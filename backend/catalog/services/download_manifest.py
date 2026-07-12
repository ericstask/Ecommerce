"""
Download manifest files for SupplierListing records to local storage.

Skips re-download when the on-disk file hash matches the stored manifest_hash,
unless force=True.
"""
import logging

import requests
from django.db import transaction
from django.utils import timezone

from catalog.manifest_storage import (
    calculate_file_hash,
    get_manifest_base_dir,
    manifest_path_for_listing,
)
from catalog.models import SupplierListing

logger = logging.getLogger(__name__)


class ManifestDownloadService:

    def __init__(self, base_dir=None):
        self.base_dir = base_dir or get_manifest_base_dir()

    def download_supplier(
        self,
        supplier_key,
        listing_id=None,
        external_id=None,
        active_only=True,
        force=False,
    ):
        listings = SupplierListing.objects.filter(supplier_key=supplier_key)

        if active_only:
            listings = listings.filter(is_active=True)

        if listing_id is not None:
            listings = listings.filter(pk=listing_id)

        if external_id is not None:
            listings = listings.filter(external_id=external_id)

        results = {
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "no_manifest_url": 0,
            "total": 0,
            "downloads": [],
        }

        for listing in listings:
            results["total"] += 1
            outcome = self.download_listing(listing, force=force)
            results["downloads"].append(outcome)

            status = outcome["status"]
            if status in results:
                results[status] += 1

        logger.info(
            "Manifest download complete for %s: downloaded=%s skipped=%s "
            "failed=%s no_manifest_url=%s total=%s",
            supplier_key,
            results["downloaded"],
            results["skipped"],
            results["failed"],
            results["no_manifest_url"],
            results["total"],
            extra={
                "supplier_key": supplier_key,
                "manifests_downloaded": results["downloaded"],
                "manifests_skipped": results["skipped"],
                "manifests_failed": results["failed"],
                "manifests_no_url": results["no_manifest_url"],
                "manifests_total": results["total"],
            },
        )

        return results

    @transaction.atomic
    def download_listing(self, listing, force=False):
        base_outcome = {
            "listing_id": listing.id,
            "external_id": listing.external_id,
            "supplier_key": listing.supplier_key,
        }

        if not listing.manifest_url:
            return {
                **base_outcome,
                "status": "no_manifest_url",
                "path": "",
                "error": "Listing has no manifest URL",
            }

        local_path = manifest_path_for_listing(listing, base_dir=self.base_dir)

        try:
            # Skip download when the on-disk file hasn't changed.
            if local_path.exists() and not force:
                file_hash = calculate_file_hash(local_path)
                if listing.manifest_hash == file_hash:
                    if listing.local_manifest_path != str(local_path):
                        listing.local_manifest_path = str(local_path)
                        listing.save(update_fields=["local_manifest_path"])

                    return {
                        **base_outcome,
                        "status": "skipped",
                        "path": str(local_path),
                    }

            local_path.parent.mkdir(parents=True, exist_ok=True)

            response = requests.get(listing.manifest_url, timeout=60)
            response.raise_for_status()
            local_path.write_bytes(response.content)

            file_hash = calculate_file_hash(local_path)
            listing.local_manifest_path = str(local_path)
            listing.manifest_hash = file_hash
            listing.last_downloaded_at = timezone.now()
            listing.save(
                update_fields=[
                    "local_manifest_path",
                    "manifest_hash",
                    "last_downloaded_at",
                ],
            )

            logger.info(
                "Downloaded manifest for listing %s to %s",
                listing.external_id,
                local_path,
                extra={
                    "listing_id": listing.id,
                    "external_id": listing.external_id,
                    "supplier_key": listing.supplier_key,
                    "manifest_path": str(local_path),
                },
            )

            return {
                **base_outcome,
                "status": "downloaded",
                "path": str(local_path),
            }

        except requests.RequestException as exc:
            logger.warning(
                "Failed to download manifest for listing %s: %s",
                listing.external_id,
                exc,
                extra={
                    "listing_id": listing.id,
                    "external_id": listing.external_id,
                    "supplier_key": listing.supplier_key,
                    "manifest_url": listing.manifest_url,
                },
            )
            return {
                **base_outcome,
                "status": "failed",
                "path": str(local_path),
                "error": str(exc),
            }
