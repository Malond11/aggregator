import json
import os
import sys
import argparse
from typing import Any, Dict

from dotenv import load_dotenv

# Ensure project root is on sys.path for local execution
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Add OTEL layer to path for local testing (must be before importing app.py)
LAYER_PATH = os.path.join(PROJECT_ROOT, "layers/otel-generic-lambda-LAYER-v2/python")
if os.path.exists(LAYER_PATH) and LAYER_PATH not in sys.path:
    sys.path.insert(0, LAYER_PATH)

# Globals populated after env is set and app is imported inside main()
logger = None  # type: ignore
log_ata_operation = None  # type: ignore
lambda_handler = None  # type: ignore
_otel_instance = None  # type: ignore


class LocalLambdaContext:
    """Minimal stub context so lambda_handler runs end-to-end locally."""

    def __init__(self) -> None:
        self.aws_request_id = os.environ.get("LOCAL_AWS_REQUEST_ID", "local-req-123")
        self.function_name = os.environ.get("LOCAL_FUNCTION_NAME", "ata-local-crashes")
        self.memory_limit_in_mb = int(os.environ.get("LOCAL_FUNCTION_MEMORY", "10240"))
        self.invoked_function_arn = os.environ.get(
            "LOCAL_FUNCTION_ARN",
            "arn:aws:lambda:local:000000000000:function:ata-local-crashes",
        )

    def get_remaining_time_in_millis(self) -> int:
        return 300000


def _set_default_envs(otel_endpoint: str) -> None:
    os.environ.setdefault("ENVIRONMENT", "development")
    os.environ.setdefault("OTEL_LAYER_ENABLED", "true")
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", otel_endpoint)
    os.environ.setdefault("OTEL_SERVICE_NAME", "ata-crashes-e2e")
    os.environ.setdefault("OTEL_SERVICE_NAMESPACE", "ata-dev")
    os.environ.setdefault("LOG_LEVEL", "INFO")


def build_event(args: argparse.Namespace) -> Dict[str, Any]:
    event: Dict[str, Any] = {
        "compare_date": args.compare_date,
        "feature": "crashes",
        "store_results": args.store_results,
    }

    if args.partner:
        event["partner"] = args.partner
    if args.platform:
        event["platform"] = args.platform
    if args.run_id:
        event["run_id"] = args.run_id
    
    # Debug/profiling flags
    if args.max_vtcs:
        event["_debug_max_vtcs"] = args.max_vtcs
    if args.profile:
        event["_debug_profile"] = True

    return event


def run_crashes_e2e(event: Dict[str, Any]) -> Dict[str, Any]:
    logger.info("Running crashes E2E locally", extra=event)
    log_ata_operation("INFO", "Local crashes E2E run start", **event)

    response = lambda_handler(event, LocalLambdaContext())
    try:
        results = json.loads(response.get("body", "{}"))
    except Exception:  # noqa: BLE001
        results = {"error": "invalid_response", "raw_body": response.get("body")}

    summary = {
        "status": results.get("analysis_summary", {}).get("status"),
        "total_results": results.get("analysis_summary", {}).get("total_results"),
        "stored_ids": results.get("analysis_summary", {}).get("stored_document_ids"),
        "error": results.get("error"),
        "traceback": results.get("traceback"),
    }

    log_ata_operation(
        "INFO",
        "Local crashes E2E run complete",
        **{**event, **{k: v for k, v in summary.items() if v is not None}},
    )

    return {"event": event, "summary": summary, "raw": results}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run local crashes E2E against Mongo + OTEL")
    parser.add_argument("--compare-date", default="2025-12-19", help="Compare date (YYYY-MM-DD)")
    parser.add_argument("--partner", default=None, help="Partner to target (matches seeded data)")
    parser.add_argument("--platform", default=None, help="Platform to target (optional)")
    parser.add_argument("--store-results", action="store_true", help="Store results in Mongo (default false)")
    parser.add_argument("--run-id", default=None, help="Optional run_id to tag logs/results")
    parser.add_argument(
        "--otel-endpoint",
        default=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318"),
        help="OTLP endpoint for OTEL export",
    )
    parser.add_argument(
        "--emit-log", action="store_true", help="Emit a test log line after completion for ES visibility"
    )
    parser.add_argument(
        "--max-vtcs", type=int, default=None, help="Limit number of VTCs to process (for debugging)"
    )
    parser.add_argument(
        "--profile", action="store_true", help="Enable detailed phase timing for each VTC"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    # Load optional local env file
    env_path = os.path.join(PROJECT_ROOT, ".env.local-otel")
    if os.path.exists(env_path):
        load_dotenv(env_path)

    # Set OTEL defaults BEFORE importing app (so layer sees them)
    _set_default_envs(args.otel_endpoint)

    # Import after env is set
    global logger, log_ata_operation, lambda_handler, _otel_instance
    from shared.ATA.observability.generic_otel_config import log_ata_operation as _log
    from src.utils.logger import logger as _logger
    from src.app import lambda_handler as _handler, _otel_instance as _otel

    logger = _logger
    log_ata_operation = _log
    lambda_handler = _handler
    _otel_instance = _otel

    if _otel_instance:
        logger.info("[LOCAL] OTEL layer initialized successfully")
    else:
        logger.info("[LOCAL] OTEL layer not active (OTEL_LAYER_ENABLED not set or layer unavailable)")

    if not os.environ.get("MONGODB_URI"):
        logger.error("MONGODB_URI is required for local E2E run")
        sys.exit(1)

    event = build_event(args)
    result = run_crashes_e2e(event)

    print(json.dumps(result, indent=2, default=str))

    if args.emit_log:
        log_ata_operation("INFO", "Local crashes E2E marker", **event)

    if _otel_instance:
        _otel_instance.flush()


if __name__ == "__main__":
    main()
