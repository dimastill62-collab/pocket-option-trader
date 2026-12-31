import unittest
from unittest.mock import patch

import app as application


class ProcessHealthTests(unittest.TestCase):
    def setUp(self):
        self.client = application.app.test_client()
        self.previous_guard_time = application._LAST_DISK_GUARD_RUN
        application._LAST_DISK_GUARD_RUN = 0.0

    def tearDown(self):
        application._LAST_DISK_GUARD_RUN = self.previous_guard_time

    def test_healthz_does_not_run_disk_maintenance(self):
        with patch.object(application, "maintain_disk") as maintenance:
            response = self.client.get("/healthz")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "ok")
        maintenance.assert_not_called()

    def test_regular_request_still_runs_periodic_disk_guard(self):
        snapshot = {
            "disk": {"warning": False, "used_percent": 50.0},
            "cleanup": {"removed_files": 0},
        }
        with patch.object(application, "maintain_disk", return_value=snapshot) as maintenance:
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        maintenance.assert_called_once()


if __name__ == "__main__":
    unittest.main()
