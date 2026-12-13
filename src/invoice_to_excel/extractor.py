"""PDF text extraction and regex-based invoice parser."""

from contextlib import closing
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


def _ocr_page(pdf_path: Path, index: int) -> str:
    page_number = index + 1
    try:
        import pypdfium2
        import pytesseract
    except ImportError as exc:
        raise RuntimeError(
            f'OCR dependencies unavailable on page {page_number}. From this checkout, run pip install -e ".[ocr]".'
        ) from exc

    try:
        with pypdfium2.PdfDocument(pdf_path) as document, closing(document[index]) as page:
            # Aim for 200 DPI while limiting unusually large PDF pages to 2,400 pixels per edge.
            size = page.get_size()
            if min(size) <= 0:
                raise ValueError("Page dimensions must be positive.")
            scale = min(200 / 72, 2400 / max(size))
            with closing(page.render(scale=scale, grayscale=True)) as bitmap, closing(bitmap.to_pil()) as image:
                # Keep tabular amounts on their source lines for the invoice parser.
                return pytesseract.image_to_string(
                    image, lang="eng", config="--psm 4 -c preserve_interword_spaces=1", timeout=15
                )
    except pytesseract.TesseractNotFoundError as exc:
        raise RuntimeError(
            f"OCR failed on page {page_number}: install Tesseract and put the executable on PATH."
        ) from exc
    except pytesseract.TesseractError as exc:
        raise RuntimeError(
            f"OCR failed on page {page_number}: check the Tesseract installation and English trained data. {exc}"
        ) from exc
    except (OSError, RuntimeError, ValueError, pypdfium2.PdfiumError) as exc:
        raise RuntimeError(f"OCR failed on page {page_number}: {exc}") from exc


def extract_text_from_pdf(pdf_path: Path, *, ocr: bool = False) -> str:
    """Read each page in order, using OCR for empty text only when enabled."""
    reader = PdfReader(str(pdf_path))
    pages = []
    for index, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if ocr and not text.strip():
            text = _ocr_page(pdf_path, index)
            if not text.strip():
                raise ValueError(f"OCR returned no text on page {index + 1}. Check the scan or remove intentional blank pages.")
        pages.append(text)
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


def process_folder(input_dir: Path, *, ocr: bool = False) -> tuple[list[InvoiceData], list[ExtractionError]]:
    """Scan a directory for PDF invoices and return `(invoices, errors)`."""
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    invoices: list[InvoiceData] = []
    errors: list[ExtractionError] = []

    for pdf_path in sorted(input_dir.glob("*.pdf")):
        try:
            text = extract_text_from_pdf(pdf_path, ocr=ocr)
            if ocr and not text:
                raise ValueError("PDF contains no extractable text after OCR.")
            invoices.append(parse_invoice_text(text, pdf_path.name))
        except Exception as exc:
            errors.append(ExtractionError(file_name=pdf_path.name, reason=str(exc)))

    return invoices, errors
