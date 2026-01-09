"""
Data Access Helper

Provides simple, standardized methods for features to access VTC and daily metrics data.
This helper abstracts away the complexity of the UniversalDataOrchestrator and provides
feature-friendly interfaces.

Usage Examples:

# Simple usage for any feature
data = DataAccessHelper.get_feature_data(
    connection_manager=connection_manager,
    compare_date="2025-09-19",
    feature="cir"
)

# Advanced usage with filtering
data = DataAccessHelper.get_feature_data(
    connection_manager=connection_manager,
    compare_date="2025-09-19",
    feature="post_tune_success_rate",
    platform="rdkb",
    partner="comcast"
)

# Get separated data for a specific VTC
base_data, compare_data = DataAccessHelper.get_separated_data_for_vtc(
    bulk_data=data['bulk_daily_metrics'],
    vtc_entry=vtc_entry,
    date_analysis=data['date_analysis']
)
"""

import pandas as pd
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Union, Tuple

from src.utils.logger import logger, log_operation
from ..orchestration.universal_data_orchestrator import UniversalDataOrchestrator


class DataAccessHelper:
    """
    Helper class providing simplified data access methods for ATA features.
    """

    @staticmethod
    def get_feature_data(connection_manager,
                        compare_date: str,
                        feature: str,
                        platform: Optional[str] = None,
                        partner: Optional[str] = None,
                        group: Optional[str] = None,
                        penetration: Optional[Union[str, List[str]]] = None,
                        **additional_filters) -> Dict[str, Any]:
        """
        Get all required data for a feature in a single call.

        This is the main entry point for features to get both VTC entries
        and daily metrics data with optimal performance.

        Args:
            connection_manager: Database connection manager
            compare_date: Target comparison date (YYYY-MM-DD)
            feature: Feature name
            platform: Optional platform filter
            partner: Optional partner filter
            group: Optional group filter (deprecated, use penetration)
            penetration: Optional penetration filter
            **additional_filters: Additional feature-specific filters

        Returns:
            Dict containing:
            - vtc_entries: List of VTC entries
            - bulk_daily_metrics: Bulk fetched daily metrics
            - date_analysis: Date analysis results
            - fetch_strategy: Applied fetching strategy
            - processing_metadata: Performance and processing metadata
            - status: 'success', 'empty', or 'error'

        Example:
            data = DataAccessHelper.get_feature_data(
                connection_manager=connection_manager,
                compare_date="2025-09-19",
                feature="cir"
            )

            if data['status'] == 'success':
                for vtc_entry in data['vtc_entries']:
                    # Process each VTC entry
                    pass
        """
        orchestrator = UniversalDataOrchestrator(connection_manager)
        return orchestrator.fetch_and_process(
            compare_date=compare_date,
            feature=feature,
            platform=platform,
            partner=partner,
            group=group,
            penetration=penetration,
            **additional_filters
        )

    @staticmethod
    def get_separated_data_for_vtc(bulk_data: Union[pd.DataFrame, List[Dict]],
                                  vtc_entry: Dict[str, Any],
                                  date_analysis: Dict[str, Any]) -> Tuple[Union[pd.DataFrame, List[Dict]], Union[pd.DataFrame, List[Dict]]]:
        """
        Extract separated base and compare data for a specific VTC entry.

        This method filters the bulk data to get only the data relevant
        to a specific VTC entry, separated by base and compare versions.

        Args:
            bulk_data: Bulk daily metrics data (DataFrame or List[Dict])
            vtc_entry: Specific VTC entry to filter for
            date_analysis: Date analysis results from orchestrator

        Returns:
            Tuple of (base_data, compare_data)

        Example:
            base_data, compare_data = DataAccessHelper.get_separated_data_for_vtc(
                bulk_data=data['bulk_daily_metrics'],
                vtc_entry=vtc_entry,
                date_analysis=data['date_analysis']
            )
        """

        # Find the date window for this VTC
        vtc_id = None
        for window_id, window in date_analysis.get('date_windows', {}).items():
            if (window.base_version == vtc_entry.get('base_version') and
                window.compare_version == vtc_entry.get('compare_version') and
                window.vtc_entry.get('partner') == vtc_entry.get('partner') and
                window.vtc_entry.get('compare_date') == vtc_entry.get('compare_date')):
                vtc_id = window_id
                break

        if not vtc_id:
            logger.warning(f"Could not find date window for VTC entry: {vtc_entry}")
            return DataAccessHelper._create_empty_data(bulk_data), DataAccessHelper._create_empty_data(bulk_data)

        date_window = date_analysis['date_windows'][vtc_id]

        # Filter bulk data for this VTC's requirements
        vtc_filtered_data = DataAccessHelper._filter_bulk_data_for_vtc(
            bulk_data, vtc_entry, date_window
        )

        # Separate base and compare data
        base_data = DataAccessHelper._filter_for_version(
            vtc_filtered_data,
            vtc_entry.get('base_version'),
            date_window.start_date,
            date_window.end_date
        )

        compare_data = DataAccessHelper._filter_for_version(
            vtc_filtered_data,
            vtc_entry.get('compare_version'),
            date_window.start_date,
            date_window.end_date
        )

        return base_data, compare_data

    @staticmethod
    def get_vtc_entries_only(connection_manager,
                            compare_date: str,
                            feature: str,
                            **filters) -> List[Dict[str, Any]]:
        """
        Get only VTC entries without daily metrics (lightweight operation).

        Useful when you only need to know what VTC entries exist
        without fetching the actual daily metrics data.

        Args:
            connection_manager: Database connection manager
            compare_date: Target comparison date (YYYY-MM-DD)
            feature: Feature name
            **filters: Additional filters

        Returns:
            List of VTC entries

        Example:
            vtc_entries = DataAccessHelper.get_vtc_entries_only(
                connection_manager=connection_manager,
                compare_date="2025-09-19",
                feature="cir"
            )
        """
        from ..data_layer.data_fetcher import DataFetcher

        data_fetcher = DataFetcher(connection_manager)
        return data_fetcher.fetch_vtc_entries(
            compare_date=compare_date,
            feature=feature,
            **filters
        )

    @staticmethod
    def get_processing_summary(data_result: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract a simplified processing summary from orchestrator results.

        Args:
            data_result: Result from get_feature_data()

        Returns:
            Simplified summary dict

        Example:
            data = DataAccessHelper.get_feature_data(...)
            summary = DataAccessHelper.get_processing_summary(data)
            print(f"Processed {summary['vtc_count']} VTC entries with {summary['optimization_factor']} optimization")
        """
        if data_result.get('status') != 'success':
            return {
                'status': data_result.get('status', 'unknown'),
                'message': data_result.get('message', 'Unknown error'),
                'vtc_count': 0,
                'data_rows': 0,
                'optimization_factor': '0x'
            }

        metadata = data_result.get('processing_metadata', {})
        orchestration = metadata.get('orchestration_summary', {})
        strategy = metadata.get('fetch_strategy', {})
        data_stats = metadata.get('data_statistics', {})

        return {
            'status': 'success',
            'vtc_count': orchestration.get('vtc_entries_processed', 0),
            'data_rows': data_stats.get('total_rows', 0),
            'optimization_factor': strategy.get('optimization_factor', '1x'),
            'strategy_type': strategy.get('strategy_type', 'unknown'),
            'date_range': orchestration.get('date_range', 'unknown'),
            'memory_usage_mb': data_stats.get('memory_usage_mb', 0)
        }

    # Private helper methods

    @staticmethod
    def _filter_bulk_data_for_vtc(bulk_data: Union[pd.DataFrame, List[Dict]],
                                 vtc_entry: Dict[str, Any],
                                 date_window) -> Union[pd.DataFrame, List[Dict]]:
        """Filter bulk data for specific VTC's requirements."""

        if isinstance(bulk_data, pd.DataFrame):
            return DataAccessHelper._filter_dataframe_for_vtc(bulk_data, vtc_entry, date_window)
        else:
            return DataAccessHelper._filter_documents_for_vtc(bulk_data, vtc_entry, date_window)

    @staticmethod
    def _filter_dataframe_for_vtc(df: pd.DataFrame,
                                 vtc_entry: Dict[str, Any],
                                 date_window) -> pd.DataFrame:
        """Filter DataFrame for specific VTC."""

        if df.empty:
            return df.copy()

        # Date filtering
        if 'metrics_date' in df.columns:
            # Handle both datetime and string columns
            if df['metrics_date'].dtype == 'object':
                # String dates - convert for comparison
                df_dates = pd.to_datetime(df['metrics_date'].str.split().str[0])
            else:
                # Already datetime
                df_dates = df['metrics_date']

            date_mask = (
                (df_dates >= date_window.start_date) &
                (df_dates <= date_window.end_date)
            )
        else:
            # No date column available - include all
            date_mask = pd.Series([True] * len(df))

        # Version filtering
        version_col = 'version' if 'version' in df.columns else 'all_fields'
        if version_col in df.columns:
            version_mask = df[version_col].isin([
                vtc_entry.get('base_version'),
                vtc_entry.get('compare_version')
            ])
        else:
            version_mask = pd.Series([True] * len(df))

        # Partner filtering
        partner_mask = pd.Series([True] * len(df))
        if vtc_entry.get('partner') and 'partner' in df.columns:
            partner_mask = df['partner'] == vtc_entry.get('partner')

        return df[date_mask & version_mask & partner_mask].copy()

    @staticmethod
    def _filter_documents_for_vtc(docs: List[Dict],
                                 vtc_entry: Dict[str, Any],
                                 date_window) -> List[Dict]:
        """Filter document list for specific VTC."""

        filtered_docs = []

        for doc in docs:
            # Date filtering
            doc_date = doc.get('metrics_date')
            if isinstance(doc_date, str):
                try:
                    doc_date = datetime.strptime(doc_date.split()[0], '%Y-%m-%d')
                except ValueError:
                    continue
            elif not isinstance(doc_date, datetime):
                continue

            if not (date_window.start_date <= doc_date <= date_window.end_date):
                continue

            # Version filtering
            doc_version = doc.get('attributes', {}).get('imageName', '')
            if doc_version not in [vtc_entry.get('base_version'), vtc_entry.get('compare_version')]:
                continue

            # Partner filtering
            if vtc_entry.get('partner'):
                doc_partner = doc.get('attributes', {}).get('partner', '')
                if doc_partner != vtc_entry.get('partner'):
                    continue

            filtered_docs.append(doc)

        return filtered_docs

    @staticmethod
    def _filter_for_version(data: Union[pd.DataFrame, List[Dict]],
                           version: str,
                           start_date: datetime,
                           end_date: datetime) -> Union[pd.DataFrame, List[Dict]]:
        """Filter data for a specific version."""

        if isinstance(data, pd.DataFrame):
            if data.empty:
                return data.copy()

            version_col = 'version' if 'version' in data.columns else 'all_fields'
            if version_col in data.columns:
                return data[data[version_col] == version].copy()
            else:
                return data.copy()
        else:
            # Filter documents
            return [
                doc for doc in data
                if doc.get('attributes', {}).get('imageName', '') == version
            ]

    @staticmethod
    def _create_empty_data(reference_data: Union[pd.DataFrame, List[Dict]]) -> Union[pd.DataFrame, List[Dict]]:
        """Create empty data of the same type as reference."""
        if isinstance(reference_data, pd.DataFrame):
            return pd.DataFrame()
        else:
            return []


# Convenience functions for backward compatibility and ease of use

def get_feature_data(connection_manager, **kwargs):
    """Convenience function for getting feature data."""
    return DataAccessHelper.get_feature_data(connection_manager, **kwargs)


def get_separated_vtc_data(bulk_data, vtc_entry, date_analysis):
    """Convenience function for getting separated VTC data."""
    return DataAccessHelper.get_separated_data_for_vtc(bulk_data, vtc_entry, date_analysis)


def get_vtc_entries(connection_manager, **kwargs):
    """Convenience function for getting VTC entries only."""
    return DataAccessHelper.get_vtc_entries_only(connection_manager, **kwargs)