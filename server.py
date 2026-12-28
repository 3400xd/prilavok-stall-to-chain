"""Prilavok — zero-dependency HTTP server (Python stdlib + SQLite) serving API & Web UI."""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from backend.adaptation import reset_adaptation
from backend.advisor import get_business_advice
from backend.automation import create_rule, delete_rule, run_automation_rules, update_rule
from backend.db import DEFAULT_DB_PATH, get_connection, init_db
from backend.ledger import (
    DomainError,
    owner_invest,
    owner_withdraw,
    reconcile_ledger,
    record_sale,
    record_supply,
    transfer_stock,
    update_sale_price,
    upgrade_stage,
)
from backend.queries import export_operations_csv, get_full_snapshot, get_inventory, query_operations
from backend.simulation import simulate_customer_tick, simulate_days

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _parse_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None or val == "":
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


class PrilavokHandler(BaseHTTPRequestHandler):
    db_path: Path = DEFAULT_DB_PATH

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise access logging
        sys.stderr.write(f"[http] {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}\n")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise DomainError("Тело запроса должно быть JSON-объектом", "invalid_json")
            return data
        except json.JSONDecodeError as exc:
            raise DomainError(f"Некорректный JSON: {exc.msg}", "invalid_json") from exc

    def _serve_static(self, req_path: str) -> None:
        if req_path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
        candidate = (STATIC_DIR / rel).resolve()
        if not str(candidate).startswith(str(STATIC_DIR.resolve())) or not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Ресурс не найден", "code": "not_found"})
            return

        mime, _ = mimetypes.guess_type(str(candidate))
        if candidate.suffix == ".js":
            mime = "application/javascript"
        elif candidate.suffix == ".css":
            mime = "text/css"
        elif candidate.suffix == ".html":
            mime = "text/html"
        elif candidate.suffix == ".svg":
            mime = "image/svg+xml"
        content_type = f"{mime or 'application/octet-stream'}; charset=utf-8"

        data = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        conn = get_connection(self.db_path)
        try:
            if path == "/api/state":
                store_id = _parse_int(qs.get("store_id", [None])[0])
                self._send_json(HTTPStatus.OK, get_full_snapshot(conn, store_id=store_id))
                return

            if path == "/api/inventory":
                items = get_inventory(
                    conn,
                    store_id=_parse_int(qs.get("store_id", [None])[0]),
                    search=qs.get("search", [""])[0],
                    category=qs.get("category", ["all"])[0],
                    stock_filter=qs.get("stock_filter", ["all"])[0],
                    sort_by=qs.get("sort_by", ["id"])[0],
                )
                self._send_json(HTTPStatus.OK, {"items": items})
                return

            if path == "/api/operations":
                data = query_operations(
                    conn,
                    store_id=_parse_int(qs.get("store_id", [None])[0]),
                    product_id=_parse_int(qs.get("product_id", [None])[0]),
                    op_type=qs.get("op_type", ["all"])[0],
                    source=qs.get("source", ["all"])[0],
                    search=qs.get("search", [""])[0],
                    day_from=_parse_int(qs.get("day_from", [None])[0]),
                    day_to=_parse_int(qs.get("day_to", [None])[0]),
                    page=_parse_int(qs.get("page", [1])[0], 1) or 1,
                    page_size=_parse_int(qs.get("page_size", [30])[0], 30) or 30,
                )
                self._send_json(HTTPStatus.OK, data)
                return

            if path == "/api/operations/export.csv":
                csv_text = export_operations_csv(
                    conn,
                    store_id=_parse_int(qs.get("store_id", [None])[0]),
                    op_type=qs.get("op_type", ["all"])[0],
                    source=qs.get("source", ["all"])[0],
                    search=qs.get("search", [""])[0],
                    day_from=_parse_int(qs.get("day_from", [None])[0]),
                    day_to=_parse_int(qs.get("day_to", [None])[0]),
                )
                body = csv_text.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="prilavok_operations.csv"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/reconcile":
                self._send_json(HTTPStatus.OK, reconcile_ledger(conn))
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Маршрут API не найден", "code": "not_found"})
        except DomainError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": exc.message, "code": exc.code, "details": exc.details},
            )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"Внутренняя ошибка сервера: {exc}", "code": "server_error"},
            )
        finally:
            conn.close()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        conn = get_connection(self.db_path)
        try:
            body = self._read_json_body()

            if path == "/api/supply":
                with conn:
                    result = record_supply(
                        conn,
                        store_id=int(body["store_id"]),
                        product_id=int(body["product_id"]),
                        quantity=int(body["quantity"]),
                        source="manual",
                        note=str(body.get("note", "")),
                    )
                self._send_json(
                    HTTPStatus.OK,
                    {"result": result, "snapshot": get_full_snapshot(conn)},
                )
                return

            if path == "/api/sale":
                with conn:
                    result = record_sale(
                        conn,
                        store_id=int(body["store_id"]),
                        product_id=int(body["product_id"]),
                        quantity=int(body["quantity"]),
                        source="manual",
                        note=str(body.get("note", "")),
                    )
                    auto_events = run_automation_rules(
                        conn,
                        only_store_id=int(body["store_id"]),
                        only_product_id=int(body["product_id"]),
                    )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "result": result,
                        "automation_events": auto_events,
                        "snapshot": get_full_snapshot(conn),
                    },
                )
                return

            if path == "/api/price":
                with conn:
                    result = update_sale_price(
                        conn,
                        store_id=int(body["store_id"]),
                        product_id=int(body["product_id"]),
                        new_price=int(body["sale_price"]),
                    )
                self._send_json(HTTPStatus.OK, {"result": result, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/owner/withdraw":
                with conn:
                    result = owner_withdraw(conn, amount=int(body["amount"]), note=str(body.get("note", "")))
                self._send_json(HTTPStatus.OK, {"result": result, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/owner/invest":
                with conn:
                    result = owner_invest(conn, amount=int(body["amount"]), note=str(body.get("note", "")))
                self._send_json(HTTPStatus.OK, {"result": result, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/transfer":
                with conn:
                    result = transfer_stock(
                        conn,
                        from_store_id=int(body["from_store_id"]),
                        to_store_id=int(body["to_store_id"]),
                        product_id=int(body["product_id"]),
                        quantity=int(body["quantity"]),
                    )
                self._send_json(HTTPStatus.OK, {"result": result, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/simulate":
                days = int(body.get("days", 1))
                seed = _parse_int(body.get("seed"))
                with conn:
                    report = simulate_days(conn, days=days, seed=seed)
                self._send_json(HTTPStatus.OK, {"report": report, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/tick":
                store_id = _parse_int(body.get("store_id"))
                seed = _parse_int(body.get("seed"))
                with conn:
                    event = simulate_customer_tick(conn, store_id=store_id, seed=seed)
                self._send_json(HTTPStatus.OK, {"event": event, "snapshot": get_full_snapshot(conn, store_id=store_id)})
                return

            if path == "/api/advisor":
                use_ai = bool(body.get("use_ai", False))
                advice = get_business_advice(conn, use_ai=use_ai)
                self._send_json(HTTPStatus.OK, {"advice": advice})
                return

            if path == "/api/upgrade":
                with conn:
                    result = upgrade_stage(conn)
                self._send_json(HTTPStatus.OK, {"result": result, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/automation/rules":
                with conn:
                    rule = create_rule(
                        conn,
                        name=str(body.get("name", "")),
                        store_id=_parse_int(body.get("store_id")),
                        product_id=_parse_int(body.get("product_id")),
                        threshold=int(body["threshold"]),
                        order_qty=int(body["order_qty"]),
                        enabled=bool(body.get("enabled", True)),
                        rule_type=str(body.get("rule_type", "low_stock")),
                    )
                self._send_json(HTTPStatus.CREATED, {"rule": rule, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/automation/run":
                with conn:
                    events = run_automation_rules(conn)
                self._send_json(HTTPStatus.OK, {"events": events, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/adaptation/reset":
                with conn:
                    result = reset_adaptation(conn)
                self._send_json(HTTPStatus.OK, {"result": result, "snapshot": get_full_snapshot(conn)})
                return

            if path == "/api/game/reset":
                conn.close()
                init_db(self.db_path, force_reset=True)
                conn = get_connection(self.db_path)
                self._send_json(HTTPStatus.OK, {"reset": True, "snapshot": get_full_snapshot(conn)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Маршрут API не найден", "code": "not_found"})
        except KeyError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Отсутствует обязательное поле: {exc.args[0]}", "code": "missing_field"},
            )
        except ValueError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Некорректный формат числового значения: {exc}", "code": "invalid_value"},
            )
        except DomainError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": exc.message, "code": exc.code, "details": exc.details},
            )
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": f"Внутренняя ошибка сервера: {exc}", "code": "server_error"},
            )
        finally:
            conn.close()

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        conn = get_connection(self.db_path)
        try:
            if path.startswith("/api/automation/rules/"):
                rule_id = int(path.rsplit("/", 1)[-1])
                body = self._read_json_body()
                with conn:
                    rule = update_rule(
                        conn,
                        rule_id=rule_id,
                        name=body.get("name"),
                        threshold=_parse_int(body.get("threshold")) if "threshold" in body else None,
                        order_qty=_parse_int(body.get("order_qty")) if "order_qty" in body else None,
                        enabled=bool(body["enabled"]) if "enabled" in body else None,
                    )
                self._send_json(HTTPStatus.OK, {"rule": rule, "snapshot": get_full_snapshot(conn)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Маршрут API не найден", "code": "not_found"})
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Некорректный ID правила", "code": "invalid_id"})
        except DomainError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": exc.message, "code": exc.code})
        finally:
            conn.close()

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        conn = get_connection(self.db_path)
        try:
            if path.startswith("/api/automation/rules/"):
                rule_id = int(path.rsplit("/", 1)[-1])
                with conn:
                    delete_rule(conn, rule_id)
                self._send_json(HTTPStatus.OK, {"deleted": rule_id, "snapshot": get_full_snapshot(conn)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Маршрут API не найден", "code": "not_found"})
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Некорректный ID правила", "code": "invalid_id"})
        except DomainError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": exc.message, "code": exc.code})
        finally:
            conn.close()


def create_server(host: str = "127.0.0.1", port: int = 8000, db_path: Optional[Path] = None) -> ThreadingHTTPServer:
    target_db = db_path or DEFAULT_DB_PATH
    init_db(target_db, force_reset=False)

    class BoundHandler(PrilavokHandler):
        pass

    BoundHandler.db_path = target_db
    return ThreadingHTTPServer((host, port), BoundHandler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Прилавок — сервер игры «От ларька до торговой сети»")
    parser.add_argument("--host", default="127.0.0.1", help="Адрес прослушивания (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Порт HTTP-сервера (по умолчанию 8000)")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Путь к файлу SQLite БД")
    args = parser.parse_args()

    server = create_server(args.host, args.port, Path(args.db))
    print(f"Прилавок запущен: http://{args.host}:{args.port}")
    print(f"База данных: {args.db}")
    print("Нажмите Ctrl+C для остановки.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
