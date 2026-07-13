import json

from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views import View
from django.views.generic import DetailView, ListView

from catalog.batch_listing import link_supplier_listing_for_batch
from catalog.listing_summary import supplier_listing_summary
from catalog.models import CatalogBatch, EnrichmentStatus
from catalog.presentation import serialize_batch_counts, serialize_catalog_item
from catalog.services.enrich_product import ProductEnrichmentService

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
        return annotated_batch_queryset().annotate(
            enriched_count=Count(
                "items",
                filter=Q(items__enrichment_status=EnrichmentStatus.MATCHED),
            ),
        ).order_by("-ingested_at")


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


class CatalogItemRawDataView(View):

    def get(self, request, pk, item_pk):
        batch = get_object_or_404(CatalogBatch, pk=pk)
        item = get_object_or_404(batch.items, pk=item_pk)

        if item.raw_data is None:
            return JsonResponse({"raw_data": None})

        return JsonResponse({"raw_data": item.raw_data})
