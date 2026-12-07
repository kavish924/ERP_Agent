"""Manual smoke script — calls the live Gemini API. Run directly:
    python -m tests.test_gemini_extraction
Guarded so pytest collection doesn't fire a real (quota-consuming) API call."""

import time

if __name__ == "__main__":
    from extraction.gemini_extractor import extract_invoice

    start = time.time()
    result = extract_invoice("data/sample_invoices/clean_happy_path.png")
    print(f"Took {time.time() - start:.1f}s")
    print(result.model_dump_json(indent=2))
