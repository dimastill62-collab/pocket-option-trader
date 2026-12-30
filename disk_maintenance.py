"""Safe disk monitoring for Pocket Option AI.

Only prunes stale regular files under the app-owned temporary directory.
Never touches source code, environment files, broker data, or mounted disks.
"""
import shutil
import tempfile
import time
from pathlib import Path

APP_TEMP_DIR = Path(tempfile.gettempdir()) / "pocket-option-ai"
WARNING_PERCENT = 80
CLEANUP_PERCENT = 90
MAX_TEMP_AGE_SECONDS = 24 * 60 * 60


def disk_usage_snapshot(path="/"):
    usage = shutil.disk_usage(path)
    used_percent = round(100 * usage.used / usage.total, 1) if usage.total else 0.0
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "used_percent": used_percent,
        "warning": used_percent >= WARNING_PERCENT,
        "cleanup_threshold_reached": used_percent >= CLEANUP_PERCENT,
    }


def cleanup_owned_temp(now=None, max_age=MAX_TEMP_AGE_SECONDS):
    """Remove old files only from this application's dedicated temp directory."""
    now = time.time() if now is None else float(now)
    removed_files = 0
    removed_bytes = 0
    APP_TEMP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = APP_TEMP_DIR.resolve()
    for candidate in root.iterdir():
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if candidate.resolve().parent != root:
                continue
            stat = candidate.stat()
            if now - stat.st_mtime < max_age:
                continue
            candidate.unlink()
            removed_files += 1
            removed_bytes += stat.st_size
        except OSError:
            continue
    return {"removed_files": removed_files, "removed_bytes": removed_bytes}


def maintain_disk(now=None):
    """Clean owned temporary files only when filesystem usage reaches 90%."""
    snapshot = disk_usage_snapshot()
    if not snapshot["cleanup_threshold_reached"]:
        return {"disk": snapshot, "cleanup": {"removed_files": 0, "removed_bytes": 0}}
    return {"disk": snapshot, "cleanup": cleanup_owned_temp(now=now)}
