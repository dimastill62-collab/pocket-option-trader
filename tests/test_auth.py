import unittest

import app as app_module


class EmailAuthTests(unittest.TestCase):
    def setUp(self):
        with app_module._AUTH_LOCK:
            app_module._AUTH_USERS.clear()
            app_module._AUTH_ATTEMPTS.clear()
        self.client = app_module.app.test_client()

    def test_register_login_and_logout_with_email(self):
        response = self.client.post(
            "/api/auth/register",
            json={"email": "Trader@example.com", "password": "strong-password-123"},
            base_url="https://localhost",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["email"], "trader@example.com")
        self.assertFalse(response.get_json()["emailVerified"])

        me = self.client.get("/api/auth/me", base_url="https://localhost")
        self.assertTrue(me.get_json()["authenticated"])

        logout = self.client.post("/api/auth/logout", base_url="https://localhost")
        self.assertFalse(logout.get_json()["authenticated"])
        self.assertFalse(self.client.get("/api/auth/me", base_url="https://localhost").get_json()["authenticated"])

        login = self.client.post(
            "/api/auth/login",
            json={"email": "TRADER@example.com", "password": "strong-password-123"},
            base_url="https://localhost",
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.get_json()["authenticated"])

    def test_register_rejects_invalid_email_and_short_password(self):
        invalid_email = self.client.post(
            "/api/auth/register",
            json={"email": "not-an-email", "password": "long-password-123"},
            base_url="https://localhost",
        )
        self.assertEqual(invalid_email.status_code, 400)
        short_password = self.client.post(
            "/api/auth/register",
            json={"email": "a@example.com", "password": "short"},
            base_url="https://localhost",
        )
        self.assertEqual(short_password.status_code, 400)

    def test_duplicate_email_is_rejected(self):
        body = {"email": "same@example.com", "password": "strong-password-123"}
        first = self.client.post("/api/auth/register", json=body, base_url="https://localhost")
        second = self.client.post("/api/auth/register", json=body, base_url="https://localhost")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 409)

    def test_login_does_not_disclose_unknown_email(self):
        response = self.client.post(
            "/api/auth/login",
            json={"email": "missing@example.com", "password": "strong-password-123"},
            base_url="https://localhost",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error"], "Неверная почта или пароль.")


if __name__ == "__main__":
    unittest.main()
