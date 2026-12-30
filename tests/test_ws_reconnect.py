import unittest
from unittest.mock import AsyncMock, patch

from pocket_option_ws import PocketOptionWebSocketClient


class WebSocketReconnectTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self):
        client = object.__new__(PocketOptionWebSocketClient)
        client._reconnect_lock = __import__("asyncio").Lock()
        client._shutdown = False
        client.connected = False
        client.authenticated = False
        client.catalog_ready = False
        client.feed_ready = False
        client.last_error = "Pocket Option Socket.IO DISCONNECT (41)."
        client.ws = None
        client.session = None
        client.pending_binary = None
        client._active_chart_key = ("EURUSD", 60)
        client._watchlist_symbol = "EURUSD"
        client.is_connected = lambda: client.connected
        return client

    async def test_reconnect_reauthenticates_after_disconnect(self):
        client = self.make_client()

        async def connect():
            self.assertIsNone(client.last_error)
            client.connected = True
            client.authenticated = True
            client.catalog_ready = True

        client._connect = AsyncMock(side_effect=connect)
        with patch("pocket_option_ws.asyncio.sleep", new=AsyncMock()):
            await client._reconnect_loop()

        client._connect.assert_awaited_once()
        self.assertTrue(client.connected)
        self.assertTrue(client.authenticated)

    async def test_shutdown_prevents_reconnect_attempt(self):
        client = self.make_client()
        client._shutdown = True
        client._connect = AsyncMock()
        await client._reconnect_loop()
        client._connect.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
