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


def test_render_select_result_builds_valid_csv_link_and_table():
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
    links = [n for n in nodes if str(n.get("type", "")).lower() == "link"]
    assert len(links) == 1
    link_props = links[0].get("props") or links[0]
    assert "Export CSV (2 rows)" in link_props["label"]
    assert link_props["href"].startswith("data:text/csv;charset=utf-8,")
    csv_body = unquote(link_props["href"].split(",", 1)[1])
    assert "id,name" in csv_body
    assert "Alice" in csv_body
    tables = [n for n in nodes if str(n.get("type", "")).lower() in ("datatable", "data_table", "table")]
    assert len(tables) >= 1
