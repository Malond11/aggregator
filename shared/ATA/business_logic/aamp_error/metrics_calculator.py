"""
AAMP Error Metrics Calculator

Handles metric calculations for AAMP error analysis using vectorized pandas operations.
Follows all_issues_error_compare patterns for performance and accuracy.

Key Features:
- Uses pre-calculated error_perc field directly (no calculation needed)
- Vectorized DataFrame operations throughout
- 15-day moving statistics calculation
- Marker-level aggregation support
- Complete data source separation awareness
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, Tuple

from src.utils.logger import logger as powertools_logger, log_operation
from ...observability.performance_profiler import profile_operation


class AAMPErrorMetricsCalculator:
    """
    Handles metric calculations for AAMP error analysis.
    
    Key differentiator: Uses error_perc field directly from raw data
    instead of calculating percentages from counts.
    """
    
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize AAMPErrorMetricsCalculator.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15)
        """
        self.window_days = time_window
        self.logger = logger or powertools_logger
        self._window_summary = None
        
    @profile_operation("aamp_error_metrics", metadata={"component": "metrics_calculator"})
    def calculate_metrics(self,
                         raw_data: pd.DataFrame = None,
                         base_version: str = None,
                         compare_version: str = None,
                         base_version_date = None,
                         compare_version_date = None,
                         compare_date = None,
                         partner: str = None,
                         vtc_entry: Dict[str, Any] = None,
                         pipeline_parameters: Dict[str, Any] = None,
                         **kwargs) -> Dict[str, Any]:
        """
        Calculate AAMP error metrics using vectorized operations.

        This implementation uses the error_perc field directly from the data,
        matching the SQL implementation that uses pre-calculated percentages.

        Args:
            raw_data: DataFrame with daily metrics data
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date (fallback for version dates)
            partner: Partner filter
            vtc_entry: VTC entry containing device counts
            pipeline_parameters: Configuration parameters from pipeline
            
        Returns:
            Dict with metrics for each error marker
        """
        
        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for aamp_error metrics calculation")

        # Validate inputs
        if raw_data is None or raw_data.empty:
            self.logger.warning("No data provided for AAMP error metrics calculation", extra={})
            return {
                'status': 'no_data',
                'message': 'No data available for analysis',
                'data': []
            }
        
        # Extract time windows from pipeline parameters
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        # Handle time windows
        self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 1)
        self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
        self.window_days = self.statistical_window_days
        
        self.logger.debug(
            f"AAMP Error metrics calculation: release_type={release_type}, "
            f"affected_window={self.affected_window_days} days, "
            f"statistical_window={self.statistical_window_days} days"
        )

        # Resolve version-specific dates with fallback to compare_date
        # Use version-specific dates if available, fallback to compare_date
        if base_version_date:
            if isinstance(base_version_date, str):
                base_version_date = pd.to_datetime(base_version_date)
        else:
            base_version_date = compare_date if isinstance(compare_date, datetime) else pd.to_datetime(compare_date) if compare_date else None

        if compare_version_date:
            if isinstance(compare_version_date, str):
                compare_version_date = pd.to_datetime(compare_version_date)
        else:
            compare_version_date = compare_date if isinstance(compare_date, datetime) else pd.to_datetime(compare_date) if compare_date else None

        # Ensure datetime format (for backward compatibility)
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        # OPTIMIZED: Single-pass filtering for both datasets
        # For AAMP error, we should use base_version_date for historical data
        # CRITICAL FIX: Pass both base_version_date and compare_version_date for Gate Wise support
        compare_day_data, historical_data = self._prepare_filtered_datasets(
            raw_data, compare_version_date, base_version_date
        )
        
        # Identify required columns based on schema
        # For AAMP, we expect: marker/code, error_perc, version/all_fields, _data_source
        self.logger.debug(f"Available columns in raw_data: {list(raw_data.columns)}")

        marker_col = self._identify_marker_column(raw_data)
        version_col = self._identify_version_column(raw_data)
        perc_col = self._identify_percentage_column(raw_data)

        if not all([marker_col, version_col, perc_col]):
            self.logger.error(
                f"Missing required columns. Found: marker={marker_col}, "
                f"version={version_col}, percentage={perc_col}. "
                f"Available columns: {list(raw_data.columns)}"
            )
            return {'status': 'error', 'message': 'Missing required columns', 'data': []}

        # CRITICAL FIX: Re-validate columns exist in compare_day_data after filtering
        # The columns detected in raw_data might not exist in filtered datasets
        if not compare_day_data.empty:
            if version_col not in compare_day_data.columns:
                self.logger.warning(
                    f"Version column '{version_col}' missing in compare_day_data. "
                    f"Available: {list(compare_day_data.columns)}. Attempting re-detection..."
                )
                version_col = self._identify_version_column(compare_day_data)
                if not version_col:
                    self.logger.error(f"Cannot identify version column in compare_day_data", extra={})
                    return {'status': 'error', 'message': 'Missing version column in filtered data', 'data': []}

            if marker_col not in compare_day_data.columns:
                self.logger.warning(
                    f"Marker column '{marker_col}' missing in compare_day_data. "
                    f"Available: {list(compare_day_data.columns)}. Attempting re-detection..."
                )
                marker_col = self._identify_marker_column(compare_day_data)
                if not marker_col:
                    self.logger.error(f"Cannot identify marker column in compare_day_data", extra={})
                    return {'status': 'error', 'message': 'Missing marker column in filtered data', 'data': []}

            if perc_col not in compare_day_data.columns:
                self.logger.warning(
                    f"Percentage column '{perc_col}' missing in compare_day_data. "
                    f"Available: {list(compare_day_data.columns)}. Attempting re-detection..."
                )
                perc_col = self._identify_percentage_column(compare_day_data)
                if not perc_col:
                    self.logger.error(f"Cannot identify percentage column in compare_day_data", extra={})
                    return {'status': 'error', 'message': 'Missing percentage column in filtered data', 'data': []}
        
        # Calculate metrics with data source awareness
        base_metrics = self._calculate_version_metrics(
            compare_day_data[compare_day_data['_data_source'] == 'base'] if '_data_source' in compare_day_data.columns else compare_day_data[compare_day_data[version_col] == base_version],
            base_version,
            marker_col,
            version_col,
            perc_col
        )
        
        compare_metrics = self._calculate_version_metrics(
            compare_day_data[compare_day_data['_data_source'] == 'compare'] if '_data_source' in compare_day_data.columns else compare_day_data[compare_day_data[version_col] == compare_version],
            compare_version,
            marker_col,
            version_col,
            perc_col
        )
        
        # Calculate 15-day statistics for base version
        # CRITICAL FIX: Check if historical_data is empty before filtering (combined penetration has no historical data)
        if historical_data.empty:
            base_stats_data = historical_data  # Pass empty DataFrame to _calculate_rolling_statistics
        elif '_data_source' in historical_data.columns:
            base_stats_data = historical_data[historical_data['_data_source'] == 'base']
        else:
            base_stats_data = historical_data[historical_data[version_col] == base_version]

        base_stats = self._calculate_rolling_statistics(
            base_stats_data,
            base_version,
            marker_col,
            version_col,
            perc_col
        )
        
        # Calculate actual device counts per marker from daily_metrics
        base_device_counts = self._calculate_device_counts(
            compare_day_data[compare_day_data['_data_source'] == 'base'] if '_data_source' in compare_day_data.columns else compare_day_data[compare_day_data[version_col] == base_version],
            base_version,
            marker_col,
            version_col
        )
        
        compare_device_counts = self._calculate_device_counts(
            compare_day_data[compare_day_data['_data_source'] == 'compare'] if '_data_source' in compare_day_data.columns else compare_day_data[compare_day_data[version_col] == compare_version],
            compare_version,
            marker_col,
            version_col
        )
        
        # Vectorized result generation
        results = self._generate_vectorized_results(
            base_metrics, compare_metrics, base_stats, vtc_entry,
            base_device_counts, compare_device_counts
        )
        
        # Log summary
        self.logger.info(
            f"AAMP Error metrics calculated: {len(results)} markers analyzed, "
            f"base_version={base_version}, compare_version={compare_version}"
        )
        
        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get('comparison_type', vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison')

        return {
            'status': 'success',
            'data': results,
            'metadata': {
                'base_version': base_version,
                'compare_version': compare_version,
                'analysis_days': len(historical_data['metrics_date'].unique()) if 'metrics_date' in historical_data.columns else 0,
                'total_markers': len(results)
            },
            'vtc_entry': vtc_entry or {},
            'analysis_settings': {
                'statistical_window_days': self.statistical_window_days,
                'affected_window_days': self.affected_window_days,
                'temporal_config': temporal_config
            },
            'calculation_mode': 'strategy_aligned',
            'comparison_type': comparison_type
        }
    
    def _identify_marker_column(self, df: pd.DataFrame) -> Optional[str]:
        """Identify the marker/error code column."""
        possible_names = ['marker', 'code', 'metric_path', 'error_code', 'parameter']
        for col in possible_names:
            if col in df.columns:
                return col
        return None
    
    def _identify_version_column(self, df: pd.DataFrame) -> Optional[str]:
        """Identify the version column."""
        possible_names = ['all_fields', 'version', 'firmware_version', 'imageName']
        for col in possible_names:
            if col in df.columns:
                return col
        return None
    
    def _identify_percentage_column(self, df: pd.DataFrame) -> Optional[str]:
        """Identify the percentage column - direct approach like tickets feature."""
        # Direct check: Use metrics_average if available (pre-calculated from data pipeline)
        if 'metrics_average' in df.columns:
            self.logger.info(f"AAMP Error: Using metrics_average from daily_metrics for percentage values", extra={})
            return 'metrics_average'

        # Fallback to error_perc for legacy compatibility
        if 'error_perc' in df.columns:
            self.logger.info(f"AAMP Error: metrics_average not available, using error_perc column")
            return 'error_perc'

        self.logger.warning("AAMP Error: No percentage column found (neither metrics_average nor error_perc)", extra={})
        return None
    
    def _prepare_filtered_datasets(self, raw_data: pd.DataFrame,
                                  compare_date: datetime,
                                  base_date: datetime = None) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """
        Single-pass filtering for optimal performance with Gate Wise Comparison support.

        CRITICAL FIX (2025-10-11): For Gate Wise Comparison, base and compare versions
        may have different dates (temporal asymmetry). This method now handles version-specific
        dates to prevent data loss when base_version_date ≠ compare_version_date.

        Args:
            raw_data: Complete DataFrame with _data_source column ('base' or 'compare')
            compare_date: Compare version date
            base_date: Base version date (for Gate Wise), defaults to compare_date if None

        Returns:
            Tuple of (compare_day_data, historical_data)
        """
        # Default base_date to compare_date for backward compatibility (Date Wise)
        if base_date is None:
            base_date = compare_date

        # Ensure metrics_date column exists and is datetime
        if 'metrics_date' in raw_data.columns:
            raw_data['metrics_date'] = pd.to_datetime(raw_data['metrics_date'])
        elif 'insert_day' in raw_data.columns:
            raw_data['metrics_date'] = pd.to_datetime(raw_data['insert_day'])
        else:
            # Assume all data is for compare date if no date column
            raw_data['metrics_date'] = compare_date

        # Check if we have data source identifiers (Gate Wise Comparison scenario)
        has_data_source = '_data_source' in raw_data.columns

        if has_data_source:
            # Gate Wise Comparison: Different dates for base and compare
            # Base data uses base_date, compare data uses compare_date
            # CRITICAL: For combined penetrations, workflow coordinator fetches ONLY the target date
            # (no historical data), so we need to include ALL fetched data in compare_day_data

            # Get unique dates to determine if we have historical data
            base_dates = raw_data[raw_data['_data_source'] == 'base']['metrics_date'].unique()
            compare_dates = raw_data[raw_data['_data_source'] == 'compare']['metrics_date'].unique()

            # Check if we only have single-day data (combined penetration scenario)
            base_single_day = len(base_dates) == 1
            compare_single_day = len(compare_dates) == 1

            if base_single_day and compare_single_day:
                # Combined penetration scenario: All data is "compare_day_data", no historical
                compare_day_data = raw_data.copy()
                historical_data = pd.DataFrame()  # Empty - no historical data fetched

                self.logger.info(
                    f"Gate Wise (Combined Penetration): base_date={base_date.strftime('%Y-%m-%d')}, "
                    f"compare_date={compare_date.strftime('%Y-%m-%d')}, "
                    f"compare_day={len(compare_day_data)} rows "
                    f"(base={len(compare_day_data[compare_day_data['_data_source']=='base'])}, "
                    f"compare={len(compare_day_data[compare_day_data['_data_source']=='compare'])}), "
                    f"historical=0 rows (combined penetration - single day only), "
                    f"columns={list(compare_day_data.columns)}"
                )
            else:
                # Standard Gate Wise: Separate compare_day and historical data
                base_compare_mask = (
                    ((raw_data['_data_source'] == 'base') & (raw_data['metrics_date'] == base_date)) |
                    ((raw_data['_data_source'] == 'compare') & (raw_data['metrics_date'] == compare_date))
                )

                # Historical data: base version uses base_date as anchor, compare uses compare_date
                base_start_date = base_date - timedelta(days=self.window_days - 1)
                compare_start_date = compare_date - timedelta(days=self.window_days - 1)

                historical_mask = (
                    ((raw_data['_data_source'] == 'base') &
                     (raw_data['metrics_date'] < base_date) &
                     (raw_data['metrics_date'] >= base_start_date)) |
                    ((raw_data['_data_source'] == 'compare') &
                     (raw_data['metrics_date'] < compare_date) &
                     (raw_data['metrics_date'] >= compare_start_date))
                )

                compare_day_data = raw_data.loc[base_compare_mask].copy()
                historical_data = raw_data.loc[historical_mask].copy()

                self.logger.debug(
                    f"Gate Wise filtering: base_date={base_date.strftime('%Y-%m-%d')}, "
                    f"compare_date={compare_date.strftime('%Y-%m-%d')}, "
                    f"compare_day={len(compare_day_data)} rows "
                    f"(base={len(compare_day_data[compare_day_data['_data_source']=='base'])}, "
                    f"compare={len(compare_day_data[compare_day_data['_data_source']=='compare'])}), "
                    f"historical={len(historical_data)} rows"
                )
        else:
            # Date Wise Comparison: Same date for both versions (backward compatibility)
            start_date = compare_date - timedelta(days=self.window_days - 1)

            compare_mask = raw_data['metrics_date'] == compare_date
            historical_mask = (raw_data['metrics_date'] < compare_date) & \
                             (raw_data['metrics_date'] >= start_date)

            compare_day_data = raw_data.loc[compare_mask].copy()
            historical_data = raw_data.loc[historical_mask].copy()

            self.logger.debug(
                f"Date Wise filtering: compare_date={compare_date.strftime('%Y-%m-%d')}, "
                f"compare_day={len(compare_day_data)} rows, "
                f"historical={len(historical_data)} rows"
            )

        return compare_day_data, historical_data
    
    def _calculate_version_metrics(self, data: pd.DataFrame, version: str,
                                   marker_col: str, version_col: str,
                                   perc_col: str) -> Dict:
        """
        Calculate metrics for a specific version - direct approach like tickets.

        When metrics_average is available, use it directly as it contains pre-calculated
        percentages from the data pipeline. Otherwise use error_perc.

        Args:
            data: DataFrame filtered for specific version
            version: Version identifier
            marker_col: Name of marker column
            version_col: Name of version column
            perc_col: Name of percentage column (metrics_average or error_perc)

        Returns:
            Dict mapping marker to percentage
        """
        if data.empty:
            return {}

        # Direct extraction: metrics_average and error_perc are pre-calculated percentages
        # Just take first value per marker to handle any duplicates from bulk fetch
        metrics = data.groupby(marker_col)[perc_col].first().to_dict()

        # More explicit logging when using metrics_average
        if perc_col == 'metrics_average':
            self.logger.debug(
                f"AAMP Error: Extracted metrics_average for {version}: {len(metrics)} markers, "
                f"sample: {list(metrics.items())[:3] if metrics else 'none'}"
            )
        else:
            self.logger.debug(
                f"AAMP Error: Extracted {perc_col} for {version}: {len(metrics)} markers, "
                f"sample: {list(metrics.items())[:3] if metrics else 'none'}"
            )

        return metrics
    
    def _calculate_rolling_statistics(self, data: pd.DataFrame, version: str,
                                     marker_col: str, version_col: str,
                                     perc_col: str) -> Dict:
        """
        Calculate 15-day moving average and standard deviation.
        
        Args:
            data: Historical DataFrame
            version: Version identifier
            marker_col: Name of marker column
            version_col: Name of version column
            perc_col: Name of percentage column
            
        Returns:
            Dict with statistics per marker
        """
        if data.empty:
            return {}
        
        # Group by day and marker, then calculate daily percentages
        daily_stats = data.groupby(['metrics_date', marker_col])[perc_col].sum().reset_index()
        
        # Calculate statistics per marker
        stats = daily_stats.groupby(marker_col)[perc_col].agg([
            ('moving_average', 'mean'),
            ('standard_deviation', 'std')
        ]).fillna(0).to_dict('index')
        
        self.logger.debug(
            f"Rolling statistics for {version}: {len(stats)} markers, "
            f"window={self.window_days} days"
        )
        
        return stats
    
    def _calculate_device_counts(self, data: pd.DataFrame, version: str,
                                marker_col: str, version_col: str) -> Dict:
        """
        Calculate device counts for each marker from daily_metrics.
        
        This matches the SQL logic that SUMs reported_count per marker.
        
        Args:
            data: DataFrame filtered for specific version
            version: Version identifier
            marker_col: Name of marker column
            version_col: Name of version column
            
        Returns:
            Dict mapping marker to device count
        """
        if data.empty:
            return {}
        
        # Identify the device count column
        # AAMP error uses 'device_reported' in daily_metrics
        count_col = None
        if 'device_reported' in data.columns:
            count_col = 'device_reported'
        elif 'count' in data.columns:
            count_col = 'count'
        elif 'reported_count' in data.columns:
            count_col = 'reported_count'
        
        if not count_col:
            self.logger.warning(f"No device count column found for version {version}", extra={})
            return {}
        
        # Group by marker and sum device counts
        counts = data.groupby(marker_col)[count_col].sum().astype(int).to_dict()
        
        self.logger.debug(
            f"Device counts for {version}: {len(counts)} markers, "
            f"sample: {list(counts.items())[:3] if counts else 'none'}"
        )
        
        return counts
    
    def _generate_vectorized_results(self, base_metrics: Dict, compare_metrics: Dict,
                                    base_stats: Dict, vtc_entry: Dict,
                                    base_device_counts: Dict, compare_device_counts: Dict) -> list:
        """
        Generate results using vectorized operations.
        
        Args:
            base_metrics: Base version metrics
            compare_metrics: Compare version metrics
            base_stats: Base version statistics
            vtc_entry: VTC entry with total device counts
            base_device_counts: Actual device counts per marker for base version
            compare_device_counts: Actual device counts per marker for compare version
            
        Returns:
            List of marker results
        """
        # Collect all unique markers
        all_markers = set(base_metrics.keys()) | set(compare_metrics.keys())
        
        if not all_markers:
            return []
        
        # Create DataFrame for vectorized operations
        df = pd.DataFrame({'marker': list(all_markers)})
        
        # Vectorized lookups for percentages (already calculated)
        df['base_percentage'] = df['marker'].map(base_metrics).fillna(0)
        df['compare_percentage'] = df['marker'].map(compare_metrics).fillna(0)
        
        # Extract statistics
        df['moving_avg'] = df['marker'].map(
            lambda x: base_stats.get(x, {}).get('moving_average', 0)
        )
        df['std_dev'] = df['marker'].map(
            lambda x: base_stats.get(x, {}).get('standard_deviation', 0)
        )
        
        # Calculate relative difference (matching SQL formula)
        # ((compare - base) / base) * 100
        df['r_freq_diff'] = np.where(
            df['base_percentage'] > 0,
            ((df['compare_percentage'] - df['base_percentage']) /
             df['base_percentage']) * 100,
            np.where(
                df['compare_percentage'] > 0,
                (df['compare_percentage'] - df['base_percentage']) * 100,
                0.0
            )
        )
        
        # Map actual device counts per marker (not total device counts)
        # This matches the SQL which SUMs reported_count per marker
        df['base_device_count'] = df['marker'].map(base_device_counts).fillna(0).astype(int)
        df['compare_device_count'] = df['marker'].map(compare_device_counts).fillna(0).astype(int)
        
        # Convert to list of dicts
        results = df.to_dict('records')
        
        # Filter out markers with zero counts in both versions (cleanup)
        results = [
            r for r in results 
            if r['base_percentage'] > 0 or r['compare_percentage'] > 0
        ]
        
        self.logger.debug(
            f"Generated {len(results)} marker results "
            f"(filtered from {len(all_markers)} total markers)"
        )
        
        return results