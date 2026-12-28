"""Business Operations Advisor: deterministic SQLite analyzer + optional Gemini API commentary."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import urllib.error
import urllib.request
from typing import Any

from .adaptation import get_adaptation_state
from .automation import list_automation_logs
from .config import STAGES, get_weather_for_day
from .ledger import compute_financial_summary, get_game_state, get_progression_status
from .queries import get_inventory, get_stores

DEFAULT_GEMINI_MODEL = "gemini-helium"


def _fmt_num(val: int) -> str:
    return f"{int(val):,}".replace(",", " ")


def is_gemini_configured() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def build_local_advice(conn: sqlite3.Connection) -> dict[str, Any]:
    """
    Deterministic, zero-dependency analytical advisor built directly from SQLite tables.
    Returns structured actionable insights with exact numbers and optional one-click actions.
    """
    state = get_game_state(conn)
    stage = state["stage"]
    day = state["current_day"]
    weather = get_weather_for_day(day)
    inventory = get_inventory(conn)
    adaptation = get_adaptation_state(conn)
    progression = get_progression_status(conn)
    summary = compute_financial_summary(conn)
    auto_logs = list_automation_logs(conn, limit=15)

    adapt_map = {(a["store_id"], a["product_id"]): a for a in adaptation["items"]}
    recommendations: list[dict[str, Any]] = []

    # 1. Stage upgrade readiness check
    if not progression["is_max_stage"] and progression["can_upgrade"]:
        nxt = progression["next_stage"]
        recommendations.append(
            {
                "id": "upgrade_ready",
                "severity": "positive",
                "title": f"Можно открыть «{nxt['target_title']}»",
                "body": (
                    f"Все условия перехода выполнены. Инвестиция {nxt['upgrade_cost']:,} ₽ ".replace(",", " ")
                    + "увеличит поток покупателей, скидку поставщика и ассортимент."
                ),
                "action": {"type": "upgrade", "label": "Перейти к расширению"},
            }
        )

    # 2. Automation skipped due to cash or capacity
    recent_skips = [l for l in auto_logs if l["status"] != "executed" and l["day"] >= max(1, day - 2)]
    if recent_skips:
        first = recent_skips[0]
        recommendations.append(
            {
                "id": f"auto_skip_{first['id']}",
                "severity": "warning",
                "title": "Автоматизация пропустила закупку",
                "body": first["message"],
                "action": {"type": "tab", "tab": "automation", "label": "Открыть правила"},
            }
        )

    # 3. Stockout risk (lowest days of cover)
    cover_list = []
    for item in inventory:
        ad = adapt_map.get((item["store_id"], item["product_id"]))
        expected = max(1.0, float(ad["expected_next_day"]) if ad else float(item["base_demand"]))
        days_left = item["quantity"] / expected
        cover_list.append((days_left, expected, item))

    cover_list.sort(key=lambda x: x[0])
    if cover_list:
        days_left, expected, urgent = cover_list[0]
        if days_left < 1.1:
            rec_qty = max(6, int(math.ceil(expected * 2.0)) - urgent["quantity"])
            rec_qty = min(rec_qty, 40)
            est_cost = rec_qty * urgent["effective_purchase_price"]
            recommendations.append(
                {
                    "id": f"restock_{urgent['store_id']}_{urgent['product_id']}",
                    "severity": "warning" if urgent["quantity"] > 0 else "negative",
                    "title": f"Риск дефицита: {urgent['product_name']}",
                    "body": (
                        f"В точке «{urgent['store_name']}» осталось {urgent['quantity']} шт. "
                        f"({days_left:.1f} дн. при прогнозе {expected:.1f} шт./день). "
                        f"Рекомендуемая закупка: {rec_qty} шт. на {est_cost:,} ₽.".replace(",", " ")
                    ),
                    "action": {
                        "type": "supply",
                        "store_id": urgent["store_id"],
                        "product_id": urgent["product_id"],
                        "quantity": rec_qty,
                        "label": f"Закупить {rec_qty} шт.",
                    },
                }
            )

    # 4. Pricing opportunity when adaptive demand multiplier grew strongly
    hot_items = [
        item
        for item in inventory
        if item["demand_multiplier"] >= 1.25 and item["sale_price"] <= item["default_sale_price"] * 1.05
    ]
    hot_items.sort(key=lambda x: x["demand_multiplier"], reverse=True)
    if hot_items:
        hot = hot_items[0]
        suggested_price = int(round(hot["sale_price"] * 1.08 / 5) * 5)
        if suggested_price > hot["sale_price"]:
            recommendations.append(
                {
                    "id": f"reprice_{hot['store_id']}_{hot['product_id']}",
                    "severity": "positive",
                    "title": f"Высокий спрос на «{hot['product_name']}»",
                    "body": (
                        f"Множитель спроса вырос до ×{hot['demand_multiplier']:.2f} "
                        f"(«{hot['store_name']}»). Можно поднять цену с {hot['sale_price']} ₽ "
                        f"до {suggested_price} ₽, увеличив маржу."
                    ),
                    "action": {
                        "type": "price",
                        "store_id": hot["store_id"],
                        "product_id": hot["product_id"],
                        "sale_price": suggested_price,
                        "label": f"Поставить {suggested_price} ₽",
                    },
                }
            )

    # 5. Weather tactical hint if fewer than 3 recommendations
    if len(recommendations) < 3:
        best_cat = max(weather["category_multipliers"].items(), key=lambda kv: kv[1])
        recommendations.append(
            {
                "id": f"weather_{weather['code']}",
                "severity": "info",
                "title": f"Прогноз дня: {weather['title']}",
                "body": (
                    f"{weather['summary']}. Категория «{best_cat[0]}» получает коэффициент "
                    f"×{best_cat[1]:.2f} к спросу."
                ),
                "action": None,
            }
        )

    # 6. Idle cash / automation tip if still room
    if len(recommendations) < 3 and summary["units_stockout"] > 10:
        recommendations.append(
            {
                "id": "dynamic_rule_hint",
                "severity": "info",
                "title": "Перейдите на динамический автозаказ по дням запаса",
                "body": (
                    f"Накоплено {summary['units_stockout']} шт. упущенного спроса. "
                    "Правило типа «По дням запаса» само пересчитывает партию с учётом адаптивного спроса."
                ),
                "action": {"type": "tab", "tab": "automation", "label": "Настроить правило"},
            }
        )

    return {
        "mode": "local",
        "mode_label": "Локальный аналитик (SQLite)",
        "ai_configured": is_gemini_configured(),
        "ai_model": os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        "day": day,
        "weather": weather,
        "summary_text": (
            f"День {day}, этап «{STAGES[stage]['title']}». "
            f"Касса магазина {_fmt_num(state['business_cash'])} ₽, "
            f"операционный результат {'+' if summary['operating_result'] >= 0 else ''}{_fmt_num(summary['operating_result'])} ₽."
        ),
        "recommendations": recommendations[:4],
    }


def _extract_interaction_text(resp_json: dict[str, Any]) -> str:
    parts: list[str] = []
    for step in resp_json.get("steps") or []:
        if step.get("type") == "model_output":
            for block in step.get("content") or []:
                if block.get("type") == "text" and block.get("text"):
                    parts.append(str(block["text"]))
    return "\n".join(parts).strip()


def get_business_advice(conn: sqlite3.Connection, use_ai: bool = False) -> dict[str, Any]:
    """
    Return business recommendations.
    - Default (use_ai=False or GEMINI_API_KEY missing): pure local deterministic engine.
    - When use_ai=True and GEMINI_API_KEY is set: augments with Gemini Interactions API (v1)
      commentary grounded strictly in the real SQLite snapshot, falling back cleanly on error.
    """
    base = build_local_advice(conn)
    if not use_ai:
        return base

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        base["ai_notice"] = (
            "Переменная GEMINI_API_KEY не задана — используется встроенный локальный аналитик. "
            "Инструкция по подключению ключа приведена в README."
        )
        return base

    model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    state = get_game_state(conn)
    summary = compute_financial_summary(conn)
    stores = [s for s in get_stores(conn) if s["is_active"]]
    inventory = get_inventory(conn)

    compact_context = {
        "day": state["current_day"],
        "stage": STAGES[state["stage"]]["title"],
        "business_cash": state["business_cash"],
        "owner_cash": state["owner_cash"],
        "weather": base["weather"]["title"],
        "revenue": summary["revenue"],
        "operating_result": summary["operating_result"],
        "units_stockout": summary["units_stockout"],
        "stores": [
            {"name": s["name"], "used": s["used_capacity"], "capacity": s["capacity"]}
            for s in stores
        ],
        "top_sku": [
            {
                "store": i["store_name"],
                "name": i["product_name"],
                "stock": i["quantity"],
                "price": i["sale_price"],
                "cost": i["effective_purchase_price"],
                "mult": i["demand_multiplier"],
            }
            for i in inventory[:12]
        ],
    }

    prompt = (
        "Ты — лаконичный финансовый и операционный консультант розничного магазина «Прилавок». "
        "На основе точных цифр из SQLite ниже напиши короткий разбор (2–3 предложения, без воды, "
        "без восклицательных знаков и без эмодзи): что сейчас является главным узким местом и какое "
        "одно конкретное действие даст лучший эффект на следующий день.\n\n"
        f"Данные:\n{json.dumps(compact_context, ensure_ascii=False)}"
    )

    payload = json.dumps(
        {
            "model": model,
            "input": prompt,
            "store": False,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1/interactions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        ai_text = _extract_interaction_text(raw)
        if ai_text:
            base["mode"] = "gemini"
            base["mode_label"] = f"Gemini API ({model}) + SQLite"
            base["summary_text"] = ai_text
            return base
        base["ai_notice"] = "Gemini API вернул пустой ответ — показан локальный аналитический разбор."
        return base
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
        base["ai_notice"] = f"Gemini API недоступен ({exc}) — сработал безопасный откат на локальный аналитик."
        return base
