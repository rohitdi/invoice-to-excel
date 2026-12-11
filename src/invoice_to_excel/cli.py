"""CLI entry point for invoice-to-excel."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .exporter import write_excel
from .extractor import process_folder


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="invoice-to-excel",
        description="Extract PDF invoices from a folder into a single Excel workbook.",
    )
    parser.add_argument("input_dir", help="Folder containing PDF invoices.")
    parser.add_argument("--output", "-o", default="invoices.xlsx", help="Output .xlsx path (default: invoices.xlsx).")
    parser.add_argument("--report", "-r", help="Optional JSON path to save extraction failure details.")
    parser.add_argument("--currency", action="store_true", help="Display monetary amounts in Excel with the rupee symbol and two decimal places.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    input_dir = Path(args.input_dir)

    if not input_dir.is_dir():
        print(f"Error: Input directory not found: {input_dir}", file=sys.stderr)
        return 2

    invoices, errors = process_folder(input_dir)
    out_path = Path(args.output)
    write_excel(invoices, errors, out_path, currency=args.currency)

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "extracted_count": len(invoices),
            "error_count": len(errors),
            "errors": [asdict(e) for e in errors],
        }
        report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(f"Extracted {len(invoices)} invoice(s), {len(errors)} failed -> {out_path}")
    for err in errors:
        print(f"  [FAILED] {err.file_name}: {err.reason}", file=sys.stderr)

    if errors and not invoices:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
