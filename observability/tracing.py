
import json
import logging
import time
import uuid

logger = logging.getLogger("invoice_agent")
logging.basicConfig(level=logging.INFO, format="%(message)s")


def new_correlation_id() -> str:
    return str(uuid.uuid4())


def log_event(correlation_id: str, stage: str, event: str, **fields) -> None:
    record = {
        "correlation_id": correlation_id,
        "stage": stage,
        "event": event,
        "timestamp": time.time(),
        **fields,
    }
    logger.info(json.dumps(record, default=str))  