"""Optional PostgreSQL-backed trade ledger and per-market performance aggregates."""
import os

class TradeStatsStore:
    def __init__(self, dsn=None):
        self.dsn = dsn
        self.status = "POSTGRES_NOT_CONFIGURED" if not dsn else "POSTGRES_READY"
        self._initialized = False

    @classmethod
    def from_environment(cls):
        return cls(os.environ.get("DATABASE_URL", "").strip() or None)

    def _connect(self):
        if not self.dsn:
            return None
        try:
            import psycopg
        except ImportError as exc:
            self.status = "POSTGRES_DRIVER_MISSING"
            raise RuntimeError("Установи psycopg для PostgreSQL.") from exc
        return psycopg.connect(self.dsn, connect_timeout=5)

    def _ensure_schema(self, conn):
        if self._initialized:
            return
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS nova_demo_trades (
                    trade_id TEXT PRIMARY KEY, asset TEXT NOT NULL, timeframe TEXT NOT NULL,
                    direction TEXT NOT NULL CHECK (direction IN ('BUY','SELL')),
                    stake NUMERIC(12,2) NOT NULL,
                    outcome TEXT NOT NULL CHECK (outcome IN ('WIN','LOSS','DRAW')),
                    profit NUMERIC(14,4) NOT NULL DEFAULT 0, quality_score INTEGER,
                    opened_at TIMESTAMPTZ, closed_at TIMESTAMPTZ NOT NULL
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS nova_market_performance (
                    asset TEXT NOT NULL, timeframe TEXT NOT NULL,
                    trades INTEGER NOT NULL DEFAULT 0, wins INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0, draws INTEGER NOT NULL DEFAULT 0,
                    net_profit NUMERIC(14,4) NOT NULL DEFAULT 0, avg_quality NUMERIC(6,2),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (asset, timeframe)
                )
            """)
        self._initialized = True

    def record_trade(self, trade):
        conn = self._connect()
        if conn is None:
            self.status = "MEMORY_ONLY_DATABASE_URL_MISSING"
            return False
        try:
            with conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute("""
                        INSERT INTO nova_demo_trades
                        (trade_id, asset, timeframe, direction, stake, outcome, profit,
                         quality_score, opened_at, closed_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (trade_id) DO NOTHING RETURNING trade_id
                    """, (trade["trade_id"], trade["asset"], trade["timeframe"],
                          trade["direction"], trade["stake"], trade["outcome"],
                          trade["profit"], trade.get("quality_score"),
                          trade.get("opened_at"), trade["closed_at"]))
                    inserted = cur.fetchone() is not None
                    if inserted:
                        cur.execute("""
                            INSERT INTO nova_market_performance
                            (asset,timeframe,trades,wins,losses,draws,net_profit,avg_quality)
                            VALUES (%s,%s,1,%s,%s,%s,%s,%s)
                            ON CONFLICT (asset,timeframe) DO UPDATE SET
                              trades = nova_market_performance.trades + 1,
                              wins = nova_market_performance.wins + EXCLUDED.wins,
                              losses = nova_market_performance.losses + EXCLUDED.losses,
                              draws = nova_market_performance.draws + EXCLUDED.draws,
                              net_profit = nova_market_performance.net_profit + EXCLUDED.net_profit,
                              avg_quality = CASE
                                WHEN EXCLUDED.avg_quality IS NULL THEN nova_market_performance.avg_quality
                                WHEN nova_market_performance.avg_quality IS NULL THEN EXCLUDED.avg_quality
                                ELSE (nova_market_performance.avg_quality * nova_market_performance.trades + EXCLUDED.avg_quality)
                                     / (nova_market_performance.trades + 1)
                              END, updated_at = NOW()
                        """, (trade["asset"], trade["timeframe"],
                              int(trade["outcome"] == "WIN"), int(trade["outcome"] == "LOSS"),
                              int(trade["outcome"] == "DRAW"), trade["profit"],
                              trade.get("quality_score")))
            self.status = "POSTGRES_CONNECTED"
            return inserted
        except Exception:
            self.status = "POSTGRES_ERROR"
            raise
        finally:
            conn.close()

    def summary(self, limit=30):
        conn = self._connect()
        if conn is None:
            return []
        try:
            with conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT asset,timeframe,trades,wins,losses,draws,net_profit,avg_quality,
                               CASE WHEN trades > 0 THEN ROUND(wins * 100.0 / trades, 2) ELSE 0 END
                        FROM nova_market_performance
                        ORDER BY trades DESC, net_profit DESC LIMIT %s
                    """, (int(limit),))
                    rows = cur.fetchall()
            self.status = "POSTGRES_CONNECTED"
            return [{"asset":r[0],"timeframe":r[1],"trades":r[2],"wins":r[3],
                     "losses":r[4],"draws":r[5],"net_profit":float(r[6]),
                     "avg_quality":float(r[7]) if r[7] is not None else None,
                     "win_rate":float(r[8])} for r in rows]
        except Exception:
            self.status = "POSTGRES_ERROR"
            return []
        finally:
            conn.close()
