"""Transparent, bounded demand adaptation engine with full audit log and reset."""

from __future__ import annotations

import sqlite3
from typing import Any

from .config import ADAPTATION_DEFAULTS, BRANCH_DEMAND_MODIFIERS, STAGES
from .db import utc_now_iso
from .ledger import get_game_state


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def update_adaptation_for_day(
    conn: sqlite3.Connection,
    day: int,
    day_signals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Update demand multipliers for FUTURE days based on accumulated sales, stockouts, and price ratio.

    Strictly guarantees:
    - Never modifies past operations in `operations`.
    - Bounds every daily change to [-max_daily_delta, +max_daily_delta].
    - Clamps multiplier to [min_multiplier, max_multiplier].
    - Writes an explicit human-readable explanation into `adaptation_history`.
    """
    cfg = ADAPTATION_DEFAULTS
    state = get_game_state(conn)
    stage_traffic = STAGES[state["stage"]]["traffic_multiplier"]
    now = utc_now_iso()
    changes: list[dict[str, Any]] = []

    for sig in day_signals:
        store_id = sig["store_id"]
        product_id = sig["product_id"]
        sold = int(sig["sold"])
        stockout = int(sig["stockout"])
        sale_price = int(sig["sale_price"])
        default_price = int(sig["default_sale_price"])
        store_code = sig["store_code"]

        param = conn.execute(
            "SELECT * FROM adaptation_params WHERE store_id = ? AND product_id = ?",
            (store_id, product_id),
        ).fetchone()
        if not param:
            continue

        old_mult = float(param["demand_multiplier"])
        base_demand = float(param["base_demand"])
        branch_mod = BRANCH_DEMAND_MODIFIERS.get(store_code, 1.0)
        expected_baseline = max(1.0, base_demand * stage_traffic * branch_mod)

        # 1. Exponentially weighted moving average of observed sales
        alpha = cfg["ewma_alpha"]
        prev_ewma = float(param["ewma_sales"])
        new_ewma = float(sold) if param["samples_count"] == 0 else (alpha * sold + (1.0 - alpha) * prev_ewma)

        # 2. Turnover signal: strong sales relative to baseline boost demand popularity
        total_interest = sold + stockout
        demand_ratio = new_ewma / expected_baseline
        delta_turnover = (demand_ratio - 0.85) * cfg["turnover_weight"]
        delta_turnover = _clamp(delta_turnover, -0.06, 0.08)

        # 3. Availability signal: chronic stockouts push loyal customers away; stable presence rewards loyalty
        stockout_share = (stockout / total_interest) if total_interest > 0 else 0.0
        if stockout > 0 and stockout_share >= cfg["stockout_penalty_threshold"]:
            delta_availability = cfg["stockout_penalty"]
            avail_note = f"дефицит {stockout} шт. ({int(stockout_share * 100)}% спроса): {delta_availability:+.2f}"
        elif sold > 0 and stockout == 0:
            delta_availability = cfg["availability_bonus"]
            avail_note = f"стабильное наличие: {delta_availability:+.2f}"
        else:
            delta_availability = 0.0
            avail_note = "наличие нейтрально"

        # 4. Price response signal: lower-than-default price builds momentum, overpricing cools demand
        price_ratio = round(sale_price / max(1, default_price), 3)
        delta_price = _clamp((1.0 - price_ratio) * cfg["price_sensitivity"], -0.06, 0.06)

        raw_delta = delta_turnover + delta_availability + delta_price
        bounded_delta = _clamp(raw_delta, -cfg["max_daily_delta"], cfg["max_daily_delta"])
        new_mult = round(
            _clamp(old_mult + bounded_delta, cfg["min_multiplier"], cfg["max_multiplier"]),
            3,
        )
        actual_delta = round(new_mult - old_mult, 3)

        parts = [
            f"продано {sold} шт. (EWMA {new_ewma:.1f} против базы {expected_baseline:.1f}, вклад {delta_turnover:+.2f})",
            avail_note,
        ]
        if abs(delta_price) >= 0.005:
            parts.append(f"цена ×{price_ratio:.2f} к базовой ({delta_price:+.2f})")
        explanation = f"День {day}: " + "; ".join(parts) + f" → множитель {old_mult:.2f} → {new_mult:.2f}"

        conn.execute(
            """
            UPDATE adaptation_params
            SET demand_multiplier = ?,
                ewma_sales = ?,
                cumulative_sales = cumulative_sales + ?,
                cumulative_stockouts = cumulative_stockouts + ?,
                samples_count = samples_count + 1,
                last_updated_day = ?,
                last_delta = ?,
                last_reason = ?
            WHERE store_id = ? AND product_id = ?
            """,
            (
                new_mult,
                round(new_ewma, 3),
                sold,
                stockout,
                day,
                actual_delta,
                explanation,
                store_id,
                product_id,
            ),
        )

        if abs(actual_delta) >= 0.001 or stockout > 0 or sold > 0:
            conn.execute(
                """
                INSERT INTO adaptation_history (
                    day, created_at, store_id, product_id,
                    old_multiplier, new_multiplier, sales_signal,
                    stockout_signal, price_ratio, explanation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    day,
                    now,
                    store_id,
                    product_id,
                    old_mult,
                    new_mult,
                    sold,
                    stockout,
                    price_ratio,
                    explanation,
                ),
            )
            changes.append(
                {
                    "store_id": store_id,
                    "product_id": product_id,
                    "old_multiplier": old_mult,
                    "new_multiplier": new_mult,
                    "delta": actual_delta,
                    "explanation": explanation,
                }
            )

    return changes


def get_adaptation_state(conn: sqlite3.Connection) -> dict[str, Any]:
    state = get_game_state(conn)
    stage = state["stage"]
    stage_traffic = STAGES[stage]["traffic_multiplier"]

    rows = conn.execute(
        """
        SELECT
            a.*,
            s.name AS store_name,
            s.code AS store_code,
            p.sku,
            p.name AS product_name,
            p.category,
            p.default_sale_price,
            i.sale_price
        FROM adaptation_params a
        JOIN stores s ON s.id = a.store_id
        JOIN products p ON p.id = a.product_id
        JOIN inventory i ON i.store_id = a.store_id AND i.product_id = a.product_id
        WHERE s.is_active = 1 AND p.min_stage <= ?
        ORDER BY a.store_id, a.product_id
        """,
        (stage,),
    ).fetchall()

    items = []
    for r in rows:
        branch_mod = BRANCH_DEMAND_MODIFIERS.get(r["store_code"], 1.0)
        price_ratio = r["sale_price"] / max(1, r["default_sale_price"])
        instant_price_effect = _clamp(1.0 / (price_ratio ** 1.15), 0.35, 1.8)
        expected_next_day = round(
            r["base_demand"] * stage_traffic * branch_mod * r["demand_multiplier"] * instant_price_effect,
            1,
        )
        items.append(
            {
                "store_id": r["store_id"],
                "store_name": r["store_name"],
                "product_id": r["product_id"],
                "sku": r["sku"],
                "product_name": r["product_name"],
                "category": r["category"],
                "base_demand": round(float(r["base_demand"]), 1),
                "demand_multiplier": round(float(r["demand_multiplier"]), 3),
                "ewma_sales": round(float(r["ewma_sales"]), 2),
                "cumulative_sales": int(r["cumulative_sales"]),
                "cumulative_stockouts": int(r["cumulative_stockouts"]),
                "samples_count": int(r["samples_count"]),
                "last_updated_day": int(r["last_updated_day"]),
                "last_delta": round(float(r["last_delta"]), 3),
                "last_reason": r["last_reason"],
                "expected_next_day": expected_next_day,
            }
        )

    history = conn.execute(
        """
        SELECT
            h.*,
            s.name AS store_name,
            p.name AS product_name,
            p.sku
        FROM adaptation_history h
        JOIN stores s ON s.id = h.store_id
        JOIN products p ON p.id = h.product_id
        ORDER BY h.id DESC
        LIMIT 60
        """
    ).fetchall()

    # Compact per-(store, product) chronological timeline for the adaptation curve chart
    timeline_rows = conn.execute(
        """
        SELECT
            h.store_id,
            h.product_id,
            p.sku,
            p.name AS product_name,
            s.name AS store_name,
            h.day,
            h.new_multiplier
        FROM adaptation_history h
        JOIN stores s ON s.id = h.store_id
        JOIN products p ON p.id = h.product_id
        WHERE s.is_active = 1
        ORDER BY h.day ASC, h.id ASC
        """
    ).fetchall()

    series_map: dict[str, dict[str, Any]] = {}
    for tr in timeline_rows:
        key = f"{tr['store_id']}:{tr['product_id']}"
        if key not in series_map:
            series_map[key] = {
                "key": key,
                "store_id": tr["store_id"],
                "store_name": tr["store_name"],
                "product_id": tr["product_id"],
                "sku": tr["sku"],
                "product_name": tr["product_name"],
                "points": [{"day": max(0, int(tr["day"]) - 1), "multiplier": 1.0}],
            }
        series_map[key]["points"].append(
            {"day": int(tr["day"]), "multiplier": round(float(tr["new_multiplier"]), 3)}
        )

    return {
        "defaults": ADAPTATION_DEFAULTS,
        "items": items,
        "history": [dict(h) for h in history],
        "series": list(series_map.values()),
    }


def reset_adaptation(conn: sqlite3.Connection) -> dict[str, Any]:
    """Reset all adaptation parameters to initial defaults without touching past operations or cash."""
    state = get_game_state(conn)
    init_m = ADAPTATION_DEFAULTS["initial_multiplier"]
    conn.execute(
        """
        UPDATE adaptation_params
        SET demand_multiplier = ?,
            ewma_sales = 0.0,
            cumulative_sales = 0,
            cumulative_stockouts = 0,
            samples_count = 0,
            last_updated_day = ?,
            last_delta = 0.0,
            last_reason = 'Параметры сброшены к базовому множителю 1.00 (история операций не изменена)'
        """,
        (init_m, state["current_day"]),
    )
    conn.execute("DELETE FROM adaptation_history")
    return {"reset": True, "current_day": state["current_day"], "multiplier": init_m}
