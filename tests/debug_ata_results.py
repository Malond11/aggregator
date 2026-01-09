#!/usr/bin/env python3
"""
Diagnostic script to trace why ATA results are not being generated.

This script runs through the ATA pipeline with detailed logging to identify
where results are being lost.
"""

import os
import sys
import json
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List

# Set minimal environment
os.environ["ATA_COLLECTION_NAME"] = "automated_threshold_analysis"
os.environ["ENVIRONMENT"] = "test"
os.environ["AWS_REGION"] = "us-east-1"
os.environ["LOG_LEVEL"] = "DEBUG"

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


class DiagnosticDataFetcher:
    """Enhanced test data fetcher with detailed logging"""

    def __init__(self, test_data_dir: Path):
        self.test_data_dir = test_data_dir
        self.query_count = 0

    def _convert_date_fields(self, doc):
        """Convert ISO datetime strings to datetime objects"""
        if "metrics_date" in doc and isinstance(doc["metrics_date"], str):
            doc["metrics_date"] = datetime.fromisoformat(doc["metrics_date"])
        if "created_date" in doc and isinstance(doc["created_date"], str):
            doc["created_date"] = datetime.fromisoformat(doc["created_date"])
        return doc

    def fetch_vtc_entries(self, platform, partner, feature, compare_date, group=None):
        """Load VTC from test files"""
        self.query_count += 1

        common_dir = self.test_data_dir / "common"
        for vtc_file in common_dir.glob(f"vtc_{compare_date}*.json"):
            with open(vtc_file) as f:
                data = json.load(f)
                vtc_list = data if isinstance(data, list) else [data]
                print(
                    f"\n[FETCH_VTC] Loaded {len(vtc_list)} VTC entries from {vtc_file.name}"
                )

                # Print detailed VTC info
                for i, vtc in enumerate(vtc_list):
                    print(f"\n[VTC_{i + 1}] Details:")
                    print(f"  run_id: {vtc.get('run_id')}")
                    print(f"  base_version: {vtc.get('base_version')}")
                    print(f"  compare_version: {vtc.get('compare_version')}")
                    print(f"  base_penetration: {vtc.get('base_penetration')}")
                    print(f"  current_penetration: {vtc.get('current_penetration')}")
                    print(f"  release_type: {vtc.get('release_type')}")
                    print(f"  comparison_type: {vtc.get('comparison_type')}")

                return vtc_list

        raise FileNotFoundError(f"No VTC file for {compare_date}")

    def fetch_daily_metrics_bulk_enhanced(
        self,
        versions,
        start_date,
        end_date,
        feature,
        platform=None,
        partner=None,
        group=None,
        penetration=None,
        run_id=None,
    ):
        """Load daily metrics from test files with detailed logging"""
        self.query_count += 1
        date_str = end_date.strftime("%Y-%m-%d")

        print(f"\n[FETCH_METRICS] Request:")
        print(f"  versions: {versions}")
        print(f"  penetration: {penetration}")
        print(f"  date_range: {start_date.strftime('%Y-%m-%d')} to {date_str}")
        print(f"  feature: {feature}")

        metrics_dir = self.test_data_dir / feature / "daily_metrics"
        base_file = metrics_dir / f"daily_metrics_base_{date_str}.json"
        compare_file = metrics_dir / f"daily_metrics_compare_{date_str}.json"

        all_metrics = []

        # Load base metrics
        if base_file.exists():
            with open(base_file) as f:
                base_data = json.load(f)
                base_metrics = base_data if isinstance(base_data, list) else [base_data]
                base_metrics = [self._convert_date_fields(doc) for doc in base_metrics]

                print(f"\n[BASE_METRICS] Loaded {len(base_metrics)} records:")
                for doc in base_metrics:
                    print(f"  xconf_group: {doc.get('xconf_group')}")
                    print(f"  imageName: {doc.get('attributes', {}).get('imageName')}")
                    print(f"  metrics_date: {doc.get('metrics_date')}")
                    if "parameters" in doc:
                        print(f"  parameters: {list(doc['parameters'].keys())}")

                all_metrics.extend(base_metrics)

        # Load compare metrics
        if compare_file.exists():
            with open(compare_file) as f:
                compare_data = json.load(f)
                compare_metrics = (
                    compare_data if isinstance(compare_data, list) else [compare_data]
                )
                compare_metrics = [
                    self._convert_date_fields(doc) for doc in compare_metrics
                ]

                print(f"\n[COMPARE_METRICS] Loaded {len(compare_metrics)} records:")
                for doc in compare_metrics:
                    print(f"  xconf_group: {doc.get('xconf_group')}")
                    print(f"  imageName: {doc.get('attributes', {}).get('imageName')}")
                    print(f"  metrics_date: {doc.get('metrics_date')}")
                    if "parameters" in doc:
                        print(f"  parameters: {list(doc['parameters'].keys())}")

                all_metrics.extend(compare_metrics)

        print(f"\n[FETCH_METRICS] Returning {len(all_metrics)} total records")
        return all_metrics

    def get_query_statistics(self):
        return {
            "total_queries_executed": self.query_count,
            "total_queries": self.query_count,
            "total_documents": 0,
            "total_duration_ms": 0.0,
            "total_duration_seconds": 0.0,
            "average_query_ms": 0.0,
            "queries_per_second": 0.0,
        }


class DiagnosticConnectionManager:
    """Stub connection manager"""

    def __init__(self):
        self.is_connected = True

    def get_database(self):
        return None

    def get_collection(self, name):
        return None


class DiagnosticStorageManager:
    """Enhanced storage manager with detailed logging"""

    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.stored_results = []

    def store_results(self, results, feature):
        """Save to JSON file with detailed logging"""
        if not results:
            print("\n[STORAGE] ⚠️ No results to store!")
            return 0

        print(f"\n[STORAGE] Storing {len(results)} results:")
        for i, result in enumerate(results):
            print(f"\n[RESULT_{i + 1}]:")
            print(f"  decision: {result.get('decision')}")
            print(f"  xconf_group: {result.get('xconf_group')}")
            print(
                f"  base_image_name: {result.get('attributes', {}).get('base_image_name')}"
            )
            print(
                f"  compare_image_name: {result.get('attributes', {}).get('compare_image_name')}"
            )

            # Check parameters
            params = result.get("parameters", {})
            if isinstance(params, dict):
                print(f"  parameters count: {len(params)}")
                print(f"  parameter keys: {list(params.keys())[:5]}...")  # First 5 keys
            else:
                print(f"  parameters: {params}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"results_{feature}_{timestamp}.json"

        with open(output_file, "w") as f:
            json.dump(results, f, indent=2, default=str)

        print(f"\n[STORAGE] ✅ Saved to {output_file.name}")
        self.stored_results = results
        return len(results)

    def export_results_to_s3(self, *args, **kwargs):
        pass


def diagnose_ata(feature: str, compare_date: str):
    """Run ATA with detailed diagnostics"""

    print("=" * 100)
    print(f"ATA DIAGNOSTIC TRACE: {feature} ({compare_date})")
    print("=" * 100)

    # Setup paths
    test_data_dir = project_root / "tests" / "test_data"
    output_dir = project_root / "tests" / "output"

    # Create diagnostic components
    data_fetcher = DiagnosticDataFetcher(test_data_dir)
    conn_mgr = DiagnosticConnectionManager()
    storage_mgr = DiagnosticStorageManager(output_dir)

    # Import after env vars are set
    from shared.ATA.orchestration.service_registry import ServiceRegistry
    from shared.ATA.ata_main_service import ATAMainService

    # Create service registry
    service_registry = ServiceRegistry()
    service_registry.register_service("connection_manager", conn_mgr)
    service_registry.register_service("data_fetcher", data_fetcher)
    service_registry.register_service("storage_manager", storage_mgr)

    try:
        print("\n[MAIN] Creating ATAMainService...")
        service = ATAMainService(
            connection_manager=conn_mgr,
            service_registry=service_registry,
        )
        service.storage_manager = storage_mgr

        print(f"\n[MAIN] Running production ATA analysis...")
        result = service.run_production_ata_analysis(
            feature=feature,
            compare_date=compare_date,
            store_results=True,
            export_to_s3=False,
        )

        # Parse result
        status_code = result.get("statusCode")
        status = result.get("status")

        print("\n" + "=" * 100)
        print("DIAGNOSTIC SUMMARY")
        print("=" * 100)

        if status_code == 200 or status == "success":
            if "body" in result:
                body = json.loads(result.get("body", "{}"))
            else:
                body = result

            total_results = body.get("total_results", 0)
            print(f"\n✅ Status: SUCCESS")
            print(f"Total results: {total_results}")

            if total_results == 0:
                print(
                    "\n⚠️ PROBLEM IDENTIFIED: Pipeline succeeds but produces 0 results!"
                )
                print("\nPossible causes:")
                print("1. Data filtering removes all records")
                print("2. Metrics calculator returns empty data")
                print("3. Decision engine filters out all markers")
                print("4. Schema validation excludes results")
                print("5. Penetration matching fails")

                print("\n🔍 CHECK POINTS:")
                print("- Are base/compare versions being matched correctly?")
                print("- Is penetration normalization working?")
                print("- Are xconf_group filters too restrictive?")
                print("- Is data being filtered by maintenance windows?")
                print("- Are all parameters being skipped due to zero counts?")

            # Show stored results
            if storage_mgr.stored_results:
                print(f"\n📊 Stored Results Sample:")
                sample = storage_mgr.stored_results[0]
                print(json.dumps(sample, indent=2, default=str)[:1000] + "...")

        else:
            print(f"\n❌ Status: FAILED")
            print(f"Error: {result.get('error', 'Unknown')}")

        print(f"\nQuery Statistics:")
        stats = (
            body.get("query_statistics", {})
            if status_code == 200 or status == "success"
            else {}
        )
        for key, value in stats.items():
            if isinstance(value, (int, float, str)):
                print(f"  {key}: {value}")

        return total_results > 0

    except Exception as e:
        import traceback

        print("\n" + "=" * 100)
        print("EXCEPTION OCCURRED")
        print("=" * 100)
        print(f"\nException: {type(e).__name__}: {e}")
        print(f"\nTraceback:")
        print(traceback.format_exc())
        return False


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Diagnostic ATA test runner")
    parser.add_argument(
        "--feature", default="unscheduled_reboots", help="Feature to test"
    )
    parser.add_argument(
        "--date", default="2025-10-23", help="Compare date (YYYY-MM-DD)"
    )

    args = parser.parse_args()

    success = diagnose_ata(args.feature, args.date)
    sys.exit(0 if success else 1)
