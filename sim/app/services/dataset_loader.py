"""Read-only loader for Hackathon_Master_Data.xlsx (Track 2: T2 Data & T2 Instructions).

Never modifies, overwrites, or deletes the source Excel file.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import openpyxl


def _normalize_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse_excel_date(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (int, float)):
        base = dt.date(1899, 12, 30)
        return (base + dt.timedelta(days=int(value))).strftime("%Y-%m-%d")
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text


class DatasetRepository:
    """In-memory read-only snapshot of T2 Data & T2 Instructions."""

    def __init__(self, xlsx_path: Path):
        self.xlsx_path = Path(xlsx_path)
        self.instructions: dict[str, str] = {}
        self.clients: list[dict[str, Any]] = []
        self.clients_by_id: dict[str, dict[str, Any]] = {}
        self.products: list[str] = []
        self.visit_log_fields: list[dict[str, str]] = []
        self.sheet_names: list[str] = []
        self.loaded_at: str = ""
        self.error: str | None = None
        self.load()

    def load(self) -> None:
        if not self.xlsx_path.exists():
            self.error = f"Dataset file not found: {self.xlsx_path}"
            return

        # Open strictly read-only so the source workbook is never modified.
        wb = openpyxl.load_workbook(self.xlsx_path, read_only=True, data_only=True)
        try:
            self.sheet_names = list(wb.sheetnames)

            if "T2 Instructions" in wb.sheetnames:
                ws_inst = wb["T2 Instructions"]
                rows = list(ws_inst.iter_rows(values_only=True))
                for row in rows[1:]:
                    if row and row[0]:
                        key = _normalize_cell(row[0])
                        val = _normalize_cell(row[1]) if len(row) > 1 else ""
                        if key:
                            self.instructions[key] = val

            if "T2 Data" not in wb.sheetnames:
                self.error = "Sheet 'T2 Data' not found in dataset workbook."
                return

            ws = wb["T2 Data"]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            self._parse_t2_data(rows)
            self.loaded_at = dt.datetime.now().isoformat(timespec="seconds")
            self.error = None
        finally:
            wb.close()

    def _parse_t2_data(self, rows: list[list[Any]]) -> None:
        clients: list[dict[str, Any]] = []
        products: list[str] = []
        visit_fields: list[dict[str, str]] = []

        section: str | None = None
        headers: list[str] = []

        for raw_row in rows:
            first = _normalize_cell(raw_row[0]) if raw_row else ""
            if not any(_normalize_cell(c) for c in raw_row):
                continue

            lower_first = first.lower()
            if lower_first == "client list":
                section = "clients_header"
                headers = []
                continue
            if lower_first == "product list":
                section = "products_header"
                headers = []
                continue
            if lower_first == "visit log fields":
                section = "fields_header"
                headers = []
                continue

            if section == "clients_header":
                headers = [_normalize_cell(c) for c in raw_row]
                # Trim trailing empty headers
                while headers and not headers[-1]:
                    headers.pop()
                section = "clients"
                continue

            if section == "clients":
                if not first:
                    continue
                record: dict[str, Any] = {}
                for i, col in enumerate(headers):
                    val = raw_row[i] if i < len(raw_row) else None
                    if col == "last_visit_date":
                        record[col] = _parse_excel_date(val)
                    else:
                        record[col] = _normalize_cell(val)
                # Derived helper list from semicolon-separated products_of_interest (no invention)
                raw_prods = record.get("products_of_interest", "")
                record["products_list"] = [p.strip() for p in raw_prods.split(";") if p.strip()]
                clients.append(record)
                continue

            if section == "products_header":
                section = "products"
                continue

            if section == "products":
                if first:
                    products.append(first)
                continue

            if section == "fields_header":
                headers = [_normalize_cell(c) for c in raw_row[:3]]
                section = "fields"
                continue

            if section == "fields":
                if first:
                    visit_fields.append({
                        "field": first,
                        "format": _normalize_cell(raw_row[1]) if len(raw_row) > 1 else "",
                        "rule": _normalize_cell(raw_row[2]) if len(raw_row) > 2 else "",
                    })

        self.clients = clients
        self.clients_by_id = {c["client_id"]: c for c in clients if c.get("client_id")}
        self.products = products
        self.visit_log_fields = visit_fields

    def get_merged_clients(self, db_conn=None) -> list[dict[str, Any]]:
        """Return dataset clients merged safely with non-destructive SQLite manual corrections."""
        overrides: dict[str, dict[str, Any]] = {}
        if db_conn is not None:
            cur = db_conn.execute("SELECT * FROM client_overrides")
            for row in cur.fetchall():
                overrides[row["client_id"]] = dict(row)

        merged: list[dict[str, Any]] = []
        for orig in self.clients:
            item = dict(orig)
            item["has_manual_override"] = False
            ov = overrides.get(orig["client_id"])
            if ov:
                editable_cols = (
                    "company", "contact_person", "called_as", "designation",
                    "city", "area", "preferred_language", "client_type",
                    "phone", "email", "products_of_interest", "status", "open_note",
                )
                changed_fields = []
                for col in editable_cols:
                    if ov.get(col) is not None and ov.get(col) != "":
                        if ov[col] != orig.get(col, ""):
                            item[col] = ov[col]
                            changed_fields.append(col)
                if changed_fields:
                    item["has_manual_override"] = True
                    item["override_fields"] = changed_fields
                    item["override_updated_at"] = ov.get("updated_at")
                    raw_prods = item.get("products_of_interest", "")
                    item["products_list"] = [p.strip() for p in raw_prods.split(";") if p.strip()]
            merged.append(item)
        return merged

    def get_merged_client(self, client_id: str, db_conn=None) -> dict[str, Any] | None:
        cid = (client_id or "").strip().upper()
        for c in self.get_merged_clients(db_conn):
            if c.get("client_id", "").upper() == cid:
                return c
        return None

    def get_schema_summary(self) -> dict[str, Any]:
        return {
            "source_file": self.xlsx_path.name,
            "sheet_names": self.sheet_names,
            "active_sheets": ["T2 Instructions", "T2 Data"],
            "instructions": self.instructions,
            "client_count": len(self.clients),
            "client_columns": [
                "client_id", "company", "contact_person", "called_as", "designation",
                "city", "area", "preferred_language", "client_type", "phone", "email",
                "products_of_interest", "last_visit_date", "status", "open_note",
            ],
            "products": self.products,
            "visit_log_fields": self.visit_log_fields,
            "loaded_at": self.loaded_at,
            "error": self.error,
        }
