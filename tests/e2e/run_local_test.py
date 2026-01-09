#!/usr/bin/env python3
"""Local test runner with platform emulator."""
import os
import json
import sys

# Add project root and OTEL layer to path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OTEL_LAYER_PATH = os.path.join(PROJECT_ROOT, 'layers', 'otel-generic-lambda-LAYER-v2', 'python')

sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, OTEL_LAYER_PATH)

# Set environment before imports - OTEL LAYER ENABLED
os.environ['MONGODB_URI'] = 'mongodb://admin:pass@localhost:27017'
os.environ['ATA_COLLECTION_NAME'] = 'automated_threshold_analysis'
os.environ['VTC_USE_STRING_DATES'] = 'true'
os.environ['OTEL_LAYER_ENABLED'] = 'true'  # Enable OTEL layer
os.environ['ENABLE_MARKER_OTEL_EXPORT'] = 'true'  # Enable marker result logs with log_type=marker_result
os.environ['OTEL_EXPORTER_OTLP_ENDPOINT'] = 'http://localhost:4318'
os.environ['OTEL_SERVICE_NAME'] = 'ata-all-issues-local'
os.environ['LOG_LEVEL'] = 'INFO'

from local_platform_emulator import run_with_platform_metrics, LocalLambdaContext
from src.app import lambda_handler

event = {
    'feature': 'all_issues_error_compare',
    'compare_date': '2025-12-03',
    'partner': 'Comcast',
    'platform': 'rdkv',
    'store_results': True  # Enable to trigger OTEL marker export
}

ctx = LocalLambdaContext(function_name='ata-all-issues-local')
print('Running ATA analysis with platform emulator...')
response = run_with_platform_metrics(lambda_handler, event, ctx)

print('\n=== RESPONSE ===')
print(f'Status: {response.get("statusCode")}')
body = json.loads(response.get('body', '{}'))
if body.get('error'):
    print(f'Error: {body.get("error")}')
    print(f'Details: {body.get("details", "")}')
else:
    summary = body.get('analysis_summary', {})
    print(f'Analysis Status: {summary.get("status")}')
    print(f'Total results: {summary.get("total_results")}')
    print(f'VTC count: {summary.get("vtc_count")}')
