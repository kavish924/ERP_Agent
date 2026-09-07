
from extraction.gemini_extractor import extract_invoice
import time

start = time.time()
result = extract_invoice("data/sample_invoices/clean_happy_path.png")
print(f"Took {time.time() - start:.1f}s")
print(result.model_dump_json(indent=2))