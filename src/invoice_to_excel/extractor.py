"""PDF text extraction and regex-based invoice parser."""

from dataclasses import dataclass, field
from pathlib import Path
import re

from pypdf import PdfReader

_GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
_INV_NO_RE = re.compile(
    r"(?:Invoice\s*(?:No\.?|Number|#)\s*[:\-]?\s*)([A-Z0-9][A-Z0-9\-/]{1,30})",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"(?:Invoice\s*Date|Date)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{2}[/-]\d{2}[/-]\d{4})",
    re.IGNORECASE,
)
_FALLBACK_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{2}[/-]\d{2}[/-]\d{4})\b")
_VENDOR_RE = re.compile(r"(?:Vendor|Supplier|From|Seller)\s*[:\-]\s*(.+)", re.IGNORECASE)
_TAX_RE = re.compile(
    r"(?:Total\s*(?:Tax|GST)|(?:CGST|SGST|IGST|GST|Tax)\s*(?:\([^)]+\))?)\s*[:\-]?\s*(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_TOTAL_RE = re.compile(
    r"(?:Grand\s*Total|Invoice\s*Total|Total\s*Amount|Net\s*Payable|Total)\s*[:\-]?\s*(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)

# Matches `Description | Qty | Unit Price | Amount` or `Description   Qty   Unit Price   Amount`
_PIPE_ITEM_RE = re.compile(
    r"^\s*(.+?)\s*\|\s*(\d+(?:\.\d+)?)\s*\|\s*(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)\s*\|\s*(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)\s*$"
)
_SPACE_ITEM_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9\s\-/&().]{2,}?)\s{2,}(\d+(?:\.\d+)?)\s{2,}(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)\s{2,}(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)\s*$"
)


@dataclass
class LineItem:
    description: str
    qty: float
    unit_price: float
    amount: float


@dataclass
class InvoiceData:
    file_name: str
    invoice_number: str
    date: str
    vendor: str
    gstin: str
    line_items: list[LineItem] = field(default_factory=list)
    tax: float = 0.0
    total: float = 0.0


@dataclass
class ExtractionError:
    file_name: str
    reason: str


def _to_float(raw: str) -> float:
    return float(raw.replace(",", "").strip())


def extract_text_from_pdf(pdf_path: Path) -> str:
    """Read all text pages from a PDF file."""
    reader = PdfReader(str(pdf_path))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(pages).strip()


def _extract_line_items(lines: list[str]) -> list[LineItem]:
    items: list[LineItem] = []
    for line in lines:
        m = _PIPE_ITEM_RE.match(line) or _SPACE_ITEM_RE.match(line)
        if not m:
            continue
        desc = m.group(1).strip()
        if desc.lower() in {"description", "item", "particulars"}:
            continue
        items.append(
            LineItem(
                description=desc,
                qty=_to_float(m.group(2)),
                unit_price=_to_float(m.group(3)),
                amount=_to_float(m.group(4)),
            )
        )
    return items


def parse_invoice_text(text: str, file_name: str) -> InvoiceData:
    """Parse extracted PDF text into InvoiceData, raising ValueError if critical fields are missing."""
    if not text.strip():
        raise ValueError("PDF contains no extractable text (may be a scanned image without OCR).")

    inv_match = _INV_NO_RE.search(text)
    if not inv_match:
        raise ValueError("Could not locate invoice number.")
    invoice_number = inv_match.group(1).strip()

    date_match = _DATE_RE.search(text) or _FALLBACK_DATE_RE.search(text)
    date_str = date_match.group(1).strip() if date_match else ""

    vendor_match = _VENDOR_RE.search(text)
    if vendor_match:
        vendor = vendor_match.group(1).strip()
    else:
        non_empty = [l.strip() for l in text.splitlines() if l.strip()]
        vendor = non_empty[0] if non_empty else "Unknown"

    gstin_match = _GSTIN_RE.search(text.upper())
    gstin = gstin_match.group(1) if gstin_match else ""

    # Sum CGST + SGST if separate lines exist without an explicit "Total Tax" line
    tax_matches = _TAX_RE.findall(text)
    tax = 0.0
    if tax_matches:
        # Prefer explicit "Total Tax"/"Total GST" if present, otherwise sum tax lines
        explicit_total_tax = re.search(
            r"Total\s*(?:Tax|GST)\s*[:\-]?\s*(?:INR|Rs\.?|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
            text,
            re.IGNORECASE,
        )
        if explicit_total_tax:
            tax = _to_float(explicit_total_tax.group(1))
        else:
            tax = sum(_to_float(x) for x in tax_matches)

    total_matches = _TOTAL_RE.findall(text)
    if not total_matches:
        raise ValueError("Could not locate grand total amount.")
    total = _to_float(total_matches[-1])

    line_items = _extract_line_items(text.splitlines())

    return InvoiceData(
        file_name=file_name,
        invoice_number=invoice_number,
        date=date_str,
        vendor=vendor,
        gstin=gstin,
        line_items=line_items,
        tax=round(tax, 2),
        total=round(total, 2),
    )


def process_folder(input_dir: Path, *, recursive: bool = False) -> tuple[list[InvoiceData], list[ExtractionError]]:
    """Scan a directory for PDF invoices and return `(invoices, errors)`."""
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    invoices: list[InvoiceData] = []
    errors: list[ExtractionError] = []

    pattern = "**/*.pdf" if recursive else "*.pdf"
    for pdf_path in sorted(input_dir.glob(pattern)):
        if pdf_path.is_dir():
            continue
        file_name = pdf_path.relative_to(input_dir).as_posix()
        try:
            text = extract_text_from_pdf(pdf_path)
            invoices.append(parse_invoice_text(text, file_name))
        except Exception as exc:
            errors.append(ExtractionError(file_name=file_name, reason=str(exc)))

    return invoices, errors
