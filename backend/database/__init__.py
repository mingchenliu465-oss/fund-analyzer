"""SQLite 数据库：持仓、交易记录。"""

import sqlite3
import os
from pathlib import Path

DB_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("FUND_ANALYZER_DB_PATH", str(DB_DIR / "portfolio.db")))


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS holdings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fund_code TEXT NOT NULL,
            fund_name TEXT NOT NULL,
            fund_type TEXT DEFAULT '',
            buy_date TEXT NOT NULL,
            buy_amount REAL NOT NULL DEFAULT 0,
            buy_nav REAL NOT NULL DEFAULT 1,
            shares REAL NOT NULL DEFAULT 0,
            fee REAL DEFAULT 0,
            notes TEXT DEFAULT '',
            is_sold INTEGER DEFAULT 0,
            sell_date TEXT,
            sell_amount REAL,
            sell_amount_auto REAL,
            sell_nav REAL,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            drip_key TEXT
        );

        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            date        TEXT NOT NULL UNIQUE,
            total_value REAL NOT NULL DEFAULT 0,
            total_cost  REAL NOT NULL DEFAULT 0,
            profit      REAL NOT NULL DEFAULT 0,
            profit_rate REAL NOT NULL DEFAULT 0,
            created_at  TEXT DEFAULT (datetime('now','localtime'))
        );
    """)
    columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(holdings)").fetchall()
    }
    if "sell_amount_auto" not in columns:
        conn.execute("ALTER TABLE holdings ADD COLUMN sell_amount_auto REAL")
    if "drip_key" not in columns:
        # 定投幂等键：生成时写入、之后不可变，备注被编辑也不影响查重。
        conn.execute("ALTER TABLE holdings ADD COLUMN drip_key TEXT")
    # 定投查重索引：每期生成都要按幂等键查一次，无键旧记录回退到
    # 自然键（代码+日期+金额+备注）。两条路径都建索引，避免持仓
    # 变多后逐期全表扫描。只建普通索引不建唯一约束：历史数据可能
    # 已有重复自然键，唯一索引会让迁移直接失败。
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_holdings_drip_key "
        "ON holdings(drip_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_holdings_drip_natural_key "
        "ON holdings(upper(fund_code), buy_date, buy_amount, notes) "
        "WHERE drip_key IS NULL"
    )
    conn.commit()
    conn.close()


# Initialize DB on import
init_db()
