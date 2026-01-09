import unittest
from unittest.mock import MagicMock, patch
import sys
import os
import time
from concurrent.futures import ThreadPoolExecutor

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))

from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import CrashesWorkflowCoordinator

class TestCrashesParallelExecution(unittest.TestCase):
    def setUp(self):
        self.mock_connection_manager = MagicMock()
        self.mock_service_registry = MagicMock()
        self.mock_data_fetcher = MagicMock()
        self.mock_service_registry.get_service.return_value = self.mock_data_fetcher
        
        # Instantiate coordinator
        self.coordinator = CrashesWorkflowCoordinator(
            self.mock_connection_manager,
            self.mock_service_registry
        )

    @patch.object(CrashesWorkflowCoordinator, '_process_single_vtc_entry')
    def test_process_vtc_entries_parallel_mock(self, mock_process_single):
        """Verify that process_vtc_entries (when parallelized) returns correct results."""
        # Setup
        vtc_entries = [{"_id": "1"}, {"_id": "2"}, {"_id": "3"}]
        parameters = {"some": "param"}
        
        # Mock single entry processing to return wrapped result shape used by coordinator
        mock_process_single.side_effect = (
            lambda entry, params: {
                "result": {"vtc_id": entry["_id"]},
                "thread_timing": {"thread_start": time.time(), "thread_end": time.time()},
            }
        )
        
        # Execute
        results = self.coordinator.process_vtc_entries(vtc_entries, parameters)
        
        # Assert
        self.assertEqual(len(results), 3)
        result_ids = {r["vtc_id"] for r in results}
        self.assertEqual(result_ids, {"1", "2", "3"})
        
        # Verify all entries were processed
        self.assertEqual(mock_process_single.call_count, 3)

    def test_internal_fetch_parallel_potential(self):
        """Verify that base and compare fetches could be parallelized."""
        # This is more of a placeholder for when we refactor _process_single_vtc_entry
        pass

if __name__ == '__main__':
    unittest.main()
