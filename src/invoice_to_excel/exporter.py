"""Excel workbook writer for extracted invoices."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from .extractor import ExtractionError, InvoiceData


def _autosize(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(cell.value or "")) for cell in col), default=10)
        col_letter = col[0].column_letter
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 45)


def _style_header(ws) -> None:
    bold = Font(bold=True)
    for cell in ws[1]:
        cell.font = bold


def write_excel(
    invoices: list[InvoiceData],
    errors: list[ExtractionError],
    output_path: Path,
    *,
    currency: bool = False,
) -> None:
    """Write Invoices, Line Items, and Errors sheets to an .xlsx workbook."""
    wb = Workbook()

    ws_inv = wb.active
    ws_inv.title = "Invoices"
    ws_inv.append(["File", "Invoice No", "Date", "Vendor", "GSTIN", "Line Items", "Tax", "Total"])
    for inv in invoices:
        ws_inv.append([
            inv.file_name,
            inv.invoice_number,
            inv.date,
            inv.vendor,
            inv.gstin,
            len(inv.line_items),
            inv.tax,
            inv.total,
        ])
    _style_header(ws_inv)
    _autosize(ws_inv)

    ws_items = wb.create_sheet("Line Items")
    ws_items.append(["File", "Invoice No", "Description", "Qty", "Unit Price", "Amount"])
    for inv in invoices:
        for item in inv.line_items:
            ws_items.append([
                inv.file_name,
                inv.invoice_number,
                item.description,
                item.qty,
                item.unit_price,
                item.amount,
            ])
    _style_header(ws_items)
    _autosize(ws_items)

    if currency:
        # Tax and total on invoices; unit price and amount on line items.
        for sheet, first_col in ((ws_inv, 7), (ws_items, 5)):
            for row in sheet.iter_rows(min_row=2, min_col=first_col, max_col=first_col + 1):
                for cell in row:
                    cell.number_format = "₹#,##0.00"

    ws_err = wb.create_sheet("Errors")
    ws_err.append(["File", "Reason"])
    for err in errors:
        ws_err.append([err.file_name, err.reason])
    _style_header(ws_err)
    _autosize(ws_err)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
