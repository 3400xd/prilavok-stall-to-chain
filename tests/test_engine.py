"""Comprehensive unit & integration tests for Prilavok accounting, automation, adaptation, and API."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from backend.adaptation import get_adaptation_state, reset_adaptation
from backend.advisor import get_business_advice
from backend.automation import create_rule, delete_rule, list_automation_logs, run_automation_rules, update_rule
from backend.db import get_connection, init_db
from backend.ledger import (
    DomainError,
    compute_financial_summary,
    get_game_state,
    get_progression_status,
    owner_invest,
    owner_withdraw,
    reconcile_ledger,
    record_sale,
    record_supply,
    transfer_stock,
    update_sale_price,
    upgrade_stage,
)
from backend.queries import export_operations_csv, get_inventory, query_operations
from backend.simulation import simulate_customer_tick, simulate_days
from server import create_server


class TestRetailAccountingEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test.db"
        init_db(self.db_path, force_reset=True)
        self.conn = get_connection(self.db_path)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp_dir.cleanup()

    def test_initial_state_reconciles_cleanly(self) -> None:
        rec = reconcile_ledger(self.conn)
        self.assertTrue(rec["balanced"])
        self.assertEqual(rec["business_cash"]["diff"], 0)
        self.assertEqual(rec["owner_cash"]["diff"], 0)
        self.assertEqual(rec["stock_mismatches"], 0)

    def test_supply_and_sale_update_stock_cash_and_reconcile(self) -> None:
        before_state = get_game_state(self.conn)
        inv_before = get_inventory(self.conn, store_id=1)[0]
        pid = inv_before["product_id"]

        with self.conn:
            sup = record_supply(self.conn, store_id=1, product_id=pid, quantity=5)
        self.assertEqual(sup["stock_after"], inv_before["quantity"] + 5)
        self.assertEqual(sup["cash_after"], before_state["business_cash"] - 5 * inv_before["effective_purchase_price"])

        with self.conn:
            sale = record_sale(self.conn, store_id=1, product_id=pid, quantity=3)
        self.assertEqual(sale["stock_after"], sup["stock_after"] - 3)
        self.assertEqual(sale["cash_after"], sup["cash_after"] + 3 * inv_before["sale_price"])

        rec = reconcile_ledger(self.conn)
        self.assertTrue(rec["balanced"])

    def test_cannot_sell_out_of_stock_or_over_available(self) -> None:
        inv = get_inventory(self.conn, store_id=1)[0]
        pid = inv["product_id"]
        avail = inv["quantity"]

        with self.assertRaises(DomainError) as ctx:
            record_sale(self.conn, store_id=1, product_id=pid, quantity=avail + 1)
        self.assertEqual(ctx.exception.code, "insufficient_stock")

        with self.conn:
            record_sale(self.conn, store_id=1, product_id=pid, quantity=avail)
        with self.assertRaises(DomainError) as ctx2:
            record_sale(self.conn, store_id=1, product_id=pid, quantity=1)
        self.assertEqual(ctx2.exception.code, "out_of_stock")

    def test_insufficient_funds_for_supply_and_owner_separation(self) -> None:
        state = get_game_state(self.conn)
        # Withdraw almost all cash to owner wallet
        with self.conn:
            owner_withdraw(self.conn, state["business_cash"] - 50)

        inv = get_inventory(self.conn, store_id=1)[0]
        with self.assertRaises(DomainError) as ctx:
            record_supply(self.conn, store_id=1, product_id=inv["product_id"], quantity=10)
        self.assertEqual(ctx.exception.code, "insufficient_funds")
        self.assertIn("Личные деньги владельца", ctx.exception.message)

        # Owner withdrawal must NOT count as operating expense
        summary = compute_financial_summary(self.conn)
        self.assertEqual(summary["owner_withdrawals"], state["business_cash"] - 50)
        self.assertEqual(get_game_state(self.conn)["owner_cash"], state["business_cash"] - 50)
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])

        # Owner can invest back into shop cash
        with self.conn:
            owner_invest(self.conn, 1000)
        self.assertEqual(get_game_state(self.conn)["business_cash"], 1050)
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])

    def test_automation_executes_and_logs_skipped_when_low_funds(self) -> None:
        # Coffee has starter_qty=16 and default rule threshold=6, order_qty=15
        coffee = [i for i in get_inventory(self.conn, store_id=1) if i["sku"] == "COF-01"][0]
        with self.conn:
            record_sale(self.conn, store_id=1, product_id=coffee["product_id"], quantity=11)
            events = run_automation_rules(self.conn)

        executed = [e for e in events if e["status"] == "executed"]
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0]["ordered_qty"], 15)
        self.assertEqual(executed[0]["stock_before"], 5)
        self.assertEqual(executed[0]["stock_after"], 20)

        # Drop stock first, then withdraw almost all business cash -> rule must log skipped_funds cleanly
        with self.conn:
            record_sale(self.conn, store_id=1, product_id=coffee["product_id"], quantity=16)
            state = get_game_state(self.conn)
            owner_withdraw(self.conn, state["business_cash"] - 10)
            events2 = run_automation_rules(self.conn)

        self.assertTrue(any(e["status"] == "skipped_funds" for e in events2))
        logs = list_automation_logs(self.conn)
        self.assertGreaterEqual(len(logs), 2)
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])

    def test_price_update_and_rule_crud_and_operation_filters(self) -> None:
        with self.conn:
            res = update_sale_price(self.conn, store_id=1, product_id=1, new_price=215)
        self.assertEqual(res["new_price"], 215)

        with self.conn:
            rule = create_rule(self.conn, "Вода автозаказ", 1, 3, threshold=8, order_qty=12)
            updated = update_rule(self.conn, rule["id"], threshold=10, enabled=False)
        self.assertEqual(updated["threshold"], 10)
        self.assertEqual(updated["enabled"], 0)

        with self.conn:
            delete_rule(self.conn, rule["id"])

        filtered = query_operations(self.conn, op_type="supply", search="Кофе", page=1, page_size=10)
        self.assertEqual(filtered["pagination"]["total_rows"], 1)
        self.assertLess(filtered["filtered_totals"]["cash_net"], 0)

    def test_high_volume_simulation_adaptation_reset_and_stage_progression(self) -> None:
        # Create universal auto-reorder rule so store runs smoothly across many days
        with self.conn:
            create_rule(
                self.conn,
                name="Сетевое пополнение всех товаров",
                store_id=None,
                product_id=None,
                threshold=10,
                order_qty=18,
                enabled=True,
            )

        # Simulate 12 days (hundreds of operations) with deterministic seed
        with self.conn:
            report = simulate_days(self.conn, days=12, seed=42)

        self.assertEqual(report["simulated_days"], 12)
        self.assertGreater(report["sales_operations_created"], 60)
        self.assertGreater(report["revenue"], 18000)

        # Accounting MUST reconcile with 0 discrepancy across all generated operations
        rec = reconcile_ledger(self.conn)
        self.assertTrue(rec["balanced"], msg=f"Reconciliation failed: {rec}")

        # Adaptation must have changed multipliers and recorded reasons
        adapt_before_reset = get_adaptation_state(self.conn)
        self.assertGreater(len(adapt_before_reset["history"]), 0)
        changed_mults = [x for x in adapt_before_reset["items"] if abs(x["demand_multiplier"] - 1.0) > 0.001]
        self.assertGreater(len(changed_mults), 0)

        # Snapshot operations count and cash before adaptation reset
        ops_before = query_operations(self.conn)["pagination"]["total_rows"]
        cash_before = get_game_state(self.conn)["business_cash"]

        # Reset adaptation -> multipliers back to 1.0, past operations & cash UNTOUCHED
        with self.conn:
            reset_adaptation(self.conn)
        adapt_after = get_adaptation_state(self.conn)
        self.assertEqual(len(adapt_after["history"]), 0)
        for item in adapt_after["items"]:
            self.assertEqual(item["demand_multiplier"], 1.0)
        self.assertEqual(query_operations(self.conn)["pagination"]["total_rows"], ops_before)
        self.assertEqual(get_game_state(self.conn)["business_cash"], cash_before)

        # Upgrade from Stage 1 (Stall) -> Stage 2 (Shop)
        prog = get_progression_status(self.conn)
        self.assertTrue(prog["can_upgrade"], msg=f"Stage 2 requirements not met: {prog}")
        with self.conn:
            up2 = upgrade_stage(self.conn)
        self.assertEqual(up2["new_stage"], 2)
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])

        # Simulate another 20 days at Stage 2 -> reach Stage 3 (Retail Chain)
        with self.conn:
            simulate_days(self.conn, days=20, seed=99)
        prog2 = get_progression_status(self.conn)
        self.assertTrue(prog2["can_upgrade"], msg=f"Stage 3 requirements not met: {prog2}")
        with self.conn:
            up3 = upgrade_stage(self.conn)
        self.assertEqual(up3["new_stage"], 3)

        # Verify 3 active stores and inter-branch stock transfer
        active_stores = self.conn.execute("SELECT id FROM stores WHERE is_active = 1 ORDER BY id").fetchall()
        self.assertEqual(len(active_stores), 3)
        central_id, north_id = active_stores[0]["id"], active_stores[1]["id"]
        with self.conn:
            record_supply(self.conn, store_id=central_id, product_id=1, quantity=10)
            transfer_stock(self.conn, from_store_id=central_id, to_store_id=north_id, product_id=1, quantity=4)
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])

    def test_persistence_across_reopen_and_http_api(self) -> None:
        server = create_server("127.0.0.1", 0, self.db_path)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{port}"
            with urllib.request.urlopen(f"{base}/api/state") as r:
                snap = json.loads(r.read().decode("utf-8"))
            self.assertEqual(snap["state"]["stage"], 1)
            self.assertTrue(snap["reconciliation"]["balanced"])

            # POST a supply via HTTP
            req = urllib.request.Request(
                f"{base}/api/supply",
                data=json.dumps({"store_id": 1, "product_id": 1, "quantity": 4}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as r:
                res = json.loads(r.read().decode("utf-8"))
            self.assertEqual(res["result"]["quantity"], 4)
            self.assertTrue(res["snapshot"]["reconciliation"]["balanced"])

            # Invalid sale returns HTTP 400 with clean Russian error
            bad_req = urllib.request.Request(
                f"{base}/api/sale",
                data=json.dumps({"store_id": 1, "product_id": 1, "quantity": 9999}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as http_err:
                urllib.request.urlopen(bad_req)
            self.assertEqual(http_err.exception.code, 400)
            http_err.exception.close()

            # Test live tick & CSV export over HTTP
            tick_req = urllib.request.Request(
                f"{base}/api/tick",
                data=json.dumps({"seed": 7}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(tick_req) as r:
                tick_res = json.loads(r.read().decode("utf-8"))
            self.assertIn(tick_res["event"]["outcome"], ("sale", "partial", "stockout"))
            self.assertTrue(tick_res["snapshot"]["reconciliation"]["balanced"])

            with urllib.request.urlopen(f"{base}/api/operations/export.csv") as r:
                csv_body = r.read().decode("utf-8-sig")
            self.assertIn("ID;День;Время UTC", csv_body)
        finally:
            server.shutdown()
            server.server_close()

        # Re-open DB directly to verify persistence after server shutdown
        conn2 = get_connection(self.db_path)
        try:
            ops = query_operations(conn2, op_type="supply")
            self.assertGreaterEqual(ops["pagination"]["total_rows"], 5)
            self.assertTrue(reconcile_ledger(conn2)["balanced"])
        finally:
            conn2.close()

    def test_days_of_cover_rule_advisor_and_adaptation_series(self) -> None:
        # Remove default coffee rule to isolate dynamic days_of_cover rule
        with self.conn:
            delete_rule(self.conn, 1)
            rule = create_rule(
                self.conn,
                name="Динамический запас 2 дня",
                store_id=1,
                product_id=1,
                threshold=1,
                order_qty=3,
                rule_type="days_of_cover",
            )
        self.assertEqual(rule["rule_type"], "days_of_cover")

        # Coffee base_demand=10, starter_qty=16 -> sell 10 so stock=6 (0.6 days <= 1 day) -> should order ~24
        with self.conn:
            record_sale(self.conn, store_id=1, product_id=1, quantity=10)
            events = run_automation_rules(self.conn)
        executed = [e for e in events if e["status"] == "executed"]
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0]["ordered_qty"], 24)
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])

        # Simulate 5 days and check adaptation series & advisor fallback
        with self.conn:
            simulate_days(self.conn, days=5, seed=11)
            tick = simulate_customer_tick(self.conn, store_id=1, seed=5)
        self.assertIn(tick["outcome"], ("sale", "partial", "stockout"))

        adapt = get_adaptation_state(self.conn)
        self.assertGreater(len(adapt["series"]), 0)
        self.assertGreaterEqual(len(adapt["series"][0]["points"]), 2)

        advice = get_business_advice(self.conn, use_ai=True)
        self.assertEqual(advice["mode"], "local")
        self.assertGreater(len(advice["recommendations"]), 0)

        csv_out = export_operations_csv(self.conn)
        self.assertTrue(csv_out.startswith("\ufeffID;"))
        self.assertTrue(reconcile_ledger(self.conn)["balanced"])


if __name__ == "__main__":
    unittest.main()
