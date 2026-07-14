import os

SANDBOX_EMPTY_SNAPSHOT_WARNING = (
    "eBay sandbox often returns zero active listings for real UPCs. "
    "Snapshots were saved but market metrics will be empty. "
    "Run seed_demo_batch for local design data, or use EBAY_ENV=production "
    "for live market data."
)


def ebay_environment():
    return os.environ.get("EBAY_ENV", "sandbox").lower()


def is_ebay_sandbox():
    return ebay_environment() != "production"


def sandbox_empty_snapshot_warning(empty_snapshots):
    if not is_ebay_sandbox() or empty_snapshots <= 0:
        return None

    return {
        "code": "SANDBOX_EMPTY_SNAPSHOTS",
        "message": SANDBOX_EMPTY_SNAPSHOT_WARNING,
        "empty_snapshots": empty_snapshots,
    }
