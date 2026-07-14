import json

from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views import View
from django.views.generic import DetailView, ListView

from catalog.batch_listing import link_supplier_listing_for_batch
from catalog.batch_snapshots import batch_snapshot_status
from catalog.forms import LotFilterPreferenceForm
from catalog.listing_summary import supplier_listing_summary
from catalog.lot_score_storage import latest_lot_score_result
from catalog.models import (
    CatalogBatch,
    CatalogBatchLotScore,
    EnrichmentStatus,
    Marketplace,
    ProductMarketSnapshot,
    RawCatalogItem,
)
from catalog.preferences import (
    VERDICT_BADGES,
    REJECTED,
    apply_preset,
    evaluate_lot_metrics,
    get_preferences,
    list_presets,
    preference_summary,
)
from catalog.presentation import (
    serialize_batch_counts,
    serialize_catalog_item,
    serialize_item_detail_context,
    serialize_lot_score_summary,
)
from catalog.services.enrich_product import ProductEnrichmentService
from catalog.services.lot_scoring import LotScoringService
from catalog.services.market_snapshot import MarketSnapshotService

VERDICT_FILTERS = tuple(VERDICT_BADGES.keys())


def latest_scores_by_batch(batch_ids, marketplace=Marketplace.EBAY):
    """Return {batch_id: latest CatalogBatchLotScore} for the given batches."""
    latest = {}
    scores = (
        CatalogBatchLotScore.objects.filter(
            batch_id__in=batch_ids,
            marketplace=marketplace,
        )
        .order_by("batch_id", "-scored_at")
        .only("batch_id", "scored_at", "composite_lot_score", "lot_metrics")
    )
    for score in scores:
        latest.setdefault(score.batch_id, score)
    return latest

BATCH_COUNT_ANNOTATIONS = {
    "item_count": Count("items"),
    "matched_count": Count(
        "items",
        filter=Q(items__enrichment_status=EnrichmentStatus.MATCHED),
    ),
    "pending_count": Count(
        "items",
        filter=Q(items__enrichment_status=EnrichmentStatus.PENDING),
    ),
    "not_found_count": Count(
        "items",
        filter=Q(items__enrichment_status=EnrichmentStatus.NOT_FOUND),
    ),
    "error_count": Count(
        "items",
        filter=Q(items__enrichment_status=EnrichmentStatus.ERROR),
    ),
}


def annotated_batch_queryset():
    return CatalogBatch.objects.select_related("supplier_listing").annotate(
        **BATCH_COUNT_ANNOTATIONS,
    )


class CatalogBatchListView(ListView):
    model = CatalogBatch
    template_name = "catalog/batch_list.html"
    context_object_name = "batches"
    paginate_by = 25

    def get_queryset(self):
        preferences = get_preferences()
        self.preferences = preferences

        batches = list(
            annotated_batch_queryset().annotate(
                enriched_count=Count(
                    "items",
                    filter=Q(items__enrichment_status=EnrichmentStatus.MATCHED),
                ),
            ).order_by("-ingested_at"),
        )

        latest = latest_scores_by_batch([batch.id for batch in batches])
        for batch in batches:
            score = latest.get(batch.id)
            batch.composite_lot_score = score.composite_lot_score if score else None
            batch.verdict = evaluate_lot_metrics(
                score.lot_metrics if score else None,
                preferences,
            )

        self.verdict_counts = {}
        for batch in batches:
            status = batch.verdict["status"]
            self.verdict_counts[status] = self.verdict_counts.get(status, 0) + 1

        requested = self.request.GET.get("verdict")
        self.active_verdict = requested

        if requested in VERDICT_FILTERS:
            batches = [b for b in batches if b.verdict["status"] == requested]
        elif requested == "all":
            pass
        elif preferences.hide_rejected_batches:
            self.active_verdict = "hide_rejected"
            batches = [b for b in batches if b.verdict["status"] != REJECTED]

        return batches

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["preferences"] = self.preferences
        context["verdict_counts"] = self.verdict_counts
        context["active_verdict"] = self.active_verdict
        context["verdict_badges"] = VERDICT_BADGES
        context["total_batch_count"] = sum(self.verdict_counts.values())
        return context


class CatalogBatchDetailView(DetailView):
    model = CatalogBatch
    template_name = "catalog/batch_detail.html"
    context_object_name = "batch"

    def get_queryset(self):
        return annotated_batch_queryset()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["items"] = (
            self.object.items.select_related("product")
            .prefetch_related("identifiers")
            .order_by("id")
        )
        listing = link_supplier_listing_for_batch(self.object)
        context["listing_summary"] = supplier_listing_summary(listing)
        latest_score = latest_lot_score_result(self.object, marketplace=Marketplace.EBAY)
        if latest_score:
            context["lot_score_summary"] = serialize_lot_score_summary(latest_score)
            context["lot_verdict"] = evaluate_lot_metrics(
                latest_score.get("lot_metrics"),
            )
        else:
            context["lot_score_summary"] = {
                "has_score": False,
                "metrics": [],
            }
            context["lot_verdict"] = None
        context["snapshot_status"] = batch_snapshot_status(self.object)
        return context


class CatalogItemDetailView(DetailView):
    model = RawCatalogItem
    template_name = "catalog/item_detail.html"
    context_object_name = "item"
    pk_url_kwarg = "item_pk"

    def get_queryset(self):
        return (
            RawCatalogItem.objects.filter(catalog_batch_id=self.kwargs["pk"])
            .select_related("product", "catalog_batch")
            .prefetch_related("identifiers", "product__identifiers")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        item = self.object
        batch = item.catalog_batch
        context["batch"] = batch

        score_result = LotScoringService().score_item(
            item,
            marketplace=Marketplace.EBAY,
        )

        snapshot = None
        if item.product_id:
            snapshot = (
                ProductMarketSnapshot.objects.filter(
                    product_id=item.product_id,
                    marketplace=Marketplace.EBAY,
                )
                .order_by("-fetched_at")
                .first()
            )

        context.update(
            serialize_item_detail_context(
                item,
                score_result=score_result,
                snapshot=snapshot,
            ),
        )
        return context


class BatchEnrichView(View):

    def post(self, request, pk):
        batch = get_object_or_404(CatalogBatch, pk=pk)

        try:
            payload = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        item_ids = payload.get("item_ids")
        service = ProductEnrichmentService()
        base_qs = batch.items.select_related("product").prefetch_related("identifiers")

        if item_ids is not None:
            if not isinstance(item_ids, list) or not item_ids:
                return JsonResponse(
                    {"error": "item_ids must be a non-empty list"},
                    status=400,
                )

            items = list(base_qs.filter(id__in=item_ids).order_by("id"))
            if len(items) != len(set(item_ids)):
                return JsonResponse(
                    {"error": "One or more item IDs are invalid for this batch"},
                    status=400,
                )

            results = service.enrich_items_force(items)
        else:
            items = list(
                base_qs.exclude(enrichment_status=EnrichmentStatus.MATCHED).order_by("id"),
            )
            results = service.enrich_items(items)

        batch = annotated_batch_queryset().get(pk=batch.pk)
        results["batch"] = serialize_batch_counts(batch)
        return JsonResponse(results)


class BatchScoreView(View):

    def post(self, request, pk):
        batch = get_object_or_404(CatalogBatch, pk=pk)

        try:
            payload = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        score_result = LotScoringService().score_and_persist_batch(
            batch,
            marketplace=Marketplace.EBAY,
            fetch_missing_snapshots=False,
        )
        lot_score_summary = serialize_lot_score_summary(score_result)
        results_html = render_to_string(
            "catalog/lot_score_results.html",
            {"lot_score_summary": lot_score_summary},
        )

        return JsonResponse(
            {
                "lot_score_summary": lot_score_summary,
                "results_html": results_html,
                "scorable_items": score_result.get("scorable_items"),
                "skipped_items": score_result.get("skipped_items"),
                "total_items": score_result.get("total_items"),
                "lot_score_id": score_result.get("lot_score_id"),
            },
        )


class BatchFetchSnapshotsView(View):

    def post(self, request, pk):
        batch = get_object_or_404(CatalogBatch, pk=pk)

        try:
            payload = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        status = batch_snapshot_status(batch)
        if not status["enabled"]:
            return JsonResponse(
                {"error": "No matched products with UPCs are available to snapshot"},
                status=400,
            )

        refresh = bool(payload.get("refresh", status["refresh"]))
        results = MarketSnapshotService().fetch_batch_snapshots(
            batch,
            marketplace=Marketplace.EBAY,
            refresh=refresh,
        )
        updated_status = batch_snapshot_status(batch)

        return JsonResponse(
            {
                **results,
                "snapshot_status": updated_status,
            },
        )


class CatalogItemRawDataView(View):

    def get(self, request, pk, item_pk):
        batch = get_object_or_404(CatalogBatch, pk=pk)
        item = get_object_or_404(batch.items, pk=item_pk)

        if item.raw_data is None:
            return JsonResponse({"raw_data": None})

        return JsonResponse({"raw_data": item.raw_data})


class LotFilterPreferenceView(View):
    template_name = "catalog/preferences.html"

    def get(self, request):
        preferences = get_preferences()
        form = LotFilterPreferenceForm(instance=preferences)
        return render(request, self.template_name, self._context(form, preferences))

    def post(self, request):
        preferences = get_preferences()

        preset_key = request.POST.get("preset")
        if preset_key:
            preset = apply_preset(preferences, preset_key)
            if preset is None:
                messages.error(request, "Unknown preset profile.")
            else:
                messages.success(
                    request,
                    f"Applied the {preset['label']} preset profile.",
                )
            return redirect("catalog:preferences")

        form = LotFilterPreferenceForm(request.POST, instance=preferences)
        if form.is_valid():
            form.save()
            messages.success(request, "Lot filter preferences saved.")
            return redirect("catalog:preferences")
        return render(request, self.template_name, self._context(form, preferences))

    def _context(self, form, preferences):
        return {
            "form": form,
            "active_rules": preference_summary(preferences),
            "presets": list_presets(),
        }
