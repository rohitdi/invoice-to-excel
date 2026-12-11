# invoice-to-excel

Batch-extract invoice metadata, GSTIN, line items, taxes, and totals from PDF invoices into a single Excel workbook.

## Features

- Scans a folder of `.pdf` files and extracts invoice number, date, vendor, 15-character GSTIN, line items, tax, and grand total.
- Outputs a 3-sheet `.xlsx` workbook (`Invoices`, `Line Items`, `Errors`) with formatted headers and auto-sized columns.
- Gracefully skips corrupt, unreadable, or incomplete PDFs and logs them in both the `Errors` sheet and an optional JSON report (`--report`).
- Includes sample GST invoice PDFs in `examples/` so you can run it out of the box.

> **Limitations:** Extraction uses regex patterns over embedded PDF text. Scanned image-only PDFs (without OCR) and unusual multi-column layouts may fail extraction and appear in the `Errors` sheet.

![invoice-to-excel demo](docs/demo.svg)

## Install

```bash
cd projects/invoice-to-excel
python -m venv .venv
# On Windows: .venv\Scripts\activate
# On macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

## Usage

Run on the included sample PDFs:

```bash
invoice-to-excel examples --output invoices.xlsx --report errors.json
```

For archives organized by year and month, pass `--recursive` to include PDFs
in subfolders. The workbook and error report identify each PDF by its path
relative to the input folder.

Sample output:

```text
Extracted 2 invoice(s), 0 failed -> invoices.xlsx
```

## Running tests

```bash
pytest -q
```

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and commit guidelines.

### Good first issues

1. Add `--recursive` flag to scan nested year/month folders for PDFs.
2. Add optional `pytesseract` OCR fallback when a PDF page yields empty text.
3. Support `--currency` formatting in the Excel output cells (`₹#,##0.00`).

## Roadmap

- [ ] Pluggable per-vendor regex profiles via YAML
- [ ] CSV export option alongside `.xlsx`
- [ ] Summary pivot sheet grouped by vendor and GSTIN
