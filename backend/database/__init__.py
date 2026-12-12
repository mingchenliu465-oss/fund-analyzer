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
            created_at  TEXT DEFAULT (datetime('now','localtime')),
            -- 快照估值所反映的持仓状态对应的审计日志最大 id：
            -- 对账据此精确判断变更发生在快照之前还是之后，
            -- 不靠自然日猜测（同日快照后改仓、刷新失败曾漏检）。
            -- 旧快照为 NULL，对账退回自然日规则（见 _audit_conflict）。
            audit_max_id INTEGER
        );

        -- 交易变更审计日志：持仓增/删/改/卖出逐笔留痕（before/after 全行快照）。
        -- holding_id 故意不设外键：持仓被硬删除后，审计行必须保留，
        -- 否则"删掉一笔交易"恰好会把自己的证据一起删掉。
        -- 审计行与持仓变更在同一事务写入（见 portfolio_service），
        -- 不存在"交易改了但没留痕"的窗口。部署前已发生的删改不在
        -- 本表覆盖范围内，对账披露必须如实说明这一边界。
        CREATE TABLE IF NOT EXISTS holding_audit_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            holding_id  INTEGER NOT NULL,
            action      TEXT NOT NULL
                        CHECK (action IN ('create', 'drip_create', 'update', 'delete', 'sell')),
            before_json TEXT,
            after_json  TEXT,
            recorded_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        );
        CREATE INDEX IF NOT EXISTS idx_holding_audit_holding
            ON holding_audit_log(holding_id, id);
        CREATE INDEX IF NOT EXISTS idx_holding_audit_recorded
            ON holding_audit_log(recorded_at, id);
    """)
    columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(holdings)").fetchall()
    }
    snapshot_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(portfolio_snapshots)").fetchall()
    }
    if "audit_max_id" not in snapshot_columns:
        conn.execute(
            "ALTER TABLE portfolio_snapshots ADD COLUMN audit_max_id INTEGER"
        )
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
