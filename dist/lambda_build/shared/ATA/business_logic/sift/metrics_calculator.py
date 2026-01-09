"""
Handles all metric calculations for Sift analysis
Implements the legacy statistical calculations from backup/ata_logic.py

This is the proven 3-sigma statistical approach from the original implementation.
Replaces previous calculations with the exact legacy methodology.

Key responsibilities:
- Legacy 15-day moving average and standard deviation for base version
- Current day counts for both base and compare versions
- Percentage calculations matching original implementation
- Raw count statistics for legacy decision engine
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional
from ...observability.performance_profiler import profile_operation

from src.utils.logger import logger as powertools_logger, log_operation

class SiftMetricsCalculator:
    """Handles all metric calculations for Sift analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize SiftMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @profile_operation("metrics_calculation", metadata={"component": "sift_calculator"})
    def calculate_metrics(self,
                         raw_data: pd.DataFrame = None,
                         base_version: str = None,
                         compare_version: str = None,
                         base_version_date=None, compare_version_date=None, compare_date = None,
                         partner: str = None,
                         vtc_entry: Dict[str, Any] = None,
                         pipeline_parameters: Dict[str, Any] = None,
                         buffered_data: pd.DataFrame = None,
                         group: str = None,
                         device_count_map: Dict[str, int] = None) -> Dict[str, Any]:
        """
        Calculate metrics using legacy methodology from backup/ata_logic.py
        
        This implements the exact statistical calculations from the original system:
        - 15-day moving average and standard deviation for base version
        - Current day counts for both base and compare versions
        - Percentage calculations matching original implementation
        
        Args:
            raw_data: DataFrame with daily metrics data (pipeline mode, optional)
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date (fallback for version dates) (YYYY-MM-DD string or datetime)
            partner: Partner filter
            vtc_entry: VTC entry containing device counts (Phase 1 approach)

        # Resolve version-specific dates with fallback to compare_date
        from datetime import datetime
        import pandas as pd
        if not base_version_date:
            base_version_date = kwargs.get('base_version_date') if 'base_version_date' not in locals() else base_version_date
        if not compare_version_date:
            compare_version_date = kwargs.get('compare_version_date') if 'compare_version_date' not in locals() else compare_version_date
        if not compare_date:
            compare_date = kwargs.get('compare_date') if 'compare_date' not in locals() else compare_date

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
            pipeline_parameters: Configuration parameters from pipeline (optional, default: {})
            buffered_data: DataFrame with daily metrics data (legacy mode, fallback for raw_data)
            device_count_map: Version to device count mapping (deprecated, for backward compatibility)
            
        Returns:
            Dict with legacy-formatted metrics for each error code
        """
        
        # Handle parameter compatibility between legacy direct calls and pipeline calls
        if buffered_data is not None and raw_data is None:
            # Legacy direct call using buffered_data parameter
            raw_data = buffered_data
        elif raw_data is None:
            raise ValueError("Either raw_data or buffered_data must be provided")
        
        # Ensure pipeline_parameters has default value
        if pipeline_parameters is None:
            pipeline_parameters = {}
        
        # Extract time_window from pipeline parameters if provided
        if 'time_window' in pipeline_parameters:
            self.window_days = pipeline_parameters.get('time_window', 15)
            self.logger.info(f"Using configurable time_window from pipeline: {self.window_days} days", extra={})
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for performance metrics analysis window", extra={})
            return {}
        
        # Ensure metrics_date column exists
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning(f"No 'metrics_date' column found in data", extra={})
            return {}
            
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"Sift Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"Sift legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("Sift: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Sift: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # Filter data for legacy analysis
        compare_day_data = self._filter_compare_day_data(raw_data, compare_date, partner)
        historical_data = self._filter_historical_data(raw_data, compare_date, partner)
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"Sift: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return {}
        
        
        # Legacy calculations: focus on base version historical analysis
        base_affected_counts_current = self._calculate_affected_counts(compare_day_data, base_version)
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Process all unique error codes from both current day and historical data
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))
        
        raw_details = []
        
        for error_code in all_error_codes:
            # Current day counts
            base_affected_count = base_affected_counts_current.get(error_code, 0)
            compare_affected_count = compare_affected_counts_current.get(error_code, 0)
            
            # Legacy 15-day statistics for base version
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_count = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)
            
            # Calculate percentages (exact legacy formula from backup/ata_logic.py lines 88-91)
            base_moving_average_percentage = (base_moving_average_count / base_total_device_count) * 100
            compare_percentage = (compare_affected_count / compare_total_device_count) * 100
            base_current_percentage = (base_affected_count / base_total_device_count) * 100
            
            # Convert standard deviation to percentage terms
            base_standard_deviation_percentage = (base_standard_deviation / base_total_device_count) * 100
            
            # Calculate R.Freq.Diff using relative percentage change
            # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0
            
            # Build legacy metrics object with proper percentages for decision engine
            raw_details.append({
                "marker": error_code,
                "base_affected_count": base_affected_count,
                "compare_affected_count": compare_affected_count,
                "base_metrics": base_current_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,  # R.Freq.Diff as difference
                "moving_average": base_moving_average_count,  # Raw count for compatibility
                "std_dev": base_standard_deviation,  # Raw std dev for compatibility
                "base_moving_average": base_moving_average_percentage,  # Percentage for decision
                "base_standard_deviation": base_standard_deviation_percentage,  # Percentage for decision
                "base_total_device_count": base_total_device_count,  # Added for decision engine
                "compare_total_devices": compare_total_device_count,
                "calculation_mode": "legacy"
            })
        
        # Raw details processing completed
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()
        
        return {
            'raw_details': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_version': base_version,
            'compare_version': compare_version,
            'analysis_days_available': total_data_days,
            'calculation_mode': 'legacy'
        }

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"Sift: Empty data or missing metrics_date column in compare_day_data filtering", extra={})
            return pd.DataFrame()
        
        filtered_data = raw_data[raw_data["metrics_date"] == compare_date]
        if partner and partner.strip():
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]
        
        # Log only if no data found (for troubleshooting)
        if filtered_data.empty:
            self.logger.warning(f"Sift: No compare day data found for date: {compare_date}, partner: {partner}")
        
        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"Sift: Empty data or missing metrics_date column in historical_data filtering", extra={})
            return pd.DataFrame()
        
        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) & (raw_data["metrics_date"] >= start_date)]
        if partner and partner.strip():
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]
        
        # Enhanced logging: Compact daily breakdown summary
        if not filtered_data.empty:
            # Overall summary
            total_unique_days = filtered_data['metrics_date'].nunique()
            total_records = len(filtered_data)
            date_range = f"{filtered_data['metrics_date'].min()} to {filtered_data['metrics_date'].max()}"
            
            # Create compact daily breakdown for JSON summary
            daily_stats = filtered_data.groupby('metrics_date').agg({
                'code': 'nunique',  # unique error codes per day
                'metrics_date': 'count'  # total records per day
            }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})
            
            # Convert to compact dictionary format
            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                daily_breakdown[date_str] = {
                    "records": int(stats['total_records']),
                    "error_codes": int(stats['error_codes'])
                }
            
            # Store summary for later logging (at end of ATA processing)
            self._window_summary = {
                "unique_days": total_unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown
            }
            
            self.logger.info(f"Sift {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(f"Sift: No historical data found for date range: {start_date} to {compare_date}, partner: {partner}")
            self._window_summary = None
        
        return filtered_data

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, int]:
        """
        Calculate affected counts using LEGACY-EXACT pattern from backup/ata_logic.py
        
        Legacy pattern (lines 51-52, 73-74):
        version_data = data[(data['all_fields'] == version) & (data['code'] == code)]
        # Group by date first to handle potential duplicates from grouped bulk fetch
        if not version_data.empty and 'metrics_date' in version_data.columns:
            daily_counts = version_data.groupby('metrics_date')['count'].first()
            affected_count = daily_counts.sum()
        else:
            affected_count = version_data['count'].sum()
        
        Args:
            data: DataFrame with columns ['all_fields', 'code', 'count'] (legacy format)
            version: Exact version string to match (must match daily_metrics imageName exactly)
            
        Returns:
            Dict mapping error_code -> affected_count (exactly like legacy)
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"Sift: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"Sift: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"Sift: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"Sift: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"Sift: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"Sift: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"Sift: Available versions (first 5): {list(unique_versions)[:5]}")
            return {}
        
        # LEGACY PATTERN: Extract affected counts exactly like backup/ata_logic.py
        affected_counts = {}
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
            affected_counts[code] = int(affected_count)
        
        # Log final results (essential for debugging)
        return affected_counts


    def _calculate_rolling_statistics(self, data: pd.DataFrame) -> Dict[str, Dict[str, float]]:
        """Legacy rolling statistics calculation (delegates to _calculate_legacy_rolling_statistics)"""
        # For backward compatibility, delegate to legacy implementation
        return self._calculate_legacy_rolling_statistics(data, None)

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
                self.logger.warning(f"Sift: No historical data found for version {version} in legacy rolling statistics", extra={})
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

            # Group by day: sum marker_count and total_count for each day
            if 'total_count' in code_data.columns:
                # If total_count is present, use it
                daily = code_data.groupby('metrics_date').agg({
                    'count': 'sum',
                    'total_count': 'sum'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily['count'] / daily['total_count']) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily['total_count'] > 0]
                daily_percentages = daily['daily_percentage'].values
            else:
                # Fallback: just use count as daily value (legacy behavior)
                daily = code_data.groupby('metrics_date').agg({'count': 'sum'})
                daily_percentages = daily['count'].values

            if len(daily_percentages) > 0:
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))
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
            self.logger.error(f"Sift: Error in percentage calculation: {e}", extra={})
            return 0.0

    def calculate_aggregated_metrics(self, raw_details: list) -> dict:
        """Calculate aggregated statistics across all markers"""
        import numpy as np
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

    def _log_window_summary(self):
        """
        Log compact JSON summary of window analysis.
        The full summary is logged at DEBUG level, while a notice for no data
        is logged at INFO level.
        """
        if hasattr(self, '_window_summary') and self._window_summary:
            # The concise summary is already logged at INFO level in _filter_historical_data.
            # This detailed JSON summary should only be logged in DEBUG mode.
            # Commented out - too verbose for CloudWatch

            # import json

            # summary_json = json.dumps(self._window_summary, separators=(',', ':'))

            # self.logger.debug(f"...DAY_WINDOW_SUMMARY: {summary_json}", extra={})

            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"Sift {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})