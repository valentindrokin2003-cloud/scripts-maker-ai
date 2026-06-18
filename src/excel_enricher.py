"""Enrich a downloaded Excel brief with reliable CRM data.

The existing ``brief_extractor`` already parses name and INN from the Excel
through DeepSeek, but those fields aren't always present in the file and the
LLM can hallucinate digits. CRM gives us ground truth (the card has a
structured INN field; the organisation name is the canonical legal form).

This module opens the downloaded ТЗ, makes sure two rows exist:
    "Наименование заказчика" | <organisation name>
    "ИНН заказчика"          | <INN>
and writes a copy. The original file in CRM is never touched.

Label conventions match what ``src/brief_source.py`` recognises, so the
existing pipeline picks them up without changes.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from openpyxl import load_workbook

logger = logging.getLogger(__name__)

NAME_LABELS = ("Наименование заказчика", "Заказчик", "Клиент", "Название компании заказчика")
INN_LABELS = ("ИНН заказчика", "ИНН клиента", "ИНН")

_INN_DIGITS_RE = re.compile(r"\d{10,12}")


def _normalize_label(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold()).strip(" :")


def _row_matches_label(cell_value, labels: tuple[str, ...]) -> bool:
    if cell_value is None:
        return False
    normalized = _normalize_label(str(cell_value))
    return any(normalized == _normalize_label(label) for label in labels)


def _extract_existing_inn(value) -> str | None:
    if value is None:
        return None
    match = _INN_DIGITS_RE.search(str(value))
    return match.group(0) if match else None


def enrich_brief_copy(
    src_path: Path | str,
    dest_path: Path | str,
    *,
    client_name: str,
    client_inn: str | None,
) -> Path:
    """Write a copy of ``src_path`` with reliable name + INN rows.

    The enrichment is idempotent: re-running it on an already-enriched file
    updates the values in place rather than inserting duplicates.

    Args:
        src_path: Path to the original Excel downloaded from CRM.
        dest_path: Where to write the enriched copy. Parent dirs are created.
        client_name: Organisation name from CRM (used as ``name`` field).
        client_inn: INN from CRM, optional. If ``None``, the row is left
            untouched if it already exists, or skipped otherwise.

    Returns:
        The destination path.
    """
    src = Path(src_path)
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    wb = load_workbook(src, data_only=False)
    ws = wb.active or wb[wb.sheetnames[0]]

    name_row_idx = _find_label_row(ws, NAME_LABELS)
    inn_row_idx = _find_label_row(ws, INN_LABELS)

    inserts = []
    if name_row_idx is None:
        inserts.append("name")
    if inn_row_idx is None:
        inserts.append("inn")

    if inserts:
        ws.insert_rows(1, amount=len(inserts))
        # Rows 1..len(inserts) are now empty. Assign them in declared order.
        for offset, key in enumerate(inserts, start=1):
            if key == "name":
                name_row_idx = offset
            elif key == "inn":
                inn_row_idx = offset

    if name_row_idx is not None:
        ws.cell(row=name_row_idx, column=1, value=NAME_LABELS[0])
        ws.cell(row=name_row_idx, column=2, value=client_name)
        logger.info("Enriched row %d: %s | %s", name_row_idx, NAME_LABELS[0], client_name)

    if client_inn and inn_row_idx is not None:
        ws.cell(row=inn_row_idx, column=1, value=INN_LABELS[0])
        ws.cell(row=inn_row_idx, column=2, value=str(client_inn))
        logger.info("Enriched row %d: %s | %s", inn_row_idx, INN_LABELS[0], client_inn)
    elif inn_row_idx is None:
        logger.warning("No INN from CRM and no existing INN row — pipeline will rely on LLM.")

    wb.save(dest)
    return dest


def _find_label_row(ws, labels: tuple[str, ...]) -> int | None:
    """Return the 1-based index of the first row whose first cell matches any
    of ``labels``, or ``None`` if no such row exists."""
    max_row = min(ws.max_row or 1, 1000)
    for row_idx in range(1, max_row + 1):
        first_cell = ws.cell(row=row_idx, column=1).value
        if _row_matches_label(first_cell, labels):
            return row_idx
    return None


__all__ = ["enrich_brief_copy", "NAME_LABELS", "INN_LABELS"]
