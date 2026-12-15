import io
import unittest
import urllib.error
from unittest.mock import patch

from scripts import live_market_audit


class LiveAuditRetryTests(unittest.TestCase):
    def test_retries_transient_gateway_error_once(self):
        gateway_error = urllib.error.HTTPError(
            "https://example.invalid/api/health",
            502,
            "Bad Gateway",
            {},
            io.BytesIO(b'{"error":"temporary gateway failure"}'),
        )

        class SuccessfulResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def read(self):
                return b'{"status":"connected"}'

        with patch.object(
            live_market_audit.urllib.request,
            "urlopen",
            side_effect=[gateway_error, SuccessfulResponse()],
        ) as urlopen, patch.object(live_market_audit.time, "sleep") as sleep:
            status, payload = live_market_audit.get_json("/api/health", timeout=1)

        self.assertEqual(status, 200)
        self.assertEqual(payload, {"status": "connected"})
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(1)


if __name__ == "__main__":
    unittest.main()
