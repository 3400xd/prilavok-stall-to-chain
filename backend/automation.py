"""Configurable automation rules engine (e.g., auto-reorder on low stock) with audit trail."""

from __future__ import annotations

import math
import sqlite3
from typing import Any, Optional

from .config import BRANCH_DEMAND_MODIFIERS, STAGES
from .db import utc_now_iso
from .ledger import (
    DomainError,
    effective_purchase_price,
    get_game_state,
    get_store_used_capacity,
    record_supply,
)

VALID_RULE_TYPES = {"low_stock", "days_of_cover"}


def _fmt_num(val: int) -> str:
    return f"{int(val):,}".replace(",", " ")


def list_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            r.*,
            s.name AS store_name,
            p.name AS product_name,
            p.sku AS product_sku
        FROM automation_rules r
        LEFT JOIN stores s ON s.id = r.store_id
        LEFT JOIN products p ON p.id = r.product_id
        ORDER BY r.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def create_rule(
    conn: sqlite3.Connection,
    name: str,
    store_id: Optional[int],
    product_id: Optional[int],
    threshold: int,
    order_qty: int,
    enabled: bool = True,
    rule_type: str = "low_stock",
) -> dict[str, Any]:
    state = get_game_state(conn)
    max_rules = STAGES[state["stage"]]["max_rules"]
    count = conn.execute("SELECT COUNT(*) AS c FROM automation_rules").fetchone()["c"]
    if count >= max_rules:
        raise DomainError(
            f"На этапе «{STAGES[state['stage']]['title']}» можно создать не более {max_rules} правил автоматизации",
            "rule_limit_reached",
        )

    clean_type = (rule_type or "low_stock").strip()
    if clean_type not in VALID_RULE_TYPES:
        raise DomainError("Неизвестный тип правила автоматизации", "invalid_rule_type")

    clean_name = (name or "").strip()
    if not clean_name:
        raise DomainError("Укажите название правила автоматизации", "invalid_name")
    if not isinstance(threshold, int) or threshold < 0:
        raise DomainError("Порог срабатывания должен быть целым числом >= 0", "invalid_threshold")
    if not isinstance(order_qty, int) or order_qty <= 0:
        raise DomainError("Параметр заказа должен быть больше 0", "invalid_qty")
    if clean_type == "days_of_cover" and order_qty <= threshold:
        raise DomainError(
            "Для правила по дням запаса целевой запас (дней) должен быть больше порога",
            "invalid_days_cover",
        )

    if store_id is not None:
        st = conn.execute("SELECT id, is_active FROM stores WHERE id = ?", (store_id,)).fetchone()
        if not st or not st["is_active"]:
            raise DomainError("Выбранная точка недоступна", "store_inactive")

    if product_id is not None:
        prod = conn.execute("SELECT id, min_stage FROM products WHERE id = ?", (product_id,)).fetchone()
        if not prod or prod["min_stage"] > state["stage"]:
            raise DomainError("Выбранный товар недоступен на текущем этапе", "product_locked")

    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO automation_rules (
            name, store_id, product_id, rule_type, threshold, order_qty, enabled, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (clean_name, store_id, product_id, clean_type, threshold, order_qty, 1 if enabled else 0, now),
    )
    row = conn.execute("SELECT * FROM automation_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def update_rule(
    conn: sqlite3.Connection,
    rule_id: int,
    name: Optional[str] = None,
    threshold: Optional[int] = None,
    order_qty: Optional[int] = None,
    enabled: Optional[bool] = None,
) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM automation_rules WHERE id = ?", (rule_id,)).fetchone()
    if not existing:
        raise DomainError("Правило автоматизации не найдено", "rule_not_found")

    new_name = existing["name"] if name is None else name.strip()
    if not new_name:
        raise DomainError("Название правила не может быть пустым", "invalid_name")

    new_threshold = existing["threshold"] if threshold is None else threshold
    if not isinstance(new_threshold, int) or new_threshold < 0:
        raise DomainError("Порог остатка должен быть >= 0", "invalid_threshold")

    new_qty = existing["order_qty"] if order_qty is None else order_qty
    if not isinstance(new_qty, int) or new_qty <= 0:
        raise DomainError("Объём автозаказа должен быть > 0", "invalid_qty")

    new_enabled = existing["enabled"] if enabled is None else (1 if enabled else 0)

    conn.execute(
        """
        UPDATE automation_rules
        SET name = ?, threshold = ?, order_qty = ?, enabled = ?
        WHERE id = ?
        """,
        (new_name, new_threshold, new_qty, new_enabled, rule_id),
    )
    row = conn.execute("SELECT * FROM automation_rules WHERE id = ?", (rule_id,)).fetchone()
    return dict(row)


def delete_rule(conn: sqlite3.Connection, rule_id: int) -> None:
    cur = conn.execute("DELETE FROM automation_rules WHERE id = ?", (rule_id,))
    if cur.rowcount == 0:
        raise DomainError("Правило автоматизации не найдено", "rule_not_found")


def run_automation_rules(
    conn: sqlite3.Connection,
    only_store_id: Optional[int] = None,
    only_product_id: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Evaluate all enabled automation rules and record every execution or skip in automation_logs."""
    state = get_game_state(conn)
    stage = state["stage"]
    day = state["current_day"]

    rules = conn.execute(
        "SELECT * FROM automation_rules WHERE enabled = 1 ORDER BY id ASC"
    ).fetchall()
    events: list[dict[str, Any]] = []

    for rule in rules:
        if only_store_id is not None and rule["store_id"] is not None and rule["store_id"] != only_store_id:
            continue
        if only_product_id is not None and rule["product_id"] is not None and rule["product_id"] != only_product_id:
            continue

        clauses = ["s.is_active = 1", "p.min_stage <= ?"]
        params: list[Any] = [stage]
        if rule["store_id"] is not None:
            clauses.append("i.store_id = ?")
            params.append(rule["store_id"])
        elif only_store_id is not None:
            clauses.append("i.store_id = ?")
            params.append(only_store_id)

        if rule["product_id"] is not None:
            clauses.append("i.product_id = ?")
            params.append(rule["product_id"])
        elif only_product_id is not None:
            clauses.append("i.product_id = ?")
            params.append(only_product_id)

        candidates = conn.execute(
            f"""
            SELECT
                i.store_id, i.product_id, i.quantity,
                s.name AS store_name, s.code AS store_code, s.capacity,
                p.name AS product_name, p.purchase_price, p.base_demand,
                a.demand_multiplier
            FROM inventory i
            JOIN stores s ON s.id = i.store_id
            JOIN products p ON p.id = i.product_id
            JOIN adaptation_params a ON a.store_id = i.store_id AND a.product_id = i.product_id
            WHERE {' AND '.join(clauses)}
            ORDER BY i.store_id, i.product_id
            """,
            params,
        ).fetchall()

        stage_traffic = STAGES[stage]["traffic_multiplier"]
        rule_type = rule["rule_type"] if "rule_type" in rule.keys() else "low_stock"

        for item in candidates:
            # Re-read live quantity because an earlier rule may have already restocked this SKU
            current_inv = conn.execute(
                "SELECT quantity FROM inventory WHERE store_id = ? AND product_id = ?",
                (item["store_id"], item["product_id"]),
            ).fetchone()
            stock_before = int(current_inv["quantity"])

            if rule_type == "days_of_cover":
                branch_mod = BRANCH_DEMAND_MODIFIERS.get(item["store_code"], 1.0)
                expected_daily = max(
                    1.0, float(item["base_demand"]) * stage_traffic * branch_mod * float(item["demand_multiplier"])
                )
                days_left = stock_before / expected_daily
                if days_left > float(rule["threshold"]):
                    continue
                target_stock = int(math.ceil(expected_daily * float(rule["order_qty"])))
                desired_qty = max(1, target_stock - stock_before)
                trigger_reason = (
                    f"запас {days_left:.1f} дн. <= {rule['threshold']} дн. "
                    f"при прогнозе {expected_daily:.1f} шт./день"
                )
            else:
                if stock_before > rule["threshold"]:
                    continue
                desired_qty = int(rule["order_qty"])
                trigger_reason = f"остаток {stock_before} <= {rule['threshold']}"

            current_state = get_game_state(conn)
            used_cap = get_store_used_capacity(conn, item["store_id"])
            free_cap = item["capacity"] - used_cap
            unit_cost = effective_purchase_price(item["purchase_price"], stage)
            now = utc_now_iso()

            if free_cap <= 0:
                msg = (
                    f"Склад точки «{item['store_name']}» заполнен ({used_cap}/{item['capacity']} ед.) — "
                    f"автозаказ «{item['product_name']}» отложен"
                )
                conn.execute(
                    """
                    INSERT INTO automation_logs (
                        day, created_at, rule_id, rule_name, store_id, product_id,
                        status, ordered_qty, cost, stock_before, stock_after, message
                    ) VALUES (?, ?, ?, ?, ?, ?, 'skipped_capacity', 0, 0, ?, ?, ?)
                    """,
                    (
                        day,
                        now,
                        rule["id"],
                        rule["name"],
                        item["store_id"],
                        item["product_id"],
                        stock_before,
                        stock_before,
                        msg,
                    ),
                )
                events.append(
                    {
                        "rule_id": rule["id"],
                        "rule_name": rule["name"],
                        "status": "skipped_capacity",
                        "message": msg,
                    }
                )
                continue

            actual_qty = min(desired_qty, free_cap)
            total_cost = actual_qty * unit_cost

            if current_state["business_cash"] < total_cost:
                msg = (
                    f"Недостаточно средств магазина для автозаказа «{item['product_name']}» "
                    f"({actual_qty} шт. на {_fmt_num(total_cost)} ₽, в кассе {_fmt_num(current_state['business_cash'])} ₽)"
                )
                conn.execute(
                    """
                    INSERT INTO automation_logs (
                        day, created_at, rule_id, rule_name, store_id, product_id,
                        status, ordered_qty, cost, stock_before, stock_after, message
                    ) VALUES (?, ?, ?, ?, ?, ?, 'skipped_funds', 0, ?, ?, ?, ?)
                    """,
                    (
                        day,
                        now,
                        rule["id"],
                        rule["name"],
                        item["store_id"],
                        item["product_id"],
                        total_cost,
                        stock_before,
                        stock_before,
                        msg,
                    ),
                )
                events.append(
                    {
                        "rule_id": rule["id"],
                        "rule_name": rule["name"],
                        "status": "skipped_funds",
                        "message": msg,
                    }
                )
                continue

            res = record_supply(
                conn,
                store_id=item["store_id"],
                product_id=item["product_id"],
                quantity=actual_qty,
                source="automation",
                rule_id=rule["id"],
                note=f"Автозаказ по правилу «{rule['name']}» ({trigger_reason})",
            )
            msg = (
                f"Заказано {actual_qty} шт. «{item['product_name']}» на {_fmt_num(total_cost)} ₽ "
                f"(остаток {stock_before} → {res['stock_after']})"
            )
            conn.execute(
                """
                UPDATE automation_rules
                SET last_triggered_day = ?, trigger_count = trigger_count + 1
                WHERE id = ?
                """,
                (day, rule["id"]),
            )
            conn.execute(
                """
                INSERT INTO automation_logs (
                    day, created_at, rule_id, rule_name, store_id, product_id,
                    status, ordered_qty, cost, stock_before, stock_after, message
                ) VALUES (?, ?, ?, ?, ?, ?, 'executed', ?, ?, ?, ?, ?)
                """,
                (
                    day,
                    now,
                    rule["id"],
                    rule["name"],
                    item["store_id"],
                    item["product_id"],
                    actual_qty,
                    total_cost,
                    stock_before,
                    res["stock_after"],
                    msg,
                ),
            )
            events.append(
                {
                    "rule_id": rule["id"],
                    "rule_name": rule["name"],
                    "status": "executed",
                    "store_id": item["store_id"],
                    "product_id": item["product_id"],
                    "ordered_qty": actual_qty,
                    "cost": total_cost,
                    "stock_before": stock_before,
                    "stock_after": res["stock_after"],
                    "message": msg,
                }
            )

    return events


def list_automation_logs(conn: sqlite3.Connection, limit: int = 40) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            l.*,
            s.name AS store_name,
            p.name AS product_name,
            p.sku AS product_sku
        FROM automation_logs l
        JOIN stores s ON s.id = l.store_id
        JOIN products p ON p.id = l.product_id
        ORDER BY l.id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
