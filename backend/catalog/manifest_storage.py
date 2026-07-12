"""
Local filesystem paths and hashing for downloaded supplier manifests.

Layout: {MANIFEST_BASE_DIR}/{supplier_key}/{external_id}{extension}
Default base dir is /data/manifests (override via MANIFEST_BASE_DIR env var).
"""
import hashlib
import os
from pathlib import Path
from urllib.parse import urlparse


def get_manifest_base_dir():
    return Path(os.environ.get("MANIFEST_BASE_DIR", "/data/manifests"))


def extension_from_url(url):
    suffix = Path(urlparse(url).path).suffix.lower()
    return suffix if suffix else ".xlsx"  # Direct Liquidation manifests are Excel


def manifest_path_for_listing(listing, base_dir=None):
    base = base_dir or get_manifest_base_dir()
    filename = f"{listing.external_id}{extension_from_url(listing.manifest_url)}"
    return base / listing.supplier_key / filename


def calculate_file_hash(file_path):
    sha256 = hashlib.sha256()

    with open(file_path, "rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(8192), b""):
            sha256.update(chunk)

    return sha256.hexdigest()
