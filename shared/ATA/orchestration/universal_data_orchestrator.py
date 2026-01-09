"""
Universal Data Orchestrator

A unified module that provides standardized data fetching and processing
for all ATA features. This module handles the complexity of variable date
windows, version management, and bulk optimization strategies.

Key Features:
- Uniform interface for all features
- Smart bulk fetching with date overlap analysis
- Automatic penetration filtering management
- VTC and daily_metrics coordination
- Performance optimization
- Comprehensive logging and monitoring

Usage:
    orchestrator = UniversalDataOrchestrator(connection_manager)
    results = orchestrator.fetch_and_process(
        compare_date="2025-09-19",
        feature="any_feature_name"
    )
"""

import pandas as pd
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Union, Tuple
import logging
from dataclasses import dataclass

from src.utils.logger import logger, log_operation
from ..data_layer.data_fetcher import DataFetcher
from ..observability.performance_profiler import profile_operation


@dataclass
class DateWindow:
    """Represents a date window for data fetching."""
    start_date: datetime
    end_date: datetime
    base_version: str
    compare_version: str
    vtc_entry: Dict[str, Any]
    vtc_id: str


@dataclass
class DataFetchStrategy:
    """Represents the optimal data fetching strategy."""
    strategy_type: str  # 'single_bulk', 'grouped_fetch', 'individual_fetch'
    groups: List[Dict[str, Any]]
    total_days: int
    overlap_ratio: float
    optimization_factor: int


class UniversalDataOrchestrator:
    """
    Universal data orchestrator for all ATA features.

    Provides a standardized interface for fetching VTC entries and daily metrics
    with optimal performance regardless of feature-specific requirements.
    """

    def __init__(self, connection_manager, data_fetcher: Optional[DataFetcher] = None):
        """
        Initialize the universal data orchestrator.

        Args:
            connection_manager: Database connection manager
            data_fetcher: Optional DataFetcher instance (will create if not provided)
        """
        self.connection_manager = connection_manager
        self.data_fetcher = data_fetcher or DataFetcher(connection_manager)
        self.logger = logger

        # Feature-specific configurations
        self.feature_configs = {
            'no_penetration_features': {'cir'},  # Features that don't use penetration filtering
            'hierarchical_features': {'web_config', 'speed_test', 'crashes', 'subprocess'},
            'tune_features': {'post_tune_success_rate', 'tune_latency_time', 'tune_metrics_success_rate'},
            'bulk_optimized_features': set()  # All features support bulk optimization
        }

    @profile_operation("universal_data_orchestration", metadata={"component": "universal_orchestrator"})
    def fetch_and_process(self,
                         compare_date: str,
                         feature: str,
                         platform: Optional[str] = None,
                         partner: Optional[str] = None,
                         group: Optional[str] = None,
                         penetration: Optional[Union[str, List[str]]] = None,
                         **additional_filters) -> Dict[str, Any]:
        """
        Universal entry point for fetching and processing data for any feature.

        Args:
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
        """

        log_operation(
            "🚀 UNIVERSAL DATA ORCHESTRATION START",
            details={
                "compare_date": compare_date,
                "feature": feature,
                "platform": platform,
                "partner": partner,
                "group": group,
                "penetration": penetration,
                "additional_filters": list(additional_filters.keys())
            },
            status="info"
        )

        try:
            # Step 1: Fetch VTC entries
            vtc_entries = self._fetch_vtc_entries(
                compare_date=compare_date,
                feature=feature,
                platform=platform,
                partner=partner,
                group=group,
                penetration=penetration,
                **additional_filters
            )

            if not vtc_entries:
                return self._create_empty_result("No VTC entries found")

            # Step 2: Analyze date requirements
            date_analysis = self._analyze_date_requirements(vtc_entries)

            # Step 3: Determine optimal fetch strategy
            fetch_strategy = self._determine_fetch_strategy(date_analysis, feature)

            # Step 4: Execute bulk data fetching
            bulk_daily_metrics = self._execute_bulk_fetch(
                fetch_strategy=fetch_strategy,
                date_analysis=date_analysis,
                feature=feature,
                platform=platform,
                partner=partner,
                group=group,
                penetration=penetration,
                **additional_filters
            )

            # Step 5: Create processing metadata
            processing_metadata = self._create_processing_metadata(
                vtc_entries, date_analysis, fetch_strategy, bulk_daily_metrics
            )

            log_operation(
                "✅ UNIVERSAL DATA ORCHESTRATION COMPLETE",
                details=processing_metadata,
                status="success"
            )

            return {
                "status": "success",
                "vtc_entries": vtc_entries,
                "bulk_daily_metrics": bulk_daily_metrics,
                "date_analysis": date_analysis,
                "fetch_strategy": fetch_strategy,
                "processing_metadata": processing_metadata
            }

        except Exception as e:
            log_operation(
                "❌ UNIVERSAL DATA ORCHESTRATION ERROR",
                details={
                    "error": str(e),
                    "feature": feature,
                    "compare_date": compare_date
                },
                status="error"
            )
            return self._create_error_result(str(e))

    def _fetch_vtc_entries(self, **filters) -> List[Dict[str, Any]]:
        """Fetch VTC entries with unified filtering."""

        log_operation(
            "📋 VTC ENTRIES FETCH",
            details={"filters": {k: v for k, v in filters.items() if v is not None}},
            status="info"
        )

        vtc_entries = self.data_fetcher.fetch_vtc_entries(**filters)

        log_operation(
            "✅ VTC ENTRIES FETCH COMPLETE",
            details={
                "unique_partners": len(set(vtc.get('partner', 'unknown') for vtc in vtc_entries)),
                "unique_base_versions": len(set(vtc.get('base_version', 'unknown') for vtc in vtc_entries)),
                "unique_compare_versions": len(set(vtc.get('compare_version', 'unknown') for vtc in vtc_entries))
            },
            status="success",
            # Top-level attribute for ES/Grafana queries
            entries_found=len(vtc_entries)
        )

        return vtc_entries

    def _analyze_date_requirements(self, vtc_entries: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Analyze date requirements across all VTC entries."""

        all_dates = set()
        all_versions = set()
        date_windows = {}
        version_date_mapping = {}

        for i, vtc in enumerate(vtc_entries):
            base_version = vtc.get('base_version', '')
            compare_version = vtc.get('compare_version', '')
            partner = vtc.get('partner', 'unknown')

            # Extract version-specific dates with fallbacks
            base_version_date = vtc.get('base_version_date')
            compare_version_date = vtc.get('compare_version_date', vtc.get('compare_date'))
            compare_date = vtc.get('compare_date')

            # Use version-specific dates if available, otherwise fall back to compare_date
            if base_version_date and compare_version_date:
                try:
                    start_date = datetime.strptime(base_version_date, '%Y-%m-%d')
                    end_date = datetime.strptime(compare_version_date, '%Y-%m-%d')
                except ValueError:
                    # Fallback to compare_date with default 15-day window
                    end_date = datetime.strptime(compare_date, '%Y-%m-%d')
                    start_date = end_date - timedelta(days=15)
            else:
                # Fallback to compare_date with default 15-day window
                end_date = datetime.strptime(compare_date, '%Y-%m-%d')
                start_date = end_date - timedelta(days=15)

            # Add all dates in range
            current_date = start_date
            while current_date <= end_date:
                all_dates.add(current_date)
                current_date += timedelta(days=1)

            # Create unique VTC identifier
            vtc_id = f"vtc_{i}_{base_version}_{compare_version}_{partner}_{compare_date}"

            # Store date window
            date_windows[vtc_id] = DateWindow(
                start_date=start_date,
                end_date=end_date,
                base_version=base_version,
                compare_version=compare_version,
                vtc_entry=vtc,
                vtc_id=vtc_id
            )

            # Track all versions
            if base_version:
                all_versions.add(base_version)
            if compare_version:
                all_versions.add(compare_version)

            # Map versions to their date ranges
            for version in [base_version, compare_version]:
                if version:
                    if version in version_date_mapping:
                        version_date_mapping[version]['start'] = min(
                            version_date_mapping[version]['start'], start_date
                        )
                        version_date_mapping[version]['end'] = max(
                            version_date_mapping[version]['end'], end_date
                        )
                    else:
                        version_date_mapping[version] = {
                            'start': start_date,
                            'end': end_date
                        }

        # Calculate overlap statistics
        unique_date_ranges = len(set(
            (window.start_date, window.end_date) for window in date_windows.values()
        ))

        analysis_result = {
            'all_dates': sorted(all_dates),
            'all_versions': list(all_versions),
            'date_windows': date_windows,
            'version_date_mapping': version_date_mapping,
            'global_start_date': min(all_dates) if all_dates else None,
            'global_end_date': max(all_dates) if all_dates else None,
            'total_days': len(all_dates),
            'unique_date_ranges': unique_date_ranges,
            'total_vtc_entries': len(vtc_entries),
            'overlap_ratio': 1 - (unique_date_ranges / len(date_windows)) if date_windows else 0
        }

        log_operation(
            "📊 DATE REQUIREMENTS ANALYSIS",
            details={
                "total_unique_days": analysis_result['total_days'],
                "unique_date_ranges": analysis_result['unique_date_ranges'],
                "overlap_ratio": f"{analysis_result['overlap_ratio']:.2%}",
                "date_range": f"{analysis_result['global_start_date'].strftime('%Y-%m-%d')} to {analysis_result['global_end_date'].strftime('%Y-%m-%d')}" if analysis_result['global_start_date'] else "No dates",
                "total_versions": len(analysis_result['all_versions'])
            },
            status="info",
            total_vtc_entries=analysis_result['total_vtc_entries']
        )

        return analysis_result

    def _determine_fetch_strategy(self, date_analysis: Dict[str, Any], feature: str) -> DataFetchStrategy:
        """Determine the optimal data fetching strategy."""

        overlap_ratio = date_analysis['overlap_ratio']
        total_days = date_analysis['total_days']
        vtc_count = date_analysis['total_vtc_entries']

        # Strategy decision logic
        if overlap_ratio > 0.7:
            # High overlap - single bulk fetch is efficient
            strategy_type = 'single_bulk'
            groups = [{
                'type': 'single_bulk',
                'versions': date_analysis['all_versions'],
                'start_date': date_analysis['global_start_date'],
                'end_date': date_analysis['global_end_date'],
                'vtc_count': vtc_count
            }]
        elif overlap_ratio > 0.3:
            # Medium overlap - grouped fetch by similar date ranges
            strategy_type = 'grouped_fetch'
            groups = self._create_date_groups(date_analysis['date_windows'])
        else:
            # Low overlap - individual fetch might be better for very few VTCs
            if vtc_count <= 3:
                strategy_type = 'individual_fetch'
                groups = [{'type': 'individual', 'vtc_id': vtc_id, 'window': window}
                         for vtc_id, window in date_analysis['date_windows'].items()]
            else:
                strategy_type = 'grouped_fetch'
                groups = self._create_date_groups(date_analysis['date_windows'])

        # Calculate optimization factor
        naive_queries = vtc_count  # One query per VTC entry
        optimized_queries = len(groups)
        optimization_factor = naive_queries // optimized_queries if optimized_queries > 0 else 1

        strategy = DataFetchStrategy(
            strategy_type=strategy_type,
            groups=groups,
            total_days=total_days,
            overlap_ratio=overlap_ratio,
            optimization_factor=optimization_factor
        )

        log_operation(
            "🎯 FETCH STRATEGY DETERMINED",
            details={
                "strategy_type": strategy_type,
                "overlap_ratio": f"{overlap_ratio:.2%}",
                "groups_count": len(groups),
                "optimization_factor": f"{optimization_factor}x",
                "rationale": self._get_strategy_rationale(strategy_type, overlap_ratio, vtc_count)
            },
            status="info"
        )

        return strategy

    def _create_date_groups(self, date_windows: Dict[str, DateWindow], tolerance_days: int = 3) -> List[Dict[str, Any]]:
        """Group VTC entries by similar date ranges."""

        groups = []
        processed_vtcs = set()

        for vtc_id, window in date_windows.items():
            if vtc_id in processed_vtcs:
                continue

            # Start a new group with this VTC
            group_windows = [window]
            processed_vtcs.add(vtc_id)

            # Find other VTCs with similar date ranges
            for other_vtc_id, other_window in date_windows.items():
                if other_vtc_id in processed_vtcs:
                    continue

                # Check if date ranges are similar (within tolerance)
                start_diff = abs((window.start_date - other_window.start_date).days)
                end_diff = abs((window.end_date - other_window.end_date).days)

                if start_diff <= tolerance_days and end_diff <= tolerance_days:
                    group_windows.append(other_window)
                    processed_vtcs.add(other_vtc_id)

            # Create group definition
            all_versions = set()
            for w in group_windows:
                all_versions.add(w.base_version)
                all_versions.add(w.compare_version)

            group_start = min(w.start_date for w in group_windows)
            group_end = max(w.end_date for w in group_windows)

            groups.append({
                'type': 'grouped',
                'group_id': f"group_{len(groups)}",
                'versions': list(all_versions),
                'start_date': group_start,
                'end_date': group_end,
                'vtc_count': len(group_windows),
                'vtc_windows': group_windows
            })

        return groups

    def _execute_bulk_fetch(self,
                           fetch_strategy: DataFetchStrategy,
                           date_analysis: Dict[str, Any],
                           feature: str,
                           **filters) -> Union[pd.DataFrame, List[Dict], None]:
        """Execute the bulk data fetching based on the determined strategy."""

        # Determine if feature uses penetration filtering
        effective_group = None if feature in self.feature_configs['no_penetration_features'] else filters.get('group')
        effective_penetration = None if feature in self.feature_configs['no_penetration_features'] else filters.get('penetration')

        if fetch_strategy.strategy_type == 'single_bulk':
            return self._execute_single_bulk_fetch(
                fetch_strategy, feature, effective_group, effective_penetration, **filters
            )
        elif fetch_strategy.strategy_type == 'grouped_fetch':
            return self._execute_grouped_fetch(
                fetch_strategy, feature, effective_group, effective_penetration, **filters
            )
        else:  # individual_fetch
            return self._execute_individual_fetch(
                fetch_strategy, feature, effective_group, effective_penetration, **filters
            )

    def _execute_single_bulk_fetch(self,
                                  fetch_strategy: DataFetchStrategy,
                                  feature: str,
                                  effective_group: Optional[str],
                                  effective_penetration: Optional[Union[str, List[str]]],
                                  **filters) -> Union[pd.DataFrame, List[Dict]]:
        """Execute single bulk fetch strategy."""

        group = fetch_strategy.groups[0]

        log_operation(
            "🔄 EXECUTING SINGLE BULK FETCH",
            details={
                "versions_count": len(group['versions']),
                "date_range": f"{group['start_date'].strftime('%Y-%m-%d')} to {group['end_date'].strftime('%Y-%m-%d')}",
                "total_days": (group['end_date'] - group['start_date']).days + 1,
                "feature": feature
            },
            status="info"
        )

        return self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
            versions=group['versions'],
            start_date=group['start_date'],
            end_date=group['end_date'],
            feature=feature,
            platform=filters.get('platform'),
            partner=filters.get('partner'),
            group=effective_group,
            penetration=effective_penetration
        )

    def _execute_grouped_fetch(self,
                              fetch_strategy: DataFetchStrategy,
                              feature: str,
                              effective_group: Optional[str],
                              effective_penetration: Optional[Union[str, List[str]]],
                              **filters) -> Union[pd.DataFrame, List[Dict]]:
        """Execute grouped fetch strategy."""

        all_data = []

        for i, group in enumerate(fetch_strategy.groups):
            log_operation(
                f"🔄 EXECUTING GROUPED FETCH: Group {i+1}/{len(fetch_strategy.groups)}",
                details={
                    "group_id": group['group_id'],
                    "versions_count": len(group['versions']),
                    "date_range": f"{group['start_date'].strftime('%Y-%m-%d')} to {group['end_date'].strftime('%Y-%m-%d')}",
                    "vtc_count": group['vtc_count']
                },
                status="info"
            )

            group_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=group['versions'],
                start_date=group['start_date'],
                end_date=group['end_date'],
                feature=feature,
                platform=filters.get('platform'),
                partner=filters.get('partner'),
                group=effective_group,
                penetration=effective_penetration
            )

            if group_data is not None:
                all_data.append(group_data)

        return self._combine_grouped_data(all_data)

    def _execute_individual_fetch(self,
                                 fetch_strategy: DataFetchStrategy,
                                 feature: str,
                                 effective_group: Optional[str],
                                 effective_penetration: Optional[Union[str, List[str]]],
                                 **filters) -> Union[pd.DataFrame, List[Dict]]:
        """Execute individual fetch strategy (for very specific cases)."""

        all_data = []

        for group in fetch_strategy.groups:
            window = group['window']

            log_operation(
                f"🔄 EXECUTING INDIVIDUAL FETCH: {window.vtc_id}",
                details={
                    "base_version": window.base_version,
                    "compare_version": window.compare_version,
                    "date_range": f"{window.start_date.strftime('%Y-%m-%d')} to {window.end_date.strftime('%Y-%m-%d')}"
                },
                status="info"
            )

            vtc_data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[window.base_version, window.compare_version],
                start_date=window.start_date,
                end_date=window.end_date,
                feature=feature,
                platform=filters.get('platform'),
                partner=filters.get('partner'),
                group=effective_group,
                penetration=effective_penetration
            )

            if vtc_data is not None:
                all_data.append(vtc_data)

        return self._combine_grouped_data(all_data)

    def _combine_grouped_data(self, data_list: List[Union[pd.DataFrame, List[Dict]]]) -> Union[pd.DataFrame, List[Dict]]:
        """Combine data from multiple fetch operations."""

        if not data_list:
            return pd.DataFrame()

        # Determine data type from first non-empty result
        sample_data = next((data for data in data_list if data is not None), None)

        if sample_data is None:
            return pd.DataFrame()

        if isinstance(sample_data, pd.DataFrame):
            # Combine DataFrames
            valid_dfs = [data for data in data_list if isinstance(data, pd.DataFrame) and not data.empty]
            return pd.concat(valid_dfs, ignore_index=True) if valid_dfs else pd.DataFrame()
        else:
            # Combine lists of documents
            combined_docs = []
            for data in data_list:
                if isinstance(data, list):
                    combined_docs.extend(data)
            return combined_docs

    def _create_processing_metadata(self,
                                   vtc_entries: List[Dict],
                                   date_analysis: Dict[str, Any],
                                   fetch_strategy: DataFetchStrategy,
                                   bulk_daily_metrics: Union[pd.DataFrame, List[Dict]]) -> Dict[str, Any]:
        """Create comprehensive processing metadata."""

        # Calculate data statistics
        if isinstance(bulk_daily_metrics, pd.DataFrame):
            data_rows = len(bulk_daily_metrics)
            data_memory_mb = bulk_daily_metrics.memory_usage(deep=True).sum() / 1024 / 1024
            data_type = "DataFrame"
        elif isinstance(bulk_daily_metrics, list):
            data_rows = len(bulk_daily_metrics)
            data_memory_mb = 0  # Approximate for lists
            data_type = "List[Dict]"
        else:
            data_rows = 0
            data_memory_mb = 0
            data_type = "None"

        return {
            "orchestration_summary": {
                "vtc_entries_processed": len(vtc_entries),
                "unique_versions": len(date_analysis['all_versions']),
                "total_days_analyzed": date_analysis['total_days'],
                "date_range": f"{date_analysis['global_start_date'].strftime('%Y-%m-%d')} to {date_analysis['global_end_date'].strftime('%Y-%m-%d')}" if date_analysis['global_start_date'] else "No dates"
            },
            "fetch_strategy": {
                "strategy_type": fetch_strategy.strategy_type,
                "groups_executed": len(fetch_strategy.groups),
                "optimization_factor": f"{fetch_strategy.optimization_factor}x",
                "overlap_ratio": f"{fetch_strategy.overlap_ratio:.2%}"
            },
            "data_statistics": {
                "data_type": data_type,
                "total_rows": data_rows,
                "memory_usage_mb": round(data_memory_mb, 2),
                "avg_rows_per_vtc": round(data_rows / len(vtc_entries), 1) if vtc_entries else 0
            },
            "performance_metrics": {
                "queries_saved": fetch_strategy.optimization_factor - len(fetch_strategy.groups),
                "efficiency_gain": f"{(1 - len(fetch_strategy.groups) / fetch_strategy.optimization_factor) * 100:.1f}%" if fetch_strategy.optimization_factor > 0 else "0%"
            }
        }

    def _get_strategy_rationale(self, strategy_type: str, overlap_ratio: float, vtc_count: int) -> str:
        """Get human-readable rationale for the chosen strategy."""

        if strategy_type == 'single_bulk':
            return f"High date overlap ({overlap_ratio:.1%}) makes single bulk fetch optimal"
        elif strategy_type == 'grouped_fetch':
            return f"Medium date overlap ({overlap_ratio:.1%}) with {vtc_count} VTCs benefits from grouping"
        else:
            return f"Low overlap ({overlap_ratio:.1%}) with few VTCs ({vtc_count}) uses individual fetching"

    def _create_empty_result(self, message: str) -> Dict[str, Any]:
        """Create an empty result with error message."""
        return {
            "status": "empty",
            "message": message,
            "vtc_entries": [],
            "bulk_daily_metrics": pd.DataFrame(),
            "date_analysis": {},
            "fetch_strategy": None,
            "processing_metadata": {}
        }

    def _create_error_result(self, error_message: str) -> Dict[str, Any]:
        """Create an error result."""
        return {
            "status": "error",
            "message": error_message,
            "vtc_entries": [],
            "bulk_daily_metrics": pd.DataFrame(),
            "date_analysis": {},
            "fetch_strategy": None,
            "processing_metadata": {}
        }


# Convenience function for easy usage
def fetch_universal_data(connection_manager, **kwargs) -> Dict[str, Any]:
    """
    Convenience function for universal data fetching.

    Usage:
        result = fetch_universal_data(
            connection_manager=connection_manager,
            compare_date="2025-09-19",
            feature="post_tune_success_rate"
        )
    """
    orchestrator = UniversalDataOrchestrator(connection_manager)
    return orchestrator.fetch_and_process(**kwargs)