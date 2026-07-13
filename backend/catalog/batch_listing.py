from pathlib import Path

from catalog.importers.registry import IMPORTERS
from catalog.models import SupplierListing


def supplier_key_for_distributor(source_distributor):
    for key, config in IMPORTERS.items():
        if config["name"] == source_distributor:
            return key
    return None


def resolve_supplier_listing_for_batch(batch):
    """
    Find the SupplierListing that matches an imported batch.

    Catalog fetch and manifest import are separate steps. Batches imported
    without --listing-id stay unlinked unless we can match on manifest hash
    or a filename like direct_liquidation/888618.xlsx.
    """
    if batch.supplier_listing_id:
        return batch.supplier_listing

    if batch.file_hash:
        listing = SupplierListing.objects.filter(manifest_hash=batch.file_hash).first()
        if listing:
            return listing

    supplier_key = supplier_key_for_distributor(batch.source_distributor)
    if not supplier_key:
        return None

    external_id = Path(batch.source_file).stem
    if external_id.isdigit():
        return SupplierListing.objects.filter(
            supplier_key=supplier_key,
            external_id=external_id,
        ).first()

    return None


def link_supplier_listing_for_batch(batch):
    """Persist a resolved listing link on the batch when possible."""
    if batch.supplier_listing_id:
        return batch.supplier_listing

    listing = resolve_supplier_listing_for_batch(batch)
    if listing is None:
        return None

    batch.supplier_listing = listing
    batch.save(update_fields=["supplier_listing"])
    return listing
