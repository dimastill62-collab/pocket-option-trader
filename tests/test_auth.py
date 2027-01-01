import os
import unittest

os.environ["SITE_ACCESS_PASSWORD_HASH"] = "pbkdf2_sha256$310000$00112233445566778899aabbccddeeff$8b7228aa35ad176e95a677b3024aaf647b3101daf565e245273aeb00effe6727"
os.environ["APP_SECRET_KEY"] = "test-session-signing-key-not-for-production"

import app as app_module


class SiteAccessTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config["ENFORCE_ACCESS_IN_TESTS"] = True
        with app_module._ACCESS_LOCK:
            app_module._ACCESS_ATTEMPTS.clear()
        self.client = app_module.app.test_client()

    def tearDown(self):
        app_module.app.config["ENFORCE_ACCESS_IN_TESTS"] = False

    def test_terminal_and_api_are_locked_until_password(self):
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get("/api/markets").status_code, 401)
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        self.assertEqual(self.client.get("/access").status_code, 200)

    def test_correct_password_opens_terminal_and_logout_locks_it_again(self):
        login = self.client.post("/access", data={"password": "test-only-password-123"}, base_url="https://localhost")
        self.assertEqual(login.status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)
        logout = self.client.post("/api/access/logout", base_url="https://localhost")
        self.assertFalse(logout.get_json()["authenticated"])
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_wrong_password_is_rejected(self):
        response = self.client.post("/access", data={"password": "wrong-password"}, base_url="https://localhost")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_logout_endpoint_is_not_public(self):
        response = self.client.post("/api/access/logout", base_url="https://localhost")
        self.assertEqual(response.status_code, 401)

    def test_static_assets_remain_available_before_login(self):
        response = self.client.get("/static/style.css")
        self.assertNotEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
