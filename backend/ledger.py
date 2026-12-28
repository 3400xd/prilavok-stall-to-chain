"""Core accounting ledger, business invariants, stage progression, and audit reconciliation."""

from __future__ import annotations

import math
import sqlite3
from typing import Any, Optional

from .config import STAGES
from .db import utc_now_iso


class DomainError(Exception):
    """Raised when an operation violates a business or accounting invariant."""

    def __init__(self, message: str, code: str = "domain_error", details: Optional[dict] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}


def get_game_state(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM game_state WHERE id = 1").fetchone()
    if not row:
        raise DomainError("Состояние игры не инициализировано", "not_initialized")
    return dict(row)


def effective_purchase_price(base_purchase_price: int, stage: int) -> int:
    discount = STAGES[stage]["supplier_discount"]
    return max(1, int(round(base_purchase_price * (1.0 - discount))))


def get_store_used_capacity(conn: sqlite3.Connection, store_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS total FROM inventory WHERE store_id = ?",
        (store_id,),
    ).fetchone()
    return int(row["total"])


def _validate_store_and_product(
    conn: sqlite3.Connection, store_id: int, product_id: int, stage: int
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    store = conn.execute("SELECT * FROM stores WHERE id = ?", (store_id,)).fetchone()
    if not store or not store["is_active"]:
        raise DomainError("Выбранная торговая точка ещё не открыта", "store_inactive")

    product = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if not product:
        raise DomainError("Товар не найден", "product_not_found")
    if product["min_stage"] > stage:
        req_title = STAGES[product["min_stage"]]["title"]
        raise DomainError(
            f"Товар «{product['name']}» откроется на этапе «{req_title}»",
            "product_locked",
        )

    inv = conn.execute(
        "SELECT * FROM inventory WHERE store_id = ? AND product_id = ?",
        (store_id, product_id),
    ).fetchone()
    if not inv:
        raise DomainError("Запись остатка не найдена", "inventory_missing")

    return dict(store), dict(product), dict(inv)


def record_supply(
    conn: sqlite3.Connection,
    store_id: int,
    product_id: int,
    quantity: int,
    source: str = "manual",
    rule_id: Optional[int] = None,
    note: str = "",
) -> dict[str, Any]:
    """Receive a supplier shipment: increases stock, decreases business cash."""
    if not isinstance(quantity, int) or quantity <= 0:
        raise DomainError("Количество поставки должно быть целым числом больше 0", "invalid_qty")

    state = get_game_state(conn)
    store, product, inv = _validate_store_and_product(conn, store_id, product_id, state["stage"])

    used_capacity = get_store_used_capacity(conn, store_id)
    free_capacity = store["capacity"] - used_capacity
    if quantity > free_capacity:
        raise DomainError(
            f"На складе точки «{store['name']}» свободно только {free_capacity} ед. "
            f"(запрошено {quantity} ед., вместимость {store['capacity']} ед.)",
            "insufficient_capacity",
            {"free_capacity": free_capacity, "requested": quantity, "capacity": store["capacity"]},
        )

    unit_cost = effective_purchase_price(product["purchase_price"], state["stage"])
    total_cost = unit_cost * quantity

    if state["business_cash"] < total_cost:
        shortage = total_cost - state["business_cash"]
        raise DomainError(
            f"Недостаточно денег магазина для закупки «{product['name']}» ({quantity} шт.): "
            f"требуется {total_cost} ₽, в кассе магазина {state['business_cash']} ₽ "
            f"(не хватает {shortage} ₽). Личные деньги владельца в закупках автоматически не расходуются — "
            f"уменьшите партию, проведите продажи или внесите средства в кассу магазина.",
            "insufficient_funds",
            {
                "required": total_cost,
                "available": state["business_cash"],
                "shortage": shortage,
                "owner_cash": state["owner_cash"],
            },
        )

    stock_before = inv["quantity"]
    stock_after = stock_before + quantity
    cash_before = state["business_cash"]
    cash_after = cash_before - total_cost
    now = utc_now_iso()

    conn.execute(
        "UPDATE inventory SET quantity = ? WHERE store_id = ? AND product_id = ?",
        (stock_after, store_id, product_id),
    )
    conn.execute(
        "UPDATE game_state SET business_cash = ?, updated_at = ? WHERE id = 1",
        (cash_after, now),
    )
    cur = conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'supply', ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            state["current_day"],
            now,
            store_id,
            product_id,
            quantity,
            unit_cost,
            -total_cost,
            stock_before,
            stock_after,
            cash_before,
            cash_after,
            source,
            rule_id,
            note or f"Закупка {product['name']} ({quantity} шт. по {unit_cost} ₽)",
        ),
    )
    return {
        "operation_id": cur.lastrowid,
        "op_type": "supply",
        "store_id": store_id,
        "store_name": store["name"],
        "product_id": product_id,
        "product_name": product["name"],
        "quantity": quantity,
        "unit_price": unit_cost,
        "amount": -total_cost,
        "stock_before": stock_before,
        "stock_after": stock_after,
        "cash_before": cash_before,
        "cash_after": cash_after,
    }


def record_sale(
    conn: sqlite3.Connection,
    store_id: int,
    product_id: int,
    quantity: int,
    source: str = "manual",
    note: str = "",
) -> dict[str, Any]:
    """Sell goods to customers: decreases stock, increases business cash."""
    if not isinstance(quantity, int) or quantity <= 0:
        raise DomainError("Количество продажи должно быть целым числом больше 0", "invalid_qty")

    state = get_game_state(conn)
    store, product, inv = _validate_store_and_product(conn, store_id, product_id, state["stage"])

    if inv["quantity"] <= 0:
        raise DomainError(
            f"Нельзя продать «{product['name']}»: остаток на точке «{store['name']}» равен 0 шт. "
            f"Сначала примите поставку.",
            "out_of_stock",
            {"available": 0, "requested": quantity},
        )
    if inv["quantity"] < quantity:
        raise DomainError(
            f"Нельзя продать {quantity} шт. «{product['name']}»: на точке «{store['name']}» "
            f"в наличии только {inv['quantity']} шт.",
            "insufficient_stock",
            {"available": inv["quantity"], "requested": quantity},
        )

    unit_price = inv["sale_price"]
    total_revenue = unit_price * quantity
    stock_before = inv["quantity"]
    stock_after = stock_before - quantity
    cash_before = state["business_cash"]
    cash_after = cash_before + total_revenue
    now = utc_now_iso()

    conn.execute(
        "UPDATE inventory SET quantity = ? WHERE store_id = ? AND product_id = ?",
        (stock_after, store_id, product_id),
    )
    conn.execute(
        "UPDATE game_state SET business_cash = ?, updated_at = ? WHERE id = 1",
        (cash_after, now),
    )
    cur = conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'sale', ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, NULL, ?)
        """,
        (
            state["current_day"],
            now,
            store_id,
            product_id,
            quantity,
            unit_price,
            total_revenue,
            stock_before,
            stock_after,
            cash_before,
            cash_after,
            source,
            note or f"Продажа {product['name']} ({quantity} шт. по {unit_price} ₽)",
        ),
    )
    return {
        "operation_id": cur.lastrowid,
        "op_type": "sale",
        "store_id": store_id,
        "store_name": store["name"],
        "product_id": product_id,
        "product_name": product["name"],
        "quantity": quantity,
        "unit_price": unit_price,
        "amount": total_revenue,
        "stock_before": stock_before,
        "stock_after": stock_after,
        "cash_before": cash_before,
        "cash_after": cash_after,
    }


def record_stockout(
    conn: sqlite3.Connection,
    store_id: int,
    product_id: int,
    missed_qty: int,
    note: str = "",
) -> dict[str, Any]:
    """Record unmet customer demand (does not alter cash or stock, used for adaptation & audit)."""
    if missed_qty <= 0:
        return {}
    state = get_game_state(conn)
    inv = conn.execute(
        "SELECT quantity, sale_price FROM inventory WHERE store_id = ? AND product_id = ?",
        (store_id, product_id),
    ).fetchone()
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'stockout', ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, 'simulation', NULL, ?)
        """,
        (
            state["current_day"],
            now,
            store_id,
            product_id,
            missed_qty,
            inv["sale_price"],
            inv["quantity"],
            inv["quantity"],
            state["business_cash"],
            state["business_cash"],
            note or f"Упущенный спрос ({missed_qty} шт.): полка пуста",
        ),
    )
    return {"operation_id": cur.lastrowid, "missed_qty": missed_qty}


def update_sale_price(
    conn: sqlite3.Connection, store_id: int, product_id: int, new_price: int
) -> dict[str, Any]:
    if not isinstance(new_price, int) or new_price <= 0:
        raise DomainError("Цена продажи должна быть положительным целым числом", "invalid_price")
    state = get_game_state(conn)
    store, product, inv = _validate_store_and_product(conn, store_id, product_id, state["stage"])
    min_allowed = max(1, int(product["purchase_price"] * 0.5))
    max_allowed = int(product["default_sale_price"] * 3)
    if new_price < min_allowed or new_price > max_allowed:
        raise DomainError(
            f"Допустимый диапазон цены для «{product['name']}»: от {min_allowed} ₽ до {max_allowed} ₽",
            "price_out_of_bounds",
        )
    conn.execute(
        "UPDATE inventory SET sale_price = ? WHERE store_id = ? AND product_id = ?",
        (new_price, store_id, product_id),
    )
    return {
        "store_id": store_id,
        "product_id": product_id,
        "old_price": inv["sale_price"],
        "new_price": new_price,
    }


def owner_withdraw(conn: sqlite3.Connection, amount: int, note: str = "") -> dict[str, Any]:
    """Transfer part of shop cash to owner's personal wallet (kept strictly separate from expenses)."""
    if not isinstance(amount, int) or amount <= 0:
        raise DomainError("Сумма вывода должна быть больше 0 ₽", "invalid_amount")

    state = get_game_state(conn)
    if amount > state["business_cash"]:
        raise DomainError(
            f"Нельзя вывести {amount} ₽: в кассе магазина доступно только {state['business_cash']} ₽",
            "insufficient_funds",
        )

    cash_before = state["business_cash"]
    cash_after = cash_before - amount
    owner_after = state["owner_cash"] + amount
    now = utc_now_iso()

    conn.execute(
        "UPDATE game_state SET business_cash = ?, owner_cash = ?, updated_at = ? WHERE id = 1",
        (cash_after, owner_after, now),
    )
    cur = conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'owner_draw', NULL, NULL, 1, ?, ?, ?, NULL, NULL, ?, ?, 'manual', NULL, ?)
        """,
        (
            state["current_day"],
            now,
            amount,
            -amount,
            amount,
            cash_before,
            cash_after,
            note or f"Вывод дивидендов владельцу ({amount} ₽)",
        ),
    )
    return {
        "operation_id": cur.lastrowid,
        "amount": amount,
        "business_cash": cash_after,
        "owner_cash": owner_after,
    }


def owner_invest(conn: sqlite3.Connection, amount: int, note: str = "") -> dict[str, Any]:
    """Return personal funds from owner's wallet back into shop cash."""
    if not isinstance(amount, int) or amount <= 0:
        raise DomainError("Сумма внесения должна быть больше 0 ₽", "invalid_amount")

    state = get_game_state(conn)
    if amount > state["owner_cash"]:
        raise DomainError(
            f"На личном счёте владельца только {state['owner_cash']} ₽ (запрошено {amount} ₽)",
            "insufficient_owner_funds",
        )

    cash_before = state["business_cash"]
    cash_after = cash_before + amount
    owner_after = state["owner_cash"] - amount
    now = utc_now_iso()

    conn.execute(
        "UPDATE game_state SET business_cash = ?, owner_cash = ?, updated_at = ? WHERE id = 1",
        (cash_after, owner_after, now),
    )
    cur = conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'owner_invest', NULL, NULL, 1, ?, ?, ?, NULL, NULL, ?, ?, 'manual', NULL, ?)
        """,
        (
            state["current_day"],
            now,
            amount,
            amount,
            -amount,
            cash_before,
            cash_after,
            note or f"Пополнение кассы магазина из личных средств ({amount} ₽)",
        ),
    )
    return {
        "operation_id": cur.lastrowid,
        "amount": amount,
        "business_cash": cash_after,
        "owner_cash": owner_after,
    }


def transfer_stock(
    conn: sqlite3.Connection,
    from_store_id: int,
    to_store_id: int,
    product_id: int,
    quantity: int,
) -> dict[str, Any]:
    """Move stock between active chain branches (available at stage 3)."""
    state = get_game_state(conn)
    if state["stage"] < 3:
        raise DomainError("Перемещения между филиалами доступны на этапе «Торговая сеть»", "stage_locked")
    if from_store_id == to_store_id:
        raise DomainError("Выберите разные филиалы для перемещения", "same_store")
    if not isinstance(quantity, int) or quantity <= 0:
        raise DomainError("Количество перемещения должно быть больше 0", "invalid_qty")

    src_store, product, src_inv = _validate_store_and_product(conn, from_store_id, product_id, state["stage"])
    dst_store, _, dst_inv = _validate_store_and_product(conn, to_store_id, product_id, state["stage"])

    if src_inv["quantity"] < quantity:
        raise DomainError(
            f"В точке «{src_store['name']}» доступно только {src_inv['quantity']} шт. «{product['name']}»",
            "insufficient_stock",
        )
    dst_free = dst_store["capacity"] - get_store_used_capacity(conn, to_store_id)
    if quantity > dst_free:
        raise DomainError(
            f"В точке «{dst_store['name']}» свободно только {dst_free} ед. склада",
            "insufficient_capacity",
        )

    now = utc_now_iso()
    src_after = src_inv["quantity"] - quantity
    dst_after = dst_inv["quantity"] + quantity
    conn.execute(
        "UPDATE inventory SET quantity = ? WHERE store_id = ? AND product_id = ?",
        (src_after, from_store_id, product_id),
    )
    conn.execute(
        "UPDATE inventory SET quantity = ? WHERE store_id = ? AND product_id = ?",
        (dst_after, to_store_id, product_id),
    )
    conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'transfer_out', ?, ?, ?, 0, 0, 0, ?, ?, ?, ?, 'manual', NULL, ?)
        """,
        (
            state["current_day"],
            now,
            from_store_id,
            product_id,
            quantity,
            src_inv["quantity"],
            src_after,
            state["business_cash"],
            state["business_cash"],
            f"Перемещение в «{dst_store['name']}» ({quantity} шт.)",
        ),
    )
    conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'transfer_in', ?, ?, ?, 0, 0, 0, ?, ?, ?, ?, 'manual', NULL, ?)
        """,
        (
            state["current_day"],
            now,
            to_store_id,
            product_id,
            quantity,
            dst_inv["quantity"],
            dst_after,
            state["business_cash"],
            state["business_cash"],
            f"Поступление из «{src_store['name']}» ({quantity} шт.)",
        ),
    )
    return {
        "from_store": src_store["name"],
        "to_store": dst_store["name"],
        "product_name": product["name"],
        "quantity": quantity,
    }


def get_progression_status(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return current stage info and exact progress toward the next stage."""
    state = get_game_state(conn)
    stage_num = state["stage"]
    stage_cfg = STAGES[stage_num]

    totals = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN amount ELSE 0 END), 0) AS total_revenue,
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN 1 ELSE 0 END), 0) AS sales_ops_count,
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN quantity ELSE 0 END), 0) AS units_sold
        FROM operations
        """
    ).fetchone()

    next_req = stage_cfg["next_requirements"]
    if not next_req:
        return {
            "current_stage": stage_num,
            "title": stage_cfg["title"],
            "subtitle": stage_cfg["subtitle"],
            "supplier_discount": stage_cfg["supplier_discount"],
            "max_rules": stage_cfg["max_rules"],
            "can_upgrade": False,
            "is_max_stage": True,
            "next_stage": None,
        }

    revenue_ok = totals["total_revenue"] >= next_req["min_revenue"]
    cash_ok = state["business_cash"] >= next_req["min_cash"]
    sales_ok = totals["sales_ops_count"] >= next_req["min_sales_count"]

    return {
        "current_stage": stage_num,
        "title": stage_cfg["title"],
        "subtitle": stage_cfg["subtitle"],
        "supplier_discount": stage_cfg["supplier_discount"],
        "max_rules": stage_cfg["max_rules"],
        "can_upgrade": bool(revenue_ok and cash_ok and sales_ok),
        "is_max_stage": False,
        "next_stage": {
            "target_stage": next_req["target_stage"],
            "target_title": next_req["target_title"],
            "upgrade_cost": next_req["upgrade_cost"],
            "unlocks": next_req["unlocks"],
            "checks": [
                {
                    "id": "revenue",
                    "label": "Накопленная выручка",
                    "current": int(totals["total_revenue"]),
                    "required": next_req["min_revenue"],
                    "unit": "₽",
                    "met": bool(revenue_ok),
                },
                {
                    "id": "cash",
                    "label": "Деньги магазина в кассе",
                    "current": int(state["business_cash"]),
                    "required": next_req["min_cash"],
                    "unit": "₽",
                    "met": bool(cash_ok),
                },
                {
                    "id": "sales",
                    "label": "Проведено операций продаж",
                    "current": int(totals["sales_ops_count"]),
                    "required": next_req["min_sales_count"],
                    "unit": "оп.",
                    "met": bool(sales_ok),
                },
            ],
        },
    }


def upgrade_stage(conn: sqlite3.Connection) -> dict[str, Any]:
    """Advance business from stall -> shop -> retail chain if all requirements are met."""
    prog = get_progression_status(conn)
    if prog["is_max_stage"]:
        raise DomainError("Достигнут максимальный этап — Торговая сеть", "max_stage")
    if not prog["can_upgrade"]:
        unmet = [c["label"] for c in prog["next_stage"]["checks"] if not c["met"]]
        raise DomainError(
            "Условия расширения ещё не выполнены: " + ", ".join(unmet),
            "requirements_unmet",
            {"unmet": unmet},
        )

    state = get_game_state(conn)
    next_stage = prog["next_stage"]["target_stage"]
    cost = prog["next_stage"]["upgrade_cost"]
    cash_before = state["business_cash"]
    cash_after = cash_before - cost
    now = utc_now_iso()

    conn.execute(
        "UPDATE game_state SET stage = ?, business_cash = ?, updated_at = ? WHERE id = 1",
        (next_stage, cash_after, now),
    )

    if next_stage == 2:
        conn.execute(
            """
            UPDATE stores
            SET name = 'Магазин «Центральный»', kind = 'shop', capacity = ?, rent_per_day = 550
            WHERE code = 'central'
            """,
            (STAGES[2]["store_capacity"],),
        )
    elif next_stage == 3:
        conn.execute(
            "UPDATE stores SET capacity = ? WHERE code = 'central'",
            (STAGES[3]["store_capacity"],),
        )
        conn.execute(
            """
            UPDATE stores
            SET is_active = 1, opened_day = ?, capacity = ?
            WHERE code IN ('north', 'south')
            """,
            (state["current_day"], STAGES[3]["store_capacity"]),
        )

    central = conn.execute("SELECT id FROM stores WHERE code = 'central'").fetchone()
    conn.execute(
        """
        INSERT INTO operations (
            day, created_at, op_type, store_id, product_id,
            quantity, unit_price, amount, owner_cash_delta,
            stock_before, stock_after, cash_before, cash_after,
            source, rule_id, note
        ) VALUES (?, ?, 'expansion', ?, NULL, 1, ?, ?, 0, NULL, NULL, ?, ?, 'manual', NULL, ?)
        """,
        (
            state["current_day"],
            now,
            central["id"],
            cost,
            -cost,
            cash_before,
            cash_after,
            f"Расширение бизнеса до этапа «{STAGES[next_stage]['title']}»",
        ),
    )

    return {
        "new_stage": next_stage,
        "title": STAGES[next_stage]["title"],
        "cost": cost,
        "business_cash": cash_after,
    }


def compute_financial_summary(
    conn: sqlite3.Connection,
    store_id: Optional[int] = None,
    day_from: Optional[int] = None,
    day_to: Optional[int] = None,
) -> dict[str, Any]:
    """Calculate transparent P&L breakdown for all time or a filtered period/store."""
    clauses = []
    params: list[Any] = []
    if store_id is not None:
        clauses.append("store_id = ?")
        params.append(store_id)
    if day_from is not None:
        clauses.append("day >= ?")
        params.append(day_from)
    if day_to is not None:
        clauses.append("day <= ?")
        params.append(day_to)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    row = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN amount ELSE 0 END), 0) AS revenue,
            COALESCE(SUM(CASE WHEN op_type = 'supply' THEN -amount ELSE 0 END), 0) AS supply_expense,
            COALESCE(SUM(CASE WHEN op_type = 'rent' THEN -amount ELSE 0 END), 0) AS rent_expense,
            COALESCE(SUM(CASE WHEN op_type = 'expansion' THEN -amount ELSE 0 END), 0) AS expansion_expense,
            COALESCE(SUM(CASE WHEN op_type = 'owner_draw' THEN owner_cash_delta ELSE 0 END), 0) AS owner_withdrawals,
            COALESCE(SUM(CASE WHEN op_type = 'owner_invest' THEN -owner_cash_delta ELSE 0 END), 0) AS owner_investments,
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN quantity ELSE 0 END), 0) AS units_sold,
            COALESCE(SUM(CASE WHEN op_type = 'supply' THEN quantity ELSE 0 END), 0) AS units_supplied,
            COALESCE(SUM(CASE WHEN op_type = 'stockout' THEN quantity ELSE 0 END), 0) AS units_stockout,
            COUNT(*) AS operations_count
        FROM operations
        {where}
        """,
        params,
    ).fetchone()

    revenue = int(row["revenue"])
    supply_expense = int(row["supply_expense"])
    rent_expense = int(row["rent_expense"])
    expansion_expense = int(row["expansion_expense"])
    operating_expenses = supply_expense + rent_expense
    operating_result = revenue - operating_expenses
    net_business_cashflow = revenue - operating_expenses - expansion_expense

    return {
        "revenue": revenue,
        "supply_expense": supply_expense,
        "rent_expense": rent_expense,
        "operating_expenses": operating_expenses,
        "expansion_expense": expansion_expense,
        "operating_result": operating_result,
        "net_business_cashflow": net_business_cashflow,
        "owner_withdrawals": int(row["owner_withdrawals"]),
        "owner_investments": int(row["owner_investments"]),
        "units_sold": int(row["units_sold"]),
        "units_supplied": int(row["units_supplied"]),
        "units_stockout": int(row["units_stockout"]),
        "operations_count": int(row["operations_count"]),
        "formula_note": (
            "Операционный результат = Выручка − Закупки − Аренда. "
            "Капитальные вложения на расширение показаны отдельно. "
            "Вывод средств владельцу не входит в расходы магазина."
        ),
    }


def reconcile_ledger(conn: sqlite3.Connection) -> dict[str, Any]:
    """Independently recompute business cash, owner cash, and every SKU stock from operations."""
    state = get_game_state(conn)

    cash_row = conn.execute(
        """
        SELECT
            COALESCE(SUM(amount), 0) AS net_amount,
            COALESCE(SUM(owner_cash_delta), 0) AS net_owner,
            COUNT(*) AS total_ops
        FROM operations
        """
    ).fetchone()

    expected_business_cash = int(state["initial_capital"]) + int(cash_row["net_amount"])
    actual_business_cash = int(state["business_cash"])
    business_diff = actual_business_cash - expected_business_cash

    expected_owner_cash = int(cash_row["net_owner"])
    actual_owner_cash = int(state["owner_cash"])
    owner_diff = actual_owner_cash - expected_owner_cash

    # Recompute stock per (store_id, product_id) purely from operations
    inv_rows = conn.execute(
        """
        SELECT
            i.store_id,
            s.name AS store_name,
            i.product_id,
            p.sku,
            p.name AS product_name,
            i.quantity AS actual_qty,
            COALESCE(op_agg.expected_qty, 0) AS expected_qty
        FROM inventory i
        JOIN stores s ON s.id = i.store_id
        JOIN products p ON p.id = i.product_id
        LEFT JOIN (
            SELECT
                store_id,
                product_id,
                SUM(
                    CASE
                        WHEN op_type IN ('supply', 'transfer_in') THEN quantity
                        WHEN op_type IN ('sale', 'transfer_out') THEN -quantity
                        ELSE 0
                    END
                ) AS expected_qty
            FROM operations
            WHERE store_id IS NOT NULL AND product_id IS NOT NULL
            GROUP BY store_id, product_id
        ) op_agg ON op_agg.store_id = i.store_id AND op_agg.product_id = i.product_id
        WHERE s.is_active = 1
        ORDER BY i.store_id, i.product_id
        """
    ).fetchall()

    stock_checks = []
    stock_mismatches = 0
    for r in inv_rows:
        diff = int(r["actual_qty"]) - int(r["expected_qty"])
        if diff != 0:
            stock_mismatches += 1
        stock_checks.append(
            {
                "store_id": r["store_id"],
                "store_name": r["store_name"],
                "product_id": r["product_id"],
                "sku": r["sku"],
                "product_name": r["product_name"],
                "actual_qty": int(r["actual_qty"]),
                "expected_qty": int(r["expected_qty"]),
                "diff": diff,
                "ok": diff == 0,
            }
        )

    is_balanced = (business_diff == 0) and (owner_diff == 0) and (stock_mismatches == 0)

    return {
        "balanced": is_balanced,
        "total_operations_checked": int(cash_row["total_ops"]),
        "business_cash": {
            "initial_capital": int(state["initial_capital"]),
            "ledger_net_flow": int(cash_row["net_amount"]),
            "expected": expected_business_cash,
            "actual": actual_business_cash,
            "diff": business_diff,
            "ok": business_diff == 0,
        },
        "owner_cash": {
            "expected": expected_owner_cash,
            "actual": actual_owner_cash,
            "diff": owner_diff,
            "ok": owner_diff == 0,
        },
        "stock_mismatches": stock_mismatches,
        "stock_checks": stock_checks,
    }
