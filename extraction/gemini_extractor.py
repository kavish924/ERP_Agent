

import json
import os

from dotenv import load_dotenv
from google import genai

from .schema import ExtractedInvoice, InvoiceLine
from .utils import hash_file

load_dotenv()

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    return _client


EXTRACTION_PROMPT = """Extract structured data from this invoice image. Return ONLY a JSON \
object with these exact keys:
{
  "vendor_name": string,
  "invoice_number": string,
  "po_number": string or null,
  "invoice_date": "YYYY-MM-DD" or null,
  "subtotal": number,
  "tax_total": number,
  "grand_total": number,
  "line_items": [
    {"description": string, "quantity": number, "unit_price": number, "line_total": number}
  ]
}
Only include actual purchased items in line_items — never the vendor name, invoice number, \
date, or PO number. If a field isn't visible, use null (0 for required numbers). Return only \
the JSON object, no markdown fences, no commentary."""


def _clean_json(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1]
        cleaned = cleaned[4:] if cleaned.lower().startswith("json") else cleaned
    return cleaned.strip()


def extract_invoice(image_path: str) -> ExtractedInvoice:
    client = _get_client()

    with open(image_path, "rb") as f:
        image_bytes = f.read()

    response = client.models.generate_content(
        model=os.environ.get("GEMINI_MODEL_ID", "gemini-2.5-flash"),
        contents=[
            {"inline_data": {"mime_type": "image/png", "data": image_bytes}},
            EXTRACTION_PROMPT,
        ],
    )

    cleaned = _clean_json(response.text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"Gemini did not return valid JSON: {e}\nRaw: {response.text[:300]}") from e

    line_items = []
    for item in parsed.get("line_items", []) or []:
        try:
            line_items.append(InvoiceLine(
                description=str(item.get("description", "")),
                quantity=float(item.get("quantity", 1)),
                unit_price=float(item.get("unit_price", 0)),
                line_total=float(item.get("line_total", 0)),
            ))
        except (TypeError, ValueError):
            continue

    subtotal = round(sum(li.line_total for li in line_items), 2) if line_items else float(parsed.get("subtotal") or 0)
    parsed_grand_total = float(parsed.get("grand_total") or 0)
    parsed_tax_total = float(parsed.get("tax_total") or 0)

    if parsed_grand_total > 0:
        grand_total = parsed_grand_total
        tax_total = round(grand_total - subtotal, 2)
    else:
        tax_total = parsed_tax_total
        grand_total = round(subtotal + tax_total, 2)
    return ExtractedInvoice(
        vendor_name=parsed.get("vendor_name") or "",
        invoice_number=parsed.get("invoice_number") or "",
        po_number=parsed.get("po_number") or None,
        invoice_date=parsed.get("invoice_date") or None,
        subtotal=subtotal,
        tax_total=tax_total,
        grand_total=grand_total,
        line_items=line_items,
        extraction_model=os.environ.get("GEMINI_MODEL_ID", "gemini-2.5-flash"),
        field_confidences={"vendor_name": 0.9, "invoice_number": 0.9, "po_number": 0.85},
        source_document_hash=hash_file(image_path),
    )