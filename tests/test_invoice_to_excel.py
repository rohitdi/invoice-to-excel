"""Tests for invoice-to-excel."""

import json
from pathlib import Path
from openpyxl import load_workbook
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from invoice_to_excel.cli import main
from invoice_to_excel.extractor import parse_invoice_text, process_folder


def _make_pdf(path: Path, lines: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica", 11)
    y = 780
    for line in lines:
        c.drawString(50, y, line)
        y -= 18
    c.save()


def test_parse_invoice_text_extracts_all_fields():
    sample = """
    Vendor: Deccan Tech Solutions
    GSTIN: 29ABCDE1234F1Z5
    Invoice No: DTS-2026-42
    Invoice Date: 12/11/2026
    Description | Qty | Unit Price | Amount
    Cloud Hosting | 2 | 1500.00 | 3000.00
    Domain Renewal | 1 | 900.00 | 900.00
    CGST (9%): 351.00
    SGST (9%): 351.00
    Grand Total: INR 4,602.00
    """
    inv = parse_invoice_text(sample, "dts.pdf")
    assert inv.invoice_number == "DTS-2026-42"
    assert inv.date == "12/11/2026"
    assert inv.vendor == "Deccan Tech Solutions"
    assert inv.gstin == "29ABCDE1234F1Z5"
    assert len(inv.line_items) == 2
    assert inv.line_items[0].description == "Cloud Hosting"
    assert inv.line_items[0].amount == 3000.0
    assert inv.tax == 702.0
    assert inv.total == 4602.0


def test_process_folder_with_valid_and_corrupt_pdfs(tmp_path: Path):
    _make_pdf(
        tmp_path / "good.pdf",
        [
            "Vendor: Sahyadri Traders",
            "GSTIN: 29PQRSX9999L1Z9",
            "Invoice No: ST-101",
            "Invoice Date: 2026-10-05",
            "LED Monitor | 1 | 10000.00 | 10000.00",
            "Total GST: 1800.00",
            "Grand Total: 11800.00",
        ],
    )
    # Missing total
    _make_pdf(tmp_path / "incomplete.pdf", ["Vendor: Broken Corp", "Invoice No: BR-1"])
    # Corrupt non-PDF bytes
    (tmp_path / "corrupt.pdf").write_bytes(b"not a real pdf file")

    invoices, errors = process_folder(tmp_path)
    assert len(invoices) == 1
    assert invoices[0].invoice_number == "ST-101"
    assert len(errors) == 2
    assert {e.file_name for e in errors} == {"incomplete.pdf", "corrupt.pdf"}


def test_cli_writes_excel_sheets_and_json_report(tmp_path: Path):
    in_dir = tmp_path / "pdfs"
    in_dir.mkdir()
    _make_pdf(
        in_dir / "inv1.pdf",
        [
            "Vendor: Kaveri Stationery",
            "GSTIN: 29AAAAA0000A1Z5",
            "Invoice No: KS-01",
            "Invoice Date: 2026-11-01",
            "Notebooks   5   100.00   500.00",
            "Total Tax: 90.00",
            "Grand Total: 590.00",
        ],
    )
    (in_dir / "bad.pdf").write_bytes(b"corrupt")

    out_xlsx = tmp_path / "out.xlsx"
    report_json = tmp_path / "report.json"

    code = main([str(in_dir), "--output", str(out_xlsx), "--report", str(report_json)])
    assert code == 0
    assert out_xlsx.is_file()

    wb = load_workbook(str(out_xlsx))
    assert wb.sheetnames == ["Invoices", "Line Items", "Errors"]
    inv_rows = list(wb["Invoices"].iter_rows(values_only=True))
    assert inv_rows[1][1] == "KS-01"
    assert inv_rows[1][4] == "29AAAAA0000A1Z5"
    assert inv_rows[1][7] == 590.0

    item_rows = list(wb["Line Items"].iter_rows(values_only=True))
    assert item_rows[1][2] == "Notebooks"
    assert item_rows[1][5] == 500.0

    err_rows = list(wb["Errors"].iter_rows(values_only=True))
    assert err_rows[1][0] == "bad.pdf"

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["extracted_count"] == 1
    assert report["error_count"] == 1


def test_cli_exit_codes_for_missing_dir_and_all_failed(tmp_path: Path):
    assert main([str(tmp_path / "missing")]) == 2

    fail_dir = tmp_path / "all_bad"
    fail_dir.mkdir()
    (fail_dir / "bad.pdf").write_bytes(b"corrupt")
    assert main([str(fail_dir), "--output", str(tmp_path / "x.xlsx")]) == 1


def test_examples_sample_pdfs_parse_cleanly():
    examples_dir = Path(__file__).resolve().parent.parent / "examples"
    invoices, errors = process_folder(examples_dir)
    assert errors == []
    assert len(invoices) >= 2
    assert invoices[0].gstin == "29ABCDE1234F1Z5"
    assert invoices[0].total == 4720.0


def test_recursive_cli_distinguishes_invoices_in_month_folders(tmp_path):
    root = tmp_path / "archive"
    for folder in (root, root / "2026" / "01", root / "2026" / "02"):
        folder.mkdir(parents=True, exist_ok=True)
        _make_pdf(folder / "invoice.pdf", ["Invoice No: A-01", "Grand Total: 42.00"])
    (root / "2026" / "02" / "bad.pdf").write_bytes(b"invalid PDF")

    invoices, errors = process_folder(root)
    assert [invoice.file_name for invoice in invoices] == ["invoice.pdf"]
    assert errors == []

    output = tmp_path / "archive.xlsx"
    report = tmp_path / "errors.json"
    assert main([str(root), "--recursive", "-o", str(output), "-r", str(report)]) == 0
    wb = load_workbook(output)
    assert [cell.value for cell in wb["Invoices"]["A"][1:]] == [
        "2026/01/invoice.pdf", "2026/02/invoice.pdf", "invoice.pdf"
    ]
    assert wb["Errors"]["A2"].value == "2026/02/bad.pdf"
    wb.close()
    assert json.loads(report.read_text())["errors"][0]["file_name"] == "2026/02/bad.pdf"
