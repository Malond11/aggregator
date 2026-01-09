import json
import os
import sys
from typing import Any, Dict

from dotenv import load_dotenv

#### run python -m dotenv -f .env.local-otel run -- python scripts/run_ata_local.py ####

# Ensure project root is on sys.path for local execution
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Add OTEL layer to path for local testing (must be before importing app.py)
# This allows local testing with the same layer used in Lambda
LAYER_PATH = os.path.join(PROJECT_ROOT, "layers/otel-generic-lambda-LAYER-v2/python")
if os.path.exists(LAYER_PATH) and LAYER_PATH not in sys.path:
    sys.path.insert(0, LAYER_PATH)
    print(f"[LOCAL] Added OTEL layer to path: {LAYER_PATH}")

# Set OTEL environment variables for local testing (can be overridden by .env file)
os.environ.setdefault("OTEL_LAYER_ENABLED", "true")
os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
os.environ.setdefault("OTEL_SERVICE_NAME", "ata-local")
os.environ.setdefault("OTEL_SERVICE_NAMESPACE", "ata-dev")

from shared.ATA.observability.generic_otel_config import log_ata_operation
from src.utils.logger import logger
from src.app import lambda_handler, _otel_instance


class LocalLambdaContext:
    """Minimal stub context so lambda_handler runs end-to-end locally."""

    def __init__(self) -> None:
        self.aws_request_id = os.environ.get("LOCAL_AWS_REQUEST_ID", "local-req-123")
        self.function_name = os.environ.get("LOCAL_FUNCTION_NAME", "ata-local")
        self.memory_limit_in_mb = int(os.environ.get("LOCAL_FUNCTION_MEMORY", "10240"))
        self.invoked_function_arn = os.environ.get(
            "LOCAL_FUNCTION_ARN",
            "arn:aws:lambda:local:000000000000:function:ata-local",
        )

    def get_remaining_time_in_millis(self) -> int:
        return 300000


def build_event() -> Dict[str, Any]:
    """Construct the local event to mimic Lambda input."""
    return {
        "compare_date": "2025-12-03",
        "feature": "all_issues_error_compare",
        # Optional overrides if you want to scope further:
        # "platform": "SCXI11BEI",
        # "partner": "cox",
        # "store_results": False,
    }


def main() -> None:
    # Load additional env vars from .env file (optional)
    env_path = os.path.join(PROJECT_ROOT, ".env.local-otel")
    load_dotenv(env_path)

    # OTEL is initialized by app.py when OTEL_LAYER_ENABLED=true
    # The layer is already on sys.path and will be initialized at import time
    if _otel_instance:
        print("[LOCAL] OTEL layer initialized successfully")
    else:
        print("[LOCAL] OTEL layer not active (OTEL_LAYER_ENABLED not set or layer unavailable)")

    event = build_event()
    logger.info("Running ATA locally", extra=event)
    log_ata_operation("INFO", "Local ATA run start", **event)

    try:
        response = lambda_handler(event, LocalLambdaContext())
        results = json.loads(response.get("body", "{}"))
    except Exception as exc:  # noqa: BLE001
        import traceback
        logger.error("Local ATA run failed", extra={"error": str(exc), "traceback": traceback.format_exc()})
        log_ata_operation("ERROR", "Local ATA run failed", error=str(exc))
        raise

    summary = {
        "status": results.get("analysis_summary", {}).get("status"),
        "total_results": results.get("analysis_summary", {}).get("total_results"),
        "stored_ids": results.get("analysis_summary", {}).get("stored_document_ids"),
        "error": results.get("error"),
        "traceback": results.get("traceback"),
    }

    log_ata_operation(
        "INFO",
        "Local ATA run complete",
        **{**event, **{k: v for k, v in summary.items() if v is not None}},
    )

    print(json.dumps({"event": event, "summary": summary}, indent=2))

    # Flush OTEL telemetry to ensure all data is exported before exit
    # Note: In local runs we do a final flush here. In Lambda, this happens in finally block.
    if _otel_instance:
        print("[LOCAL] Flushing OTEL telemetry...")
        _otel_instance.flush()
        print("[LOCAL] OTEL flush complete")


if __name__ == "__main__":
    main()
