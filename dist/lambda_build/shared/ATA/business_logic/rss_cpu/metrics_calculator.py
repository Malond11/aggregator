"""
RSS CPU Metrics Calculator - Separated Data Architecture (v3.0)

This calculator is used exclusively by the dedicated RssCpuWorkflowCoordinator
which handles all data separation, penetration filtering, and date window filtering
at the coordinator level.

Key responsibilities:
- 15-day rolling statistics calculation for base version
- Affected counts calculation with PRE release averaging support
- Percentage calculations for decision engine
"""

import pandas as pd
import numpy as np
from typing import Dict, Any, Optional, List
import logging
from ...observability.performance_profiler import profile_operation

from src.utils.logger import logger as powertools_logger, log_operation

class RssCpuMetricsCalculator:
    """Handles all metric calculations for RSS CPU analysis using legacy methodology"""

    # VERSION IDENTIFIER - Updated for dedicated coordinator cleanup
    VERSION = "3.0.0-SEPARATED"

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize RssCpuMetricsCalculator with injected dependencies.

        Args:
            logger: Logger instance (defaults to PowerTools logger for OTEL compatibility)
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window
        # Use PowerTools logger as default for OTEL compatibility (matching all_issues_error_compare)
        self.logger = logger or powertools_logger

        self.logger.info(f"RSS CPU METRICS CALCULATOR v{self.VERSION} INITIALIZED", extra={})

    @profile_operation("metrics_calculation_separated", metadata={"component": "rss_cpu_calculator"})
    def calculate_metrics_separated(
        self,
        base_raw_data: pd.DataFrame = None,
        compare_raw_data: pd.DataFrame = None,
        base_statistical_data: pd.DataFrame = None,
        base_version: str = None,
        compare_version: str = None,
        base_version_date=None,
        compare_version_date=None,
        compare_date=None,
        partner: str = None,
        vtc_entry: Dict[str, Any] = None,
        pipeline_parameters: Dict[str, Any] = None,
        release_type: str = None,
        affected_window_days: int = None,
        statistical_window_days: int = None,
        **kwargs
    ) -> Dict[str, Any]:
        """
        Calculate metrics using SEPARATED base and compare data to prevent contamination.

        This method is called by the dedicated RssCpuWorkflowCoordinator which handles:
        - Data fetching with complete version separation
        - Penetration filtering at coordinator level
        - Date window filtering at coordinator level

        Args:
            base_raw_data: Base version data ONLY (pre-filtered for affected window)
            compare_raw_data: Compare version data ONLY (pre-filtered for affected window)
            base_statistical_data: Base version data for statistical calculations (15-day window)
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date
            partner: Partner filter
            vtc_entry: VTC entry containing device counts
            pipeline_parameters: Configuration parameters from pipeline
            release_type: 'pre' or 'post' release type
            affected_window_days: Time window for affected counts
            statistical_window_days: Time window for statistical calculations

        Returns:
            Dict with legacy-formatted metrics for each error code
        """
        if pipeline_parameters is None:
            pipeline_parameters = {}

        # Set window days from parameters
        self.affected_window_days = affected_window_days or (60 if release_type == 'pre' else 1)
        self.statistical_window_days = statistical_window_days or 15
        self.window_days = self.statistical_window_days

        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        def build_result(status: str,
                         raw_details: Optional[List[Dict[str, Any]]] = None,
                         message: Optional[str] = None,
                         **extra_fields: Any) -> Dict[str, Any]:
            response: Dict[str, Any] = {
                'status': status,
                'raw_details': raw_details or [],
                'data': raw_details or [],
                'message': message,
                'analysis_settings': {
                    'statistical_window_days': self.statistical_window_days,
                    'affected_window_days': self.affected_window_days,
                },
                'calculation_mode': 'separated',
                'comparison_type': comparison_type,
                'vtc_entry': vtc_entry or {}
            }
            if extra_fields:
                response.update({k: v for k, v in extra_fields.items() if v is not None})
            return response

        # Validate inputs
        if base_raw_data is None or compare_raw_data is None:
            self.logger.error("RSS CPU SEPARATED: Missing base_raw_data or compare_raw_data", extra={})
            return build_result("error", message="Missing required separated data")

        self.logger.info(
            f"RSS CPU SEPARATED: Processing with pre-filtered data - "
            f"base_rows={len(base_raw_data)}, compare_rows={len(compare_raw_data)}, "
            f"base_statistical_rows={len(base_statistical_data) if base_statistical_data is not None else 0}"
        )

        # Extract device counts from VTC entry
        if vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
        else:
            self.logger.error("RSS CPU SEPARATED: No vtc_entry provided for device counts", extra={})
            return build_result("error", message="No vtc_entry provided")

        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"RSS CPU SEPARATED: Zero device counts - base={base_total_device_count}, compare={compare_total_device_count}"
            )
            return build_result(
                "no_data",
                message="Zero device counts detected",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
            )

        # Handle empty DataFrames
        if base_raw_data.empty and compare_raw_data.empty:
            self.logger.warning("RSS CPU SEPARATED: Both base and compare data are empty", extra={})
            return build_result("no_data", message="No data available for analysis")

        # Ensure metrics_date column is datetime
        for df in [base_raw_data, compare_raw_data, base_statistical_data]:
            if df is not None and not df.empty and 'metrics_date' in df.columns:
                df['metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')

        # Calculate affected counts for base version
        # For PRE release, coordinator already filtered to affected_window
        # We still average if release_type is 'pre'
        release_type = release_type or vtc_entry.get('release_type', 'post')

        if release_type == 'pre' and not base_raw_data.empty:
            # Use averaging logic for PRE release
            base_affected_counts_current = self._calculate_pre_release_average_separated(
                base_raw_data, base_version, "base"
            )
        else:
            # Standard single-day logic for POST
            base_affected_counts_current = self._calculate_affected_counts(base_raw_data, base_version)

        # Calculate affected counts for compare version (always single day logic)
        compare_affected_counts_current = self._calculate_affected_counts(compare_raw_data, compare_version)

        # Calculate 15-day rolling statistics from base_statistical_data
        if base_statistical_data is not None and not base_statistical_data.empty:
            base_historical_stats = self._calculate_legacy_rolling_statistics(base_statistical_data, base_version)
        else:
            base_historical_stats = {}

        # Process all unique error codes
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))

        if not all_error_codes:
            self.logger.warning("RSS CPU SEPARATED: No error codes found in data", extra={})
            return build_result("no_data", message="No error codes found")

        raw_details = []

        percentile_mapping = {
            'metrics_25_percentile': '25',
            'metrics_50_percentile': '50',
            'metrics_75_percentile': '75',
            'metrics_90_percentile': '90',
            'metrics_95_percentile': '95',
            'metrics_99_percentile': '99',
        }

        for error_code in all_error_codes:
            # Extract metrics
            base_metrics = base_affected_counts_current.get(error_code, {})
            compare_metrics = compare_affected_counts_current.get(error_code, {})

            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get('count', 0)
                base_percentage_from_avg = base_metrics.get('percentage', None)
                base_percentiles = base_metrics.get('percentiles', {})
            else:
                base_affected_count = base_metrics
                base_percentage_from_avg = None
                base_percentiles = {}

            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get('count', 0)
                compare_percentage_from_avg = compare_metrics.get('percentage', None)
                compare_percentiles = compare_metrics.get('percentiles', {})
            else:
                compare_affected_count = compare_metrics
                compare_percentage_from_avg = None
                compare_percentiles = {}

            # Get historical stats
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)

            # Calculate percentages
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0

            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0

            # Calculate R.Freq.Diff
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0

            # Build metrics detail
            detail = {
                "marker": error_code,
                "base_affected_count": base_affected_count,
                "compare_affected_count": compare_affected_count,
                "base_metrics": base_current_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,
                "moving_average": base_moving_average_percentage,
                "std_dev": base_standard_deviation_percentage,
                "base_moving_average": base_moving_average_percentage,
                "base_standard_deviation": base_standard_deviation_percentage,
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "calculation_mode": "separated"
            }

            # Add percentiles
            for source_field, suffix in percentile_mapping.items():
                base_value = base_percentiles.get(source_field, 0.0)
                if base_value is None or pd.isna(base_value):
                    base_value = 0.0
                detail[f"base_{suffix}_percentile"] = round(float(base_value), 4)

                compare_value = compare_percentiles.get(source_field, 0.0)
                if compare_value is None or pd.isna(compare_value):
                    compare_value = 0.0
                detail[f"compare_{suffix}_percentile"] = round(float(compare_value), 4)

            raw_details.append(detail)

        self.logger.info(f"✅ RSS CPU SEPARATED METRICS CALCULATED - {len(raw_details)} markers")

        # Count data days available
        total_data_days = 0
        if not base_raw_data.empty and 'metrics_date' in base_raw_data.columns:
            total_data_days = len(base_raw_data['metrics_date'].dropna().unique())

        return build_result(
            'success',
            raw_details=raw_details,
            message=f'Calculated {len(raw_details)} rss_cpu metrics (separated)',
            base_total_device_count=base_total_device_count,
            compare_total_device_count=compare_total_device_count,
            base_version=base_version,
            compare_version=compare_version,
            analysis_days_available=total_data_days,
            metadata={
                'base_version': base_version,
                'compare_version': compare_version,
                'analysis_days': total_data_days,
                'total_markers': len(raw_details)
            },
            calculator_version=self.VERSION,
            calculation_mode='separated'
        )

    def _calculate_pre_release_average_separated(
        self,
        data: pd.DataFrame,
        version: str,
        range_label: str
    ) -> Dict[str, Any]:
        """
        Calculate average device count for pre-release across all days in data.

        Follows all_issues_error_compare pattern:
        1. Average COUNTS across days
        2. Percentage is calculated later from: avg_count / total * 100

        Args:
            data: Pre-filtered DataFrame for the affected window
            version: Version to filter for
            range_label: Label for logging (e.g., 'base', 'compare')

        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float}
        """
        if data.empty:
            return {}

        # Filter for version
        if 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
        else:
            version_data = data

        if version_data.empty:
            self.logger.warning(f"RSS CPU PRE-RELEASE: No data for version '{version}'", extra={})
            return {}

        affected_metrics = {}
        unique_codes = version_data['code'].unique() if 'code' in version_data.columns else []

        percentile_fields = [
            'metrics_25_percentile', 'metrics_50_percentile', 'metrics_75_percentile',
            'metrics_90_percentile', 'metrics_95_percentile', 'metrics_99_percentile',
        ]

        for code in unique_codes:
            code_data = version_data[version_data['code'] == code]

            if 'metrics_date' in code_data.columns and not code_data.empty:
                daily_counts = code_data.groupby('metrics_date')['count'].sum()
                avg_count = daily_counts.mean()

                # Get date range for logging
                sorted_dates = sorted(daily_counts.index)
                if sorted_dates:
                    start_date = sorted_dates[0].strftime('%Y-%m-%d') if hasattr(sorted_dates[0], 'strftime') else str(sorted_dates[0])
                    end_date = sorted_dates[-1].strftime('%Y-%m-%d') if hasattr(sorted_dates[-1], 'strftime') else str(sorted_dates[-1])

                    self.logger.info(
                        f"[PRE-RELEASE] range='{range_label}' code='{code}' "
                        f"date_range={start_date}_to_{end_date} "
                        f"days_found={len(daily_counts)} "
                        f"avg_affected={avg_count:.2f}",
                        extra={
                            "range_label": range_label,
                            "code": code,
                            "days_with_data": len(daily_counts),
                            "avg_affected_count": round(avg_count, 2),
                        },
                    )

                # Calculate percentile averages
                percentiles = {}
                for field in percentile_fields:
                    if field in code_data.columns:
                        values = code_data.groupby('metrics_date')[field].mean().dropna()
                        if not values.empty:
                            percentiles[field] = float(values.mean())

                affected_metrics[code] = {
                    'count': int(round(avg_count)),
                    'percentage': None,  # Calculated later
                    'percentiles': percentiles,
                }
            else:
                # Fallback
                total_count = code_data['count'].sum() if 'count' in code_data.columns else 0
                affected_metrics[code] = {
                    'count': int(total_count),
                    'percentage': None,
                    'percentiles': {},
                }

        return affected_metrics

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, Any]:
        """
        Calculate affected counts and percentages using metrics_average when available.
        
        Now returns both counts and percentages for each error code.
        
        Args:
            data: DataFrame with columns ['all_fields', 'code', 'count'] and optionally 'metrics_average'
            version: Exact version string to match (must match daily_metrics imageName exactly)
            
        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float}
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"RSS CPU: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"RSS CPU: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"RSS CPU: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"RSS CPU: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        percentile_fields = [
            'metrics_25_percentile',
            'metrics_50_percentile',
            'metrics_75_percentile',
            'metrics_90_percentile',
            'metrics_95_percentile',
            'metrics_99_percentile',
        ]

        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("RSS CPU: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("RSS CPU: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"RSS CPU: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"RSS CPU: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"RSS CPU: Available versions (first 5): {list(unique_versions)[:5]}")
            return {}
        
        # Extract affected counts and percentages
        affected_metrics = {}
        unique_codes = version_data['code'].unique()
        
        for code in unique_codes:
            # Replicate exact legacy logic: data[(data['all_fields'] == version) & (data['code'] == code)]
            code_data = version_data[version_data['code'] == code]
            # Group by date first to handle potential duplicates from grouped bulk fetch
            if not code_data.empty and 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')['count'].first()
                affected_count = daily_counts.sum()
            else:
                affected_count = code_data['count'].sum()  # Legacy: version_data['count'].sum()
            
            # Get percentage from metrics_average if available
            if has_metrics_average and not code_data.empty:
                # Use metrics_average directly as percentage (already in 0-100 scale)
                percentage = code_data['metrics_average'].mean() if len(code_data) > 1 else code_data['metrics_average'].iloc[0]
                self.logger.debug(f"RSS CPU: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
            else:
                # Will be calculated later when we have total device count
                percentage = None

            percentiles: Dict[str, Optional[float]] = {}
            for field in percentile_fields:
                if field in code_data.columns:
                    values = code_data[field].dropna()
                    if not values.empty:
                        percentiles[field] = float(values.mean())

            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage,
                'percentiles': percentiles,
            }
        
        # Log final results (essential for debugging)
        return affected_metrics

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics to match SQL logic:
        - For each error code, for each day, calculate daily affected percentage for the version.
        - Then, compute mean and stddev of these daily percentages (one per day, not per event).
        Args:
            data: Historical data DataFrame (last 15 days before compare_date)
            version: Version to calculate statistics for (None for all versions)
        Returns:
            Dict mapping error_code -> {moving_average, standard_deviation, data_points}
        """
        if data.empty or 'code' not in data.columns or 'count' not in data.columns or 'metrics_date' not in data.columns:
            return {}

        # Filter for specific version if provided
        if version and 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                self.logger.warning(f"RSS CPU: No historical data found for version {version} in legacy rolling statistics", extra={})
                return {}
        else:
            version_data = data

        # Group by error code and day, then calculate daily affected percentage
        legacy_stats = {}
        for error_code in version_data['code'].unique():
            code_data = version_data[version_data['code'] == error_code]
            if code_data.empty:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

            # FIXED: Use metrics_average directly (maps to avg_perc in legacy SQL)
            # This is the actual percentage value, not device_reported/total_reported
            if 'metrics_average' in code_data.columns:
                # Group by date and get average of metrics_average per day
                daily_percentages = code_data.groupby('metrics_date')['metrics_average'].mean().dropna().values

                if len(daily_percentages) == 0:
                    self.logger.warning(f"RSS CPU: No valid metrics_average values for {error_code}", extra={})
                    legacy_stats[error_code] = {
                        "moving_average": 0.0,
                        "standard_deviation": 0.0,
                        "data_points": 0
                    }
                    continue
            else:
                # Fallback: calculate from counts if metrics_average not available
                total_column = None
                if 'total_count' in code_data.columns:
                    total_column = 'total_count'
                elif 'total_devices' in code_data.columns:
                    total_column = 'total_devices'

                if total_column:
                    daily = code_data.groupby('metrics_date').agg({
                        'count': 'sum',
                        total_column: 'sum'
                    })
                    daily['daily_percentage'] = (daily['count'] / daily[total_column]) * 100
                    daily = daily[daily[total_column] > 0]
                    daily_percentages = daily['daily_percentage'].values
                else:
                    self.logger.error(f"RSS CPU CRITICAL: No metrics_average or total column for {error_code}", extra={})
                    self.logger.error(f"RSS CPU Available columns: {list(code_data.columns)}")
                    legacy_stats[error_code] = {
                        "moving_average": 0.0,
                        "standard_deviation": 0.0,
                        "data_points": 0
                    }
                    continue

            if len(daily_percentages) > 0:
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))
                
                # Debug logging to understand std_dev = 0
                if error_code in ['app_loaded', 'text_search', 'app_launch', 'error', 'device_reset', 'background', 'foreground']:
                    self.logger.info(f"RSS CPU STATS_DEBUG {error_code}: data_points={len(daily_percentages)}, "
                                    f"moving_avg={moving_average:.4f}, std_dev={standard_deviation:.4f}, "
                                    f"daily_values={[f'{v:.4f}' for v in daily_percentages[:10]]}, "
                                    f"unique_values={len(set(daily_percentages))}")
                
                legacy_stats[error_code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(daily_percentages)
                }
            else:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
        return legacy_stats

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"RSS CPU: Error in percentage calculation: {e}", extra={})
            return 0.0

    def calculate_aggregated_metrics(self, raw_details: list) -> dict:
        """Calculate aggregated statistics across all markers"""
        if not raw_details:
            return {}
        base_metrics = [d['base_metrics'] for d in raw_details if 'base_metrics' in d]
        compare_metrics = [d['compare_metrics'] for d in raw_details if 'compare_metrics' in d]
        differences = [d['difference'] for d in raw_details if 'difference' in d]
        return {
            'base_metrics_mean': float(np.mean(base_metrics)) if base_metrics else 0.0,
            'compare_metrics_mean': float(np.mean(compare_metrics)) if compare_metrics else 0.0,
            'difference_mean': float(np.mean(differences)) if differences else 0.0,
            'base_metrics_std': float(np.std(base_metrics)) if base_metrics else 0.0,
            'compare_metrics_std': float(np.std(compare_metrics)) if compare_metrics else 0.0,
            'difference_std': float(np.std(differences)) if differences else 0.0,
        }
