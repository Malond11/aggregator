"""
Metrics Calculator for Unscheduled Reboots Feature

Implements vectorized DataFrame processing following all_issues_error_compare patterns.
Handles maintenance window filtering and statistical calculations.
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, Tuple, List, Set
import logging
import math
from ...observability.performance_profiler import profile_operation
from src.utils.logger import logger as powertools_logger, log_operation
from ...orchestration.penetration_utils import (
    normalize_penetration_values,
    is_combined_penetration,
)


class UnscheduledRebootsMetricsCalculator:
    """
    Handles metric calculations using vectorized pandas operations.
    Follows all_issues_error_compare patterns for performance and accuracy.
    """
    
    def __init__(self, data_fetcher=None, connection_manager=None, logger=None):
        """
        Initialize metrics calculator.

        Args:
            data_fetcher: Data fetcher service (optional)
            connection_manager: Database connection manager (optional)
            logger: Logger instance (defaults to PowerTools logger for OTEL compatibility)
        """
        self.data_fetcher = data_fetcher
        self.connection_manager = connection_manager
        # Use PowerTools logger as default for OTEL compatibility (matching all_issues_error_compare)
        self.logger = logger or powertools_logger
        self.window_days = 15  # Default statistical window
        
    @profile_operation("metrics_calculation", metadata={"component": "unscheduled_reboots_metrics"})
    def calculate_metrics(self, raw_data: pd.DataFrame, **kwargs) -> Dict[str, Any]:
        """
        Calculate metrics using vectorized operations.

        Key Features:
        - Single-pass data filtering
        - Vectorized percentage calculations
        - 15-day moving statistics
        - Pre-release averaging support
        - Maintenance window filtering

        Args:
            raw_data: Combined DataFrame with base and compare data
            **kwargs: Additional parameters including vtc_entry, pipeline_parameters

        Returns:
            Dict with calculated metrics and status
        """
        # Normalize raw data input to DataFrame
        if raw_data is None:
            raw_data = pd.DataFrame()
        elif not isinstance(raw_data, pd.DataFrame):
            raw_data = pd.DataFrame(raw_data)

        # Resolve version-specific dates with fallback to compare_date
        base_version_date = kwargs.get('base_version_date')
        compare_version_date = kwargs.get('compare_version_date')
        compare_date = kwargs.get('compare_date')

        # Extract parameters
        base_version = kwargs.get('base_version')
        compare_version = kwargs.get('compare_version')
        vtc_entry = kwargs.get('vtc_entry', {})
        pipeline_parameters = kwargs.get('pipeline_parameters', {}) or {}
        maintenance_window_enabled = pipeline_parameters.get(
            'maintenance_window_enabled', False
        )

        release_type = (vtc_entry or {}).get(
            'release_type',
            pipeline_parameters.get('release_type', 'post')
        )
        temporal_config = pipeline_parameters.get('comparison_temporal_config') or {}

        statistical_window_days = pipeline_parameters.get('statistical_analysis_window')
        if statistical_window_days is None:
            statistical_window_days = pipeline_parameters.get('time_window')
        if statistical_window_days:
            self.window_days = statistical_window_days
        else:
            statistical_window_days = self.window_days

        affected_window_days = pipeline_parameters.get('affected_device_count_window')
        if affected_window_days is None:
            default_affected = 60 if release_type == 'pre' else 1
            affected_window_days = pipeline_parameters.get('time_window', default_affected)
        self.affected_window_days = affected_window_days

        # Convert string date to datetime if needed
        compare_date_ts = pd.to_datetime(compare_date) if compare_date is not None else None
        base_version_ts = pd.to_datetime(base_version_date) if base_version_date is not None else None
        compare_version_ts = pd.to_datetime(compare_version_date) if compare_version_date is not None else None

        if base_version_ts is None:
            base_version_ts = compare_date_ts
        if compare_version_ts is None:
            compare_version_ts = compare_date_ts
        if compare_date_ts is None:
            compare_date_ts = compare_version_ts or base_version_ts

        # Validate data
        if raw_data.empty:
            self.logger.warning("No data available for unscheduled_reboots analysis", extra={})
            return {'status': 'no_data', 'message': 'No data available'}
        
        # Check if _data_source column exists (added by coordinator)
        # If not, add it based on version matching (for standard pipeline compatibility)
        if '_data_source' not in raw_data.columns:
            self.logger.warning("_data_source column missing - adding based on version matching", extra={})
            
            # Check different possible locations for version information
            if 'attributes' in raw_data.columns:
                # Standard case: attributes column exists with imageName
                raw_data['_data_source'] = raw_data['attributes'].apply(
                    lambda x: 'base' if isinstance(x, dict) and x.get('imageName') == base_version else 
                             'compare' if isinstance(x, dict) and x.get('imageName') == compare_version else 'unknown'
                )
            elif 'imageName' in raw_data.columns:
                # Alternative: imageName directly in columns (flattened structure)
                raw_data['_data_source'] = raw_data['imageName'].apply(
                    lambda x: 'base' if x == base_version else 
                             'compare' if x == compare_version else 'unknown'
                )
            elif 'version' in raw_data.columns:
                # Fallback: version column
                raw_data['_data_source'] = raw_data['version'].apply(
                    lambda x: 'base' if x == base_version else 
                             'compare' if x == compare_version else 'unknown'
                )
            else:
                # Last resort: check if we're working with parameters directly
                # This might happen if data is pre-filtered by coordinator/pipeline
                self.logger.error("Cannot determine version column - checking available columns", extra={})
                self.logger.error(f"Available columns: {list(raw_data.columns)}")
                self.logger.error(f"Sample row: {raw_data.iloc[0].to_dict() if not raw_data.empty else 'No data'}")
                raise ValueError("Cannot separate base/compare data - no version information found")
            
            # Log the distribution
            base_count = (raw_data['_data_source'] == 'base').sum()
            compare_count = (raw_data['_data_source'] == 'compare').sum()
            unknown_count = (raw_data['_data_source'] == 'unknown').sum()
            self.logger.info(f"Added _data_source: base={base_count}, compare={compare_count}, unknown={unknown_count}")
            
            # Warn if we have unknown data sources
            if unknown_count > 0:
                self.logger.warning(f"Found {unknown_count} rows with unknown data source", extra={})
        
        # Ensure metrics_date column is available
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, 'metrics_date'] = pd.to_datetime(raw_data['metrics_date'], errors='coerce')
        else:
            self.logger.warning(
                "No 'metrics_date' column found in raw_data. Available columns: %s",
                raw_data.columns.tolist()
            )
            return {'status': 'error', 'message': 'Missing metrics_date column'}

        # Prepare filtered datasets based on strategy-aligned windows
        base_day_data = self._filter_day_data(raw_data, base_version_ts, source='base')
        compare_day_data = self._filter_day_data(raw_data, compare_version_ts, source='compare')
        base_historical_data = self._filter_historical_data(
            raw_data,
            base_version_ts,
            source='base',
            window_days=statistical_window_days
        )

        # Extract markers from data
        markers = self._extract_reboot_markers(raw_data)

        base_total_devices = vtc_entry.get('base_total_device_count', 0)
        compare_total_devices = vtc_entry.get('compare_total_device_count', 0)

        base_tokens = self._collect_penetration_tokens('base', vtc_entry, pipeline_parameters)
        compare_tokens = self._collect_penetration_tokens('compare', vtc_entry, pipeline_parameters)
        base_force_direct = self._should_force_direct_percentages(base_tokens)
        compare_force_direct = self._should_force_direct_percentages(compare_tokens)

        # Calculate metrics with data source awareness
        base_metrics = self._calculate_version_metrics(
            base_day_data,
            base_version,
            markers,
            base_total_devices,
            force_direct_percentages=base_force_direct
        )

        compare_metrics = self._calculate_version_metrics(
            compare_day_data,
            compare_version,
            markers,
            compare_total_devices,
            force_direct_percentages=compare_force_direct
        )

        # Calculate statistical window metrics for base version
        base_stats = self._calculate_rolling_statistics(
            base_historical_data,
            base_version,
            markers,
            base_total_devices
        )

        # Handle pre-release averaging if needed
        if release_type == 'pre':
            averaging_source = base_historical_data if not base_historical_data.empty else base_day_data
            base_metrics = self._apply_pre_release_averaging(
                averaging_source,
                base_version,
                markers,
                base_total_devices
            )

        analysis_settings = {
            'statistical_window_days': statistical_window_days,
            'affected_window_days': self.affected_window_days,
            'temporal_config': temporal_config
        }

        # Vectorized result generation
        results = self._generate_vectorized_results(
            base_metrics, compare_metrics, base_stats, vtc_entry
        )

        analysis_days = (
            len(base_historical_data['metrics_date'].dropna().unique())
            if not base_historical_data.empty and 'metrics_date' in base_historical_data.columns
            else 0
        )

        return {
            'status': 'success',
            'data': results,
            'metadata': {
                'base_version': base_version,
                'compare_version': compare_version,
                'analysis_days': analysis_days,
                'total_markers': len(markers),
                'maintenance_window_applied': maintenance_window_enabled,
                'release_type': release_type
            },
            'analysis_settings': analysis_settings
        }
    
    def _filter_day_data(
        self,
        raw_data: pd.DataFrame,
        target_date: Optional[pd.Timestamp],
        source: Optional[str] = None
    ) -> pd.DataFrame:
        """Filter dataset for a specific day and optional data source."""
        if target_date is None or raw_data.empty or 'metrics_date' not in raw_data.columns:
            return pd.DataFrame()

        metrics_dates = pd.to_datetime(raw_data['metrics_date'], errors='coerce')
        normalized_metrics = metrics_dates.dt.normalize()
        target_normalized = pd.to_datetime(target_date).normalize()

        mask = normalized_metrics == target_normalized
        filtered = raw_data.loc[mask].copy()

        if source and '_data_source' in filtered.columns:
            filtered = filtered[filtered['_data_source'] == source]

        return filtered

    def _filter_historical_data(
        self,
        raw_data: pd.DataFrame,
        end_date: Optional[pd.Timestamp],
        source: Optional[str],
        window_days: Optional[int]
    ) -> pd.DataFrame:
        """Filter dataset for historical window ending before the end_date."""
        if end_date is None or raw_data.empty or 'metrics_date' not in raw_data.columns:
            return pd.DataFrame()

        window_days = window_days or self.window_days
        metrics_dates = pd.to_datetime(raw_data['metrics_date'], errors='coerce')
        normalized_metrics = metrics_dates.dt.normalize()

        end_day = pd.to_datetime(end_date).normalize()
        start_day = end_day - timedelta(days=window_days)

        mask = (normalized_metrics < end_day) & (normalized_metrics >= start_day)
        filtered = raw_data.loc[mask].copy()

        if source and '_data_source' in filtered.columns:
            filtered = filtered[filtered['_data_source'] == source]

        return filtered

    def _extract_reboot_markers(self, data: pd.DataFrame) -> List[str]:
        """
        Extract unique reboot markers from data.
        Handles both original nested format and transformed flat format.
        Matches patterns containing: reset, reboot, REBOOT (case-insensitive check)
        """
        markers = set()
        
        # Check for flattened data format (like aamp_error handles it)
        # Look for marker columns used in transformed data
        marker_col = None
        for col in ['metric_path', 'parameter', 'marker', 'code']:
            if col in data.columns:
                marker_col = col
                break
        
        if marker_col:
            # Flattened format: each row is a marker
            # Extract ALL unique markers (not just reboot-related)
            # This ensures we capture all unscheduled reboot types including FIRMWARE_FAILURE, APP_TRIGGERED, etc.
            unique_markers = data[marker_col].unique()
            for marker in unique_markers:
                if isinstance(marker, str):
                    # Include ALL markers from the unscheduled_reboots feature
                    markers.add(marker)
            self.logger.debug(f"Extracted {len(markers)} markers from {marker_col} column: {sorted(markers)[:10]}")
        
        elif 'parameters' in data.columns:
            # Original nested format: parameters column with dicts
            for params in data['parameters']:
                if isinstance(params, dict):
                    # Include ALL markers from the unscheduled_reboots feature
                    for marker in params.keys():
                        markers.add(marker)
            self.logger.debug(f"Extracted {len(markers)} markers from parameters column")
        
        else:
            self.logger.warning("No marker column found in data. Checked: metric_path, parameter, marker, code, parameters", extra={})
            self.logger.debug(f"Available columns: {list(data.columns)}")
        
        return sorted(list(markers))
    
    def _calculate_version_metrics(
        self,
        data: pd.DataFrame,
        version: str,
        markers: List[str],
        total_devices: int,
        force_direct_percentages: bool = False,
    ) -> Dict[str, float]:
        """Calculate metrics for a specific version, handling both nested and flat data formats."""
        metrics = {}

        if data.empty or total_devices == 0:
            # Return zeros for all markers
            return {marker: {'count': 0, 'percentage': 0.0, 'markers_perc': 0.0} for marker in markers}

        # Check if this is aggregated data from combined penetrations
        is_aggregated = '_is_aggregated' in data.columns and data['_is_aggregated'].any()
        if is_aggregated:
            self.logger.info(f"Processing AGGREGATED data for version {version} with combined penetration", extra={})

        if force_direct_percentages and not is_aggregated:
            self.logger.debug(
                "Forcing direct percentage calculations for version %s due to combined penetration context",
                version,
            )

        force_direct = force_direct_percentages or is_aggregated

        # Check data format
        marker_col = None
        for col in ['metric_path', 'parameter', 'marker', 'code']:
            if col in data.columns:
                marker_col = col
                break

        if marker_col:
            # Flattened format: process like aamp_error does
            # Group by marker and aggregate metrics
            for marker in markers:
                marker_data = data[data[marker_col] == marker]
                if not marker_data.empty:
                    device_count = 0
                    if 'device_reported' in marker_data.columns:
                        device_count = marker_data['device_reported'].iloc[0]
                    elif 'count' in marker_data.columns:
                        device_count = marker_data['count'].iloc[0]
                    elif 'reported_count' in marker_data.columns:
                        device_count = marker_data['reported_count'].iloc[0]

                    markers_perc = 0.0
                    percentage = 0.0
                    precomputed_available = False

                    if not force_direct:
                        if 'metrics_average' in marker_data.columns:
                            markers_perc = marker_data['metrics_average'].iloc[0]
                        elif 'metrics_percentage' in marker_data.columns:
                            markers_perc = marker_data['metrics_percentage'].iloc[0]
                        elif 'percentage' in marker_data.columns:
                            markers_perc = marker_data['percentage'].iloc[0]

                        precomputed_available = not pd.isna(markers_perc) and markers_perc != 0.0

                    if precomputed_available:
                        percentage = markers_perc
                        calc_method = 'pre_calculated_average'
                    else:
                        if total_devices > 0:
                            percentage = (device_count / total_devices) * 100.0
                        markers_perc = percentage
                        calc_method = 'direct_from_counts'
                        if is_aggregated:
                            self.logger.debug(
                                f"Using direct aggregation for {marker}: device_count={device_count}, percentage={percentage:.4f}%"
                            )

                    # Get percentile values (occurrence metrics)
                    # metrics_25_percentile = occurrence count (device count)
                    # metrics_50_percentile = occurrence percentage
                    metrics_25_percentile = 0.0
                    metrics_50_percentile = 0.0
                    if not marker_data.empty:
                        if 'metrics_25_percentile' in marker_data.columns:
                            if is_aggregated:
                                # For combined penetrations: SUM occurrence counts, RECALCULATE percentage
                                # (Issue #15 fix)
                                metrics_25_percentile = marker_data['metrics_25_percentile'].sum()
                                # Recalculate percentage from summed count and VTC total devices
                                metrics_50_percentile = (metrics_25_percentile / total_devices * 100) if total_devices > 0 else 0.0
                                self.logger.debug(
                                    f"Combined penetration occurrence for {marker}: "
                                    f"count={metrics_25_percentile}, percentage={metrics_50_percentile:.4f}%"
                                )
                            else:
                                # Single penetration: use first value
                                metrics_25_percentile = marker_data['metrics_25_percentile'].iloc[0]
                                metrics_50_percentile = marker_data['metrics_50_percentile'].iloc[0] if 'metrics_50_percentile' in marker_data.columns else 0.0

                    metrics[marker] = {
                        'count': device_count,
                        'percentage': percentage,
                        'markers_perc': markers_perc,
                        'total_marker_count': device_count,
                        'metrics_25_percentile': metrics_25_percentile,
                        'metrics_50_percentile': metrics_50_percentile,
                        'calc_method': calc_method
                    }
                else:
                    metrics[marker] = {
                        'count': 0,
                        'percentage': 0.0,
                        'markers_perc': 0.0,
                        'total_marker_count': 0,
                        'calc_method': 'pre_calculated_average'
                    }
        else:
            # Original nested format
            total_marker_count = 0
            for marker in markers:
                device_count, markers_perc, metrics_25_percentile, metrics_50_percentile = self._extract_marker_count(data, marker)
                total_marker_count += device_count

                if force_direct:
                    percentage = (device_count / total_devices * 100) if total_devices > 0 else 0.0
                    markers_perc = percentage
                    calc_method = 'direct_from_counts'
                else:
                    percentage = markers_perc if markers_perc > 0 else (device_count / total_devices * 100) if total_devices > 0 else 0.0
                    calc_method = 'pre_calculated_average' if markers_perc > 0 else 'direct_from_counts'
                    if calc_method == 'direct_from_counts':
                        markers_perc = percentage
                
                metrics[marker] = {
                    'count': device_count,
                    'percentage': percentage,
                    'markers_perc': markers_perc,
                    'total_marker_count': device_count,
                    'metrics_25_percentile': metrics_25_percentile,  # For compare_day only
                    'metrics_50_percentile': metrics_50_percentile,
                    'calc_method': calc_method
                }
            
            # Add total across all markers
            if metrics:
                for marker in metrics:
                    metrics[marker]['total_marker_count_all'] = total_marker_count
        
        return metrics
    
    def _extract_marker_count(self, data: pd.DataFrame, marker: str) -> Tuple[float, float, float, float]:
        """
        Extract device count, percentage, and percentile values for a specific marker from DataFrame.
        
        Returns:
            Tuple of (device_count, marker_percentage, metrics_25_percentile, metrics_50_percentile)
        """
        total_count = 0
        total_percentage = 0.0
        rows_with_data = 0
        metrics_25_percentile = 0.0
        metrics_50_percentile = 0.0
        
        for _, row in data.iterrows():
            if 'parameters' in row and isinstance(row['parameters'], dict):
                if marker in row['parameters']:
                    marker_data = row['parameters'][marker]
                    if isinstance(marker_data, dict) and 'metrics' in marker_data:
                        metrics = marker_data['metrics']
                        if isinstance(metrics, dict):
                            total_count += metrics.get('device_reported', 0)
                            # Extract pre-calculated percentage from daily_metrics
                            if 'metrics_percentage' in metrics:
                                total_percentage += metrics.get('metrics_percentage', 0)
                                rows_with_data += 1
                            # Extract percentile values (from compare_day only)
                            # These should be single values, not summed
                            if rows_with_data == 1:  # Only take from first row (compare_day)
                                metrics_25_percentile = metrics.get('metrics_25_percentile', 0.0)
                                metrics_50_percentile = metrics.get('metrics_50_percentile', 0.0)
        
        # Average the percentage if we have multiple rows
        avg_percentage = total_percentage / rows_with_data if rows_with_data > 0 else 0.0
        
        return total_count, avg_percentage, metrics_25_percentile, metrics_50_percentile
    
    def _calculate_rolling_statistics(self, data: pd.DataFrame, version: str, 
                                      markers: List[str], total_devices: int) -> Dict:
        """Calculate 15-day moving average and standard deviation."""
        if data.empty or not markers:
            return {}
        
        stats = {}
        
        # Check data format
        marker_col = None
        for col in ['metric_path', 'parameter', 'marker', 'code']:
            if col in data.columns:
                marker_col = col
                break
        
        if marker_col:
            # Flattened format: process like aamp_error
            for marker in markers:
                marker_data = data[data[marker_col] == marker]
                if not marker_data.empty:
                    # Find percentage column
                    perc_col = None
                    for col in ['metrics_average', 'metrics_percentage', 'percentage', 'perc']:
                        if col in marker_data.columns:
                            perc_col = col
                            break
                    
                    if perc_col:
                        # Group by day and calculate statistics
                        daily_stats = marker_data.groupby('metrics_date')[perc_col].sum()
                        if not daily_stats.empty:
                            stats[marker] = {
                                'moving_average': daily_stats.mean(),
                                'standard_deviation': daily_stats.std() if len(daily_stats) > 1 else 0.0
                            }
                        else:
                            stats[marker] = {'moving_average': 0.0, 'standard_deviation': 0.0}
                    else:
                        # Fallback: calculate from device counts
                        count_col = None
                        for col in ['device_reported', 'count', 'reported_count']:
                            if col in marker_data.columns:
                                count_col = col
                                break
                        
                        if count_col:
                            daily_counts = marker_data.groupby('metrics_date')[count_col].sum()
                            daily_percentages = (daily_counts / total_devices * 100) if total_devices > 0 else daily_counts * 0
                            stats[marker] = {
                                'moving_average': daily_percentages.mean(),
                                'standard_deviation': daily_percentages.std() if len(daily_percentages) > 1 else 0.0
                            }
                        else:
                            stats[marker] = {'moving_average': 0.0, 'standard_deviation': 0.0}
                else:
                    stats[marker] = {'moving_average': 0.0, 'standard_deviation': 0.0}
        else:
            # Original nested format with defensive column checking
            for marker in markers:
                daily_values = []

                if 'metrics_date' in data.columns:
                    for date in data['metrics_date'].unique():
                        day_data = data[data['metrics_date'] == date]
                        device_count, markers_perc, _, _ = self._extract_marker_count(day_data, marker)
                        percentage = markers_perc if markers_perc > 0 else (device_count / total_devices * 100) if total_devices > 0 else 0.0
                        daily_values.append(percentage)
                else:
                    # No metrics_date column, process data as single day
                    device_count, markers_perc, _, _ = self._extract_marker_count(data, marker)
                    percentage = markers_perc if markers_perc > 0 else (device_count / total_devices * 100) if total_devices > 0 else 0.0
                    daily_values.append(percentage)
                
                if daily_values:
                    stats[marker] = {
                        'moving_average': np.mean(daily_values),
                        'standard_deviation': np.std(daily_values)
                    }
                else:
                    stats[marker] = {'moving_average': 0.0, 'standard_deviation': 0.0}
        
        return stats
    
    def _apply_pre_release_averaging(self, data: pd.DataFrame, version: str,
                                     markers: List[str], total_devices: int) -> Dict:
        """Apply averaging for pre-release VTCs across the time window."""
        if data.empty:
            return {
                marker: {
                    'count': 0,
                    'percentage': 0.0,
                    'raw_average_count': 0.0,
                    'raw_average_percentage': 0.0,
                    'metrics_25_percentile': 0.0,
                    'metrics_50_percentile': 0.0,
                    'calc_method': 'pre_release_average',
                }
                for marker in markers
            }
        
        averaged_metrics = {}
        
        # Check data format
        marker_col = None
        for col in ['metric_path', 'parameter', 'marker', 'code']:
            if col in data.columns:
                marker_col = col
                break
        
        if marker_col:
            # Flattened format
            for marker in markers:
                marker_data = data[data[marker_col] == marker]
                if not marker_data.empty:
                    # Find count column
                    count_col = None
                    for col in ['device_reported', 'count', 'reported_count']:
                        if col in marker_data.columns:
                            count_col = col
                            break
                    
                    if count_col:
                        # Calculate average across days
                        daily_counts = marker_data.groupby('metrics_date')[count_col].sum()
                        avg_count = daily_counts.mean() if not daily_counts.empty else 0.0
                        ceil_count = math.ceil(avg_count) if avg_count > 0 else 0
                        avg_percentage = (ceil_count / total_devices * 100) if total_devices > 0 else 0.0

                        percentile_avgs = self._average_percentile_values(marker_data)
                        
                        averaged_metrics[marker] = {
                            'count': ceil_count,
                            'percentage': avg_percentage,
                            'raw_average_count': avg_count,
                            'raw_average_percentage': (avg_count / total_devices * 100) if total_devices > 0 else 0.0,
                            'metrics_25_percentile': percentile_avgs['metrics_25_percentile'],
                            'metrics_50_percentile': percentile_avgs['metrics_50_percentile'],
                            'calc_method': 'pre_release_average',
                        }
                        
                        self.logger.debug(
                            "Pre-release averaging for %s: avg_count=%.6f ceil_count=%s (days=%s)",
                            marker,
                            avg_count,
                            ceil_count,
                            len(daily_counts),
                        )
                    else:
                        averaged_metrics[marker] = {
                            'count': 0,
                            'percentage': 0.0,
                            'raw_average_count': 0.0,
                            'raw_average_percentage': 0.0,
                            'metrics_25_percentile': 0.0,
                            'metrics_50_percentile': 0.0,
                            'calc_method': 'pre_release_average',
                        }
                else:
                    averaged_metrics[marker] = {
                        'count': 0,
                        'percentage': 0.0,
                        'raw_average_count': 0.0,
                        'raw_average_percentage': 0.0,
                        'metrics_25_percentile': 0.0,
                        'metrics_50_percentile': 0.0,
                        'calc_method': 'pre_release_average',
                    }
        else:
            # Original nested format with defensive column checking
            for marker in markers:
                total_count = 0
                days_with_data = 0
                metrics_25_values = []
                metrics_50_values = []

                if 'metrics_date' in data.columns:
                    for date in data['metrics_date'].unique():
                        day_data = data[data['metrics_date'] == date]
                        device_count, markers_perc, metrics_25_val, metrics_50_val = self._extract_marker_count(day_data, marker)
                        if device_count > 0:
                            total_count += device_count
                            days_with_data += 1
                        metrics_25_values.append(metrics_25_val)
                        metrics_50_values.append(metrics_50_val)
                else:
                    # No metrics_date column, process data as single day
                    device_count, markers_perc, metrics_25_val, metrics_50_val = self._extract_marker_count(data, marker)
                    if device_count > 0:
                        total_count += device_count
                        days_with_data += 1
                    metrics_25_values.append(metrics_25_val)
                    metrics_50_values.append(metrics_50_val)
                
                # Calculate average
                if days_with_data > 0:
                    avg_count = total_count / days_with_data
                    ceil_count = math.ceil(avg_count) if avg_count > 0 else 0
                    avg_percentage = (ceil_count / total_devices * 100) if total_devices > 0 else 0.0
                else:
                    avg_count = 0.0
                    ceil_count = 0
                    avg_percentage = 0.0
                
                # Average percentile fields
                if metrics_25_values:
                    avg_metrics_25 = sum(metrics_25_values) / len(metrics_25_values)
                else:
                    avg_metrics_25 = 0.0
                if metrics_50_values:
                    avg_metrics_50 = sum(metrics_50_values) / len(metrics_50_values)
                else:
                    avg_metrics_50 = 0.0

                averaged_metrics[marker] = {
                    'count': ceil_count,
                    'percentage': avg_percentage,
                    'raw_average_count': avg_count,
                    'raw_average_percentage': (avg_count / total_devices * 100) if total_devices > 0 else 0.0,
                    'metrics_25_percentile': avg_metrics_25,
                    'metrics_50_percentile': avg_metrics_50,
                    'calc_method': 'pre_release_average',
                }
                
                self.logger.debug(
                    "Pre-release averaging for %s: avg_count=%.6f ceil_count=%s over %s days",
                    marker,
                    avg_count,
                    ceil_count,
                    days_with_data,
                )
        
        return averaged_metrics

    def _average_percentile_values(self, marker_data: pd.DataFrame) -> Dict[str, float]:
        """Average metrics_25/metrics_50 percentiles across days for a marker."""
        result = {
            'metrics_25_percentile': 0.0,
            'metrics_50_percentile': 0.0,
        }

        if marker_data is None or marker_data.empty:
            return result

        for column in ['metrics_25_percentile', 'metrics_50_percentile']:
            if column not in marker_data.columns:
                continue

            series = marker_data[column].dropna()
            if series.empty:
                continue

            if 'metrics_date' in marker_data.columns:
                daily_values = marker_data.groupby('metrics_date')[column].mean().dropna()
                if not daily_values.empty:
                    result[column] = float(daily_values.mean())
                    continue

            result[column] = float(series.mean())

        return result
    
    def _generate_vectorized_results(self, base_metrics: Dict, compare_metrics: Dict,
                                     base_stats: Dict, vtc_entry: Dict) -> List[Dict]:
        """Generate results using vectorized operations."""
        # Collect all unique markers
        all_markers = set()
        if base_metrics:
            all_markers.update(base_metrics.keys())
        if compare_metrics:
            all_markers.update(compare_metrics.keys())
        
        if not all_markers:
            return []
        
        results = []
        
        for marker in sorted(all_markers):
            # Extract metrics with safe defaults
            base_data = base_metrics.get(marker, {'count': 0, 'percentage': 0.0})
            compare_data = compare_metrics.get(marker, {'count': 0, 'percentage': 0.0})
            stats_data = base_stats.get(marker, {'moving_average': 0.0, 'standard_deviation': 0.0})
            
            # Handle dict vs float types
            if isinstance(base_data, dict):
                base_count = base_data.get('count', 0)
                base_percentage = base_data.get('percentage', 0.0)
                base_markers_perc = base_data.get('markers_perc', 0.0)
                base_total_marker_count = base_data.get('total_marker_count', 0)
                base_total_marker_count_all = base_data.get('total_marker_count_all', 0)
                # Extract base percentiles
                base_metrics_25_percentile = base_data.get('metrics_25_percentile', 0.0)
                base_metrics_50_percentile = base_data.get('metrics_50_percentile', 0.0)
                base_calc_method = base_data.get('calc_method', 'pre_calculated_average')
            else:
                base_count = base_data
                base_percentage = base_data
                base_markers_perc = 0.0
                base_total_marker_count = 0
                base_total_marker_count_all = 0
                base_metrics_25_percentile = 0.0
                base_metrics_50_percentile = 0.0
                base_calc_method = 'direct_from_counts'
            
            if isinstance(compare_data, dict):
                compare_count = compare_data.get('count', 0)
                compare_percentage = compare_data.get('percentage', 0.0)
                compare_markers_perc = compare_data.get('markers_perc', 0.0)
                compare_total_marker_count = compare_data.get('total_marker_count', 0)
                compare_total_marker_count_all = compare_data.get('total_marker_count_all', 0)
                # Extract compare percentiles
                compare_metrics_25_percentile = compare_data.get('metrics_25_percentile', 0.0)
                compare_metrics_50_percentile = compare_data.get('metrics_50_percentile', 0.0)
                compare_calc_method = compare_data.get('calc_method', 'pre_calculated_average')
            else:
                compare_count = compare_data
                compare_percentage = compare_data
                compare_markers_perc = 0.0
                compare_total_marker_count = 0
                compare_total_marker_count_all = 0
                compare_metrics_25_percentile = 0.0
                compare_metrics_50_percentile = 0.0
                compare_calc_method = 'direct_from_counts'
            
            # Calculate relative difference
            if base_percentage > 0:
                r_freq_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
            else:
                r_freq_diff = -9999.0 if compare_percentage > 0 else 0.0
            
            # Add comparison type (from SQL logic)
            comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison')
            
            result = {
                'marker': marker,
                'base_count': base_count,
                'compare_count': compare_count,
                'base_percentage': base_percentage,
                'compare_percentage': compare_percentage,
                'base_markers_perc': base_markers_perc,  # Pre-calculated % from daily_metrics
                'compare_markers_perc': compare_markers_perc,  # Pre-calculated % from daily_metrics
                'total_marker_count': compare_total_marker_count,  # Individual marker count
                'base_total_marker_count': base_total_marker_count_all,  # Total across all markers for base
                'compare_total_marker_count': compare_total_marker_count_all,  # Total across all markers for compare
                'r_freq_diff': r_freq_diff,
                'moving_avg': stats_data.get('moving_average', 0.0),
                'std_dev': stats_data.get('standard_deviation', 0.0),
                'comparison_type': comparison_type,
                # New percentile fields with requested naming
                'base_count_by_occurance': base_metrics_25_percentile,  # From base metrics_25_percentile
                'compare_count_by_occurance': compare_metrics_25_percentile,  # From compare metrics_25_percentile
                'base_reboot_perc_by_occurance': base_metrics_50_percentile,  # From base metrics_50_percentile
                'compare_reboot_perc_by_occurance': compare_metrics_50_percentile,  # From compare metrics_50_percentile
                'base_calc_method': base_calc_method,
                'compare_calc_method': compare_calc_method
            }
            
            results.append(result)
        
        return results
    
    @profile_operation("metrics_calculation_separated", metadata={"component": "unscheduled_reboots_metrics"})
    def calculate_metrics_separated(self,
                                   base_raw_data: pd.DataFrame = None,
                                   compare_raw_data: pd.DataFrame = None,
                                   base_statistical_data: pd.DataFrame = None,
                                   base_version: str = None,
                                   compare_version: str = None,
                                   base_version_date = None,
                                   compare_version_date = None,
                                   compare_date = None,
                                   partner: str = None,
                                   vtc_entry: Dict[str, Any] = None,
                                   pipeline_parameters: Dict[str, Any] = None,
                                   affected_window_days: int = None,
                                   statistical_window_days: int = None,
                                   **kwargs) -> Dict[str, Any]:
        """
        Calculate metrics using SEPARATED base and compare data to prevent contamination.
        This method is called by the dedicated coordinator with pre-separated data.
        
        Args:
            base_raw_data: Base version data ONLY (for affected counts)
            compare_raw_data: Compare version data ONLY (for affected counts)
            base_statistical_data: Base version data for statistical calculations (15-day window)
            base_version: Base version identifier
            compare_version: Compare version identifier
            compare_date: Target comparison date
            partner: Partner filter
            vtc_entry: VTC entry containing metadata
            pipeline_parameters: Configuration parameters from pipeline
            affected_window_days: Time window for affected counts (1 for post, 60 for pre)
            statistical_window_days: Time window for statistical calculations (always 15)
            **kwargs: Additional parameters
            
        Returns:
            Dict with separated metrics for each reboot marker
        """
        self.logger.info(
            "Calculating unscheduled_reboots metrics with SEPARATED base and compare data",
            extra={"feature": "unscheduled_reboots", "data_separation": "complete"}
        )
        
        # Validate required data
        if base_raw_data is None or compare_raw_data is None:
            self.logger.error("Missing required separated data: base_raw_data or compare_raw_data", extra={})
            return {'status': 'error', 'message': 'Missing required separated data'}
        
        pipeline_parameters = pipeline_parameters or {}
        maintenance_window_enabled = pipeline_parameters.get(
            'maintenance_window_enabled', False
        )
        release_type = (vtc_entry or {}).get(
            'release_type',
            pipeline_parameters.get('release_type', 'post')
        )
        temporal_config = pipeline_parameters.get('comparison_temporal_config') or {}

        # Configure time windows
        if affected_window_days is not None:
            self.affected_window_days = affected_window_days
        else:
            self.affected_window_days = 60 if release_type == 'pre' else 1

        if statistical_window_days is not None:
            self.statistical_window_days = statistical_window_days
        else:
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)

        if not self.statistical_window_days:
            self.statistical_window_days = 15

        self.window_days = self.statistical_window_days

        self.logger.info(
            "Time windows - Affected: %s days, Statistical: %s days",
            self.affected_window_days,
            self.statistical_window_days
        )

        # Normalize input DataFrames
        if not isinstance(base_raw_data, pd.DataFrame):
            base_raw_data = pd.DataFrame(base_raw_data)
        if not isinstance(compare_raw_data, pd.DataFrame):
            compare_raw_data = pd.DataFrame(compare_raw_data)
        if base_statistical_data is not None and not isinstance(base_statistical_data, pd.DataFrame):
            base_statistical_data = pd.DataFrame(base_statistical_data)

        base_raw_data = self._validate_single_source(base_raw_data.copy(), 'base')
        compare_raw_data = self._validate_single_source(compare_raw_data.copy(), 'compare')
        if base_statistical_data is not None:
            base_statistical_data = self._validate_single_source(base_statistical_data.copy(), 'base')

        if '_data_source' not in base_raw_data.columns:
            base_raw_data['_data_source'] = 'base'
        if '_data_source' not in compare_raw_data.columns:
            compare_raw_data['_data_source'] = 'compare'
        if base_statistical_data is not None and '_data_source' not in base_statistical_data.columns:
            base_statistical_data['_data_source'] = 'base'

        # Convert dates to pandas Timestamps
        base_version_ts = pd.to_datetime(base_version_date) if base_version_date is not None else None
        compare_version_ts = pd.to_datetime(compare_version_date) if compare_version_date is not None else None
        compare_date_ts = pd.to_datetime(compare_date) if compare_date is not None else None

        if base_version_ts is None:
            base_version_ts = compare_date_ts
        if compare_version_ts is None:
            compare_version_ts = compare_date_ts

        # Ensure metrics_date columns are datetime
        for dataset in (base_raw_data, compare_raw_data, base_statistical_data):
            if dataset is not None and 'metrics_date' in dataset.columns:
                dataset.loc[:, 'metrics_date'] = pd.to_datetime(dataset['metrics_date'], errors='coerce')

        raw_data = pd.concat([base_raw_data, compare_raw_data], ignore_index=True)
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, 'metrics_date'] = pd.to_datetime(raw_data['metrics_date'], errors='coerce')
        else:
            self.logger.warning(
                "No 'metrics_date' column found in separated raw_data. Columns: %s",
                raw_data.columns.tolist()
            )
            return {'status': 'error', 'message': 'Missing metrics_date column in raw data'}

        # Prepare day-specific and historical datasets
        base_day_data = self._filter_day_data(base_raw_data, base_version_ts, source='base')
        compare_day_data = self._filter_day_data(compare_raw_data, compare_version_ts, source='compare')

        if base_statistical_data is not None and not base_statistical_data.empty:
            if 'metrics_date' in base_statistical_data.columns:
                base_statistical_data.loc[:, 'metrics_date'] = pd.to_datetime(base_statistical_data['metrics_date'], errors='coerce')
            base_historical_data = self._filter_historical_data(
                base_statistical_data,
                base_version_ts,
                source='base',
                window_days=self.statistical_window_days
            )
        else:
            base_historical_data = self._filter_historical_data(
                base_raw_data,
                base_version_ts,
                source='base',
                window_days=self.statistical_window_days
            )

        markers = self._extract_reboot_markers(raw_data)

        base_total_devices = vtc_entry.get('base_total_device_count', 0) if vtc_entry else 0
        compare_total_devices = vtc_entry.get('compare_total_device_count', 0) if vtc_entry else 0

        base_tokens = self._collect_penetration_tokens('base', vtc_entry, pipeline_parameters)
        compare_tokens = self._collect_penetration_tokens('compare', vtc_entry, pipeline_parameters)
        base_force_direct = self._should_force_direct_percentages(base_tokens)
        compare_force_direct = self._should_force_direct_percentages(compare_tokens)

        base_metrics = self._calculate_version_metrics(
            base_day_data,
            base_version,
            markers,
            base_total_devices,
            force_direct_percentages=base_force_direct
        )

        compare_metrics = self._calculate_version_metrics(
            compare_day_data,
            compare_version,
            markers,
            compare_total_devices,
            force_direct_percentages=compare_force_direct
        )

        base_stats = self._calculate_rolling_statistics(
            base_historical_data,
            base_version,
            markers,
            base_total_devices
        )

        if release_type == 'pre':
            averaging_source = base_historical_data if not base_historical_data.empty else base_day_data
            base_metrics = self._apply_pre_release_averaging(
                averaging_source,
                base_version,
                markers,
                base_total_devices
            )

        analysis_settings = {
            'statistical_window_days': self.statistical_window_days,
            'affected_window_days': self.affected_window_days,
            'temporal_config': temporal_config
        }

        results = self._generate_vectorized_results(
            base_metrics, compare_metrics, base_stats, vtc_entry or {}
        )

        analysis_days = (
            len(base_historical_data['metrics_date'].dropna().unique())
            if not base_historical_data.empty and 'metrics_date' in base_historical_data.columns
            else 0
        )

        return {
            'status': 'success',
            'data': results,
            'metadata': {
                'base_version': base_version,
                'compare_version': compare_version,
                'analysis_days': analysis_days,
                'total_markers': len(markers),
                'maintenance_window_applied': maintenance_window_enabled,
                'release_type': release_type,
                'data_separation': 'complete'
            },
            'analysis_settings': analysis_settings
        }
    
    def _collect_penetration_tokens(
        self,
        side: str,
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> List[str]:
        """Gather normalized penetration tokens for the requested side."""

        vtc_entry = vtc_entry or {}
        pipeline_parameters = pipeline_parameters or {}
        pipeline_filters = pipeline_parameters.get('penetration_filters') or {}
        context_filters = pipeline_filters.get('context') or {}

        candidates: List[Any] = []
        side_lower = (side or '').lower()

        if side_lower == 'base':
            candidates.extend([
                pipeline_filters.get('base'),
                context_filters.get('base_filters'),
                vtc_entry.get('_resolved_base_penetrations'),
                vtc_entry.get('base_penetration_normalized'),
                vtc_entry.get('base_penetration'),
            ])
        else:
            candidates.extend([
                pipeline_filters.get('compare'),
                context_filters.get('compare_filters'),
                vtc_entry.get('_resolved_compare_penetrations'),
                vtc_entry.get('compare_penetration_normalized'),
                vtc_entry.get('compare_penetration'),
                vtc_entry.get('current_penetration'),
            ])

        resolved: List[str] = []
        seen: Set[str] = set()
        for candidate in candidates:
            for token in normalize_penetration_values(candidate):
                if not token:
                    continue
                if token in seen:
                    continue
                seen.add(token)
                resolved.append(token)

        return resolved

    def _should_force_direct_percentages(self, tokens: List[str]) -> bool:
        """Return True when any token represents a combined penetration."""

        if not tokens:
            return False

        for token in tokens:
            if token and is_combined_penetration(token):
                return True

        return False

    def _validate_single_source(self, data: pd.DataFrame, expected_source: str) -> pd.DataFrame:
        """
        Validate that DataFrame contains only data from a single source.
        
        Args:
            data: DataFrame to validate
            expected_source: Expected data source ('base' or 'compare')
            
        Returns:
            Validated DataFrame
            
        Raises:
            ValueError: If data contains mixed sources
        """
        if data.empty:
            return data
        
        # Check if _data_source column exists
        if '_data_source' in data.columns:
            unique_sources = data['_data_source'].unique()
            if len(unique_sources) > 1:
                self.logger.error(f"Data contamination detected: Multiple sources {unique_sources} in {expected_source} data", extra={})
                raise ValueError(f"Data contamination: Expected only '{expected_source}' but found {unique_sources}")
            
            if len(unique_sources) == 1 and unique_sources[0] != expected_source:
                self.logger.error(f"Wrong data source: Expected '{expected_source}' but found '{unique_sources[0]}'", extra={})
                raise ValueError(f"Wrong data source: Expected '{expected_source}' but found '{unique_sources[0]}'")
        
        return data
    
    def _calculate_averaged_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, float]:
        """
        Calculate averaged affected counts for pre-release analysis.
        
        This method calculates the average device count across the time window
        for each marker, used in pre-release VTCs where averaging is needed.
        
        Args:
            data: DataFrame with marker data
            version: Version identifier (not used but kept for compatibility)
            
        Returns:
            Dict mapping marker -> averaged count
        """
        if data.empty:
            return {}
        
        # Extract markers from data
        markers = self._extract_reboot_markers(data)
        averaged_counts = {}
        
        for marker in markers:
            total_count = 0
            days_with_data = 0
            
            # Group by date and calculate daily counts
            if 'metrics_date' in data.columns:
                for date in data['metrics_date'].unique():
                    day_data = data[data['metrics_date'] == date]
                    device_count, _, _, _ = self._extract_marker_count(day_data, marker)
                    if device_count > 0:
                        total_count += device_count
                        days_with_data += 1
            else:
                # No metrics_date column, process data as single day
                device_count, _, _, _ = self._extract_marker_count(data, marker)
                if device_count > 0:
                    total_count += device_count
                    days_with_data += 1
            
            # Calculate average
            if days_with_data > 0:
                averaged_counts[marker] = total_count / days_with_data
            else:
                averaged_counts[marker] = 0
                
            self.logger.debug(f"Averaged count for {marker}: {averaged_counts[marker]:.2f} over {days_with_data} days", extra={})
        
        return averaged_counts