"""Unit tests for sql-db SQL parser, formatter, and result renderers."""
from __future__ import annotations

import base64
import os
from urllib.parse import unquote

os.environ.setdefault("DB_SERVICE_URL", "http://localhost:8099")

from imperal_sdk import ui
from sql_parser import classify_sql, format_sql, split_statements
from _editor_result_renderers import (
    detect_single_table,
    strip_trailing_limit,
    render_select_result,
)


def test_format_sql_keywords_and_clauses():
    raw = "select id, name from users where active = 1 order by id desc limit 10"
    formatted = format_sql(raw)
    assert formatted.startswith("SELECT id, name")
    assert "\n  FROM users" in formatted
    assert "\n  WHERE active = 1" in formatted
    assert "\n  ORDER BY id DESC" in formatted
    assert "\n  LIMIT 10;" in formatted


def test_format_sql_preserves_string_literals():
    raw = "select 'from where select' as txt from notes where title = 'order by'"
    formatted = format_sql(raw)
    assert "'from where select'" in formatted
    assert "'order by'" in formatted


def test_split_statements_ignores_semicolon_in_strings_and_comments():
    script = (
        "INSERT INTO t VALUES ('a;b');\n"
        "-- comment ; here\n"
        "/* block ; comment */\n"
        "UPDATE t SET x = 1 WHERE id = 2;"
    )
    stmts = split_statements(script)
    assert len(stmts) == 2
    assert stmts[0].startswith("INSERT")
    assert "UPDATE t SET x = 1" in stmts[1]


def test_classify_sql_modes():
    assert classify_sql("SELECT * FROM users") == ("SELECT", True, False)
    assert classify_sql("EXPLAIN SELECT 1") == ("EXPLAIN", False, True)
    assert classify_sql("DELETE FROM users WHERE id = 1") == ("DELETE", False, False)
    assert classify_sql("DROP TABLE temp_data") == ("DROP", False, False)


def test_detect_single_table_and_strip_limit():
    assert detect_single_table("SELECT * FROM `orders` WHERE total > 10 LIMIT 50") == "orders"
    assert detect_single_table("SELECT * FROM a JOIN b ON a.id = b.id") == ""
    assert strip_trailing_limit("SELECT * FROM orders LIMIT 50 OFFSET 100") == "SELECT * FROM orders"


def _collect_nodes(items: list) -> list[dict]:
    out: list[dict] = []
    for item in items:
        if isinstance(item, dict):
            d = item
        elif hasattr(item, "to_dict"):
            d = item.to_dict()
        elif hasattr(item, "type") and hasattr(item, "props"):
            d = {"type": item.type, "props": item.props}
        else:
            d = vars(item)
        out.append(d)
        props = d.get("props") if isinstance(d.get("props"), dict) else {}
        sub = props.get("children") or d.get("children") or props.get("items") or d.get("items") or []
        if isinstance(sub, list):
            out.extend(_collect_nodes(sub))
    return out


def test_render_select_result_builds_valid_csv_preview_and_table():
    children: list = []
    render_select_result(
        children,
        conn_id="conn-1",
        table="users",
        pk_col="id",
        columns=["id", "name"],
        raw_rows=[{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}],
    )
    assert len(children) >= 2
    nodes = _collect_nodes(children)
    # SDK v6.20.0 forbids data: URIs in ui.Link / ui.Open
    for n in nodes:
        props = n.get("props") or n
        if str(n.get("type", "")).lower() == "link":
            assert not str(props.get("href", "")).startswith("data:")
    sections = [n for n in nodes if str(n.get("type", "")).lower() == "section"]
    assert any("Export CSV (2 rows)" in str((s.get("props") or s).get("title", "")) for s in sections)
    codes = [n for n in nodes if str(n.get("type", "")).lower() == "code"]
    assert len(codes) >= 1
    csv_body = str((codes[0].get("props") or codes[0]).get("content", ""))
    assert "id,name" in csv_body
    assert "Alice" in csv_body
    tables = [n for n in nodes if str(n.get("type", "")).lower() in ("datatable", "data_table", "table")]
    assert len(tables) >= 1


def test_needs_human_error_helpers():
    import app as sql_app

    r1 = sql_app.no_active_connection_error()
    assert r1.status == "error"
    assert r1.error_code == "DB_NO_ACTIVE_CONNECTION"
    d1 = r1.to_dict()
    assert d1.get("needs_human", {}).get("kind") == "means"
    assert "connection" in d1["needs_human"]["what"].lower()

    r2 = sql_app.connection_failed_error("Access denied for user")
    assert r2.status == "error"
    assert r2.error_code == "DB_CONNECTION_FAILED"
    d2 = r2.to_dict()
    assert d2.get("needs_human", {}).get("kind") == "means"
    assert "Access denied" in (r2.error or "")


def test_redesigned_panels_render_smoke():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import app as sql_app
    import panels
    import panels_editor

    conn_doc = SimpleNamespace(
        id="conn-1",
        data={
            "name": "Prod DB",
            "host": "db.example.com",
            "port": 3306,
            "db_user": "admin",
            "password_encrypted": "enc",
            "database": "app_prod",
            "server_version": "8.0.36",
            "is_active": True,
        },
    )

    async def _run():
        # Empty sidebar
        ctx_empty = SimpleNamespace(
            user=SimpleNamespace(imperal_id="u1"),
            store=SimpleNamespace(query=AsyncMock(return_value=SimpleNamespace(data=[]))),
        )
        n_empty = await panels.sql_sidebar(ctx_empty)
        assert n_empty.to_dict() is not None

        # New connection form view
        n_new = await panels.sql_sidebar(ctx_empty, view="new_connection")
        assert n_new.to_dict() is not None

        # Connected sidebar with warm cache
        cat = sql_app.CatalogCache(conn_id="conn-1", databases=[sql_app.CatalogDb(name="app_prod", table_count=1)])
        page = sql_app.TablesPageCache(
            conn_id="conn-1",
            database="app_prod",
            items=[sql_app.TablesPageItem(name="users", engine="InnoDB", rows_estimate=42)],
            total_count=1,
        )

        async def _cache_get(key, cls):
            return cat if cls is sql_app.CatalogCache else page

        ctx_conn = SimpleNamespace(
            user=SimpleNamespace(imperal_id="u1"),
            store=SimpleNamespace(
                query=AsyncMock(return_value=SimpleNamespace(data=[conn_doc])),
                get=AsyncMock(return_value=conn_doc),
            ),
            cache=SimpleNamespace(get=AsyncMock(side_effect=_cache_get)),
            http=SimpleNamespace(
                get=AsyncMock(return_value=SimpleNamespace(ok=True, status_code=200, body={"history": [], "saved_queries": []})),
            ),
            secrets=SimpleNamespace(get=AsyncMock(return_value="k")),
        )
        n_conn = await panels.sql_sidebar(ctx_conn)
        assert n_conn.to_dict() is not None

        # Editor tabs
        n_ed = await panels_editor.sql_editor(ctx_conn, note_id="conn-1", tab="editor", sql="SELECT * FROM users")
        assert n_ed.to_dict() is not None
        n_hist = await panels_editor.sql_editor(ctx_conn, note_id="conn-1", tab="history")
        assert n_hist.to_dict() is not None
        n_saved = await panels_editor.sql_editor(ctx_conn, note_id="conn-1", tab="saved")
        assert n_saved.to_dict() is not None

    asyncio.run(_run())

