import unittest

import app as app_module


class PublicTerminalAccessTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    def test_terminal_opens_without_login(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"pocketoption", response.data.lower())

    def test_read_only_outcomes_api_is_public(self):
        response = self.client.get("/api/outcomes")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.get_json(), dict)

    def test_old_access_routes_are_removed(self):
        self.assertEqual(self.client.get("/access").status_code, 404)
        self.assertEqual(self.client.post("/api/access/logout").status_code, 404)


if __name__ == "__main__":
    unittest.main()
