#!/usr/bin/env python3
"""Run ATA speed_test analysis using file-based fixtures and persist ATA result docs.

This helper mirrors the production pipeline by wiring `ATAMainService` with
file-backed data fetchers and using `ATAResultSchema` for final result shaping.
It allows manual inspection of the generated ATA results without touching the
standard test runner.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.ata_main_service import ATAMainService
from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.orchestration.service_registry import ServiceRegistry

from tests.test_runner import (
    DEFAULT_CONFIG_PATH,
    FileBasedConnectionManager,
    FileBasedDataFetcher,
    FileBasedStorageManager,
    load_runner_config,
)


def _ensure_env() -> None:
    os.environ.setdefault("ATA_COLLECTION_NAME", "automated_threshold_analysis")
    os.environ.setdefault("ENVIRONMENT", "test")
    os.environ.setdefault("AWS_REGION", "us-east-1")
    os.environ.setdefault("LOG_LEVEL", "WARNING")
    os.environ.setdefault("POWERTOOLS_TRACE_DISABLED", "true")
    os.environ.setdefault("POWERTOOLS_LOG_DEDUPLICATION_DISABLED", "true")
    os.environ.setdefault("POWERTOOLS_LOGGER_LOG_EVENT", "false")
    os.environ.setdefault("POWERTOOLS_SERVICE_NAME", "ata-test")
    os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "test")
    os.environ.setdefault("_LAMBDA_TELEMETRY_LOG_FD", "1")


def _extract_results(body: Dict[str, Any]) -> Dict[str, Any]:
    results = body.get("results", [])
    metadata = {
        "status": body.get("status"),
        "total_results": body.get("total_results", len(results)),
        "storage_summary": body.get("storage_summary"),
        "database_statistics": body.get("database_statistics"),
    }
    return {"results": results, "metadata": metadata}


def run(feature: str, compare_date: str, test_data_dir: Path, output_dir: Path, config_path: Path) -> None:
    _ensure_env()

    config = load_runner_config(config_path)
    output_dir.mkdir(parents=True, exist_ok=True)

    data_fetcher = FileBasedDataFetcher(test_data_dir, config=config)
    connection_manager = FileBasedConnectionManager()
    storage_manager = FileBasedStorageManager(output_dir)

    registry = ServiceRegistry()
    registry.register_service("connection_manager", connection_manager)
    registry.register_service("data_fetcher", data_fetcher)
    registry.register_service("storage_manager", storage_manager)

    service = ATAMainService(connection_manager=connection_manager, service_registry=registry)
    service.storage_manager = storage_manager

    response = service.run_production_ata_analysis(
        feature=feature,
        compare_date=compare_date,
        store_results=False,
        export_to_s3=False,
    )

    body = response.get("body") if isinstance(response.get("body"), dict) else response
    if isinstance(body, str):
        body = json.loads(body)

    status = body.get("status") or response.get("status")
    if status != "success":
        raise RuntimeError(f"ATA analysis failed: {body}")

    if body.get("processing_skipped"):
        raise RuntimeError(f"ATA analysis skipped: {body.get('skip_reason', 'no reason provided')}")

    payload = _extract_results(body)
    results = payload["results"]

    if not results:
        raise RuntimeError("ATA analysis produced no results to persist")

    schema = ATAResultSchema()
    validated: list[Dict[str, Any]] = []
    for doc in results:
        is_valid, errors = schema.validate_result_document(doc)
        if not is_valid:
            raise ValueError(f"ATA result validation failed: {errors}")
        validated.append(doc)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    envelope_path = output_dir / f"ata_envelope_{feature}_{compare_date.replace('-', '')}_{timestamp}.json"
    results_path = output_dir / f"ata_results_{feature}_{compare_date.replace('-', '')}_{timestamp}.json"

    with envelope_path.open("w") as fh:
        json.dump(body, fh, indent=2, default=str)

    with results_path.open("w") as fh:
        json.dump(validated, fh, indent=2, default=str)

    print(f"Saved ATA envelope to {envelope_path}")
    print(f"Saved {len(validated)} ATA results to {results_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Save ATA results for manual validation")
    parser.add_argument("--feature", default="speed_test", help="Feature to analyze (default: speed_test)")
    parser.add_argument("--date", required=True, help="Compare date in YYYY-MM-DD format")
    parser.add_argument(
        "--test-data-dir",
        type=Path,
        default=PROJECT_ROOT / "tests" / "test_data",
        help="Directory containing test fixtures",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "tests" / "output",
        help="Directory to write ATA result files",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to test runner configuration JSON",
    )

    args = parser.parse_args()
    run(args.feature, args.date, args.test_data_dir, args.output_dir, args.config)


if __name__ == "__main__":
    main()
