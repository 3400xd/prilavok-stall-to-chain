"""Configuration constants: stages, products, initial state, and adaptation bounds."""

INITIAL_CAPITAL = 15000  # Starting capital invested into the stall (RUB, integer)

STAGES = {
    1: {
        "stage": 1,
        "code": "stall",
        "title": "Уличный ларёк",
        "subtitle": "Одна точка с базовым ассортиментом и ручным управлением",
        "max_stores": 1,
        "store_capacity": 80,
        "max_rules": 3,
        "supplier_discount": 0.0,
        "traffic_multiplier": 1.0,
        "upgrade_cost": 0,
        "next_requirements": {
            "target_stage": 2,
            "target_title": "Магазин у дома",
            "min_revenue": 18000,
            "min_cash": 12000,
            "min_sales_count": 15,
            "upgrade_cost": 9000,
            "unlocks": [
                "Расширение торгового зала и склада до 200 ед.",
                "3 новых товара категории «Гастрономия» с высокой маржой",
                "Скидка поставщика 5% на все закупки",
                "Рост потока покупателей в 1.6 раза и до 8 правил автоматизации",
            ],
        },
    },
    2: {
        "stage": 2,
        "code": "shop",
        "title": "Магазин у дома",
        "subtitle": "Полноценный торговый зал, расширенный ассортимент и оптовая скидка",
        "max_stores": 1,
        "store_capacity": 200,
        "max_rules": 8,
        "supplier_discount": 0.05,
        "traffic_multiplier": 1.6,
        "upgrade_cost": 9000,
        "next_requirements": {
            "target_stage": 3,
            "target_title": "Торговая сеть (3 филиала)",
            "min_revenue": 75000,
            "min_cash": 38000,
            "min_sales_count": 55,
            "upgrade_cost": 26000,
            "unlocks": [
                "Открытие 2 новых филиалов: «Северный» и «Южный» (всего 3 точки)",
                "3 премиальных товара в ассортименте и склад 320 ед. на точку",
                "Сетевая скидка поставщика 10% и неограниченные правила автоматизации",
                "Перемещение остатков между филиалами и сводный учёт по всей сети",
            ],
        },
    },
    3: {
        "stage": 3,
        "code": "chain",
        "title": "Торговая сеть",
        "subtitle": "Три филиала, централизованный учёт, перемещения и сетевые автозаказы",
        "max_stores": 3,
        "store_capacity": 320,
        "max_rules": 25,
        "supplier_discount": 0.10,
        "traffic_multiplier": 2.0,
        "upgrade_cost": 26000,
        "next_requirements": None,
    },
}

INITIAL_STORES = [
    {
        "code": "central",
        "name": "Киоск у метро",
        "shop_name": "Магазин «Центральный»",
        "kind": "stall",
        "capacity": 80,
        "rent_per_day": 350,
        "is_active": 1,
    },
    {
        "code": "north",
        "name": "Филиал «Северный»",
        "shop_name": "Филиал «Северный»",
        "kind": "branch",
        "capacity": 320,
        "rent_per_day": 650,
        "is_active": 0,
    },
    {
        "code": "south",
        "name": "Филиал «Южный»",
        "shop_name": "Филиал «Южный»",
        "kind": "branch",
        "capacity": 320,
        "rent_per_day": 600,
        "is_active": 0,
    },
]

PRODUCTS = [
    {
        "sku": "COF-01",
        "name": "Кофе в стакане",
        "category": "Напитки",
        "purchase_price": 75,
        "default_sale_price": 190,
        "base_demand": 10.0,
        "min_stage": 1,
        "starter_qty": 16,
    },
    {
        "sku": "BUN-02",
        "name": "Булочка с корицей",
        "category": "Выпечка",
        "purchase_price": 55,
        "default_sale_price": 135,
        "base_demand": 9.0,
        "min_stage": 1,
        "starter_qty": 14,
    },
    {
        "sku": "WAT-03",
        "name": "Вода негазированная 0.5 л",
        "category": "Напитки",
        "purchase_price": 28,
        "default_sale_price": 75,
        "base_demand": 12.0,
        "min_stage": 1,
        "starter_qty": 18,
    },
    {
        "sku": "SND-04",
        "name": "Сэндвич с индейкой",
        "category": "Выпечка",
        "purchase_price": 120,
        "default_sale_price": 260,
        "base_demand": 6.0,
        "min_stage": 1,
        "starter_qty": 8,
    },
    # Stage 2 unlocks
    {
        "sku": "BER-05",
        "name": "Свежая клубника 250 г",
        "category": "Гастрономия",
        "purchase_price": 165,
        "default_sale_price": 340,
        "base_demand": 7.0,
        "min_stage": 2,
        "starter_qty": 0,
    },
    {
        "sku": "CHS-06",
        "name": "Фермерский сыр 200 г",
        "category": "Гастрономия",
        "purchase_price": 210,
        "default_sale_price": 430,
        "base_demand": 5.5,
        "min_stage": 2,
        "starter_qty": 0,
    },
    {
        "sku": "BRD-07",
        "name": "Ремесленный хлеб",
        "category": "Выпечка",
        "purchase_price": 80,
        "default_sale_price": 185,
        "base_demand": 8.5,
        "min_stage": 2,
        "starter_qty": 0,
    },
    # Stage 3 unlocks
    {
        "sku": "OIL-08",
        "name": "Оливковое масло 500 мл",
        "category": "Бакалея",
        "purchase_price": 420,
        "default_sale_price": 790,
        "base_demand": 3.5,
        "min_stage": 3,
        "starter_qty": 0,
    },
    {
        "sku": "TEA-09",
        "name": "Листовой чай улун 100 г",
        "category": "Напитки",
        "purchase_price": 240,
        "default_sale_price": 490,
        "base_demand": 4.5,
        "min_stage": 3,
        "starter_qty": 0,
    },
    {
        "sku": "GRN-10",
        "name": "Гранола с орехами 350 г",
        "category": "Бакалея",
        "purchase_price": 175,
        "default_sale_price": 360,
        "base_demand": 5.0,
        "min_stage": 3,
        "starter_qty": 0,
    },
]

# Demand adaptation engine parameters (transparent, bounded, resettable)
ADAPTATION_DEFAULTS = {
    "initial_multiplier": 1.0,
    "min_multiplier": 0.55,
    "max_multiplier": 2.20,
    "ewma_alpha": 0.25,
    "max_daily_delta": 0.12,
    "turnover_weight": 0.08,
    "stockout_penalty_threshold": 0.30,
    "stockout_penalty": -0.05,
    "availability_bonus": 0.02,
    "price_sensitivity": 0.10,
}

# Branch demand profile differences when retail chain opens
BRANCH_DEMAND_MODIFIERS = {
    "central": 1.0,
    "north": 0.90,
    "south": 0.85,
}

# Daily weather & local neighborhood conditions affecting category demand transparently
WEATHER_TYPES = [
    {
        "code": "sunny",
        "title": "Ясный день",
        "summary": "Обычный прогулочный трафик, повышенный интерес к воде и ягодам",
        "category_multipliers": {
            "Напитки": 1.10,
            "Выпечка": 1.00,
            "Гастрономия": 1.12,
            "Бакалея": 1.00,
        },
        "traffic_bonus": 1.04,
    },
    {
        "code": "cloudy",
        "title": "Облачно и спокойно",
        "summary": "Ровный будничный поток без перекосов по категориям",
        "category_multipliers": {
            "Напитки": 1.00,
            "Выпечка": 1.02,
            "Гастрономия": 1.00,
            "Бакалея": 1.04,
        },
        "traffic_bonus": 1.00,
    },
    {
        "code": "rain",
        "title": "Дождь",
        "summary": "Прохожих меньше, но чаще берут горячий кофе, чай и свежую выпечку",
        "category_multipliers": {
            "Напитки": 1.18,
            "Выпечка": 1.15,
            "Гастрономия": 0.88,
            "Бакалея": 0.94,
        },
        "traffic_bonus": 0.88,
    },
    {
        "code": "market_day",
        "title": "Ярмарка выходного дня",
        "summary": "Поток гостей выше обычного по всем витринам района",
        "category_multipliers": {
            "Напитки": 1.20,
            "Выпечка": 1.24,
            "Гастрономия": 1.22,
            "Бакалея": 1.12,
        },
        "traffic_bonus": 1.20,
    },
]


def get_weather_for_day(day: int) -> dict:
    """Deterministic, reproducible weather & street rhythm per calendar day."""
    if day % 7 == 6:
        return WEATHER_TYPES[3]  # Market Saturday
    cycle = [0, 1, 0, 2, 1, 3, 0, 1, 2, 0]
    return WEATHER_TYPES[cycle[(day - 1) % len(cycle)]]

