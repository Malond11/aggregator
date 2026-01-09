import os
import sys
import json
from datetime import datetime
import pytest
from unittest.mock import MagicMock

# Ensure project root is importable
_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_CURRENT_DIR, os.pardir, os.pardir))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import CrashesWorkflowCoordinator
from shared.ATA.orchestration.service_registry import ServiceRegistry
from shared.ATA.data_layer.connection_manager import ConnectionManager

def test_crashes_aggregation_end_to_end_local_db():
    """
    End-to-end integration test for crashes aggregation using local MongoDB.
    Verifies that the entire pipeline from fetch to reconstruction works.
    """
    # 1. Setup connection to local DB
    os.environ["MONGODB_URI"] = "mongodb://admin:pass@localhost:27017/release_hound_2_0?authSource=admin"
    os.environ["RELEASE_HOUND_DB_NAME"] = "release_hound_2_0"
    
    connection_manager = ConnectionManager()
    from shared.ATA.data_layer.data_fetcher import DataFetcher
    data_fetcher = DataFetcher(connection_manager)
    
    service_registry = ServiceRegistry()
    service_registry.register_service("data_fetcher", data_fetcher)
    service_registry.register_service("connection_manager", connection_manager)
    
    coordinator = CrashesWorkflowCoordinator(connection_manager, service_registry)
    
    # 2. Get a real VTC entry from the DB
    db = connection_manager.get_database("release_hound_2_0")
    # Use the run_id we verified exists in the daily_metrics collection
    vtc_entry = db.vtc.find_one({"run_id": "rdkv2025-12-03TX061AEIComcast6.6p30s16.6p32s3DateWise"})
        
    assert vtc_entry is not None, "Could not find test VTC entry in local MongoDB"
    
    # Convert ObjectId to string for compatibility
    vtc_entry['_id'] = str(vtc_entry['_id'])
    
    print(f"\nTesting with VTC: {vtc_entry['run_id']}")
    
    # 3. Execute processing
    # Note: process_vtc_entries handles the list
    results = coordinator.process_vtc_entries([vtc_entry], parameters={})
    
    # 4. Verify results
    assert len(results) == 1, "Should produce 1 result document"
    result = results[0]

    # Result should have 'attributes' and 'parameters' according to ATAResultSchema
    assert 'attributes' in result, "Result missing 'attributes'"
    assert 'parameters' in result, "Result missing 'parameters'"

    params = result['parameters']
    assert len(params) > 0, "Should have reconstructed parameters"

    # Check for hierarchical structure (root level should have processes)
    print(f"✓ Successfully processed {len(params)} processes")
    print("✓ Integration test PASSED")


if __name__ == "__main__":
    test_crashes_aggregation_end_to_end_local_db()