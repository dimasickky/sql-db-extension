"""sql-db · Editor panel — Row Form tab (insert / edit).

Rendered as a tab inside the existing editor panel. Fetches schema for the
given table, detects primary key, and builds a type-aware Form.

This file is the orchestrator. Input rendering lives in
`_row_form_inputs.py`; submit handling lives in `_row_form_submit.py`.
"""
from __future__ import annotations

import logging

from imperal_sdk import ui

from app import _api_post, build_conn_info
from _row_form_inputs import render_input, append_back_button

log = logging.getLogger("sql-db")


# ─── Tab renderer ─────────────────────────────────────────────────────── #

async def append_row_form(
    children: list, ctx, uid: str, conn_id: str, conn_data: dict,
    table: str, mode: str, pk_col: str, pk_value: str,
) -> None:
    """Render the row_form tab: type-aware Form for insert/edit."""
    if not table:
        children.append(ui.Empty(
            message="No table specified. Open a table from the sidebar first.",
            icon="Table",
        ))
        return

    database = conn_data.get("database", "")
    conn_info = build_conn_info(conn_data)

    # ── Fetch schema to know columns + PK ─────────────────────────────
    try:
        schema_res = await _api_post(ctx, f"/v1/connections/{conn_id}/schema", {
            "user_id": uid, "database": database, "connection": conn_info,
        })
    except Exception as e:
        children.append(ui.Alert(title="Schema error", message="Request failed. Please try again.", type="error"))
        return

    tables = schema_res.get("tables", [])
    target = next((t for t in tables if t.get("name") == table), None)
    if not target:
        children.append(ui.Alert(
            title="Table not found",
            message=f"Table '{table}' not found in database '{database}'.",
            type="error",
        ))
        return

    columns = target.get("columns", [])
    if not columns:
        children.append(ui.Alert(
            title="No columns",
            message=f"Table '{table}' has no columns (or schema fetch incomplete).",
            type="warning",
        ))
        return

    # Detect PK (first PRI column) unless pk_col explicitly provided
    detected_pk = next((c.get("COLUMN_NAME", "")
                        for c in columns if c.get("COLUMN_KEY") == "PRI"), "")
    effective_pk = pk_col or detected_pk

    # pk_col arrives as a panel routing param — never trust it blindly. It
    # gets interpolated below as a raw SQL identifier (query_sql, and the
    # delete_row on_click), so it must be checked against the table's real
    # column names first (already fetched into `columns` above).
    known_column_names = {c.get("COLUMN_NAME", "") for c in columns}
    if effective_pk and effective_pk not in known_column_names:
        children.append(ui.Alert(
            title="Invalid primary key column",
            message=f"'{effective_pk}' is not a column of table '{table}'.",
            type="error",
        ))
        append_back_button(children, conn_id, table)
        return

    if mode == "edit" and not effective_pk:
        children.append(ui.Alert(
            title="No primary key",
            message=(f"Table '{table}' has no single primary key column — edit and delete "
                     "are disabled to avoid affecting multiple rows. Use the SQL Editor."),
            type="warning",
        ))
        append_back_button(children, conn_id, table)
        return

    # ── Fetch current row for edit mode ───────────────────────────────
    current_row: dict = {}

    if mode == "edit" and effective_pk and pk_value:
        try:
            safe_value = pk_value.replace("'", "''")
            query_sql = (f"SELECT * FROM `{table}` "
                         f"WHERE `{effective_pk}` = '{safe_value}' LIMIT 1")
            query_res = await _api_post(ctx, f"/v1/connections/{conn_id}/query", {
                "user_id": uid, "sql": query_sql, "limit": 1,
                "connection": conn_info,
            })
            rows = query_res.get("rows", [])
            if rows:
                current_row = rows[0]
            else:
                children.append(ui.Alert(
                    title="Row not found",
                    message=f"No row with {effective_pk}={pk_value} in {table}.",
                    type="warning",
                ))
                append_back_button(children, conn_id, table)
                return
        except Exception as e:
            children.append(ui.Alert(title="Row fetch failed", message="Request failed. Please try again.", type="error"))
            return

    # ── Build the form ────────────────────────────────────────────────
    title = f"Edit row in {table}" if mode == "edit" else f"Insert new row into {table}"
    subtitle = f"Primary key: {effective_pk} = {pk_value}" if mode == "edit" else f"Database: {database}"

    form_children: list = []
    for col in columns:
        col_name = col.get("COLUMN_NAME", "")
        raw_val = current_row.get(col_name, "") if mode == "edit" else ""
        form_children.extend(render_input(col, "" if raw_val is None else str(raw_val)))

    # Routing params + column defaults. Column values go into defaults
    # because FormContext only registers a child after the user edits it —
    # pre-filled TextArea/Input/Toggle `value=` props don't travel on
    # submit otherwise.
    form_defaults = {
        "note_id": conn_id,
        "table": table,
        "mode": mode,
        "tab": "row_form_submit",
    }
    if mode == "edit":
        form_defaults["pk_col"] = effective_pk
        form_defaults["pk_value"] = pk_value
        for col in columns:
            col_name = col.get("COLUMN_NAME", "")
            extra = col.get("EXTRA", "")
            if "auto_increment" in extra.lower():
                continue
            raw_val = current_row.get(col_name)
            form_defaults[f"col__{col_name}"] = (
                "" if raw_val is None else str(raw_val)
            )

    card_children: list = []
    if mode == "edit":
        card_children.append(ui.Stack([
            ui.Badge(label=f"{effective_pk} = {pk_value}", color="blue"),
            ui.Badge(label=table, color="gray"),
        ], direction="horizontal", gap=2, align="center", wrap=True))
    card_children.append(ui.Form(
        action="__panel__editor",
        submit_label="Save changes" if mode == "edit" else "Insert row",
        defaults=form_defaults,
        children=form_children,
    ))

    children.append(ui.Card(
        title=title,
        subtitle=subtitle,
        content=ui.Stack(card_children, gap=3),
    ))

    # Delete button (edit mode only)
    if mode == "edit":
        children.append(ui.Card(
            title="Danger zone",
            subtitle="Permanent row deletion — cannot be undone",
            content=ui.Stack([
                ui.Alert(
                    title=f"Delete row ({effective_pk} = {pk_value})?",
                    message=f"This permanently deletes the matching record from `{table}`.",
                    type="warning",
                ),
                ui.Button(
                    "Delete this row", icon="Trash2", variant="danger", size="sm",
                    on_click=ui.Call(
                        "delete_row",
                        table=table, pk_col=effective_pk, pk_value=pk_value,
                        connection_id=conn_id,
                    ),
                ),
            ], gap=2),
        ))

    append_back_button(children, conn_id, table)


# ─── Submit handler re-export ─────────────────────────────────────────── #
#
# panels_editor.py imports `process_row_form_submit` from this module.
# Keep the name stable by re-exporting from the split submit module.

from _row_form_submit import process_row_form_submit  # noqa: E402, F401
