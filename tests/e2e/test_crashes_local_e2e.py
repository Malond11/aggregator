import json
import os
from typing import Any, Dict

import pytest

from src.app import lambda_handler


class _LocalLambdaContext:
    def __init__(self) -> None:
        self.aws_request_id = os.environ.get("LOCAL_AWS_REQUEST_ID", "local-req-e2e")
        self.function_name = os.environ.get("LOCAL_FUNCTION_NAME", "ata-local-crashes")
        self.memory_limit_in_mb = int(os.environ.get("LOCAL_FUNCTION_MEMORY", "10240"))
        self.invoked_function_arn = os.environ.get(
            "LOCAL_FUNCTION_ARN",
            "arn:aws:lambda:local:000000000000:function:ata-local-crashes",
        )

    def get_remaining_time_in_millis(self) -> int:
        return 300000


def _is_local_mongo() -> bool:
    uri = os.environ.get("MONGODB_URI") or ""
    return uri.startswith("mongodb://localhost") or uri.startswith("mongodb://127.0.0.1")


def _build_event() -> Dict[str, Any]:
    return {
        "feature": "crashes",
        "compare_date": os.environ.get("CRASHES_E2E_COMPARE_DATE", "2025-12-19"),
        "partner": os.environ.get("CRASHES_E2E_PARTNER"),
        "platform": os.environ.get("CRASHES_E2E_PLATFORM"),
        "store_results": False,
    }


@pytest.mark.skipif(not _is_local_mongo(), reason="MONGODB_URI not pointing to localhost")
def test_crashes_local_e2e_smoke():
    # Ensure OTEL defaults for local run
    os.environ.setdefault("OTEL_LAYER_ENABLED", "true")
    os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318"))
    os.environ.setdefault("OTEL_SERVICE_NAME", "ata-crashes-e2e")
    os.environ.setdefault("OTEL_SERVICE_NAMESPACE", "ata-dev")
    os.environ.setdefault("LOG_LEVEL", "INFO")

    event = _build_event()
    response = lambda_handler(event, _LocalLambdaContext())

    assert isinstance(response, dict)
    status_code = response.get("statusCode", 0)
    assert status_code == 200

    body = response.get("body") or "{}"
    results = json.loads(body)

    # Basic health checks
    assert results.get("error") is None
    assert results.get("traceback") is None

    summary = results.get("analysis_summary", {})
    assert summary.get("status") in {"success", "partial_success"}
    assert (summary.get("total_results") or 0) > 0

    # Ensure crashes feature made it through
    outputs = results.get("outputs") or []
    if outputs:
        assert any(out.get("feature") == "crashes" for out in outputs if isinstance(out, dict))
