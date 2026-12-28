"""Read/query helpers for dashboard overview, searchable tables, and daily charts."""

from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any, Optional

from .adaptation import get_adaptation_state
from .automation import list_automation_logs, list_rules
from .config import STAGES, get_weather_for_day
from .ledger import (
    compute_financial_summary,
    effective_purchase_price,
    get_game_state,
    get_progression_status,
    reconcile_ledger,
)


def get_stores(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            s.*,
            COALESCE(SUM(i.quantity), 0) AS used_capacity,
            COALESCE(SUM(i.quantity * i.sale_price), 0) AS retail_stock_value
        FROM stores s
        LEFT JOIN inventory i ON i.store_id = s.id
        GROUP BY s.id
        ORDER BY s.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_inventory(
    conn: sqlite3.Connection,
    store_id: Optional[int] = None,
    search: str = "",
    category: str = "",
    stock_filter: str = "all",
    sort_by: str = "id",
) -> list[dict[str, Any]]:
    state = get_game_state(conn)
    stage = state["stage"]
    clauses = ["s.is_active = 1", "p.min_stage <= ?"]
    params: list[Any] = [stage]

    if store_id is not None:
        clauses.append("i.store_id = ?")
        params.append(store_id)

    clean_search = search.strip().lower()
    if clean_search:
        clauses.append("(ULOWER(p.name) LIKE ? OR ULOWER(p.sku) LIKE ? OR ULOWER(p.category) LIKE ? OR ULOWER(s.name) LIKE ?)")
        like = f"%{clean_search}%"
        params.extend([like, like, like, like])

    if category and category != "all":
        clauses.append("p.category = ?")
        params.append(category)

    if stock_filter == "low":
        clauses.append("i.quantity > 0 AND i.quantity <= 8")
    elif stock_filter == "empty":
        clauses.append("i.quantity = 0")
    elif stock_filter == "in_stock":
        clauses.append("i.quantity > 0")

    order_map = {
        "id": "i.store_id ASC, p.id ASC",
        "stock_asc": "i.quantity ASC, p.id ASC",
        "stock_desc": "i.quantity DESC, p.id ASC",
        "price_desc": "i.sale_price DESC, p.id ASC",
        "demand_desc": "a.demand_multiplier DESC, p.id ASC",
        "name": "p.name ASC, i.store_id ASC",
    }
    order_sql = order_map.get(sort_by, order_map["id"])

    rows = conn.execute(
        f"""
        SELECT
            i.store_id,
            s.name AS store_name,
            s.code AS store_code,
            i.product_id,
            p.sku,
            p.name AS product_name,
            p.category,
            p.purchase_price AS base_purchase_price,
            p.default_sale_price,
            p.base_demand,
            p.min_stage,
            i.quantity,
            i.sale_price,
            a.demand_multiplier,
            a.ewma_sales,
            a.cumulative_sales,
            a.cumulative_stockouts,
            a.last_delta
        FROM inventory i
        JOIN stores s ON s.id = i.store_id
        JOIN products p ON p.id = i.product_id
        JOIN adaptation_params a ON a.store_id = i.store_id AND a.product_id = i.product_id
        WHERE {' AND '.join(clauses)}
        ORDER BY {order_sql}
        """,
        params,
    ).fetchall()

    items = []
    for r in rows:
        eff_cost = effective_purchase_price(r["base_purchase_price"], stage)
        margin = r["sale_price"] - eff_cost
        margin_pct = round((margin / r["sale_price"]) * 100, 1) if r["sale_price"] > 0 else 0.0
        item = dict(r)
        item["effective_purchase_price"] = eff_cost
        item["unit_margin"] = margin
        item["margin_pct"] = margin_pct
        item["stock_value_cost"] = r["quantity"] * eff_cost
        item["stock_value_retail"] = r["quantity"] * r["sale_price"]
        items.append(item)
    return items


def query_operations(
    conn: sqlite3.Connection,
    store_id: Optional[int] = None,
    product_id: Optional[int] = None,
    op_type: str = "all",
    source: str = "all",
    search: str = "",
    day_from: Optional[int] = None,
    day_to: Optional[int] = None,
    page: int = 1,
    page_size: int = 30,
) -> dict[str, Any]:
    clauses = []
    params: list[Any] = []

    if store_id is not None:
        clauses.append("o.store_id = ?")
        params.append(store_id)
    if product_id is not None:
        clauses.append("o.product_id = ?")
        params.append(product_id)
    if op_type and op_type != "all":
        clauses.append("o.op_type = ?")
        params.append(op_type)
    if source and source != "all":
        clauses.append("o.source = ?")
        params.append(source)
    if day_from is not None:
        clauses.append("o.day >= ?")
        params.append(day_from)
    if day_to is not None:
        clauses.append("o.day <= ?")
        params.append(day_to)

    clean_search = search.strip().lower()
    if clean_search:
        clauses.append(
            "(ULOWER(o.note) LIKE ? OR ULOWER(COALESCE(p.name, '')) LIKE ? "
            "OR ULOWER(COALESCE(p.sku, '')) LIKE ? OR ULOWER(COALESCE(s.name, '')) LIKE ? "
            "OR CAST(o.id AS TEXT) LIKE ?)"
        )
        like = f"%{clean_search}%"
        params.extend([like, like, like, like, like])

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    agg = conn.execute(
        f"""
        SELECT
            COUNT(*) AS total_rows,
            COALESCE(SUM(o.amount), 0) AS filtered_cash_net,
            COALESCE(SUM(CASE WHEN o.op_type = 'sale' THEN o.amount ELSE 0 END), 0) AS filtered_revenue,
            COALESCE(SUM(CASE WHEN o.op_type IN ('supply', 'rent') THEN -o.amount ELSE 0 END), 0) AS filtered_operating_expense,
            COALESCE(SUM(CASE WHEN o.op_type = 'expansion' THEN -o.amount ELSE 0 END), 0) AS filtered_expansion,
            COALESCE(SUM(o.owner_cash_delta), 0) AS filtered_owner_net,
            COALESCE(SUM(CASE WHEN o.op_type IN ('supply', 'transfer_in') THEN o.quantity WHEN o.op_type IN ('sale', 'transfer_out') THEN -o.quantity ELSE 0 END), 0) AS filtered_stock_net
        FROM operations o
        LEFT JOIN stores s ON s.id = o.store_id
        LEFT JOIN products p ON p.id = o.product_id
        {where_sql}
        """,
        params,
    ).fetchone()

    safe_page_size = max(10, min(100, int(page_size)))
    total_rows = int(agg["total_rows"])
    total_pages = max(1, (total_rows + safe_page_size - 1) // safe_page_size)
    safe_page = max(1, min(total_pages, int(page)))
    offset = (safe_page - 1) * safe_page_size

    rows = conn.execute(
        f"""
        SELECT
            o.*,
            s.name AS store_name,
            p.name AS product_name,
            p.sku AS product_sku
        FROM operations o
        LEFT JOIN stores s ON s.id = o.store_id
        LEFT JOIN products p ON p.id = o.product_id
        {where_sql}
        ORDER BY o.id DESC
        LIMIT ? OFFSET ?
        """,
        params + [safe_page_size, offset],
    ).fetchall()

    return {
        "items": [dict(r) for r in rows],
        "pagination": {
            "page": safe_page,
            "page_size": safe_page_size,
            "total_rows": total_rows,
            "total_pages": total_pages,
        },
        "filtered_totals": {
            "cash_net": int(agg["filtered_cash_net"]),
            "revenue": int(agg["filtered_revenue"]),
            "operating_expense": int(agg["filtered_operating_expense"]),
            "expansion": int(agg["filtered_expansion"]),
            "owner_net": int(agg["filtered_owner_net"]),
            "stock_net": int(agg["filtered_stock_net"]),
        },
    }


def get_daily_series(conn: sqlite3.Connection, store_id: Optional[int] = None, limit: int = 30) -> list[dict[str, Any]]:
    """Aggregate revenue, operating expenses, stockouts, and closing business cash per day."""
    clauses = []
    params: list[Any] = []
    if store_id is not None:
        clauses.append("store_id = ?")
        params.append(store_id)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    rows = conn.execute(
        f"""
        SELECT
            day,
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN amount ELSE 0 END), 0) AS revenue,
            COALESCE(SUM(CASE WHEN op_type IN ('supply', 'rent') THEN -amount ELSE 0 END), 0) AS expenses,
            COALESCE(SUM(CASE WHEN op_type = 'sale' THEN quantity ELSE 0 END), 0) AS units_sold,
            COALESCE(SUM(CASE WHEN op_type = 'stockout' THEN quantity ELSE 0 END), 0) AS stockouts,
            MAX(id) AS last_op_id
        FROM operations
        {where}
        GROUP BY day
        ORDER BY day DESC
        LIMIT ?
        """,
        params + [limit],
    ).fetchall()

    # Fetch exact closing cash at the last operation of each day
    result = []
    for r in reversed(rows):
        last_op = conn.execute("SELECT cash_after FROM operations WHERE id = ?", (r["last_op_id"],)).fetchone()
        result.append(
            {
                "day": int(r["day"]),
                "revenue": int(r["revenue"]),
                "expenses": int(r["expenses"]),
                "profit": int(r["revenue"]) - int(r["expenses"]),
                "units_sold": int(r["units_sold"]),
                "stockouts": int(r["stockouts"]),
                "closing_cash": int(last_op["cash_after"]) if last_op else 0,
            }
        )
    return result


def export_operations_csv(
    conn: sqlite3.Connection,
    store_id: Optional[int] = None,
    op_type: str = "all",
    source: str = "all",
    search: str = "",
    day_from: Optional[int] = None,
    day_to: Optional[int] = None,
) -> str:
    """Export filtered ledger operations as UTF-8 BOM CSV for Excel/auditing."""
    data = query_operations(
        conn,
        store_id=store_id,
        op_type=op_type,
        source=source,
        search=search,
        day_from=day_from,
        day_to=day_to,
        page=1,
        page_size=10000,
    )
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "ID",
            "День",
            "Время UTC",
            "Тип",
            "Точка",
            "SKU",
            "Товар",
            "Количество",
            "Цена ед.",
            "Касса Δ",
            "Кошелёк владельца Δ",
            "Остаток до",
            "Остаток после",
            "Касса до",
            "Касса после",
            "Источник",
            "Примечание",
        ]
    )
    for op in data["items"]:
        writer.writerow(
            [
                op["id"],
                op["day"],
                op["created_at"],
                op["op_type"],
                op["store_name"] or "Весь бизнес",
                op["product_sku"] or "",
                op["product_name"] or "",
                op["quantity"],
                op["unit_price"],
                op["amount"],
                op["owner_cash_delta"],
                "" if op["stock_before"] is None else op["stock_before"],
                "" if op["stock_after"] is None else op["stock_after"],
                op["cash_before"],
                op["cash_after"],
                op["source"],
                op["note"],
            ]
        )
    return "\ufeff" + buf.getvalue()


def get_full_snapshot(conn: sqlite3.Connection, store_id: Optional[int] = None) -> dict[str, Any]:
    """Assemble full game dashboard snapshot in a single consistent read."""
    from .advisor import build_local_advice

    state = get_game_state(conn)
    stores = get_stores(conn)
    active_stores = [s for s in stores if s["is_active"]]
    inventory = get_inventory(conn, store_id=store_id)
    all_inventory = get_inventory(conn, store_id=None)
    summary_all = compute_financial_summary(conn)
    summary_scope = compute_financial_summary(conn, store_id=store_id) if store_id else summary_all
    recent_day_summary = compute_financial_summary(
        conn, store_id=store_id, day_from=max(1, state["current_day"] - 1), day_to=state["current_day"]
    )
    reconciliation = reconcile_ledger(conn)
    progression = get_progression_status(conn)
    rules = list_rules(conn)
    auto_logs = list_automation_logs(conn, limit=30)
    adaptation = get_adaptation_state(conn)
    daily_series = get_daily_series(conn, store_id=store_id, limit=24)
    weather = get_weather_for_day(state["current_day"])
    advice = build_local_advice(conn)

    total_stock_units = sum(item["quantity"] for item in all_inventory)
    total_stock_cost = sum(item["stock_value_cost"] for item in all_inventory)
    categories = sorted({item["category"] for item in all_inventory})

    return {
        "state": state,
        "stage_info": STAGES[state["stage"]],
        "weather": weather,
        "stores": stores,
        "active_stores": active_stores,
        "inventory": inventory,
        "all_inventory_count": len(all_inventory),
        "total_stock_units": total_stock_units,
        "total_stock_cost": total_stock_cost,
        "categories": categories,
        "summary": summary_all,
        "scope_summary": summary_scope,
        "recent_day_summary": recent_day_summary,
        "reconciliation": reconciliation,
        "progression": progression,
        "automation_rules": rules,
        "automation_logs": auto_logs,
        "adaptation": adaptation,
        "daily_series": daily_series,
        "advice": advice,
    }
