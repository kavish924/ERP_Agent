
import hashlib
import re


def hash_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_price(raw) -> float:
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = re.sub(r"[^\d.\-]", "", str(raw))
    if cleaned in ("", "-", "."):
        return 0.0
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def parse_float(raw, default: float = 1.0) -> float:
    if raw is None:
        return default
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = re.sub(r"[^\d.\-]", "", str(raw))
    if cleaned in ("", "-", "."):
        return default
    try:
        return float(cleaned)
    except ValueError:
        return default


def flatten_text(raw) -> str:
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        return " ".join(flatten_text(r) for r in raw).strip()
    if isinstance(raw, dict):
        return " ".join(flatten_text(v) for v in raw.values()).strip()
    return str(raw).strip()
