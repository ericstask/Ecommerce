from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from catalog.demo_seed import DemoBatchExistsError, seed_demo_batch


class Command(BaseCommand):
    help = (
        "Seed a demo catalog batch with supplier listing, mixed enrichment "
        "states, and synthetic eBay snapshots for local UI design."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Delete and recreate the demo batch if it already exists.",
        )

    def handle(self, *args, **options):
        try:
            batch = seed_demo_batch(force=options["force"])
        except DemoBatchExistsError as exc:
            raise CommandError(
                f"{exc}. Use --force to recreate it.",
            ) from exc

        detail_path = reverse("catalog:batch_detail", args=[batch.id])
        self.stdout.write(self.style.SUCCESS(f"Created demo batch #{batch.id}"))
        self.stdout.write(f"  Demo lot id: {batch.supplier_listing.external_id}")
        self.stdout.write(f"  Items: {batch.items.count()}")
        self.stdout.write(f"  Matched: {batch.items.filter(enrichment_status='MATCHED').count()}")
        self.stdout.write(f"  Detail page: {detail_path}")
        self.stdout.write(
            "Next: open the batch detail page, score the lot, or fetch snapshots "
            "to see the sandbox empty-listing warning.",
        )
