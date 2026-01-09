import unittest
from unittest.mock import MagicMock, ANY
import sys
import os
from datetime import datetime

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))

from shared.ATA.data_layer.data_fetcher import DataFetcher

class TestDataFetcherOptimization(unittest.TestCase):
    def setUp(self):
        self.mock_connection_manager = MagicMock()
        self.mock_collection = MagicMock()
        self.mock_connection_manager.get_daily_metrics_collection.return_value = self.mock_collection
        self.data_fetcher = DataFetcher(self.mock_connection_manager)

    def test_fetch_daily_metrics_bulk_raw_projection(self):
        """Verify that fetch_daily_metrics_bulk_raw accepts and uses a projection."""
        # Setup
        versions = ["V1"]
        start_date = "2025-01-01"
        end_date = "2025-01-01"
        feature = "crashes"
        projection = {"parameters.crashes": 1, "metrics_date": 1, "attributes": 1}

        # Mock find return value
        self.mock_collection.find.return_value = []

        # Execute
        # This will fail initially because projection is not a valid argument
        try:
            self.data_fetcher.fetch_daily_metrics_bulk_raw(
                versions=versions,
                start_date=start_date,
                end_date=end_date,
                feature=feature,
                projection=projection
            )
        except TypeError as e:
            self.fail(f"fetch_daily_metrics_bulk_raw raised TypeError: {e}")

        # Assert
        # Verify find was called with the projection
        self.mock_collection.find.assert_called_with(ANY, projection)

if __name__ == '__main__':
    unittest.main()
