CREATE TABLE IF NOT EXISTS nova_demo_trades (
  trade_id TEXT PRIMARY KEY, asset TEXT NOT NULL, timeframe TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('BUY','SELL')),
  stake NUMERIC(12,2) NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('WIN','LOSS','DRAW')),
  profit NUMERIC(14,4) NOT NULL DEFAULT 0, quality_score INTEGER,
  opened_at TIMESTAMPTZ, closed_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS nova_market_performance (
  asset TEXT NOT NULL, timeframe TEXT NOT NULL,
  trades INTEGER NOT NULL DEFAULT 0, wins INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0, draws INTEGER NOT NULL DEFAULT 0,
  net_profit NUMERIC(14,4) NOT NULL DEFAULT 0, avg_quality NUMERIC(6,2),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (asset, timeframe)
);
ALTER TABLE nova_demo_trades ENABLE ROW LEVEL SECURITY;
ALTER TABLE nova_market_performance ENABLE ROW LEVEL SECURITY;
