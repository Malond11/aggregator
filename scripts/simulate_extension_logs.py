#!/usr/bin/env python3
"""
Simulate Lambda Extension Platform Logs Locally

Mimics what the real ata-platform-monitor extension does:
1. Reads /tmp/ata_context.json (beacon file written by app.py)
2. Generates mock platform events (platform.report, platform.fault)
3. Sends to OTEL endpoint using OTLP/HTTP logs protocol
4. Verifies logs appear in Elasticsearch

Usage:
    # After running run_ata_local.py:
    python scripts/simulate_extension_logs.py

    # Or with custom beacon file:
    python scripts/simulate_extension_logs.py --beacon /tmp/custom_context.json

    # Generate specific event types:
    python scripts/simulate_extension_logs.py --event report
    python scripts/simulate_extension_logs.py --event timeout
    python scripts/simulate_extension_logs.py --event oom
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests
from dotenv import load_dotenv

# Load environment
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(os.path.join(PROJECT_ROOT, ".env.local-otel"))

# OTEL configuration
OTEL_ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
OTEL_HEADERS = {}
headers_env = os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "")
if headers_env:
    for pair in headers_env.split(","):
        if "=" in pair:
            key, value = pair.split("=", 1)
            OTEL_HEADERS[key.strip()] = value.strip()

# Elasticsearch configuration (for verification)
ES_ENDPOINT = os.environ.get("ELASTICSEARCH_ENDPOINT", "http://localhost:9200")
ES_INDEX = os.environ.get("ES_INDEX", "ata-logs")

# Lambda pricing (us-east-1)
GB_SECOND_PRICE = 0.0000166667
REQUEST_PRICE = 0.0000002


def read_beacon_file(beacon_path: str = "/tmp/ata_context.json") -> Dict[str, Any]:
    """Read ATA context from beacon file."""
    try:
        with open(beacon_path, "r") as f:
            return json.load(f)
    except FileNotFoundError:
        print(f"⚠️  Beacon file not found: {beacon_path}")
        print("   Run run_ata_local.py first to generate the beacon file.")
        return {}
    except json.JSONDecodeError as e:
        print(f"❌ Invalid JSON in beacon file: {e}")
        return {}


def generate_platform_report(
    ata_context: Dict[str, Any],
    duration_ms: float = 45000.0,
    memory_size_mb: int = 10240,
    memory_used_mb: int = 2048,
) -> Dict[str, Any]:
    """Generate a mock platform.report event."""
    
    billed_duration_ms = ((duration_ms // 100) + 1) * 100  # Round up to 100ms
    
    # Calculate derived metrics
    memory_utilization = round((memory_used_mb / memory_size_mb) * 100, 2)
    memory_headroom_mb = memory_size_mb - memory_used_mb
    memory_headroom_percent = round((memory_headroom_mb / memory_size_mb) * 100, 2)
    
    # Timeout proximity (assume 300s timeout)
    timeout_limit_ms = 300000
    timeout_headroom_ms = timeout_limit_ms - duration_ms
    timeout_proximity_percent = round((duration_ms / timeout_limit_ms) * 100, 2)
    
    # Cost estimation
    gb_seconds = (billed_duration_ms / 1000) * (memory_size_mb / 1024)
    estimated_cost = (gb_seconds * GB_SECOND_PRICE) + REQUEST_PRICE
    
    # Efficiency score
    duration_efficiency = (duration_ms / billed_duration_ms) * 100
    memory_efficiency = (memory_used_mb / memory_size_mb) * 100
    efficiency_score = round((duration_efficiency * 0.5) + (memory_efficiency * 0.5), 2)
    
    # Build attributes (using underscore naming to match extension)
    attributes = [
        {"key": "log_type", "value": {"stringValue": "lambda_platform"}},
        {"key": "event_kind", "value": {"stringValue": "event"}},
        {"key": "event_category", "value": {"stringValue": "observability"}},
        {"key": "lambda_event_type", "value": {"stringValue": "platform.report"}},
        {"key": "lambda_function_name", "value": {"stringValue": "ata-local"}},
        {"key": "lambda_region", "value": {"stringValue": "us-east-1"}},
        {"key": "lambda_request_id", "value": {"stringValue": ata_context.get("request_id", "local-req-123")}},
        {"key": "aws_request_id", "value": {"stringValue": ata_context.get("request_id", "local-req-123")}},
        
        # ATA context (flat naming)
        {"key": "feature", "value": {"stringValue": str(ata_context.get("feature", "unknown"))}},
        {"key": "partner", "value": {"stringValue": str(ata_context.get("partner", "local"))}},
        {"key": "platform", "value": {"stringValue": str(ata_context.get("platform", "local"))}},
        {"key": "compare_date", "value": {"stringValue": str(ata_context.get("compare_date", "2025-12-19"))}},
        {"key": "run_id", "value": {"stringValue": str(ata_context.get("run_id", "local-run"))}},
        
        # Core metrics
        {"key": "lambda_duration_ms", "value": {"doubleValue": duration_ms}},
        {"key": "lambda_billed_duration_ms", "value": {"doubleValue": billed_duration_ms}},
        {"key": "lambda_memory_size_mb", "value": {"intValue": memory_size_mb}},
        {"key": "lambda_max_memory_used_mb", "value": {"intValue": memory_used_mb}},
        {"key": "lambda_memory_utilization_percent", "value": {"doubleValue": memory_utilization}},
        {"key": "lambda_cold_start", "value": {"boolValue": False}},
        
        # Derived metrics
        {"key": "lambda_memory_headroom_mb", "value": {"intValue": memory_headroom_mb}},
        {"key": "lambda_memory_headroom_percent", "value": {"doubleValue": memory_headroom_percent}},
        {"key": "lambda_timeout_limit_ms", "value": {"doubleValue": float(timeout_limit_ms)}},
        {"key": "lambda_timeout_headroom_ms", "value": {"doubleValue": timeout_headroom_ms}},
        {"key": "lambda_timeout_proximity_percent", "value": {"doubleValue": timeout_proximity_percent}},
        {"key": "lambda_estimated_cost_usd", "value": {"doubleValue": round(estimated_cost, 10)}},
        {"key": "lambda_gb_seconds", "value": {"doubleValue": round(gb_seconds, 6)}},
        {"key": "lambda_efficiency_score", "value": {"doubleValue": efficiency_score}},
        
        # Outcome
        {"key": "event_outcome", "value": {"stringValue": "success"}},
    ]
    
    feature_str = f" [{ata_context.get('feature', 'unknown')}]" if ata_context.get('feature') else ""
    message = f"Lambda{feature_str} completed: {duration_ms:.2f}ms, Memory: {memory_used_mb}/{memory_size_mb}MB"
    
    return build_otlp_log(attributes, message, "INFO")


def generate_platform_timeout(ata_context: Dict[str, Any]) -> Dict[str, Any]:
    """Generate a mock platform.fault event (timeout)."""
    
    attributes = [
        {"key": "log_type", "value": {"stringValue": "lambda_platform"}},
        {"key": "event_kind", "value": {"stringValue": "event"}},
        {"key": "event_category", "value": {"stringValue": "observability"}},
        {"key": "lambda_event_type", "value": {"stringValue": "platform.fault"}},
        {"key": "lambda_function_name", "value": {"stringValue": "ata-local"}},
        {"key": "lambda_region", "value": {"stringValue": "us-east-1"}},
        {"key": "lambda_request_id", "value": {"stringValue": ata_context.get("request_id", "local-req-123")}},
        {"key": "aws_request_id", "value": {"stringValue": ata_context.get("request_id", "local-req-123")}},
        
        # ATA context
        {"key": "feature", "value": {"stringValue": str(ata_context.get("feature", "unknown"))}},
        {"key": "partner", "value": {"stringValue": str(ata_context.get("partner", "local"))}},
        {"key": "platform", "value": {"stringValue": str(ata_context.get("platform", "local"))}},
        {"key": "run_id", "value": {"stringValue": str(ata_context.get("run_id", "local-run"))}},
        
        # Fault classification
        {"key": "lambda_timed_out", "value": {"boolValue": True}},
        {"key": "lambda_oom", "value": {"boolValue": False}},
        {"key": "lambda_fault_type", "value": {"stringValue": "timeout"}},
        {"key": "error_message", "value": {"stringValue": "Task timed out after 300.00 seconds"}},
        {"key": "error_type", "value": {"stringValue": "Runtime.ExitError"}},
        {"key": "event_outcome", "value": {"stringValue": "failure"}},
    ]
    
    feature_str = f" [{ata_context.get('feature', 'unknown')}]" if ata_context.get('feature') else ""
    message = f"Lambda{feature_str} fault: Task timed out after 300.00 seconds"
    
    return build_otlp_log(attributes, message, "ERROR")


def generate_platform_oom(ata_context: Dict[str, Any]) -> Dict[str, Any]:
    """Generate a mock platform.fault event (OOM)."""
    
    attributes = [
        {"key": "log_type", "value": {"stringValue": "lambda_platform"}},
        {"key": "event_kind", "value": {"stringValue": "event"}},
        {"key": "event_category", "value": {"stringValue": "observability"}},
        {"key": "lambda_event_type", "value": {"stringValue": "platform.fault"}},
        {"key": "lambda_function_name", "value": {"stringValue": "ata-local"}},
        {"key": "lambda_region", "value": {"stringValue": "us-east-1"}},
        {"key": "lambda_request_id", "value": {"stringValue": ata_context.get("request_id", "local-req-123")}},
        {"key": "aws_request_id", "value": {"stringValue": ata_context.get("request_id", "local-req-123")}},
        
        # ATA context
        {"key": "feature", "value": {"stringValue": str(ata_context.get("feature", "unknown"))}},
        {"key": "partner", "value": {"stringValue": str(ata_context.get("partner", "local"))}},
        {"key": "platform", "value": {"stringValue": str(ata_context.get("platform", "local"))}},
        {"key": "run_id", "value": {"stringValue": str(ata_context.get("run_id", "local-run"))}},
        
        # Fault classification
        {"key": "lambda_timed_out", "value": {"boolValue": False}},
        {"key": "lambda_oom", "value": {"boolValue": True}},
        {"key": "lambda_fault_type", "value": {"stringValue": "oom"}},
        {"key": "error_message", "value": {"stringValue": "Runtime exited with error: signal: killed (SIGKILL)"}},
        {"key": "error_type", "value": {"stringValue": "Runtime.ExitError"}},
        {"key": "event_outcome", "value": {"stringValue": "failure"}},
    ]
    
    feature_str = f" [{ata_context.get('feature', 'unknown')}]" if ata_context.get('feature') else ""
    message = f"Lambda{feature_str} fault: Runtime exited with error: signal: killed (SIGKILL)"
    
    return build_otlp_log(attributes, message, "ERROR")


def build_otlp_log(attributes: List[Dict], message: str, severity: str) -> Dict[str, Any]:
    """Build OTLP log payload."""
    
    severity_map = {"INFO": 9, "ERROR": 17, "DEBUG": 5}
    
    return {
        "resourceLogs": [{
            "resource": {
                "attributes": [
                    {"key": "service.name", "value": {"stringValue": "ata-local"}},
                    {"key": "service.namespace", "value": {"stringValue": "ata-dev"}},
                    {"key": "service.type", "value": {"stringValue": "lambda"}},
                ]
            },
            "scopeLogs": [{
                "scope": {"name": "lambda-platform-extension-simulator", "version": "1.0.0"},
                "logRecords": [{
                    "timeUnixNano": str(int(time.time() * 1e9)),
                    "severityText": severity,
                    "severityNumber": severity_map.get(severity, 9),
                    "body": {"stringValue": message},
                    "attributes": attributes
                }]
            }]
        }]
    }


def send_to_otel(payload: Dict[str, Any]) -> bool:
    """Send log to OTEL endpoint."""
    
    endpoint = f"{OTEL_ENDPOINT.rstrip('/')}/v1/logs"
    headers = {"Content-Type": "application/json"}
    headers.update(OTEL_HEADERS)
    
    try:
        response = requests.post(endpoint, json=payload, headers=headers, timeout=5)
        if response.status_code in (200, 202):
            print(f"✅ Sent to OTEL: {response.status_code}")
            return True
        else:
            print(f"❌ OTEL error: {response.status_code} - {response.text}")
            return False
    except requests.exceptions.ConnectionError:
        print(f"❌ Cannot connect to OTEL endpoint: {endpoint}")
        print("   Make sure your local OTEL collector is running.")
        return False
    except Exception as e:
        print(f"❌ Failed to send to OTEL: {e}")
        return False


def verify_in_es(ata_context: Dict[str, Any], wait_seconds: int = 5) -> bool:
    """Verify logs appear in Elasticsearch."""
    
    print(f"\n⏳ Waiting {wait_seconds}s for ES indexing...")
    time.sleep(wait_seconds)
    
    run_id = ata_context.get("run_id", "local-run")
    
    try:
        # Search for platform logs with this run_id (use match query for text fields)
        search_endpoint = f"{ES_ENDPOINT}/{ES_INDEX}/_search"
        query = {
            "query": {
                "bool": {
                    "must": [
                        {"term": {"Attributes.log_type": "lambda_platform"}},
                        {"match": {"Attributes.run_id": run_id}}
                    ]
                }
            },
            "size": 10,
            "sort": [{"@timestamp": "desc"}]
        }
        
        response = requests.post(search_endpoint, json=query, timeout=5)
        if response.status_code != 200:
            print(f"❌ ES query failed: {response.status_code}")
            print(f"   Response: {response.text[:200]}")
            return False
        
        results = response.json()
        hit_count = results.get("hits", {}).get("total", {}).get("value", 0)
        
        if hit_count > 0:
            print(f"✅ Found {hit_count} platform log(s) in ES!")
            print(f"\n📊 ES Query to view:")
            print(f'   Attributes.log_type:lambda_platform AND Attributes.run_id:"{run_id}"')
            
            # Show first result
            first_hit = results["hits"]["hits"][0]["_source"]
            attrs = first_hit.get("Attributes", {})
            print(f"\n📝 Sample log attributes:")
            for key in sorted(list(attrs.keys())[:15]):
                value = attrs[key]
                if isinstance(value, (int, float, bool, str)):
                    print(f"   {key}: {value}")
            
            return True
        else:
            print(f"❌ No platform logs found for run_id: {run_id}")
            
            # Try a broader query to see if ANY platform logs exist
            broad_query = {"query": {"term": {"Attributes.log_type": "lambda_platform"}}, "size": 1}
            broad_response = requests.post(search_endpoint, json=broad_query, timeout=5)
            if broad_response.status_code == 200:
                broad_results = broad_response.json()
                total = broad_results.get("hits", {}).get("total", {}).get("value", 0)
                print(f"\n🔍 Debug: Found {total} total platform logs in ES (different run_id)")
                if total > 0:
                    sample = broad_results["hits"]["hits"][0]["_source"]
                    sample_run_id = sample.get("Attributes", {}).get("run_id")
                    print(f"   Sample run_id: {sample_run_id}")
                    print(f"   Expected run_id: {run_id}")
            
            print(f"\n🔍 Manual query:")
            print(f'   curl "{ES_ENDPOINT}/{ES_INDEX}/_search?q=Attributes.log_type:lambda_platform&pretty"')
            return False
            
    except requests.exceptions.ConnectionError:
        print(f"❌ Cannot connect to ES: {ES_ENDPOINT}")
        print("   Make sure Elasticsearch is running.")
        return False
    except Exception as e:
        print(f"❌ Failed to query ES: {e}")
        import traceback
        traceback.print_exc()
        return False


def main():
    parser = argparse.ArgumentParser(description="Simulate Lambda extension platform logs locally")
    parser.add_argument("--beacon", default="/tmp/ata_context.json", help="Path to beacon file")
    parser.add_argument("--event", default="all", choices=["all", "report", "timeout", "oom"],
                       help="Event type to generate")
    parser.add_argument("--skip-verify", action="store_true", help="Skip ES verification")
    args = parser.parse_args()
    
    print("=" * 70)
    print("Lambda Extension Simulator")
    print("=" * 70)
    
    # Read beacon file
    print(f"\n1️⃣  Reading beacon file: {args.beacon}")
    ata_context = read_beacon_file(args.beacon)
    
    if not ata_context:
        print("\n⚠️  No ATA context available. Using defaults.")
        ata_context = {
            "feature": "test_feature",
            "partner": "local",
            "platform": "local",
            "compare_date": datetime.now().strftime("%Y-%m-%d"),
            "run_id": f"local-{int(time.time())}",
            "request_id": "local-req-123"
        }
    else:
        print(f"   ✅ Feature: {ata_context.get('feature')}")
        print(f"   ✅ Partner: {ata_context.get('partner')}")
        print(f"   ✅ Run ID: {ata_context.get('run_id')}")
    
    # Generate events
    print(f"\n2️⃣  Generating platform event(s): {args.event}")
    events = []
    
    if args.event in ("all", "report"):
        events.append(("platform.report", generate_platform_report(ata_context)))
    
    if args.event in ("all", "timeout"):
        events.append(("platform.fault (timeout)", generate_platform_timeout(ata_context)))
    
    if args.event in ("all", "oom"):
        events.append(("platform.fault (OOM)", generate_platform_oom(ata_context)))
    
    # Send to OTEL
    print(f"\n3️⃣  Sending to OTEL endpoint: {OTEL_ENDPOINT}")
    success_count = 0
    for event_name, payload in events:
        print(f"\n   Event: {event_name}")
        if send_to_otel(payload):
            success_count += 1
    
    if success_count == 0:
        print("\n❌ All OTEL sends failed. Check your OTEL collector.")
        sys.exit(1)
    
    # Verify in ES
    if not args.skip_verify:
        print(f"\n4️⃣  Verifying in Elasticsearch: {ES_ENDPOINT}")
        if verify_in_es(ata_context):
            print("\n🎉 SUCCESS! Platform logs are working correctly.")
        else:
            print("\n⚠️  Logs sent to OTEL but not found in ES.")
            print("   Check OTEL collector → ES pipeline.")
            sys.exit(1)
    else:
        print("\n⏭️  Skipping ES verification (--skip-verify)")
    
    print("\n" + "=" * 70)


if __name__ == "__main__":
    main()
