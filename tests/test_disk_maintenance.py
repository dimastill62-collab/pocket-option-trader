import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import disk_maintenance as maintenance


class DiskMaintenanceTests(unittest.TestCase):
    def test_cleanup_removes_only_old_regular_files_in_owned_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "owned"
            root.mkdir()
            old_file = root / "old.tmp"
            new_file = root / "new.tmp"
            old_file.write_text("old")
            new_file.write_text("new")
            old_time = time.time() - 10_000
            os.utime(old_file, (old_time, old_time))
            with patch.object(maintenance, "APP_TEMP_DIR", root):
                result = maintenance.cleanup_owned_temp(now=time.time(), max_age=3600)
            self.assertFalse(old_file.exists())
            self.assertTrue(new_file.exists())
            self.assertEqual(result["removed_files"], 1)
            self.assertEqual(result["removed_bytes"], 3)

    def test_cleanup_does_not_follow_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "owned"
            root.mkdir()
            protected = base / "important.txt"
            protected.write_text("keep")
            link = root / "link.tmp"
            link.symlink_to(protected)
            old_time = time.time() - 10_000
            os.utime(link, (old_time, old_time), follow_symlinks=False)
            with patch.object(maintenance, "APP_TEMP_DIR", root):
                result = maintenance.cleanup_owned_temp(now=time.time(), max_age=3600)
            self.assertTrue(protected.exists())
            self.assertTrue(link.is_symlink())
            self.assertEqual(result["removed_files"], 0)

    def test_maintenance_cleans_only_at_ninety_percent(self):
        snapshot = {
            "total_bytes": 1000, "used_bytes": 850, "free_bytes": 150,
            "used_percent": 85.0, "warning": True,
            "cleanup_threshold_reached": False,
        }
        with patch.object(maintenance, "disk_usage_snapshot", return_value=snapshot), patch.object(
            maintenance, "cleanup_owned_temp"
        ) as cleanup:
            result = maintenance.maintain_disk()
        cleanup.assert_not_called()
        self.assertEqual(result["disk"]["used_percent"], 85.0)

    def test_maintenance_runs_cleanup_at_ninety_percent(self):
        snapshot = {
            "total_bytes": 1000, "used_bytes": 920, "free_bytes": 80,
            "used_percent": 92.0, "warning": True,
            "cleanup_threshold_reached": True,
        }
        with patch.object(maintenance, "disk_usage_snapshot", return_value=snapshot), patch.object(
            maintenance, "cleanup_owned_temp",
            return_value={"removed_files": 2, "removed_bytes": 128}
        ) as cleanup:
            result = maintenance.maintain_disk()
        cleanup.assert_called_once()
        self.assertEqual(result["cleanup"]["removed_files"], 2)


if __name__ == "__main__":
    unittest.main()
