"""Secure CSV report export with UTF-8 BOM, RFC-4180 dialect, and formula-injection neutralization."""

from __future__ import annotations

import csv
import io
import re
from typing import Iterable, Sequence

MAX_EXPORT_ROWS = 10_000
_FORMULA_TRIGGERS = (
    "=",
    "+",
    "-",
    "@",
    "\t",
    "\r",
    "\n",
    "\uff1d",  # full-width '='
    "\uff0b",  # full-width '+'
    "\uff0d",  # full-width '-'
    "\uff20",  # full-width '@'
)


class ReportExportLimitError(ValueError):
    """Raised when an export exceeds MAX_EXPORT_ROWS (never silently truncates)."""

    def __init__(self, row_count: int, max_rows: int = MAX_EXPORT_ROWS) -> None:
        self.row_count = row_count
        self.max_rows = max_rows
        super().__init__(
            f"Export contains {row_count} rows, which exceeds the {max_rows}-row limit. Narrow your date range or filters."
        )


def paise_to_decimal_str(paise: int) -> str:
    """Exact integer-paise to decimal rupee string (preserves negative sign cleanly)."""
    neg = paise < 0
    abs_p = abs(int(paise))
    rupees, rem = divmod(abs_p, 100)
    prefix = "-" if neg and abs_p > 0 else ""
    return f"{prefix}{rupees}.{rem:02d}"


def sanitize_csv_text(value: object) -> str:
    """Neutralize spreadsheet formula injection in untrusted text cells while preserving Unicode."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip()
    if text[0] in _FORMULA_TRIGGERS or (stripped and stripped[0] in _FORMULA_TRIGGERS):
        return "'" + text
    return text


def safe_export_filename(report_type: str, shop_id: int, start_date: str, end_date: str) -> str:
    clean_type = re.sub(r"[^a-z0-9_]+", "_", report_type.lower()).strip("_") or "report"
    clean_s = re.sub(r"[^0-9-]+", "", start_date)
    clean_e = re.sub(r"[^0-9-]+", "", end_date)
    return f"voicekhata_{clean_type}_shop{int(shop_id)}_{clean_s}_to_{clean_e}.csv"


def build_csv_bytes(
    headers: Sequence[str],
    rows: Iterable[Sequence[object]],
    *,
    numeric_columns: frozenset[int] = frozenset(),
    max_rows: int = MAX_EXPORT_ROWS,
) -> bytes:
    """Build UTF-8 BOM CSV bytes, rejecting oversized exports and neutralizing text formulas."""
    buf = io.StringIO()
    writer = csv.writer(buf, dialect="excel", lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([sanitize_csv_text(h) for h in headers])
    count = 0
    for row in rows:
        count += 1
        if count > max_rows:
            raise ReportExportLimitError(count, max_rows=max_rows)
        out_row: list[str] = []
        for idx, cell in enumerate(row):
            if idx in numeric_columns:
                out_row.append("" if cell is None else str(cell))
            else:
                out_row.append(sanitize_csv_text(cell))
        writer.writerow(out_row)
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
