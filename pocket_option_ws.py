"""Read-only Pocket Option Socket.IO connector for the browser sessionToken AUTH format.

This connector is deliberately DEMO/read-only: no order methods are implemented.
"""
import asyncio
import json
import struct
import logging
import math
import os
import threading
import time
from collections import OrderedDict, defaultdict, deque
from concurrent.futures import TimeoutError as FutureTimeout

import aiohttp


logger = logging.getLogger("nova.pocket_option_ws")

# The broker history endpoint currently returns about 150 candles per page.
# Budget pagination against the observed page size, not an assumed 200.
HISTORY_PAGE_TARGET_ROWS = 150
HISTORY_MAX_PAGES = 100


def history_page_budget(count, period=60):
    count = max(1, int(count))
    period = max(1, int(period))
    if period < 60:
        # Fast-history tick payloads are folded into roughly 12 minute buckets
        # per 15-minute request window. Budget pages from the requested minute
        # coverage instead of pretending each raw tick is a separate candle.
        estimated_rows_per_page = 12
        return min(
            HISTORY_MAX_PAGES,
            max(1, (count + estimated_rows_per_page - 1) // estimated_rows_per_page + 2),
        )
    return min(HISTORY_MAX_PAGES, max(1, (count + HISTORY_PAGE_TARGET_ROWS - 1) // HISTORY_PAGE_TARGET_ROWS + 2))


class PocketOptionWebSocketError(RuntimeError):
    pass


def _touch_lru(mapping, key):
    """Mark a cached mapping entry as recently used (works with dict test doubles)."""
    if key not in mapping:
        return
    if hasattr(mapping, "move_to_end"):
        mapping.move_to_end(key)
    else:
        value = mapping.pop(key)
        mapping[key] = value


def _trim_lru(mapping, max_items):
    while len(mapping) > max_items:
        try:
            mapping.popitem(last=False)
        except TypeError:
            mapping.pop(next(iter(mapping)), None)


class PocketOptionWebSocketClient:
    DEFAULT_WS_URL = "wss://demo-api-eu.po.market/socket.io/?EIO=4&transport=websocket"
    TICK_BUFFER_MAX_SYMBOLS = 256
    TICK_BUFFER_MAX_PER_SYMBOL = 12000
    HISTORY_MAX_KEYS = 8
    HISTORY_MAX_CANDLES_PER_KEY = 12000

    def __init__(self, token, uid, lang="ru", current_url="cabinet", ws_url=None):
        # Current Pocket Option browser AUTH dialect for this endpoint:
        # {"session": "...", "isDemo": 1, "uid": 123, "platform": 2,
        #  "isFastHistory": true, "isOptimized": true}
        self.token = str(token).strip()
        self.uid = str(uid).strip()
        self.lang = str(lang or "ru").strip()
        self.auth_format = str(os.environ.get("POCKET_OPTION_AUTH_FORMAT", "session")).strip().lower()
        # The current sessionToken browser dialect is issued from the demo
        # trading screen; a bare "cabinet" URL can be silently ignored by AUTH.
        default_url = "cabinet/demo-quick-high-low" if self.auth_format in ("sessiontoken", "browser", "legacy") else "cabinet"
        self.current_url = str(current_url or os.environ.get("POCKET_OPTION_CURRENT_URL") or default_url).strip()
        self.is_chart_auth = str(os.environ.get("POCKET_OPTION_IS_CHART", "1")).strip()
        self.ws_url = str(ws_url or self.DEFAULT_WS_URL).strip()
        try:
            self.platform = int(os.environ.get("POCKET_OPTION_PLATFORM", "2"))
            self.is_demo_auth = str(os.environ.get("POCKET_OPTION_IS_DEMO", "1")).strip().lower() in ("1", "true", "yes")
        except (TypeError, ValueError):
            raise PocketOptionWebSocketError("Проверь POCKET_OPTION_PLATFORM и POCKET_OPTION_IS_DEMO в Render Environment.")
        if not self.token or not self.uid:
            raise PocketOptionWebSocketError("Нужны session из AUTH и uid из того же браузерного AUTH.")
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, daemon=True, name="po-ws-loop")
        self.thread.start()
        self.ws = None
        self.session = None
        self.reader_task = None
        self.connected = False
        self.authenticated = False
        self.feed_ready = False  # True only after a real broker tick is accepted.
        self.catalog_ready = False  # Asset metadata is not proof of a live price feed.
        self.demo_confirmed = False
        self.last_message_at = 0.0
        self.last_quote_at = 0.0
        self.last_quote_by_symbol = OrderedDict()
        self.last_error = None
        self.pending_binary = None
        self.assets = []
        self.asset_id_to_symbol = {}
        self._logged_tick_symbols = set()
        # Retain full-resolution buffers for a bounded set of recently used
        # symbols. Per-symbol tick depth remains 5,000; only inactive symbols
        # are evicted when the cache reaches its cap.
        self._ticks = OrderedDict()
        self._history_time_offsets = OrderedDict()
        self.history = OrderedDict()
        self.history_waiters = {}
        self.request_index = 0
        self.subscriptions = OrderedDict()
        self.subscription_sent_at = OrderedDict()
        self.lock = threading.RLock()
        # Pocket Option streams the chart symbol, not arbitrary concurrent
        # scanner symbols. Serialize chart switches and wait for a real tick.
        self._quote_subscription_lock = threading.Lock()
        # Pocket Option has a chart stream plus a small watchlist stream pool.
        # Rotate one watchlist subscription with the scanner and track the chart
        # target explicitly; a historical "subscribed once" cache is not proof
        # that the broker is still streaming that symbol.
        self._active_chart_key = None
        self._watchlist_symbol = None
        self._shutdown = False
        self._reconnect_task = None
        self._reconnect_lock = asyncio.Lock()
        self._submit(self._connect(), timeout=35)

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _submit(self, coro, timeout=30):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=timeout)

    def _build_auth_payload(self):
        """Build the exact Pocket Option AUTH dialect selected for this session."""
        if self.auth_format in ("sessiontoken", "browser", "legacy"):
            return {
                "sessionToken": self.token,
                "uid": int(self.uid),
                "lang": self.lang,
                "currentUrl": self.current_url,
                "isChart": int(self.is_chart_auth),
            }
        return {
            "session": self.token,
            "isDemo": 1 if self.is_demo_auth else 0,
            "uid": int(self.uid),
            "platform": self.platform,
            "isFastHistory": True,
            "isOptimized": True,
        }

    async def _connect(self):
        headers = {
            "Origin": "https://pocketoption.com",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        self.session = aiohttp.ClientSession(headers=headers)
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=None, autoping=True, receive_timeout=None)
        opened = False
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            msg = await self.ws.receive(timeout=10)
            if msg.type == aiohttp.WSMsgType.TEXT and msg.data.startswith("0"):
                opened = True
                break
            if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break
        if not opened:
            raise PocketOptionWebSocketError("Не получен Engine.IO OPEN от Pocket Option.")
        await self.ws.send_str("40")
        socketio_ok = False
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            msg = await self.ws.receive(timeout=10)
            if msg.type == aiohttp.WSMsgType.TEXT:
                if msg.data.startswith("40"):
                    socketio_ok = True
                    break
                if msg.data.startswith("41"):
                    raise PocketOptionWebSocketError("Pocket Option отклонил Socket.IO CONNECT.")
            if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break
        if not socketio_ok:
            raise PocketOptionWebSocketError("Не подтверждён Socket.IO CONNECT.")
        self.reader_task = asyncio.create_task(self._reader())
        auth = self._build_auth_payload()
        logger.warning("PO WS sending AUTH: format=%s session_present=%s uid_present=%s", self.auth_format, bool(self.token), bool(self.uid))
        await self.ws.send_str("42" + json.dumps(["auth", auth], separators=(",", ":"), ensure_ascii=False))
        # A catalogue is public metadata, not proof that the supplied browser
        # session was accepted. In particular, sessionToken sessions can receive
        # updateAssets while an expired/mismatched AUTH is silently ignored.
        # Do not expose a half-authorized socket to the scanner.
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if self.authenticated and self.catalog_ready:
                logger.warning("PO AUTH confirmed; catalogue_ready=%s assets=%s", self.catalog_ready, len(self.assets))
                return
            if self.last_error:
                raise PocketOptionWebSocketError(self.last_error)
            await asyncio.sleep(0.1)
        if self.catalog_ready and not self.authenticated:
            raise PocketOptionWebSocketError(
                "Pocket Option прислал каталог активов, но не подтвердил AUTH. "
                "Сессия могла устареть или currentUrl не совпадает с браузерным AUTH."
            )
        raise PocketOptionWebSocketError("Тайм-аут: Pocket Option не подтвердил AUTH и не прислал каталог активов.")

    async def _reader(self):
        try:
            async for msg in self.ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self.last_message_at = time.time()
                    data = msg.data
                    # Safe protocol trace: event names only, never payloads or credentials.
                    if data.startswith("41"):
                        logger.warning("PO WS received Socket.IO DISCONNECT frame")
                    elif data.startswith("40"):
                        logger.warning("PO WS received Socket.IO CONNECT acknowledgement")
                    elif data.startswith("451-"):
                        try:
                            dash = data.find("-")
                            header = json.loads(data[dash + 1:])
                            event_name = header[0] if isinstance(header, list) and header else "unknown"
                            logger.warning("PO WS received binary event header: event=%s", event_name)
                        except Exception:
                            logger.warning("PO WS received unparseable binary event header")
                    elif data.startswith("42"):
                        try:
                            packet = json.loads(data[2:])
                            event_name = packet[0] if isinstance(packet, list) and packet else "unknown"
                            logger.warning("PO WS received event: %s", event_name)
                        except Exception:
                            logger.warning("PO WS received unparseable event frame")
                    elif data.startswith("0"):
                        logger.warning("PO WS received Engine.IO OPEN frame")
                    if data == "2":
                        await self.ws.send_str("3")
                    elif data.startswith("451-"):
                        # Socket.IO binary event: 451-[event, {_placeholder:true,num:0}]
                        # The actual JSON payload arrives in the next BINARY frame.
                        try:
                            dash = data.find("-")
                            attachments = int(data[2:dash])
                            packet = json.loads(data[dash + 1:])
                            if isinstance(packet, list) and packet:
                                self.pending_binary = {
                                    "event": packet[0],
                                    "remaining": attachments,
                                    "parts": [],
                                }
                                # The successauth event name itself is the broker's
                                # authentication acknowledgement. Its attachment may
                                # contain non-JSON binary metadata, so do not make
                                # successful authentication depend on decoding it.
                                if packet[0] in ("auth/success", "successauth", "successAuth",
                                                 "authenticated", "user_ready"):
                                    self.authenticated = True
                                    self.connected = True
                                    self.last_error = None
                                if attachments == 0:
                                    pending = self.pending_binary
                                    self.pending_binary = None
                                    await self._event(pending["event"], packet[1] if len(packet) > 1 else None)
                        except (ValueError, TypeError, IndexError):
                            self.pending_binary = None
                    elif data.startswith("42"):
                        try:
                            event = json.loads(data[2:])
                            if isinstance(event, list) and event:
                                await self._event(event[0], event[1] if len(event) > 1 else None)
                        except (ValueError, TypeError):
                            pass
                    elif data.startswith("41"):
                        self.connected = False
                        self.authenticated = False
                        self.catalog_ready = False
                        self.feed_ready = False
                        self.last_error = "Pocket Option Socket.IO DISCONNECT (41)."
                        break
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    self.last_message_at = time.time()
                    pending = self.pending_binary
                    if pending is not None:
                        logger.warning("PO WS received binary attachment: bytes=%s pending_event=%s", len(msg.data), pending.get("event"))
                        try:
                            raw = json.loads(msg.data.decode("utf-8"))
                            pending["parts"].append(raw)
                            if len(pending["parts"]) >= pending["remaining"]:
                                self.pending_binary = None
                                payload = pending["parts"][0] if len(pending["parts"]) == 1 else pending["parts"]
                                await self._event(pending["event"], payload)
                        except (UnicodeDecodeError, ValueError, TypeError):
                            # Socket.IO binary market events may carry the raw
                            # StreamUpdate attachment instead of JSON. Do not drop it.
                            if self._ingest_raw_tick(msg.data):
                                pending["remaining"] -= 1
                                if pending["remaining"] <= 0:
                                    self.pending_binary = None
                            else:
                                self.pending_binary = None
                    elif len(msg.data) >= 36:
                        # Also accept unwrapped raw StreamUpdate frames.
                        self._ingest_raw_tick(msg.data)
                    elif len(msg.data) == 19:
                        # Chafor signal/candle-close frame; not a price tick.
                        logger.debug("PO Chafor binary event received")
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    logger.warning("PO WS transport ended: message_type=%s close_code=%s exception_type=%s", msg.type, getattr(self.ws, "close_code", None), type(msg.data).__name__ if msg.type == aiohttp.WSMsgType.ERROR else "none")
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("PO WS reader failed: %s", type(exc).__name__)
            self.last_error = "WebSocket reader error: " + type(exc).__name__
        finally:
            logger.warning("PO WS reader stopped: authenticated=%s connected=%s close_code=%s", self.authenticated, self.connected, getattr(self.ws, "close_code", None))
            self.connected = False
            self.authenticated = False
            self.catalog_ready = False
            self.feed_ready = False
            # Broker sessions can be disconnected independently of the Render
            # process. Re-authenticate with the existing browser session token;
            # never reconnect after an intentional application shutdown.
            if not self._shutdown:
                task = self._reconnect_task
                if task is None or task.done():
                    self._reconnect_task = asyncio.create_task(self._reconnect_loop())

    async def _reconnect_loop(self):
        async with self._reconnect_lock:
            delay = 2.0
            while not self._shutdown and not self.is_connected():
                await asyncio.sleep(delay)
                if self._shutdown or self.is_connected():
                    return
                old_ws, old_session = self.ws, self.session
                try:
                    if old_ws is not None and not old_ws.closed:
                        await old_ws.close()
                except Exception:
                    pass
                try:
                    if old_session is not None and not old_session.closed:
                        await old_session.close()
                except Exception:
                    pass
                self.ws = None
                self.session = None
                self.pending_binary = None
                self._active_chart_key = None
                self._watchlist_symbol = None
                self.last_error = None
                try:
                    await self._connect()
                    logger.warning("PO WS session re-authenticated after broker disconnect")
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("PO WS reconnect failed: %s; retry_in=%.1fs",
                                   type(exc).__name__, delay)
                    self.connected = False
                    self.authenticated = False
                    self.catalog_ready = False
                    self.feed_ready = False
                    delay = min(delay * 2.0, 30.0)

    def _ingest_raw_tick(self, payload):
        """Decode one Pocket Option binary StreamUpdate frame into a real quote."""
        if len(payload) < 36:
            return False
        try:
            asset_id, price, stamp, volume, change, bid, ask, spread = struct.unpack_from("<IdIfffff", payload)
            symbol = self.asset_id_to_symbol.get(int(asset_id))
            now = time.time()
            if stamp:
                candidates = (float(stamp), float(stamp) + 7200.0, float(stamp) - 7200.0)
                stamp = min(candidates, key=lambda value: abs(value - now))
            if not symbol or not math.isfinite(price) or price <= 0 or abs(now - stamp) > 86400:
                count = getattr(self, "_unmatched_binary_log_count", 0)
                if count < 3:
                    logger.warning("PO raw stream frame not mapped: bytes=%s asset_id=%s mapped_assets=%s",
                                   len(payload), int(asset_id), len(self.asset_id_to_symbol))
                    self._unmatched_binary_log_count = count + 1
                return False
            key = self.normalize_symbol(symbol)
            with self.lock:
                buf = self._ticks.get(key)
                if buf is None:
                    buf = deque(maxlen=self.TICK_BUFFER_MAX_PER_SYMBOL)
                    self._ticks[key] = buf
                buf.append((stamp, price))
                _touch_lru(self._ticks, key)
                _trim_lru(self._ticks, self.TICK_BUFFER_MAX_SYMBOLS)
                previous = float(self.last_quote_by_symbol.get(key, 0) or 0)
                self.last_quote_by_symbol.pop(key, None)
                self.last_quote_by_symbol[key] = max(previous, stamp)
                _trim_lru(self.last_quote_by_symbol, self.TICK_BUFFER_MAX_SYMBOLS)
                self.last_quote_at = max(float(self.last_quote_at or 0), stamp)
            self.connected = True
            self.catalog_ready = True
            self.feed_ready = True
            if key not in self._logged_tick_symbols:
                self._logged_tick_symbols.add(key)
                logger.warning("PO first live binary tick accepted: symbol=%s age_seconds=%.2f", key, max(0.0, now - stamp))
            return True
        except (struct.error, ValueError, TypeError, OverflowError):
            return False

    async def _event(self, name, data):
        if name in ("auth/success", "successauth", "successAuth", "authenticated", "user_ready"):
            self.authenticated = True
            self.connected = True
            self.last_error = None
        elif name in ("auth/fail", "auth/error", "auth_error", "NotAuthorized"):
            # An explicit AUTH rejection overrides any earlier catalog packet.
            self.authenticated = False
            self.connected = False
            self.feed_ready = False
            self.last_error = "Pocket Option отклонил AUTH."
        elif name == "updateAssets":
            # Pocket Option has sent the asset catalog in several envelope shapes.
            # Unwrap only known catalog containers; retain the raw rows for diagnostics.
            rows = data if isinstance(data, list) else []
            if isinstance(data, dict):
                for key in ("assets", "data", "items", "result", "instruments"):
                    candidate = data.get(key)
                    if isinstance(candidate, list):
                        rows = candidate
                        break
                    if isinstance(candidate, dict):
                        rows = list(candidate.values())
                        break
                if not rows and data and all(isinstance(v, dict) for v in data.values()):
                    rows = list(data.values())
            with self.lock:
                self.assets = rows
                id_map = {}
                for item in rows:
                    try:
                        if isinstance(item, dict):
                            asset_id = item.get("id", item.get("asset_id"))
                            symbol = item.get("symbol") or item.get("asset") or item.get("code") or item.get("ticker") or item.get("name")
                        elif isinstance(item, (list, tuple)) and len(item) >= 3:
                            asset_id, symbol = item[0], item[1]
                        else:
                            continue
                        if asset_id is not None and symbol:
                            id_map[int(asset_id)] = str(symbol)
                    except (TypeError, ValueError, OverflowError):
                        continue
                self.asset_id_to_symbol = id_map
            if rows and not self.last_error:
                self.catalog_ready = True
                self.connected = True
            sample = []
            for item in rows[:3]:
                if isinstance(item, dict):
                    sample.append({k: item.get(k) for k in ("id", "asset", "symbol", "code", "name", "title", "isEnabled", "enabled", "type") if k in item})
                elif isinstance(item, (list, tuple)):
                    # Asset catalog rows are public market metadata, not credentials.
                    sample.append([str(v)[:100] if isinstance(v, (str, int, float, bool)) or v is None else type(v).__name__ for v in item[:12]])
                else:
                    sample.append(type(item).__name__)
            logger.warning("PO updateAssets parsed: payload_type=%s payload_keys=%s rows=%s sample=%s",
                           type(data).__name__, list(data.keys())[:12] if isinstance(data, dict) else [],
                           len(rows), sample)
        elif name == "updateStream":
            rows = data if isinstance(data, list) else [data]
            parsed = 0
            samples = []
            for row in rows:
                symbol = price = stamp = None
                if isinstance(row, dict):
                    symbol = row.get("asset") or row.get("symbol") or row.get("active")
                    price = row.get("price", row.get("value", row.get("close")))
                    stamp = row.get("timestamp", row.get("time"))
                elif isinstance(row, (list, tuple)) and len(row) >= 2:
                    symbol = row[0]
                    # Broker stream variants: [asset, price, timestamp],
                    # [asset, timestamp, price], or [asset, [timestamp, price]].
                    values = row[1] if isinstance(row[1], (list, tuple)) else row[1:]
                    try:
                        if len(values) >= 2:
                            a, b = float(values[0]), float(values[1])
                            if a > 1_000_000_000:
                                stamp, price = a, b
                            elif b > 1_000_000_000:
                                price, stamp = a, b
                            else:
                                price, stamp = a, b
                        else:
                            price = float(values[0])
                    except (TypeError, ValueError, IndexError):
                        pass
                try:
                    if symbol is not None and price is not None:
                        p = float(price)
                        t = float(stamp or time.time())
                        if t > 10**12:
                            t /= 1000
                        # Pocket Option's JSON updateStream timestamps can be
                        # offset by the broker server timezone (+/- 2 hours).
                        # Normalize to the candidate nearest this server's clock,
                        # matching the raw StreamUpdate decoder below.
                        now = time.time()
                        if math.isfinite(t) and t > 0:
                            t = min((t, t + 7200.0, t - 7200.0),
                                    key=lambda candidate: abs(candidate - now))
                        # Reject malformed broker ticks at ingestion, not only
                        # when a consumer later asks for the latest quote.
                        if (math.isfinite(p) and math.isfinite(t)
                                and p > 0 and t > 0 and t <= now + 2):
                            key = self.normalize_symbol(symbol)
                            if not hasattr(self, "last_quote_by_symbol"):
                                self.last_quote_by_symbol = OrderedDict()
                            if not hasattr(self, "last_quote_at"):
                                self.last_quote_at = 0.0
                            with self.lock:
                                tick_buffer = self._ticks.get(key)
                                if tick_buffer is None:
                                    tick_buffer = deque(maxlen=self.TICK_BUFFER_MAX_PER_SYMBOL)
                                    self._ticks[key] = tick_buffer
                                tick_buffer.append((t, p))
                                _touch_lru(self._ticks, key)
                                _trim_lru(self._ticks, self.TICK_BUFFER_MAX_SYMBOLS)
                                # Stream packets can arrive out of timestamp order.
                                # Keep freshness watermarks monotonic per symbol and globally.
                                self.last_quote_at = max(float(self.last_quote_at or 0), t)
                                previous_quote = float(self.last_quote_by_symbol.get(key, 0) or 0)
                                self.last_quote_by_symbol.pop(key, None)
                                self.last_quote_by_symbol[key] = max(previous_quote, t)
                                _trim_lru(self.last_quote_by_symbol, self.TICK_BUFFER_MAX_SYMBOLS)
                            parsed += 1
                            if key not in self._logged_tick_symbols:
                                self._logged_tick_symbols.add(key)
                                logger.warning("PO first live JSON tick accepted: symbol=%s age_seconds=%.2f", key, max(0.0, time.time() - t))
                except (TypeError, ValueError):
                    pass
                if len(samples) < 2:
                    if isinstance(row, dict):
                        samples.append({"keys": list(row.keys())[:10]})
                    elif isinstance(row, (list, tuple)):
                        samples.append([str(v)[:80] for v in row[:4]])
                    else:
                        samples.append(type(row).__name__)
            if parsed:
                self.feed_ready = True
                self.connected = True
            if rows:
                logger.warning("PO updateStream parsed: rows=%s ticks=%s samples=%s", len(rows), parsed, samples)
        elif name in ("updateHistoryNewFast", "updateHistory", "history", "history/success",
                      "loadHistoryPeriod", "loadHistoryPeriodFast"):
            self._store_history(data)

    def _parse_candle(self, row):
        try:
            if isinstance(row, dict):
                t = row.get("timestamp", row.get("time", row.get("from")))
                o, h, l, c = row["open"], row["high"], row["low"], row["close"]
                v = row.get("volume", 0)
            elif isinstance(row, (list, tuple)) and len(row) >= 5:
                t = row[0]
                a, b, c0, d = map(float, row[1:5])
                if b >= max(a, d) and c0 <= min(a, d):
                    o, h, l, c = a, b, c0, d
                elif c0 >= max(a, b) and d <= min(a, b):
                    o, h, l, c = a, c0, d, b
                else:
                    return None
                v = row[5] if len(row) > 5 else 0
            else:
                return None
            t = float(t)
            if t > 10**12:
                t /= 1000
            o, h, low, close = float(o), float(h), float(l), float(c)
            volume = float(v or 0)
            if (not math.isfinite(t) or t <= 0
                    or not all(math.isfinite(value) and value > 0 for value in (o, h, low, close))
                    or not math.isfinite(volume) or volume < 0
                    or h < max(o, close, low) or low > min(o, close, h)):
                return None
            return {"time": int(t), "open": o, "high": h, "low": low,
                    "close": close, "volume": volume}
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    def _store_history(self, data):
        if isinstance(data, dict):
            idx = data.get("index")
            symbol = data.get("asset") or data.get("symbol")
            period = data.get("period")
            # Pocket Option can include several parallel history arrays in one
            # event. The short "candles" array is not necessarily the complete
            # history array; parse every supported list and merge by timestamp.
            candidate_sets = [
                (name, data[name])
                for name in ("candles", "history", "data", "result", "items", "values")
                if isinstance(data.get(name), list)
            ]
            shape = {
                k: (len(v) if isinstance(v, (list, tuple, dict, str)) else type(v).__name__)
                for k, v in list(data.items())[:12]
            }
        elif isinstance(data, list):
            idx, symbol, period = None, None, None
            candidate_sets = [("root", data)]
            shape = {
                "root_len": len(data),
                "first_type": type(data[0]).__name__ if data else "empty",
                "first_len": len(data[0]) if data and isinstance(data[0], (list, tuple, dict)) else None,
            }
        else:
            logger.warning("PO history payload ignored: type=%s", type(data).__name__)
            return

        key = None
        if idx is not None:
            meta = self.history_waiters.get(int(idx))
            if meta:
                key = meta[0]
                symbol = symbol or key[0]
                period = period or key[1]
        if symbol is None:
            logger.warning(
                "PO history payload has no asset identity: index=%s keys_or_shape=%s",
                idx, shape
            )
            return
        if period is None:
            period = 60
        key = (self.normalize_symbol(symbol), int(period))

        sample_shapes = {}
        for source_name, candidates in candidate_sets:
            sample_shapes[source_name] = []
            for sample in candidates[:3]:
                if isinstance(sample, dict):
                    sample_shapes[source_name].append({"type":"dict","keys":list(sample.keys())[:12]})
                elif isinstance(sample, (list, tuple)):
                    sample_shapes[source_name].append({
                        "type":type(sample).__name__,
                        "length":len(sample),
                        "values":[str(value)[:48] for value in sample[:4]],
                        "items":[
                            {"type":type(value).__name__,"length":len(value) if isinstance(value,(list,tuple,dict,str)) else None}
                            for value in sample[:8]
                        ]
                    })
                else:
                    sample_shapes[source_name].append({"type":type(sample).__name__})
        by_timestamp = {}
        parsed_counts = {}
        tick_count = 0
        # Pocket Option's fast-history event can contain [timestamp, price]
        # tick pairs rather than OHLC rows. Build minute OHLC candles directly
        # from those real broker prices; do not fabricate volume.
        try:
            period_seconds = max(60, int(period))
        except (TypeError, ValueError):
            period_seconds = 60
        for source_name, candidates in candidate_sets:
            parsed = [row for row in (self._parse_candle(value) for value in candidates) if row]
            ticks = []
            now = time.time()
            raw_tick_stamps = []
            for value in candidates:
                try:
                    if isinstance(value, dict):
                        stamp_value = value.get("time", value.get("timestamp"))
                        price_value = value.get("price")
                        if stamp_value is None or price_value is None:
                            continue
                        raw_stamp = float(stamp_value)
                    elif isinstance(value, (list, tuple)) and len(value) == 2:
                        raw_stamp = float(value[0])
                    else:
                        continue
                    if raw_stamp > 10**12:
                        raw_stamp /= 1000.0
                    if math.isfinite(raw_stamp) and raw_stamp > 0:
                        raw_tick_stamps.append(raw_stamp)
                except (TypeError, ValueError, OverflowError):
                    continue

            # Fast-history pages can carry broker-local timestamps (+2h).
            # Infer that offset once from the newest page and keep it stable
            # across older pages; choosing the nearest offset per tick makes
            # pages older than one hour flip back into the future.
            history_offset = 0.0
            if symbol and raw_tick_stamps:
                offsets = getattr(self, "_history_time_offsets", None)
                if offsets is None:
                    offsets = OrderedDict()
                    self._history_time_offsets = offsets
                newest_raw = max(raw_tick_stamps)
                with self.lock:
                    history_offset = offsets.get(symbol)
                    if history_offset is None:
                        history_offset = 0.0
                        if idx is not None:
                            # Indexed loadHistoryPeriod replies are anchored to
                            # the requested UTC end time. Some broker fast-history
                            # pages encode their timestamps in broker-local time
                            # (UTC+2); infer the fixed offset from this request,
                            # not from a concurrent live updateHistoryNewFast
                            # packet that may already contain current UTC ticks.
                            waiter = self.history_waiters.get(int(idx))
                            expected_end = (
                                waiter[2] if waiter and len(waiter) > 2 else None
                            )
                            if expected_end is not None:
                                delta = float(expected_end) - newest_raw
                                nearest_hour_offset = round(delta / 3600.0) * 3600.0
                                if (
                                    nearest_hour_offset in (-7200.0, 7200.0)
                                    and abs(delta - nearest_hour_offset) <= 300.0
                                ):
                                    history_offset = nearest_hour_offset
                            if (
                                history_offset == 0.0
                                and newest_raw > now + 2
                                and newest_raw - 7200.0 <= now + 2
                            ):
                                history_offset = -7200.0
                            offsets[symbol] = history_offset
                        elif newest_raw > now + 2 and newest_raw - 7200.0 <= now + 2:
                            # Unindexed fast updates are not request-correlated;
                            # normalize only this packet and do not cache its
                            # offset for a later indexed historical response.
                            history_offset = -7200.0
                    if hasattr(offsets, "move_to_end") and symbol in offsets:
                        offsets.move_to_end(symbol)
                    while len(offsets) > self.TICK_BUFFER_MAX_SYMBOLS:
                        offsets.popitem(last=False)

            for value in candidates:
                try:
                    if isinstance(value, dict):
                        stamp_value = value.get("time", value.get("timestamp"))
                        price_value = value.get("price")
                        if stamp_value is None or price_value is None:
                            continue
                        stamp, price = float(stamp_value), float(price_value)
                    elif isinstance(value, (list, tuple)) and len(value) == 2:
                        stamp, price = float(value[0]), float(value[1])
                    else:
                        continue
                    if stamp > 10**12:
                        stamp /= 1000.0
                    stamp += history_offset
                    if (not math.isfinite(stamp) or not math.isfinite(price)
                            or stamp <= 0 or stamp > now + 2 or price <= 0):
                        continue
                    ticks.append((stamp, price))
                except (TypeError, ValueError, OverflowError):
                    continue
            ticks.sort(key=lambda item: item[0])
            if ticks:
                # Merge historical broker ticks with any live ticks already
                # buffered. OrderedDict does not auto-create missing keys, so
                # create the deque explicitly and keep the result chronological.
                tick_symbol = self.normalize_symbol(symbol)
                with self.lock:
                    tick_buffer = self._ticks.get(tick_symbol)
                    if tick_buffer is None:
                        tick_buffer = deque(maxlen=self.TICK_BUFFER_MAX_PER_SYMBOL)
                        self._ticks[tick_symbol] = tick_buffer
                    merged_ticks = {stamp: price for stamp, price in tick_buffer}
                    for stamp, price in ticks:
                        merged_ticks[stamp] = price
                    tick_buffer.clear()
                    tick_buffer.extend(sorted(merged_ticks.items())[-self.TICK_BUFFER_MAX_PER_SYMBOL:])
                    _touch_lru(self._ticks, tick_symbol)
                    _trim_lru(self._ticks, self.TICK_BUFFER_MAX_SYMBOLS)
            tick_bars = {}
            for stamp, price in ticks:
                bucket = int(stamp) // period_seconds * period_seconds
                bar = tick_bars.get(bucket)
                if bar is None:
                    tick_bars[bucket] = {
                        "time": bucket, "open": price, "high": price,
                        "low": price, "close": price, "volume": 0
                    }
                else:
                    bar["high"] = max(bar["high"], price)
                    bar["low"] = min(bar["low"], price)
                    bar["close"] = price
            parsed.extend(tick_bars.values())
            tick_count += len(ticks)
            parsed_counts[source_name] = len(parsed)
            for row in parsed:
                by_timestamp[row["time"]] = row
        candles = sorted(by_timestamp.values(), key=lambda row: row["time"])
        tick_stamps = [stamp for stamp, _ in ticks]
        unique_tick_times = len({int(round(stamp * 1000.0)) for stamp in tick_stamps})
        tick_span_seconds = max(tick_stamps) - min(tick_stamps) if len(tick_stamps) > 1 else 0.0
        tick_start = min(tick_stamps) if tick_stamps else 0.0
        tick_end = max(tick_stamps) if tick_stamps else 0.0
        logger.warning(
            "PO history decoded: type=%s keys_or_shape=%s parsed_by_source=%s parsed_unique=%s tick_points=%s unique_tick_times=%s tick_span_seconds=%.1f tick_start=%.3f tick_end=%.3f index=%s symbol=%s period=%s",
            type(data).__name__, shape, parsed_counts, len(candles), tick_count,
            unique_tick_times, tick_span_seconds, tick_start, tick_end, idx, str(symbol)[:40], period
        )
        if not candles:
            logger.warning("PO history sample structure: %s", sample_shapes)
        if not candles:
            return

        # Merge indexed replies and unsolicited history updates so a compact
        # response cannot replace a larger history already received for the key.
        with self.lock:
            merged = {row["time"]: row for row in self.history.get(key, [])}
            merged.update({row["time"]: row for row in candles})
            self.history.pop(key, None)
            self.history[key] = sorted(merged.values(), key=lambda row: row["time"])[-self.HISTORY_MAX_CANDLES_PER_KEY:]
            _trim_lru(self.history, self.HISTORY_MAX_KEYS)
            resolved_history = list(self.history.get(key, []))
        if idx is not None:
            waiter = self.history_waiters.get(int(idx))
            if waiter and not waiter[1].done():
                waiter[1].set_result(resolved_history)
        else:
            # Fast tick-history replies may omit the request index even though
            # they carry the requested asset and period. Resolve only an
            # unambiguous waiter for this exact key; never wake another symbol
            # or a concurrent request with unrelated broker history.
            matching_waiters = [
                waiter for waiter in self.history_waiters.values()
                if waiter[0] == key and not waiter[1].done()
            ]
            if len(matching_waiters) == 1:
                matching_waiters[0][1].set_result(resolved_history)

    @staticmethod
    def normalize_symbol(symbol):
        # Canonicalize broker tick keys and UI symbols identically.
        # Forex: "AUD/JPY" -> "AUDJPY"; OTC: "AUD/JPY OTC" -> "AUDJPY_otc".
        # Pocket Option's updateAssets catalog prefixes symbols with '#',
        # while the website/API uses the same symbol without that marker.
        # Strip it before canonicalizing so raw binary StreamUpdate ticks map
        # to the exact same key used by latest_tick('EURUSD' / 'AAPL_otc').
        s = str(symbol).strip().lstrip("#").strip()
        upper = s.upper()
        if upper.endswith(" OTC"):
            return s[:-4].upper().replace("/", "").replace(" ", "") + "_otc"
        if upper.endswith("_OTC"):
            return s[:-4].upper().replace("/", "").replace(" ", "") + "_otc"
        return upper.replace("/", "").replace(" ", "")

    def is_connected(self):
        # The server may have started closing the transport before the reader
        # coroutine has processed the DISCONNECT frame. Never reuse that socket.
        try:
            transport_open = (
                self.loop.is_running()
                and self.ws is not None
                and not self.ws.closed
            )
        except Exception:
            transport_open = False
        # Only a positively acknowledged browser session may be reused.
        # updateAssets alone is not authentication and must never unlock scans.
        return bool(self.connected and self.authenticated and self.catalog_ready and transport_open)

    def is_responsive(self, seconds=90):
        return self.is_connected() and time.time() - self.last_message_at < seconds

    def is_demo(self):
        # The token-only guest/demo session is read-only here. Never enable orders.
        return False

    def get_server_time(self):
        return int(time.time())

    def active_assets(self):
        deadline = time.time() + 12
        while time.time() < deadline:
            with self.lock:
                if self.assets:
                    return list(self.assets)
            time.sleep(0.2)
        raise PocketOptionWebSocketError("Подключение есть, но Pocket Option не прислал updateAssets.")

    def ticks_for(self, symbol, limit=1000):
        key = self.normalize_symbol(symbol)
        with self.lock:
            rows = self._ticks.get(key, ())
            _touch_lru(self._ticks, key)
            safe_limit = max(0, min(int(limit), self.TICK_BUFFER_MAX_PER_SYMBOL))
            return list(rows)[-safe_limit:] if safe_limit else []

    def latest_tick(self, symbol, max_age=30):
        """Return the latest broker tick only while its broker timestamp is fresh."""
        # Never assume append order equals exchange timestamp order.
        # A delayed packet must not hide a newer valid quote already buffered.
        rows = self.ticks_for(
            symbol, limit=getattr(self, "TICK_BUFFER_MAX_PER_SYMBOL", 5000)
        )
        if not rows:
            return None
        valid = []
        for row in rows:
            try:
                stamp, price = float(row[0]), float(row[1])
                if math.isfinite(stamp) and math.isfinite(price) and stamp > 0 and price > 0:
                    valid.append((stamp, price))
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
        if not valid:
            return None
        stamp, price = max(enumerate(valid), key=lambda item: (item[1][0], item[0]))[1]
        now = time.time()
        if not math.isfinite(stamp) or not math.isfinite(price) or stamp <= 0 or price <= 0 or stamp > now + 2:
            return None
        age = max(0.0, now - stamp)
        if age > float(max_age):
            return None
        return {"time": float(stamp), "price": float(price), "ageSeconds": round(age, 2)}

    def quote_status(self, max_age=30):
        now = time.time()
        with self.lock:
            recent = {
                symbol: stamp for symbol, stamp in self.last_quote_by_symbol.items()
                if 0 <= now - float(stamp) <= float(max_age)
            }
            last_quote_at = self.last_quote_at
        return {
            "ready": bool(recent),
            "lastQuoteAt": last_quote_at or None,
            "freshSymbols": len(recent),
        }

    def candles_for(self, symbol, period=60, limit=1000):
        key = (self.normalize_symbol(symbol), int(period))
        with self.lock:
            rows = list(self.history.get(key, []))
            _touch_lru(self.history, key)
            safe_limit = max(0, min(int(limit), self.HISTORY_MAX_CANDLES_PER_KEY))
            return rows[-safe_limit:] if safe_limit else []

    async def _subscribe(self, symbol, period, force=False):
        asset = self.normalize_symbol(symbol)
        key = (asset, int(period))
        if self.ws is None or self.ws.closed:
            raise PocketOptionWebSocketError("WebSocket Pocket Option закрыт.")

        # The current Pocket Option SDK initializes a live asset with
        # subscribeSymbol(asset) AND changeSymbol({asset, period}). The former
        # is the real-time asset subscription; subfor is only market sentiment.
        # Keep one rotating watchlist slot so a full-market scan does not exceed
        # the broker's observed concurrent stream limit.
        if self._watchlist_symbol != asset:
            previous_asset = self._watchlist_symbol
            if previous_asset:
                await self.ws.send_str("42" + json.dumps(
                    ["unSubscribeSymbol", previous_asset], separators=(",", ":")
                ))
            await self.ws.send_str("42" + json.dumps(
                ["subscribeSymbol", asset], separators=(",", ":")
            ))
            self._watchlist_symbol = asset

        # A cached historical subscription does not mean this is still the
        # broker's selected chart. Re-point whenever symbol/period changes.
        if force or self._active_chart_key != key:
            await self.ws.send_str("42" + json.dumps(
                ["changeSymbol", {"asset": asset, "period": int(period)}],
                separators=(",", ":")
            ))
            self._active_chart_key = key

        previous_request = self.subscription_sent_at.get(key, 0)
        if not previous_request or time.time() - previous_request >= 60:
            logger.info(
                "PO market subscription requested: symbol=%s period=%s watchlist=%s",
                asset, int(period), self._watchlist_symbol == asset
            )
        self.subscriptions.pop(key, None)
        self.subscriptions[key] = None
        _trim_lru(self.subscriptions, 96)
        with self.lock:
            self.subscription_sent_at.pop(key, None)
            self.subscription_sent_at[key] = time.time()
            _trim_lru(self.subscription_sent_at, 96)

    def ticks(self, symbol, limit=1000):
        if self.is_connected():
            asset = self.normalize_symbol(symbol)
            key = (asset, 1)
            try:
                # The broker has a chart-stream limit: concurrent scanner
                # workers overwrite each other's changeSymbol. Keep one chart
                # symbol active and wait briefly for its own tick.
                with self._quote_subscription_lock:
                    recent = self.ticks_for(
                        asset, limit=getattr(self, "TICK_BUFFER_MAX_PER_SYMBOL", 5000)
                    )
                    last_tick_at = max((float(row[0]) for row in recent), default=0.0)
                    with self.lock:
                        last_subscribe = self.subscription_sent_at.get(key, 0)
                        _touch_lru(self.subscription_sent_at, key)
                    stale = not last_tick_at or time.time() - float(last_tick_at) > 5
                    if stale and time.time() - last_subscribe >= 3:
                        self._submit(self._subscribe(asset, 1, force=True), timeout=8)
                    # A newly selected symbol may take several seconds
                    # to appear on the broker stream. Wait for a quote within
                    # the scanner's 30-second freshness window, not an arbitrary
                    # 5-second threshold.
                    deadline = time.monotonic() + 6.0
                    while time.monotonic() < deadline:
                        if self.latest_tick(asset, max_age=30):
                            break
                        time.sleep(0.1)
            except Exception as exc:
                logger.warning("PO quote subscription failed: symbol=%s error=%s",
                               asset, type(exc).__name__)
        return self.ticks_for(symbol, limit)

    def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
        count = int(count)
        effective_timeout = float(timeout)
        if deep and count > 0:
            page_budget = history_page_budget(count, period)
            effective_timeout = max(effective_timeout, min(105.0, 15.0 + page_budget * 1.5))
        return self._submit(
            self._candles(symbol, period, count, effective_timeout, deep=deep),
            timeout=effective_timeout + 5
        )

    async def _request_history_page(self, asset, period, end_time, offset_seconds, timeout):
        """Fetch one broker history window ending at end_time (offset is seconds)."""
        key = (asset, int(period))
        self.request_index += 1
        idx = self.request_index
        fut = self.loop.create_future()
        self.history_waiters[idx] = (key, fut, int(end_time))
        await self._subscribe(asset, period)
        await asyncio.sleep(0.35)
        payload = {
            "asset": asset,
            "index": idx,
            "time": int(end_time),
            "offset": int(offset_seconds),
            "period": int(period),
        }
        await self.ws.send_str("42" + json.dumps(["loadHistoryPeriod", payload], separators=(",", ":")))
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            with self.lock:
                cached = list(self.history.get(key, []))
                _touch_lru(self.history, key)
            if cached:
                return cached
            raise PocketOptionWebSocketError("Pocket Option не вернул историю свечей для " + asset)
        finally:
            self.history_waiters.pop(idx, None)

    async def _candles_paginated(self, asset, period, count, timeout):
        """Walk broker history backwards until count candles or the time budget is reached."""
        if not self.is_connected():
            raise PocketOptionWebSocketError("Нет активного канала рыночных данных Pocket Option.")
        period = int(period)
        count = int(count)
        deadline = time.monotonic() + float(timeout)
        page_span_seconds = max(period * 200, 900)
        max_pages = history_page_budget(count, period)
        end_time = (int(time.time()) // period) * period
        collected = {}
        previous_oldest = None

        for page_number in range(max_pages):
            remaining = deadline - time.monotonic()
            if remaining <= 1.0:
                break
            try:
                page_rows = await self._request_history_page(
                    asset, period, end_time, page_span_seconds,
                    min(18.0, max(2.0, remaining))
                )
            except Exception as exc:
                if not collected:
                    raise
                logger.warning(
                    "PO deep history stopped: asset=%s period=%s page=%s reason=%s",
                    asset, period, page_number + 1, type(exc).__name__
                )
                break

            fallback_page_step = max(60, period) if period < 60 else period
            page_window_start = end_time - page_span_seconds - fallback_page_step
            page_stamps = []
            for row in page_rows or []:
                try:
                    stamp = int(float(row.get("time")))
                except (AttributeError, TypeError, ValueError, OverflowError):
                    continue
                # The broker client may return the merged history cache, not
                # just this page. Only use rows inside the requested page window
                # when advancing the cursor; otherwise an old cached candle can
                # jump the next request hours backward and leave a large gap.
                if page_window_start <= stamp <= end_time:
                    collected[stamp] = row
                    page_stamps.append(stamp)
            page_stamps = sorted(set(page_stamps))
            if not page_stamps:
                break
            if len(collected) >= count:
                break
            page_gaps = [
                later - earlier
                for earlier, later in zip(page_stamps, page_stamps[1:])
                if later > earlier
            ]
            page_step_seconds = (
                max(period, min(page_gaps)) if page_gaps else fallback_page_step
            )
            page_oldest = page_stamps[0]
            if previous_oldest is not None and page_oldest >= previous_oldest:
                logger.warning(
                    "PO deep history made no backward progress: asset=%s period=%s page=%s rows=%s",
                    asset, period, page_number + 1, len(collected)
                )
                break
            previous_oldest = page_oldest
            # Include the full oldest candle in the next page so boundary
            # ticks are not lost between adjacent broker history windows.
            next_end_time = page_oldest + page_step_seconds
            if next_end_time >= end_time:
                break
            end_time = next_end_time

        rows = [collected[key] for key in sorted(collected)]
        if len(rows) < count:
            logger.warning(
                "PO deep history incomplete: asset=%s period=%s requested=%s received=%s",
                asset, period, count, len(rows)
            )
        return rows[-count:]

    async def _candles(self, symbol, period, count, timeout, deep=False):
        if not self.is_connected():
            raise PocketOptionWebSocketError("Нет авторизованного WebSocket-соединения.")
        asset = self.normalize_symbol(symbol)
        period = int(period)
        count = int(count)
        if deep and count > 0:
            return await self._candles_paginated(asset, period, count, timeout)

        now = (int(time.time()) // period) * period
        history_span_seconds = max(count * period, 900)
        return await self._request_history_page(
            asset, period, now, history_span_seconds, timeout
        )

    def candles_many(self, symbols, period=60, count=240, timeout=90):
        result = {}
        deadline = time.time() + timeout
        for symbol in symbols:
            left = max(5, deadline - time.time())
            try:
                result[symbol] = self.candles(symbol, period, count, min(25, left))
            except Exception:
                result[symbol] = []
        return result

    def get_candles_live(self, symbol, period, hours=2.0, max_rows=240):
        def generate():
            rows = self.candles(symbol, period, max_rows, timeout=25)
            last_seen = rows[-1]["time"] if rows else 0
            while self.is_connected():
                time.sleep(2)
                try:
                    updated = self.candles(symbol, period, max_rows, timeout=20)
                    if updated:
                        rows = updated
                    closed = [x for x in rows if x["time"] < (int(time.time()) // int(period)) * int(period)]
                    forming = next((x for x in rows if x["time"] >= (int(time.time()) // int(period)) * int(period)), None)
                    if rows and (rows[-1]["time"] != last_seen or forming):
                        last_seen = rows[-1]["time"]
                        yield closed, forming
                except Exception:
                    continue
        return generate()

    def payout(self, symbol):
        return None

    def reconnect(self):
        self.shutdown()
        raise PocketOptionWebSocketError("Переподключение требует повторной инициализации клиента.")

    def shutdown(self):
        self._shutdown = True
        try:
            if self.loop.is_running():
                async def close():
                    # Avoid writing a close frame to a transport already closing.
                    if self.ws is not None and not self.ws.closed:
                        await self.ws.close()
                    if self.session is not None and not self.session.closed:
                        await self.session.close()
                try:
                    self._submit(close(), timeout=5)
                except Exception as exc:
                    logger.debug("PO WS shutdown skipped: %s", type(exc).__name__)
                try:
                    self.loop.call_soon_threadsafe(self.loop.stop)
                except RuntimeError:
                    pass
        except Exception as exc:
            logger.debug("PO WS shutdown error: %s", type(exc).__name__)
