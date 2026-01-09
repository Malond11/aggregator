import time
import tracemalloc
import unittest
from unittest.mock import MagicMock, patch
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import CrashesWorkflowCoordinator
from shared.ATA.orchestration.service_registry import ServiceRegistry

class BenchmarkCrashes:
    def __init__(self):
        self.mock_connection_manager = MagicMock()
        self.mock_service_registry = MagicMock(spec=ServiceRegistry)
        self.mock_data_fetcher = MagicMock()
        
        # Setup ServiceRegistry to return mocks
        self.mock_service_registry.get_service.side_effect = self._get_service_side_effect
        
    def _get_service_side_effect(self, service_name):
        if service_name == "data_fetcher":
            return self.mock_data_fetcher
        return MagicMock()

    def generate_large_dataset(self, num_records=10000, version="1.0.0"):
        """Generates a large synthetic dataset of crash metrics."""
        data = []
        base_date = datetime.now()
        
        # Generate random data
        dates = [base_date - timedelta(days=x) for x in range(7)]
        markers = [f"Marker_{i}" for i in range(100)]
        signatures = [f"Signature_{i}" for i in range(500)]
        
        for _ in range(num_records):
            doc = {
                "metrics_date": np.random.choice(dates).strftime("%Y-%m-%d"),
                "attributes": {
                    "imageName": version,
                    "partner": "Comcast",
                    "xconf_group": "GroupA"
                },
                "parameters": {
                    "crashes": {
                        "metrics": {
                            "device_reported": 100,
                            "total_reported": 1000
                        },
                        "levelone": [
                            {
                                "parameter": np.random.choice(markers),
                                "metrics": {
                                    "device_reported": np.random.randint(1, 100),
                                    "total_reported": 1000
                                },
                                "leveltwo": [
                                    {
                                        "parameter": np.random.choice(signatures),
                                        "metrics": {
                                            "count": np.random.randint(1, 100),
                                            "device_reported": np.random.randint(1, 50),
                                            "total_reported": 1000
                                        }
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
            data.append(doc)
            
        return data

    def generate_aggregated_dataset(self, num_records=1000, version="1.0.0"):
        """Generates a synthetic aggregated dataset."""
        data = []
        markers = [f"Marker_{i}" for i in range(100)]
        
        for _ in range(num_records):
            marker = np.random.choice(markers)
            path = marker
            level = 0
            
            # Simulate hierarchy
            if np.random.random() > 0.5:
                path += f"/Signature_{np.random.randint(0, 100)}"
                level = 1
                
            doc = {
                "metric_path": path,
                "hierarchy_level": level,
                "metric_level": level,
                "marker": marker,
                "error_code": path.split('/')[1] if '/' in path else "",
                "device_reported": np.random.randint(1, 100),
                "total_reported": 1000,
                "metrics_percentage": np.random.random() * 10,
                "version": version,
                "metrics_date": datetime.now().strftime("%Y-%m-%d"),
                "_is_aggregated": True
            }
            data.append(doc)
        return data

    def _mock_aggregated_fetch_side_effect(self, target_date, versions, *args, **kwargs):
        """Simulates DocumentDB latency for aggregation."""
        print(f"DEBUG: Mock fetch called for versions={versions}")
        time.sleep(0.5) # 500ms latency
        version = versions[0] if versions else "unknown"
        data = self.generate_aggregated_dataset(5000, version)
        print(f"DEBUG: Returning {len(data)} aggregated records")
        # Return an iterator (list) of aggregated records
        return iter(data)

    def run_benchmark(self, num_vtcs=1, records_per_vtc=5000):
        print(f"Starting benchmark with {num_vtcs} VTCs and {records_per_vtc} records per VTC...")
        
        # Instantiate Coordinator
        coordinator = CrashesWorkflowCoordinator(
            self.mock_connection_manager,
            self.mock_service_registry
        )
        
        # Configure mock with latency
        # Mock the NEW aggregation method
        self.mock_data_fetcher.fetch_crashes_aggregated.side_effect = self._mock_aggregated_fetch_side_effect
        
        # Also mock legacy just in case
        self.mock_data_fetcher.fetch_daily_metrics_bulk_enhanced.return_value = []

        # Create VTC entries
        base_version = "Base_V1"
        compare_version = "Compare_V1"
        vtc_entries = []
        for i in range(num_vtcs):
            vtc_entries.append({
                "_id": f"vtc_{i}",
                "run_id": f"run_{i}",
                "base_version": base_version,
                "compare_version": compare_version,
                "partner": "Comcast",
                "compare_date": datetime.now().strftime("%Y-%m-%d"),
                "base_total_device_count": 1000,
                "compare_total_device_count": 1000,
                "base_penetration": "GroupA",
                "current_penetration": "GroupA"
            })

        # Measure Performance
        tracemalloc.start()
        start_time = time.time()
        
        results = coordinator.process_vtc_entries(vtc_entries, parameters={})
        
        end_time = time.time()
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        
        execution_time = end_time - start_time
        peak_memory_mb = peak / 10**6
        
        print(f"Benchmark Completed:")
        print(f"  Execution Time: {execution_time:.4f} seconds")
        print(f"  Peak Memory Usage: {peak_memory_mb:.2f} MB")
        print(f"  Processed VTCs: {len(results)}")
        
        return execution_time, peak_memory_mb

if __name__ == "__main__":
    benchmark = BenchmarkCrashes()
    # Run a smaller warm-up
    benchmark.run_benchmark(num_vtcs=1, records_per_vtc=5000)
    print("-" * 30)
    # Run the final load verification (50,000 records)
    benchmark.run_benchmark(num_vtcs=1, records_per_vtc=50000)

