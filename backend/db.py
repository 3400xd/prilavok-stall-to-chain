"""SQLite database layer: schema creation, connection helpers, and game seeding."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import (
    ADAPTATION_DEFAULTS,
    INITIAL_CAPITAL,
    INITIAL_STORES,
    PRODUCTS,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "prilavok.db"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: Optional[Path | str] = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    # SQLite built-in LOWER() is ASCII-only; register Unicode-aware lower for Cyrillic search
    conn.create_function("ULOWER", 1, lambda s: s.lower() if isinstance(s, str) else "")
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS game_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    current_day INTEGER NOT NULL DEFAULT 1,
    stage INTEGER NOT NULL DEFAULT 1,
    initial_capital INTEGER NOT NULL,
    business_cash INTEGER NOT NULL,
    owner_cash INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    capacity INTEGER NOT NULL,
    rent_per_day INTEGER NOT NULL,
    opened_day INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    purchase_price INTEGER NOT NULL,
    default_sale_price INTEGER NOT NULL,
    base_demand REAL NOT NULL,
    min_stage INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS inventory (
    store_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    sale_price INTEGER NOT NULL CHECK (sale_price > 0),
    PRIMARY KEY (store_id, product_id),
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    op_type TEXT NOT NULL,
    store_id INTEGER,
    product_id INTEGER,
    quantity INTEGER NOT NULL DEFAULT 0,
    unit_price INTEGER NOT NULL DEFAULT 0,
    amount INTEGER NOT NULL DEFAULT 0,
    owner_cash_delta INTEGER NOT NULL DEFAULT 0,
    stock_before INTEGER,
    stock_after INTEGER,
    cash_before INTEGER NOT NULL,
    cash_after INTEGER NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    rule_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE INDEX IF NOT EXISTS idx_operations_day ON operations(day DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_operations_type ON operations(op_type);
CREATE INDEX IF NOT EXISTS idx_operations_store ON operations(store_id);
CREATE INDEX IF NOT EXISTS idx_operations_product ON operations(product_id);
CREATE INDEX IF NOT EXISTS idx_operations_source ON operations(source);

CREATE TABLE IF NOT EXISTS automation_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    store_id INTEGER,
    product_id INTEGER,
    rule_type TEXT NOT NULL DEFAULT 'low_stock',
    threshold INTEGER NOT NULL CHECK (threshold >= 0),
    order_qty INTEGER NOT NULL CHECK (order_qty > 0),
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_triggered_day INTEGER,
    trigger_count INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE IF NOT EXISTS automation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    rule_id INTEGER,
    rule_name TEXT NOT NULL,
    store_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    ordered_qty INTEGER NOT NULL DEFAULT 0,
    cost INTEGER NOT NULL DEFAULT 0,
    stock_before INTEGER NOT NULL,
    stock_after INTEGER NOT NULL,
    message TEXT NOT NULL,
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE INDEX IF NOT EXISTS idx_automation_logs_id ON automation_logs(id DESC);

CREATE TABLE IF NOT EXISTS adaptation_params (
    store_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    base_demand REAL NOT NULL,
    demand_multiplier REAL NOT NULL DEFAULT 1.0,
    ewma_sales REAL NOT NULL DEFAULT 0.0,
    cumulative_sales INTEGER NOT NULL DEFAULT 0,
    cumulative_stockouts INTEGER NOT NULL DEFAULT 0,
    samples_count INTEGER NOT NULL DEFAULT 0,
    last_updated_day INTEGER NOT NULL DEFAULT 1,
    last_delta REAL NOT NULL DEFAULT 0.0,
    last_reason TEXT NOT NULL DEFAULT 'Начальное состояние (множитель 1.00)',
    PRIMARY KEY (store_id, product_id),
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE IF NOT EXISTS adaptation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    store_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    old_multiplier REAL NOT NULL,
    new_multiplier REAL NOT NULL,
    sales_signal INTEGER NOT NULL,
    stockout_signal INTEGER NOT NULL,
    price_ratio REAL NOT NULL,
    explanation TEXT NOT NULL,
    FOREIGN KEY (store_id) REFERENCES stores(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE INDEX IF NOT EXISTS idx_adaptation_history_id ON adaptation_history(id DESC);
"""


def init_db(db_path: Optional[Path | str] = None, force_reset: bool = False) -> None:
    """Initialize tables and seed initial game state if empty (or when force_reset=True)."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        # Lightweight forward migration for existing DBs created before rule_type existed
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(automation_rules)").fetchall()}
        if "rule_type" not in cols:
            conn.execute("ALTER TABLE automation_rules ADD COLUMN rule_type TEXT NOT NULL DEFAULT 'low_stock'")
        existing = conn.execute("SELECT id FROM game_state WHERE id = 1").fetchone()
        if existing and not force_reset:
            return

        with conn:
            if force_reset:
                for table in (
                    "adaptation_history",
                    "adaptation_params",
                    "automation_logs",
                    "automation_rules",
                    "operations",
                    "inventory",
                    "products",
                    "stores",
                    "game_state",
                ):
                    conn.execute(f"DELETE FROM {table}")
                # Reset sqlite autoincrement sequences cleanly
                conn.execute("DELETE FROM sqlite_sequence")

            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO game_state (
                    id, current_day, stage, initial_capital, business_cash, owner_cash, updated_at
                ) VALUES (1, 1, 1, ?, ?, 0, ?)
                """,
                (INITIAL_CAPITAL, INITIAL_CAPITAL, now),
            )

            store_ids = {}
            for st in INITIAL_STORES:
                cur = conn.execute(
                    """
                    INSERT INTO stores (code, name, kind, capacity, rent_per_day, opened_day, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        st["code"],
                        st["name"],
                        st["kind"],
                        st["capacity"],
                        st["rent_per_day"],
                        1 if st["is_active"] else 0,
                        st["is_active"],
                    ),
                )
                store_ids[st["code"]] = cur.lastrowid

            product_ids = {}
            for prod in PRODUCTS:
                cur = conn.execute(
                    """
                    INSERT INTO products (
                        sku, name, category, purchase_price, default_sale_price, base_demand, min_stage
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prod["sku"],
                        prod["name"],
                        prod["category"],
                        prod["purchase_price"],
                        prod["default_sale_price"],
                        prod["base_demand"],
                        prod["min_stage"],
                    ),
                )
                product_ids[prod["sku"]] = cur.lastrowid

            # Initialize inventory & adaptation rows for all stores x products
            for st_code, st_id in store_ids.items():
                for prod in PRODUCTS:
                    p_id = product_ids[prod["sku"]]
                    conn.execute(
                        """
                        INSERT INTO inventory (store_id, product_id, quantity, sale_price)
                        VALUES (?, ?, 0, ?)
                        """,
                        (st_id, p_id, prod["default_sale_price"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO adaptation_params (
                            store_id, product_id, base_demand, demand_multiplier,
                            ewma_sales, cumulative_sales, cumulative_stockouts,
                            samples_count, last_updated_day, last_delta, last_reason
                        ) VALUES (?, ?, ?, ?, 0.0, 0, 0, 0, 1, 0.0, ?)
                        """,
                        (
                            st_id,
                            p_id,
                            prod["base_demand"],
                            ADAPTATION_DEFAULTS["initial_multiplier"],
                            "Начальное состояние (множитель 1.00)",
                        ),
                    )

            # Seed starter stock for the stall as genuine ledger supply operations
            # so accounting reconciliation equals 0 from second one!
            central_id = store_ids["central"]
            running_cash = INITIAL_CAPITAL
            for prod in PRODUCTS:
                qty = prod.get("starter_qty", 0)
                if qty <= 0:
                    continue
                p_id = product_ids[prod["sku"]]
                cost = qty * prod["purchase_price"]
                cash_before = running_cash
                running_cash -= cost
                conn.execute(
                    "UPDATE inventory SET quantity = ? WHERE store_id = ? AND product_id = ?",
                    (qty, central_id, p_id),
                )
                conn.execute(
                    """
                    INSERT INTO operations (
                        day, created_at, op_type, store_id, product_id,
                        quantity, unit_price, amount, owner_cash_delta,
                        stock_before, stock_after, cash_before, cash_after,
                        source, rule_id, note
                    ) VALUES (1, ?, 'supply', ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 'system', NULL, ?)
                    """,
                    (
                        now,
                        central_id,
                        p_id,
                        qty,
                        prod["purchase_price"],
                        -cost,
                        qty,
                        cash_before,
                        running_cash,
                        "Стартовая закупка при открытии ларька",
                    ),
                )

            conn.execute(
                "UPDATE game_state SET business_cash = ?, updated_at = ? WHERE id = 1",
                (running_cash, now),
            )

            # Seed one transparent default automation rule (coffee low-stock reorder)
            coffee_id = product_ids["COF-01"]
            conn.execute(
                """
                INSERT INTO automation_rules (
                    name, store_id, product_id, rule_type, threshold, order_qty, enabled, created_at
                ) VALUES (?, ?, ?, 'low_stock', ?, ?, 1, ?)
                """,
                (
                    "Автодозаказ кофе при низком остатке",
                    central_id,
                    coffee_id,
                    6,
                    15,
                    now,
                ),
            )
    finally:
        conn.close()
