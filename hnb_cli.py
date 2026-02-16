#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

API_URL = "https://api.hnb.hr/tecajn-eur/v3"
DATE_FMT = "%Y-%m-%d"


@dataclass
class CliArgs:
    date_from: str
    date_to: str
    currency: str
    export_format: str
    output: str | None
    base_amount: float | None


def parse_args() -> CliArgs:
    parser = argparse.ArgumentParser(
        description="Fetch Croatian National Bank exchange rates for a date range and currency."
    )
    parser.add_argument("--date-from", required=True, help="Start date in YYYY-MM-DD format.")
    parser.add_argument("--date-to", required=True, help="End date in YYYY-MM-DD format.")
    parser.add_argument("--currency", required=True, help="Currency code, e.g. USD, CHF, GBP.")
    parser.add_argument(
        "--format",
        required=True,
        dest="export_format",
        choices=["csv", "excel", "terminal"],
        help="Output mode: csv, excel, or terminal.",
    )
    parser.add_argument(
        "--output",
        help=(
            "Output file path for csv/excel export. "
            "If omitted, a default file name is generated."
        ),
    )
    parser.add_argument(
        "--base-amount",
        "--base-eur",
        dest="base_amount",
        type=float,
        help=(
            "Optional base amount in the selected currency to convert into EUR "
            "for each day using middle_rate."
        ),
    )

    parsed = parser.parse_args()
    return CliArgs(
        date_from=parsed.date_from,
        date_to=parsed.date_to,
        currency=parsed.currency.upper(),
        export_format=parsed.export_format,
        output=parsed.output,
        base_amount=parsed.base_amount,
    )


def validate_dates(date_from: str, date_to: str) -> None:
    try:
        start = datetime.strptime(date_from, DATE_FMT).date()
        end = datetime.strptime(date_to, DATE_FMT).date()
    except ValueError as err:
        raise SystemExit(f"Invalid date format: {err}. Expected YYYY-MM-DD.") from err

    if start > end:
        raise SystemExit("--date-from must be before or equal to --date-to.")


def validate_base_amount(base_amount: float | None) -> None:
    if base_amount is None:
        return
    if base_amount < 0:
        raise SystemExit("--base-amount must be greater than or equal to 0.")


def fetch_rates(date_from: str, date_to: str) -> list[dict[str, Any]]:
    params = {
        "datum-primjene-od": date_from,
        "datum-primjene-do": date_to,
    }
    url = f"{API_URL}?{urlencode(params)}"
    try:
        with urlopen(url, timeout=30) as response:
            body = response.read().decode("utf-8")
    except HTTPError as err:
        raise SystemExit(f"Request failed with HTTP {err.code}: {err.reason}") from err
    except URLError:
        # Fallback path for environments where Python outbound network is restricted
        # but CLI-level curl is available.
        try:
            result = subprocess.run(
                ["curl", "-sS", url],
                capture_output=True,
                text=True,
                check=True,
            )
            body = result.stdout
        except subprocess.CalledProcessError as err:
            stderr = (err.stderr or "").strip()
            raise SystemExit(f"Request failed via curl: {stderr}") from err

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as err:
        raise SystemExit("API response is not valid JSON.") from err

    if not isinstance(payload, list):
        raise SystemExit("Unexpected API response shape; expected a JSON list.")

    return payload


def filter_currency(rows: list[dict[str, Any]], currency: str) -> list[dict[str, Any]]:
    filtered = [row for row in rows if str(row.get("valuta", "")).upper() == currency]
    return sorted(filtered, key=lambda row: str(row.get("datum_primjene", "")))


def to_decimal(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    return value.replace(",", ".")


def normalize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output_rows: list[dict[str, Any]] = []
    for row in rows:
        output_rows.append(
            {
                "date": row.get("datum_primjene", ""),
                "currency": row.get("valuta", ""),
                "country": row.get("drzava", ""),
                "country_iso": row.get("drzava_iso", ""),
                "list_number": row.get("broj_tecajnice", ""),
                "buy_rate": to_decimal(row.get("kupovni_tecaj", "")),
                "middle_rate": to_decimal(row.get("srednji_tecaj", "")),
                "sell_rate": to_decimal(row.get("prodajni_tecaj", "")),
            }
        )
    return output_rows


def apply_eur_conversion(
    rows: list[dict[str, Any]], base_amount: float
) -> tuple[list[dict[str, Any]], Decimal]:
    total_converted_eur = Decimal("0")
    base_amount_dec = Decimal(str(base_amount))

    for row in rows:
        try:
            middle_rate = Decimal(str(row["middle_rate"]))
        except (InvalidOperation, KeyError) as err:
            raise SystemExit("Could not parse middle_rate for EUR conversion.") from err

        if middle_rate <= 0:
            raise SystemExit("middle_rate must be greater than 0 for EUR conversion.")

        converted_eur = (base_amount_dec / middle_rate).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
        row["base_amount_currency"] = f"{base_amount_dec:.2f}"
        row["converted_eur"] = f"{converted_eur:.6f}"
        total_converted_eur += converted_eur

    total_converted_eur = total_converted_eur.quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )
    return rows, total_converted_eur


def append_summary_row(rows: list[dict[str, Any]], total_converted_eur: Decimal) -> list[dict[str, Any]]:
    if not rows:
        return rows

    headers = list(rows[0].keys())
    summary = {header: "" for header in headers}
    if "date" in summary:
        summary["date"] = "TOTAL"
    if "converted_eur" in summary:
        summary["converted_eur"] = f"{total_converted_eur:.6f}"

    return rows + [summary]


def default_output_path(export_format: str, currency: str, date_from: str, date_to: str) -> Path:
    ext = "csv" if export_format == "csv" else "xlsx"
    name = f"hnb_rates_{currency}_{date_from}_{date_to}.{ext}"
    return Path(name)


def export_csv(rows: list[dict[str, Any]], output_path: Path) -> None:
    fieldnames = list(rows[0].keys())
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def export_excel(rows: list[dict[str, Any]], output_path: Path) -> None:
    headers = list(rows[0].keys())
    matrix = [headers] + [[row[col] for col in headers] for row in rows]

    def build_sheet_xml(data: list[list[Any]]) -> str:
        row_xml: list[str] = []
        for row_idx, row in enumerate(data, start=1):
            cells: list[str] = []
            for col_idx, value in enumerate(row, start=1):
                ref = f"{column_letter(col_idx)}{row_idx}"
                cell_value = escape(str(value))
                cells.append(
                    f'<c r="{ref}" t="inlineStr"><is><t>{cell_value}</t></is></c>'
                )
            row_xml.append(f'<row r="{row_idx}">{"".join(cells)}</row>')

        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheetData>{"".join(row_xml)}</sheetData>'
            "</worksheet>"
        )

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="exchange_rates" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/>'
            "</Relationships>",
        )
        zf.writestr("xl/worksheets/sheet1.xml", build_sheet_xml(matrix))
        zf.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
            '<borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
            "</styleSheet>",
        )


def column_letter(column_number: int) -> str:
    letters: list[str] = []
    while column_number > 0:
        column_number, remainder = divmod(column_number - 1, 26)
        letters.append(chr(65 + remainder))
    return "".join(reversed(letters))


def print_terminal(rows: list[dict[str, Any]]) -> None:
    headers = list(rows[0].keys())
    matrix = [headers] + [[str(row[h]) for h in headers] for row in rows]

    widths = [max(len(r[i]) for r in matrix) for i in range(len(headers))]

    def format_row(values: list[str]) -> str:
        return " | ".join(v.ljust(widths[i]) for i, v in enumerate(values))

    print(format_row(headers))
    print("-+-".join("-" * w for w in widths))
    for row in rows:
        print(format_row([str(row[h]) for h in headers]))


def main() -> None:
    args = parse_args()
    validate_dates(args.date_from, args.date_to)
    validate_base_amount(args.base_amount)

    raw_rows = fetch_rates(args.date_from, args.date_to)
    filtered_rows = filter_currency(raw_rows, args.currency)

    if not filtered_rows:
        print(
            f"No exchange-rate rows found for currency {args.currency} "
            f"between {args.date_from} and {args.date_to}."
        )
        return

    rows = normalize_rows(filtered_rows)
    total_converted_eur: Decimal | None = None

    if args.base_amount is not None:
        rows, total_converted_eur = apply_eur_conversion(rows, args.base_amount)

    if args.export_format == "terminal":
        print_terminal(rows)
        if total_converted_eur is not None:
            print()
            print(f"Total converted EUR: {total_converted_eur:.6f}")
        return

    output_path = Path(args.output) if args.output else default_output_path(
        args.export_format, args.currency, args.date_from, args.date_to
    )

    rows_to_export = rows
    if total_converted_eur is not None:
        rows_to_export = append_summary_row(rows, total_converted_eur)

    if args.export_format == "csv":
        export_csv(rows_to_export, output_path)
    elif args.export_format == "excel":
        export_excel(rows_to_export, output_path)
    else:
        raise SystemExit(f"Unsupported format: {args.export_format}")

    print(f"Export complete: {output_path.resolve()}")
    if total_converted_eur is not None:
        print(f"Total converted EUR: {total_converted_eur:.6f}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
