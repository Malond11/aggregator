#!/usr/bin/env python3
"""
Local Lambda Platform Emulator

Emulates Lambda platform metrics (duration, memory, cost, efficiency) for local testing.
Sends OTEL logs identical to the ata-platform-monitor extension so Grafana dashboards
work with local test data.

Usage:
    from tests.e2e.local_platform_emulator import run_with_platform_metrics

    response = run_with_platform_metrics(
        lambda_handler,
        event={'feature': 'crashes', 'compare_date': '2025-12-03'},
        context=LocalContext(),
    )

Environment Variables:
    OTEL_EXPORTER_OTLP_ENDPOINT - OTEL collector endpoint (default: http://localhost:4318)
    OTEL_SERVICE_NAME - Service name for logs (default: ata-local)
    EMULATED_MEMORY_SIZE_MB - Simulated Lambda memory (default: 10240)
    EMULATED_TIMEOUT_SECONDS - Simulated Lambda timeout (default: 900)
"""

import os
import sys
import json
import time
import traceback
import urllib.request
import urllib.error
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional
from functools import wraps

# Try to get memory usage (platform-dependent)
try:
    import resource
    def get_memory_mb() -> float:
        """Get current memory usage in MB (Unix/macOS)."""
        usage = resource.getrusage(resource.RUSAGE_SELF)
        # ru_maxrss is in bytes on Linux, kilobytes on macOS
        if sys.platform == 'darwin':
            return usage.ru_maxrss / (1024 * 1024)  # KB to MB
        else:
            return usage.ru_maxrss / 1024  # bytes to MB
except ImportError:
    def get_memory_mb() -> float:
        """Fallback: estimate memory usage."""
        return 512.0  # Default estimate

# Configuration
OTEL_ENDPOINT = os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT', 'http://localhost:4318').rstrip('/')
SERVICE_NAME = os.environ.get('OTEL_SERVICE_NAME', 'ata-local')
ENVIRONMENT = os.environ.get('ENVIRONMENT', 'local-emulated')

# Emulated Lambda configuration
EMULATED_MEMORY_SIZE_MB = int(os.environ.get('EMULATED_MEMORY_SIZE_MB', '10240'))
EMULATED_TIMEOUT_SECONDS = int(os.environ.get('EMULATED_TIMEOUT_SECONDS', '900'))
FUNCTION_NAME = os.environ.get('AWS_LAMBDA_FUNCTION_NAME', 'ata-local-emulated')
FUNCTION_VERSION = os.environ.get('AWS_LAMBDA_FUNCTION_VERSION', '$LOCAL')
AWS_REGION = os.environ.get('AWS_REGION', 'local')

# Lambda pricing (us-east-1)
GB_SECOND_PRICE = 0.0000166667
REQUEST_PRICE = 0.0000002

# ATA context file (same as real extension)
ATA_CONTEXT_FILE = '/tmp/ata_context.json'


def get_ata_context() -> Dict[str, Any]:
    """Read ATA context written by the application."""
    try:
        with open(ATA_CONTEXT_FILE, 'r') as f:
            ctx = json.load(f)
            return ctx if isinstance(ctx, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, PermissionError):
        return {}


def write_ata_context(event: Dict[str, Any], request_id: str) -> None:
    """Write ATA context for correlation (mimics what app.py does)."""
    context = {
        'feature': event.get('feature', 'unknown'),
        'partner': event.get('partner', 'unknown'),
        'platform': event.get('platform', 'unknown'),
        'compare_date': event.get('compare_date', ''),
        'run_id': request_id,
        'store_results': event.get('store_results', False),
    }
    try:
        with open(ATA_CONTEXT_FILE, 'w') as f:
            json.dump(context, f)
    except Exception as e:
        print(f"[Emulator] Warning: Could not write ATA context: {e}")


def send_platform_report(
    duration_ms: float,
    memory_used_mb: float,
    memory_size_mb: int,
    request_id: str,
    cold_start: bool = True,
    init_duration_ms: float = 0,
    success: bool = True,
    error_message: Optional[str] = None,
) -> None:
    """
    Send emulated platform.report to OTEL endpoint.

    Generates the same payload as ata-platform-monitor extension.
    """
    timestamp = datetime.now(timezone.utc).isoformat()

    # Calculate derived metrics (same logic as extension)
    billed_duration_ms = ((int(duration_ms) // 100) + 1) * 100  # Round up to 100ms

    memory_utilization = round((memory_used_mb / memory_size_mb) * 100, 2) if memory_size_mb > 0 else 0
    memory_headroom_mb = memory_size_mb - memory_used_mb
    memory_headroom_percent = round((memory_headroom_mb / memory_size_mb) * 100, 2) if memory_size_mb > 0 else 0

    timeout_limit_ms = EMULATED_TIMEOUT_SECONDS * 1000
    timeout_headroom_ms = timeout_limit_ms - duration_ms
    timeout_proximity_percent = round((duration_ms / timeout_limit_ms) * 100, 2) if timeout_limit_ms > 0 else 0

    gb_seconds = (billed_duration_ms / 1000) * (memory_size_mb / 1024)
    estimated_cost = (gb_seconds * GB_SECOND_PRICE) + REQUEST_PRICE

    # Efficiency score (same formula as extension)
    duration_efficiency = (duration_ms / billed_duration_ms) * 100 if billed_duration_ms > 0 else 100
    memory_efficiency = (memory_used_mb / memory_size_mb) * 100 if memory_size_mb > 0 else 0
    efficiency_score = round((duration_efficiency * 0.5) + (memory_efficiency * 0.5), 2)

    # Get ATA context for correlation
    ata_ctx = get_ata_context()

    # Build attributes list (OTLP format)
    attributes = [
        {'key': 'log_type', 'value': {'stringValue': 'lambda_platform'}},
        {'key': 'event_kind', 'value': {'stringValue': 'event'}},
        {'key': 'event_category', 'value': {'stringValue': 'observability'}},
        {'key': 'lambda_event_type', 'value': {'stringValue': 'platform.report'}},
        {'key': 'lambda_function_name', 'value': {'stringValue': FUNCTION_NAME}},
        {'key': 'lambda_function_version', 'value': {'stringValue': FUNCTION_VERSION}},
        {'key': 'lambda_region', 'value': {'stringValue': AWS_REGION}},
        {'key': 'lambda_request_id', 'value': {'stringValue': request_id}},
        {'key': 'aws_request_id', 'value': {'stringValue': request_id}},
        {'key': 'emulated', 'value': {'boolValue': True}},  # Mark as emulated

        # Core metrics
        {'key': 'lambda_duration_ms', 'value': {'doubleValue': float(duration_ms)}},
        {'key': 'lambda_billed_duration_ms', 'value': {'doubleValue': float(billed_duration_ms)}},
        {'key': 'lambda_memory_size_mb', 'value': {'intValue': int(memory_size_mb)}},
        {'key': 'lambda_max_memory_used_mb', 'value': {'intValue': int(memory_used_mb)}},

        # Cold start
        {'key': 'lambda_cold_start', 'value': {'boolValue': cold_start}},

        # Memory metrics
        {'key': 'lambda_memory_utilization_percent', 'value': {'doubleValue': memory_utilization}},
        {'key': 'lambda_memory_headroom_mb', 'value': {'intValue': int(memory_headroom_mb)}},
        {'key': 'lambda_memory_headroom_percent', 'value': {'doubleValue': memory_headroom_percent}},

        # Timeout metrics
        {'key': 'lambda_timeout_limit_ms', 'value': {'doubleValue': float(timeout_limit_ms)}},
        {'key': 'lambda_timeout_headroom_ms', 'value': {'doubleValue': float(timeout_headroom_ms)}},
        {'key': 'lambda_timeout_proximity_percent', 'value': {'doubleValue': timeout_proximity_percent}},

        # Cost metrics
        {'key': 'lambda_gb_seconds', 'value': {'doubleValue': round(gb_seconds, 6)}},
        {'key': 'lambda_estimated_cost_usd', 'value': {'doubleValue': round(estimated_cost, 10)}},

        # Efficiency
        {'key': 'lambda_efficiency_score', 'value': {'doubleValue': efficiency_score}},

        # Outcome
        {'key': 'event_outcome', 'value': {'stringValue': 'success' if success else 'failure'}},
    ]

    # Add cold start init duration if applicable
    if cold_start and init_duration_ms > 0:
        attributes.append({'key': 'lambda_init_duration_ms', 'value': {'doubleValue': float(init_duration_ms)}})

    # Near timeout warning
    if timeout_proximity_percent > 80:
        attributes.append({'key': 'lambda_near_timeout', 'value': {'boolValue': True}})

    # Add ATA context fields
    if ata_ctx.get('feature'):
        attributes.append({'key': 'feature', 'value': {'stringValue': str(ata_ctx['feature'])}})
    if ata_ctx.get('partner'):
        attributes.append({'key': 'partner', 'value': {'stringValue': str(ata_ctx['partner'])}})
    if ata_ctx.get('platform'):
        attributes.append({'key': 'platform', 'value': {'stringValue': str(ata_ctx['platform'])}})
    if ata_ctx.get('compare_date'):
        attributes.append({'key': 'compare_date', 'value': {'stringValue': str(ata_ctx['compare_date'])}})
    if ata_ctx.get('run_id'):
        attributes.append({'key': 'run_id', 'value': {'stringValue': str(ata_ctx['run_id'])}})

    # Add error info if failed
    if not success and error_message:
        attributes.append({'key': 'error_message', 'value': {'stringValue': error_message}})

    # Format message
    feature_str = f" [{ata_ctx.get('feature', 'unknown')}]" if ata_ctx.get('feature') else ""
    message = f"Lambda{feature_str} completed: {duration_ms:.2f}ms, Memory: {memory_used_mb:.0f}/{memory_size_mb}MB (emulated)"

    # Build OTEL log payload
    log_payload = {
        'resourceLogs': [{
            'resource': {
                'attributes': [
                    {'key': 'service.name', 'value': {'stringValue': SERVICE_NAME}},
                    {'key': 'service.environment', 'value': {'stringValue': ENVIRONMENT}},
                    {'key': 'service.type', 'value': {'stringValue': 'lambda'}},
                    {'key': 'cloud.region', 'value': {'stringValue': AWS_REGION}},
                    {'key': 'faas.name', 'value': {'stringValue': FUNCTION_NAME}},
                    {'key': 'faas.version', 'value': {'stringValue': FUNCTION_VERSION}},
                ]
            },
            'scopeLogs': [{
                'scope': {'name': 'lambda-platform-emulator', 'version': '1.0.0'},
                'logRecords': [{
                    'timeUnixNano': str(int(datetime.now(timezone.utc).timestamp() * 1e9)),
                    'severityText': 'INFO',
                    'severityNumber': 9,
                    'body': {'stringValue': message},
                    'attributes': attributes
                }]
            }]
        }]
    }

    # Send to OTEL endpoint
    try:
        data = json.dumps(log_payload).encode('utf-8')
        req = urllib.request.Request(
            f'{OTEL_ENDPOINT}/v1/logs',
            data=data,
            headers={'Content-Type': 'application/json'},
            method='POST'
        )

        with urllib.request.urlopen(req, timeout=5) as response:
            if response.status >= 400:
                print(f"[Emulator] OTEL error: {response.status}")
            else:
                print(f"[Emulator] Platform metrics sent to OTEL (HTTP {response.status})")
                print(f"[Emulator]   Duration: {duration_ms:.2f}ms | Memory: {memory_used_mb:.0f}/{memory_size_mb}MB")
                print(f"[Emulator]   Cost: ${estimated_cost:.8f} | Efficiency: {efficiency_score:.1f}%")

    except urllib.error.URLError as e:
        print(f"[Emulator] Failed to send platform metrics: {e.reason}")
    except Exception as e:
        print(f"[Emulator] Error sending platform metrics: {e}")


def send_platform_fault(
    request_id: str,
    error_message: str,
    error_type: str = 'UnknownError',
    is_timeout: bool = False,
    is_oom: bool = False,
) -> None:
    """Send emulated platform.fault event to OTEL endpoint."""
    ata_ctx = get_ata_context()

    # Determine fault type
    if is_timeout:
        fault_type = 'timeout'
    elif is_oom:
        fault_type = 'oom'
    else:
        fault_type = 'error'

    attributes = [
        {'key': 'log_type', 'value': {'stringValue': 'lambda_platform'}},
        {'key': 'event_kind', 'value': {'stringValue': 'event'}},
        {'key': 'event_category', 'value': {'stringValue': 'observability'}},
        {'key': 'lambda_event_type', 'value': {'stringValue': 'platform.fault'}},
        {'key': 'lambda_function_name', 'value': {'stringValue': FUNCTION_NAME}},
        {'key': 'lambda_request_id', 'value': {'stringValue': request_id}},
        {'key': 'emulated', 'value': {'boolValue': True}},
        {'key': 'lambda_timed_out', 'value': {'boolValue': is_timeout}},
        {'key': 'lambda_oom', 'value': {'boolValue': is_oom}},
        {'key': 'lambda_fault_type', 'value': {'stringValue': fault_type}},
        {'key': 'event_outcome', 'value': {'stringValue': 'failure'}},
        {'key': 'error_message', 'value': {'stringValue': error_message}},
        {'key': 'error_type', 'value': {'stringValue': error_type}},
    ]

    # Add ATA context
    if ata_ctx.get('feature'):
        attributes.append({'key': 'feature', 'value': {'stringValue': str(ata_ctx['feature'])}})
    if ata_ctx.get('run_id'):
        attributes.append({'key': 'run_id', 'value': {'stringValue': str(ata_ctx['run_id'])}})

    feature_str = f" [{ata_ctx.get('feature', 'unknown')}]" if ata_ctx.get('feature') else ""
    message = f"Lambda{feature_str} fault: {error_message} (emulated)"

    log_payload = {
        'resourceLogs': [{
            'resource': {
                'attributes': [
                    {'key': 'service.name', 'value': {'stringValue': SERVICE_NAME}},
                    {'key': 'service.environment', 'value': {'stringValue': ENVIRONMENT}},
                ]
            },
            'scopeLogs': [{
                'scope': {'name': 'lambda-platform-emulator', 'version': '1.0.0'},
                'logRecords': [{
                    'timeUnixNano': str(int(datetime.now(timezone.utc).timestamp() * 1e9)),
                    'severityText': 'ERROR',
                    'severityNumber': 17,
                    'body': {'stringValue': message},
                    'attributes': attributes
                }]
            }]
        }]
    }

    try:
        data = json.dumps(log_payload).encode('utf-8')
        req = urllib.request.Request(
            f'{OTEL_ENDPOINT}/v1/logs',
            data=data,
            headers={'Content-Type': 'application/json'},
            method='POST'
        )

        with urllib.request.urlopen(req, timeout=5) as response:
            print(f"[Emulator] Platform fault sent to OTEL: {fault_type}")

    except Exception as e:
        print(f"[Emulator] Error sending platform fault: {e}")


def run_with_platform_metrics(
    handler: Callable,
    event: Dict[str, Any],
    context: Any,
    memory_size_mb: int = EMULATED_MEMORY_SIZE_MB,
    simulate_cold_start: bool = True,
    init_duration_ms: float = 500.0,
) -> Dict[str, Any]:
    """
    Run a Lambda handler with emulated platform metrics.

    Wraps the handler, measures execution time and memory, then sends
    platform.report (or platform.fault) to OTEL endpoint.

    Args:
        handler: Lambda handler function (lambda_handler)
        event: Lambda event dict
        context: Lambda context object
        memory_size_mb: Emulated memory size (default: 10240MB)
        simulate_cold_start: Whether to simulate cold start (default: True)
        init_duration_ms: Simulated init duration for cold start (default: 500ms)

    Returns:
        Handler response dict
    """
    request_id = getattr(context, 'aws_request_id', f'local-{int(time.time())}')

    # Write ATA context for correlation
    write_ata_context(event, request_id)

    print(f"\n{'='*60}")
    print(f"[Emulator] Starting Lambda execution (emulated)")
    print(f"[Emulator] Request ID: {request_id}")
    print(f"[Emulator] Feature: {event.get('feature', 'unknown')}")
    print(f"[Emulator] Memory: {memory_size_mb}MB | Timeout: {EMULATED_TIMEOUT_SECONDS}s")
    print(f"{'='*60}\n")

    # Measure initial memory
    memory_before = get_memory_mb()

    # Execute handler
    start_time = time.perf_counter()
    success = True
    error_message = None
    response = {}

    try:
        response = handler(event, context)

        # Check for error status in response
        status_code = response.get('statusCode', 200)
        if status_code >= 500:
            success = False
            body = response.get('body', '{}')
            if isinstance(body, str):
                try:
                    body = json.loads(body)
                except:
                    pass
            error_message = body.get('error', f'HTTP {status_code}') if isinstance(body, dict) else str(body)

    except Exception as e:
        success = False
        error_message = f"{type(e).__name__}: {str(e)}"
        response = {
            'statusCode': 500,
            'body': json.dumps({'error': error_message})
        }
        traceback.print_exc()

    end_time = time.perf_counter()
    duration_ms = (end_time - start_time) * 1000

    # Measure peak memory (approximate)
    memory_after = get_memory_mb()
    memory_used_mb = max(memory_after, memory_before + 50)  # Add baseline

    print(f"\n{'='*60}")
    print(f"[Emulator] Execution completed")
    print(f"[Emulator] Duration: {duration_ms:.2f}ms")
    print(f"[Emulator] Memory used: ~{memory_used_mb:.0f}MB")
    print(f"[Emulator] Success: {success}")
    print(f"{'='*60}\n")

    # Send platform metrics
    if success:
        send_platform_report(
            duration_ms=duration_ms,
            memory_used_mb=memory_used_mb,
            memory_size_mb=memory_size_mb,
            request_id=request_id,
            cold_start=simulate_cold_start,
            init_duration_ms=init_duration_ms if simulate_cold_start else 0,
            success=True,
        )
    else:
        # Send both fault and report
        send_platform_fault(
            request_id=request_id,
            error_message=error_message or 'Unknown error',
            is_timeout='timeout' in (error_message or '').lower(),
            is_oom='memory' in (error_message or '').lower(),
        )
        send_platform_report(
            duration_ms=duration_ms,
            memory_used_mb=memory_used_mb,
            memory_size_mb=memory_size_mb,
            request_id=request_id,
            cold_start=simulate_cold_start,
            init_duration_ms=init_duration_ms if simulate_cold_start else 0,
            success=False,
            error_message=error_message,
        )

    return response


# Convenience class for local context
class LocalLambdaContext:
    """Mock Lambda context for local testing."""

    def __init__(
        self,
        function_name: str = 'ata-local-emulated',
        memory_limit_in_mb: int = 10240,
        request_id: Optional[str] = None,
    ):
        self.function_name = function_name
        self.memory_limit_in_mb = memory_limit_in_mb
        self.aws_request_id = request_id or f'local-{int(time.time())}-{os.getpid()}'
        self.invoked_function_arn = f'arn:aws:lambda:local:000000000000:function:{function_name}'
        self.function_version = '$LOCAL'
        self.log_group_name = f'/aws/lambda/{function_name}'
        self.log_stream_name = 'local-stream'

    def get_remaining_time_in_millis(self) -> int:
        return EMULATED_TIMEOUT_SECONDS * 1000


if __name__ == '__main__':
    """Test the emulator with a simple handler."""

    def test_handler(event, context):
        print(f"Handler executing with event: {event}")
        time.sleep(0.5)  # Simulate work
        return {'statusCode': 200, 'body': json.dumps({'message': 'success'})}

    # Test
    ctx = LocalLambdaContext()
    event = {'feature': 'test', 'compare_date': '2025-12-03'}

    response = run_with_platform_metrics(test_handler, event, ctx)
    print(f"\nResponse: {response}")
