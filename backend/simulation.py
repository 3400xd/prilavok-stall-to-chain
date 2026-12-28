"""Multi-day retail flow simulator: generates sales, stockouts, rent, automation, and adaptation."""

from __future__ import annotations

import random
import sqlite3
from typing import Any, Optional

from .adaptation import update_adaptation_for_day
from .automation import run_automation_rules
from .config import BRANCH_DEMAND_MODIFIERS, STAGES, get_weather_for_day
from .db import utc_now_iso
from .ledger import (
    DomainError,
    get_game_state,
    record_sale,
    record_stockout,
)


def simulate_customer_tick(
    conn: sqlite3.Connection,
    store_id: Optional[int] = None,
    seed: Optional[int] = None,
) -> dict[str, Any]:
    """
    Simulate one single live shopper visit for the interactive real-time mode.
    Every sale, stockout, and triggered auto-reorder writes directly to SQLite.
    """
    rng = random.Random(seed)
    state = get_game_state(conn)
    stage = state["stage"]
    day = state["current_day"]
    weather = get_weather_for_day(day)
    stage_traffic = STAGES[stage]["traffic_multiplier"]

    clauses = ["s.is_active = 1", "p.min_stage <= ?"]
    params: list[Any] = [stage]
    if store_id is not None:
        clauses.append("i.store_id = ?")
        params.append(store_id)

    rows = conn.execute(
        f"""
        SELECT
            i.store_id, i.product_id, i.quantity, i.sale_price,
            s.code AS store_code, s.name AS store_name,
            p.name AS product_name, p.sku, p.category, p.base_demand, p.default_sale_price,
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

    if not rows:
        raise DomainError("Нет доступных товаров для обслуживания покупателя", "no_products")

    weights = []
    for r in rows:
        cat_mod = weather["category_multipliers"].get(r["category"], 1.0)
        price_ratio = r["sale_price"] / max(1, r["default_sale_price"])
        price_effect = max(0.35, min(1.8, 1.0 / (price_ratio ** 1.15)))
        w = max(0.2, float(r["base_demand"]) * float(r["demand_multiplier"]) * cat_mod * price_effect)
        weights.append(w)

    picked = rng.choices(rows, weights=weights, k=1)[0]
    wanted = rng.choices([1, 2, 3], weights=[0.55, 0.32, 0.13], k=1)[0]
    avail = int(picked["quantity"])

    if avail >= wanted:
        sale = record_sale(
            conn,
            store_id=picked["store_id"],
            product_id=picked["product_id"],
            quantity=wanted,
            source="simulation",
            note=f"Покупатель у прилавка: {picked['product_name']} ({weather['title'].lower()})",
        )
        auto_events = run_automation_rules(
            conn, only_store_id=picked["store_id"], only_product_id=picked["product_id"]
        )
        return {
            "outcome": "sale",
            "store_id": picked["store_id"],
            "store_name": picked["store_name"],
            "product_id": picked["product_id"],
            "product_name": picked["product_name"],
            "quantity": wanted,
            "amount": sale["amount"],
            "stock_after": sale["stock_after"],
            "automation_events": auto_events,
            "weather": weather,
        }
    elif avail > 0:
        sale = record_sale(
            conn,
            store_id=picked["store_id"],
            product_id=picked["product_id"],
            quantity=avail,
            source="simulation",
            note=f"Покупатель забрал последние {avail} шт.: {picked['product_name']}",
        )
        record_stockout(conn, picked["store_id"], picked["product_id"], wanted - avail)
        auto_events = run_automation_rules(
            conn, only_store_id=picked["store_id"], only_product_id=picked["product_id"]
        )
        return {
            "outcome": "partial",
            "store_id": picked["store_id"],
            "store_name": picked["store_name"],
            "product_id": picked["product_id"],
            "product_name": picked["product_name"],
            "quantity": avail,
            "missed_qty": wanted - avail,
            "amount": sale["amount"],
            "stock_after": sale["stock_after"],
            "automation_events": auto_events,
            "weather": weather,
        }
    else:
        record_stockout(conn, picked["store_id"], picked["product_id"], wanted)
        auto_events = run_automation_rules(
            conn, only_store_id=picked["store_id"], only_product_id=picked["product_id"]
        )
        return {
            "outcome": "stockout",
            "store_id": picked["store_id"],
            "store_name": picked["store_name"],
            "product_id": picked["product_id"],
            "product_name": picked["product_name"],
            "quantity": 0,
            "missed_qty": wanted,
            "amount": 0,
            "stock_after": 0,
            "automation_events": auto_events,
            "weather": weather,
        }


def _charge_daily_rent(conn: sqlite3.Connection, day: int) -> list[dict[str, Any]]:
    stores = conn.execute(
        "SELECT id, name, rent_per_day FROM stores WHERE is_active = 1 ORDER BY id ASC"
    ).fetchall()
    charged = []
    now = utc_now_iso()
    for st in stores:
        state = get_game_state(conn)
        rent = int(st["rent_per_day"])
        if rent <= 0:
            continue
        payable = min(state["business_cash"], rent)
        if payable <= 0:
            charged.append(
                {
                    "store_id": st["id"],
                    "store_name": st["name"],
                    "paid": 0,
                    "due": rent,
                    "note": "Аренда пропущена: касса магазина пуста",
                }
            )
            continue
        cash_before = state["business_cash"]
        cash_after = cash_before - payable
        conn.execute(
            "UPDATE game_state SET business_cash = ?, updated_at = ? WHERE id = 1",
            (cash_after, now),
        )
        note = (
            f"Дневная аренда точки «{st['name']}»"
            if payable == rent
            else f"Частичная оплата аренды «{st['name']}» ({payable} из {rent} ₽ — нехватка кассы)"
        )
        conn.execute(
            """
            INSERT INTO operations (
                day, created_at, op_type, store_id, product_id,
                quantity, unit_price, amount, owner_cash_delta,
                stock_before, stock_after, cash_before, cash_after,
                source, rule_id, note
            ) VALUES (?, ?, 'rent', ?, NULL, 1, ?, ?, 0, NULL, NULL, ?, ?, 'simulation', NULL, ?)
            """,
            (day, now, st["id"], payable, -payable, cash_before, cash_after, note),
        )
        charged.append({"store_id": st["id"], "store_name": st["name"], "paid": payable, "due": rent})
    return charged


def simulate_days(
    conn: sqlite3.Connection,
    days: int = 1,
    seed: Optional[int] = None,
) -> dict[str, Any]:
    """
    Simulate 1..120 business days to create realistic high-volume operation streams.

    Each simulated day:
    1. Computes customer demand per active store & unlocked product using current adaptive multiplier.
    2. Splits demand into realistic customer purchase batches (generating multiple sale records).
    3. Records stockouts if shelves empty out.
    4. Runs automation rules mid-day and end-of-day (logged with exact trigger outcomes).
    5. Charges daily rent per active store.
    6. Updates demand adaptation parameters for FUTURE days without mutating past operations.
    7. Advances current_day.
    """
    if not isinstance(days, int) or days < 1 or days > 120:
        raise DomainError("Количество дней симуляции должно быть от 1 до 120", "invalid_days")

    rng = random.Random(seed)
    start_state = get_game_state(conn)
    start_day = start_state["current_day"]

    total_sales_ops = 0
    total_units_sold = 0
    total_revenue = 0
    total_stockouts = 0
    total_auto_executed = 0
    total_auto_skipped = 0
    daily_reports: list[dict[str, Any]] = []

    for offset in range(days):
        state = get_game_state(conn)
        day = state["current_day"]
        stage = state["stage"]
        stage_traffic = STAGES[stage]["traffic_multiplier"]

        # Run automation at morning opening in case stock is already below threshold
        morning_auto = run_automation_rules(conn)

        rows = conn.execute(
            """
            SELECT
                i.store_id, i.product_id, i.quantity, i.sale_price,
                s.code AS store_code, s.name AS store_name,
                p.name AS product_name, p.category, p.base_demand, p.default_sale_price,
                a.demand_multiplier
            FROM inventory i
            JOIN stores s ON s.id = i.store_id
            JOIN products p ON p.id = i.product_id
            JOIN adaptation_params a ON a.store_id = i.store_id AND a.product_id = i.product_id
            WHERE s.is_active = 1 AND p.min_stage <= ?
            ORDER BY i.store_id, i.product_id
            """,
            (stage,),
        ).fetchall()

        day_signals: list[dict[str, Any]] = []
        day_sales_ops = 0
        day_units_sold = 0
        day_revenue = 0
        day_stockouts = 0

        # Weather & neighborhood street rhythm for this calendar day
        weather = get_weather_for_day(day)
        weather_traffic = float(weather["traffic_bonus"])

        for r in rows:
            branch_mod = BRANCH_DEMAND_MODIFIERS.get(r["store_code"], 1.0)
            cat_weather_mod = float(weather["category_multipliers"].get(r["category"], 1.0))
            price_ratio = r["sale_price"] / max(1, r["default_sale_price"])
            price_effect = max(0.35, min(1.8, 1.0 / (price_ratio ** 1.15)))

            mean_demand = (
                float(r["base_demand"])
                * stage_traffic
                * branch_mod
                * float(r["demand_multiplier"])
                * price_effect
                * weather_traffic
                * cat_weather_mod
            )
            noise = rng.uniform(0.75, 1.28)
            wanted_qty = max(0, int(round(mean_demand * noise)))

            sold_for_item = 0
            stockout_for_item = 0

            # Split day's demand into 2..4 realistic customer waves so the ledger reflects real traffic
            remaining = wanted_qty
            waves = rng.randint(2, 4) if wanted_qty >= 3 else (1 if wanted_qty > 0 else 0)
            for w in range(waves):
                if remaining <= 0:
                    break
                batch = remaining if w == waves - 1 else max(1, int(round(remaining / (waves - w))))
                batch = min(batch, remaining)
                remaining -= batch

                live_inv = conn.execute(
                    "SELECT quantity FROM inventory WHERE store_id = ? AND product_id = ?",
                    (r["store_id"], r["product_id"]),
                ).fetchone()
                avail = int(live_inv["quantity"])

                if avail >= batch:
                    res = record_sale(
                        conn,
                        store_id=r["store_id"],
                        product_id=r["product_id"],
                        quantity=batch,
                        source="simulation",
                        note=f"Покупатели (волна {w + 1}): {r['product_name']}",
                    )
                    sold_for_item += batch
                    day_sales_ops += 1
                    day_units_sold += batch
                    day_revenue += res["amount"]
                elif avail > 0:
                    res = record_sale(
                        conn,
                        store_id=r["store_id"],
                        product_id=r["product_id"],
                        quantity=avail,
                        source="simulation",
                        note=f"Покупатели (последние {avail} шт.): {r['product_name']}",
                    )
                    sold_for_item += avail
                    day_sales_ops += 1
                    day_units_sold += avail
                    day_revenue += res["amount"]
                    missed = batch - avail
                    record_stockout(conn, r["store_id"], r["product_id"], missed)
                    stockout_for_item += missed
                    day_stockouts += missed
                else:
                    record_stockout(conn, r["store_id"], r["product_id"], batch)
                    stockout_for_item += batch
                    day_stockouts += batch

            day_signals.append(
                {
                    "store_id": r["store_id"],
                    "store_code": r["store_code"],
                    "product_id": r["product_id"],
                    "sold": sold_for_item,
                    "stockout": stockout_for_item,
                    "sale_price": r["sale_price"],
                    "default_sale_price": r["default_sale_price"],
                }
            )

        # End-of-day automation check after sales depleted shelves
        evening_auto = run_automation_rules(conn)
        all_auto = morning_auto + evening_auto
        auto_exec = sum(1 for e in all_auto if e["status"] == "executed")
        auto_skip = sum(1 for e in all_auto if e["status"] != "executed")

        # Charge daily rent
        rent_info = _charge_daily_rent(conn, day)

        # Adapt future demand parameters from today's signals
        adapt_changes = update_adaptation_for_day(conn, day, day_signals)

        # Advance calendar day
        conn.execute(
            "UPDATE game_state SET current_day = current_day + 1, updated_at = ? WHERE id = 1",
            (utc_now_iso(),),
        )

        total_sales_ops += day_sales_ops
        total_units_sold += day_units_sold
        total_revenue += day_revenue
        total_stockouts += day_stockouts
        total_auto_executed += auto_exec
        total_auto_skipped += auto_skip

        if offset >= days - 5:
            daily_reports.append(
                {
                    "day": day,
                    "sales_ops": day_sales_ops,
                    "units_sold": day_units_sold,
                    "revenue": day_revenue,
                    "stockouts": day_stockouts,
                    "automation_executed": auto_exec,
                    "automation_skipped": auto_skip,
                    "rent_paid": sum(x["paid"] for x in rent_info),
                    "adaptation_updates": len(adapt_changes),
                }
            )

    end_state = get_game_state(conn)
    return {
        "simulated_days": days,
        "from_day": start_day,
        "to_day": end_state["current_day"] - 1,
        "new_current_day": end_state["current_day"],
        "sales_operations_created": total_sales_ops,
        "units_sold": total_units_sold,
        "revenue": total_revenue,
        "stockouts": total_stockouts,
        "automation_executed": total_auto_executed,
        "automation_skipped": total_auto_skipped,
        "recent_days": daily_reports,
    }
