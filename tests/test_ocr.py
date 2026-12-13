"""Regression tests for the optional, page-scoped OCR path."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

from openpyxl import load_workbook
from reportlab.pdfgen import canvas

from invoice_to_excel import extractor
from invoice_to_excel.cli import main


def test_empty_pages_use_ocr_in_source_order_only_when_enabled(monkeypatch):
    pages = [
        SimpleNamespace(extract_text=lambda: "embedded first"),
        SimpleNamespace(extract_text=lambda: " \n\t"),
        SimpleNamespace(extract_text=lambda: None),
        SimpleNamespace(extract_text=lambda: "embedded last"),
    ]
    monkeypatch.setattr(extractor, "PdfReader", lambda _: SimpleNamespace(pages=pages))
    calls = []

    def ocr_page(path, index):
        calls.append((path, index))
        return "recovered scan" if index == 1 else "more recovered text"

    monkeypatch.setattr(extractor, "_ocr_page", ocr_page)
    path = Path("fictional.pdf")
    assert extractor.extract_text_from_pdf(path).split() == ["embedded", "first", "embedded", "last"]
    assert calls == []
    assert extractor.extract_text_from_pdf(path, ocr=True).splitlines() == [
        "embedded first", "recovered scan", "more recovered text", "embedded last",
    ]
    assert calls == [(path, 1), (path, 2)]


def test_cli_adds_one_missing_line_and_keeps_embedded_entries(tmp_path, monkeypatch):
    source = tmp_path / "mixed.pdf"
    pdf = canvas.Canvas(str(source))
    for index, line in enumerate([
        "Invoice No: FX-101", "Paper | 2 | 20.00 | 40.00", "Total Tax: 6.00", "Grand Total: 66.00",
    ]):
        pdf.drawString(50, 720 - 25 * index, line)
    pdf.showPage()
    pdf.showPage()
    pdf.save()
    calls = []

    def ocr_page(path, index):
        calls.append((path, index))
        return "Clips | 1 | 20.00 | 20.00"

    monkeypatch.setattr(extractor, "_ocr_page", ocr_page)
    output = tmp_path / "out.xlsx"
    assert main([str(tmp_path), "--output", str(output), "--ocr"]) == 0
    assert calls == [(source, 1)]
    wb = load_workbook(output, read_only=True)
    try:
        invoice, = list(wb["Invoices"].values)[1:]
        assert invoice[1] == "FX-101"
        assert invoice[5:] == (2, 6, 66)
        assert [row[2:] for row in list(wb["Line Items"].values)[1:]] == [
            ("Paper", 2, 20, 40), ("Clips", 1, 20, 20),
        ]
    finally:
        wb.close()


def test_missing_optional_dependencies_report_which_page_failed(tmp_path, monkeypatch):
    pdf = canvas.Canvas(str(tmp_path / "blank.pdf"))
    pdf.showPage()
    pdf.save()
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    report = tmp_path / "errors.json"
    assert main([str(tmp_path), "--output", str(tmp_path / "none.xlsx"), "--report", str(report), "--ocr"]) == 1
    errors = json.loads(report.read_text(encoding="utf-8"))["errors"]
    assert len(errors) == 1
    assert errors[0]["file_name"] == "blank.pdf"
    assert "page 1" in errors[0]["reason"]
    assert 'pip install -e ".[ocr]"' in errors[0]["reason"]


def test_genuinely_blank_ocr_page_stays_an_extraction_error(tmp_path, monkeypatch):
    pdf = canvas.Canvas(str(tmp_path / "blank.pdf"))
    pdf.showPage()
    pdf.save()
    monkeypatch.setattr(extractor, "_ocr_page", lambda _path, _index: "")
    invoices, errors = extractor.process_folder(tmp_path, ocr=True)
    assert not invoices
    error, = errors
    assert error.reason.startswith("OCR returned no text on page 1.")

def test_empty_ocr_from_page_two_does_not_export_a_partial_invoice(tmp_path, monkeypatch):
    source = tmp_path / "mixed.pdf"
    pdf = canvas.Canvas(str(source))
    pdf.drawString(50, 720, "Invoice No: FX-102")
    pdf.drawString(50, 692, "Grand Total: 66.00")
    pdf.showPage()
    pdf.showPage()
    pdf.save()

    calls = []

    def ocr_page(path, index):
        calls.append((path, index))
        return "   \t\n"

    monkeypatch.setattr(extractor, "_ocr_page", ocr_page)
    output = tmp_path / "out.xlsx"
    report = tmp_path / "errors.json"

    assert main([str(tmp_path), "--output", str(output), "--report", str(report), "--ocr"]) == 1
    assert calls == [(source, 1)]
    wb = load_workbook(output, read_only=True)
    try:
        assert len(list(wb["Invoices"].values)) == 1
        assert len(list(wb["Line Items"].values)) == 1
        error, = list(wb["Errors"].values)[1:]
        assert error[0] == "mixed.pdf"
        assert "OCR returned no text on page 2" in error[1]
    finally:
        wb.close()
    receipt = json.loads(report.read_text(encoding="utf-8"))
    assert receipt == {"extracted_count": 0, "error_count": 1, "errors": [
        {"file_name": "mixed.pdf", "reason": error[1]},
    ]}

    assert main([str(tmp_path), "--output", str(output), "--report", str(report)]) == 0
    assert calls == [(source, 1)]
    assert json.loads(report.read_text(encoding="utf-8"))["extracted_count"] == 1
