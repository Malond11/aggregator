"""
Standalone viper_smart_thumbnail_upload metrics calculator with combined-penetration aggregation.

This mirrors the proven 3-sigma statistical approach from the legacy
implementation while incorporating viper_smart_thumbnail_upload-specific aggregation fixes for
combined penetration groups.
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, Iterable, List, Tuple
from ...observability.performance_profiler import profile_operation

from shared.ATA.orchestration.penetration_utils import (
    expand_penetration_filters,
    filter_by_penetration,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from src.utils.logger import logger as powertools_logger, log_operation


class viper_smart_thumbnail_uploadMetricsCalculator:
    """Handles all metric calculations for viper_smart_thumbnail_upload analysis using legacy methodology."""

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize viper_smart_thumbnail_uploadMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @staticmethod
    def _normalize_partner(partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_normalized = str(partner).strip().lower()
        return partner_normalized or None

    @profile_operation("metrics_calculation", metadata={"component": "viper_smart_thumbnail_upload_calculator"})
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
        
        # Extract time windows from pipeline parameters if provided
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        # New format: separate windows for different purposes
        if 'affected_device_count_window' in pipeline_parameters:
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
        # Fall back to legacy single time_window
        elif 'time_window' in pipeline_parameters:
            time_window_days = pipeline_parameters.get('time_window', 15)
            # Convert based on release type
            if release_type == 'pre':
                self.affected_window_days = time_window_days
                self.statistical_window_days = 15
            else:
                self.affected_window_days = 1
                self.statistical_window_days = time_window_days
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.warning(f"Using legacy time_window format: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        else:
            # No time window config at all - use defaults
            self.affected_window_days = 60 if release_type == 'pre' else 1
            self.statistical_window_days = 15
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.debug(f"No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for peering success analysis window", extra={})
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
            self.logger.info(f"viper_smart_thumbnail_upload Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"viper_smart_thumbnail_upload legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("viper_smart_thumbnail_upload: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"viper_smart_thumbnail_upload: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        partner_normalized = self._normalize_partner(partner)

        # Filter data for legacy analysis
        compare_day_data = self._filter_compare_day_data(raw_data, compare_date, partner_normalized)
        historical_data = self._filter_historical_data(raw_data, compare_date, partner_normalized)
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"viper_smart_thumbnail_upload: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return {}
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data, compare_day_data, base_version, vtc_entry, compare_date
        )
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Process all unique error codes from both current day and historical data
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))
        
        raw_details = []
        
        for error_code in all_error_codes:
            # Current day metrics (counts and potentially percentages)
            base_metrics = base_affected_counts_current.get(error_code, {})
            compare_metrics = compare_affected_counts_current.get(error_code, {})
            
            # Extract counts (backward compatibility)
            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get('count', 0)
                base_percentage_from_avg = base_metrics.get('percentage', None)
            else:
                # Old format compatibility
                base_affected_count = base_metrics
                base_percentage_from_avg = None
                
            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get('count', 0)
                compare_percentage_from_avg = compare_metrics.get('percentage', None)
            else:
                # Old format compatibility
                compare_affected_count = compare_metrics
                compare_percentage_from_avg = None
            
            # Legacy 15-day statistics for base version
            base_stats = base_historical_stats.get(error_code, {})
            # IMPORTANT: These values are ALREADY percentages from _calculate_legacy_rolling_statistics
            # when total_count is available (which matches SQL behavior)
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)  # Already percentage
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)  # Already percentage
            
            # Calculate current day percentages
            # Use metrics_average if available, otherwise calculate from counts
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
                self.logger.debug(f"viper_smart_thumbnail_upload: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                
            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(f"viper_smart_thumbnail_upload: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
            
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
                "moving_average": base_moving_average_percentage,  # Percentage (matches legacy SQL)
                "std_dev": base_standard_deviation_percentage,  # Percentage (matches legacy SQL)
                "base_moving_average": base_moving_average_percentage,  # Same percentage value
                "base_standard_deviation": base_standard_deviation_percentage,  # Same percentage value
                "base_total_device_count": base_total_device_count,  # Added for decision engine
                "compare_total_devices": compare_total_device_count,
                "base_version": base_version,
                "compare_version": compare_version,
                "calculation_mode": "legacy"
            })
        
        # Raw details processing completed

        # Log 15-day window summary at end of calculation
        self._log_window_summary()

        result: Dict[str, Any] = {
            "raw_details": raw_details,
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "analysis_days_available": total_data_days,
            "calculation_mode": "legacy",
            "vtc_entry": vtc_entry or {},
        }

        result = self._apply_combined_penetration_adjustments(
            result=result,
            raw_data=raw_data,
            buffered_data=buffered_data,
            vtc_entry=vtc_entry,
            base_version=base_version,
            compare_version=compare_version,
            compare_date=compare_date,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            partner_normalized=partner_normalized,
        )

        if result.get("status") == "no_data":
            return result

        result.setdefault("status", "success")
        return result

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner_normalized: Optional[str]) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"viper_smart_thumbnail_upload: Empty data or missing metrics_date column in compare_day_data filtering", extra={})
            return pd.DataFrame()
        
        filtered_data = raw_data[raw_data["metrics_date"] == compare_date]
        if partner_normalized:
            if "partner" in filtered_data.columns:
                filtered_data = filtered_data[
                    filtered_data["partner"].astype(str).str.lower() == partner_normalized
                ]
        
        # Log only if no data found (for troubleshooting)
        if filtered_data.empty:
            self.logger.warning(
                "viper_smart_thumbnail_upload: No compare day data found after partner filtering",
                extra={
                    "compare_date": str(compare_date),
                    "partner": partner_normalized,
                },
            )
        
        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner_normalized: Optional[str]) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"viper_smart_thumbnail_upload: Empty data or missing metrics_date column in historical_data filtering", extra={})
            return pd.DataFrame()
        
        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) & (raw_data["metrics_date"] >= start_date)]
        if partner_normalized and "partner" in filtered_data.columns:
            filtered_data = filtered_data[
                filtered_data["partner"].astype(str).str.lower() == partner_normalized
            ]
        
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
            
            self.logger.info(f"viper_smart_thumbnail_upload {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(
                "viper_smart_thumbnail_upload: No historical data found after partner filtering",
                extra={
                    "start_date": str(start_date),
                    "end_date": str(compare_date),
                    "partner": partner_normalized,
                },
            )
            self._window_summary = None
        
        return filtered_data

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
            self.logger.warning(f"viper_smart_thumbnail_upload: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"viper_smart_thumbnail_upload: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"viper_smart_thumbnail_upload: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"viper_smart_thumbnail_upload: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("viper_smart_thumbnail_upload: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("viper_smart_thumbnail_upload: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"viper_smart_thumbnail_upload: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"viper_smart_thumbnail_upload: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"viper_smart_thumbnail_upload: Available versions (first 5): {list(unique_versions)[:5]}")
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
                self.logger.debug(f"viper_smart_thumbnail_upload: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
            else:
                # Will be calculated later when we have total device count
                percentage = None
                
            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage
            }
        
        # Log final results (essential for debugging)
        return affected_metrics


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
                self.logger.warning(f"viper_smart_thumbnail_upload: No historical data found for version {version} in legacy rolling statistics", extra={})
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
            # Handle both 'total_count' and 'total_devices' column names
            total_column = None
            if 'total_count' in code_data.columns:
                total_column = 'total_count'
            elif 'total_devices' in code_data.columns:
                total_column = 'total_devices'
                
            if total_column:
                # If total count/devices is present, calculate percentages
                daily = code_data.groupby('metrics_date').agg({
                    'count': 'sum',
                    total_column: 'sum'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily['count'] / daily[total_column]) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily[total_column] > 0]
                daily_percentages = daily['daily_percentage'].values
            else:
                # CRITICAL: No total column found - cannot calculate percentages
                # This is a data quality issue that must be fixed
                self.logger.error(f"viper_smart_thumbnail_upload CRITICAL: No total_count or total_devices column found for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"viper_smart_thumbnail_upload Available columns: {list(code_data.columns)}")
                # Return zeros instead of raw counts to avoid mixing units
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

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

    def _calculate_base_affected_with_pre_release_logic(self, all_data: pd.DataFrame, compare_day_data: pd.DataFrame, 
                                                        base_version: str, vtc_entry: Dict[str, Any], 
                                                        compare_date: datetime) -> Dict[str, Any]:
        """
        Calculate base affected counts and percentages with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        
        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float}
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        if release_type == 'pre':
            # For pre-releases: use AVERAGE across affected window days
            affected_window_days = getattr(self, 'affected_window_days', 60)
            self.logger.info(f"PRE-RELEASE detected: Calculating viper_smart_thumbnail_upload base affected counts using averaging over {affected_window_days} days", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in all_data.columns
            if has_metrics_average:
                self.logger.info("viper_smart_thumbnail_upload PRE-RELEASE: Using metrics_average for percentage averaging", extra={})
            
            # Filter data to the affected time window
            if 'metrics_date' in all_data.columns:
                from datetime import datetime, timedelta
                compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d') if isinstance(compare_date, str) else compare_date
                window_start = compare_date_obj - timedelta(days=affected_window_days)
                filtered_data = all_data[all_data['metrics_date'] >= window_start]
            else:
                filtered_data = all_data
            
            # Get base version data within the time window
            base_data = filtered_data[filtered_data['all_fields'] == base_version]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in viper_smart_thumbnail_upload pre-release averaging", extra={})
                return {}
            
            # Calculate daily counts and percentages for each error code
            affected_metrics = {}
            unique_codes = base_data['code'].unique()
            
            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]
                
                # Group by date and sum, then take average
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()
                    
                    # Average the metrics_average values if available
                    if has_metrics_average and not code_data.empty:
                        daily_percentages = code_data.groupby('metrics_date')['metrics_average'].mean()
                        avg_percentage = daily_percentages.mean()
                        self.logger.info(f"PRE-RELEASE viper_smart_thumbnail_upload: Code '{code}' - Average count = {avg_count:.2f}, Average percentage = {avg_percentage:.4f}% (from {len(daily_counts)} days)")
                    else:
                        avg_percentage = None
                        self.logger.info(f"PRE-RELEASE viper_smart_thumbnail_upload: Code '{code}' - Average affected count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }
                else:
                    # Fallback if metrics_date not available
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    
                    # Average metrics_average if available
                    if has_metrics_average and not code_data.empty:
                        avg_percentage = code_data['metrics_average'].mean()
                    else:
                        avg_percentage = None
                    
                    self.logger.info(f"PRE-RELEASE viper_smart_thumbnail_upload: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }
            
            return affected_metrics
        else:
            # Standard logic: use only compare day
            self.logger.debug(f"Standard viper_smart_thumbnail_upload release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(compare_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"viper_smart_thumbnail_upload: Error in percentage calculation: {e}", extra={})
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

    def _apply_combined_penetration_adjustments(
        self,
        result: Dict[str, Any],
        raw_data: Optional[pd.DataFrame],
        buffered_data: Optional[pd.DataFrame],
        vtc_entry: Optional[Dict[str, Any]],
        base_version: Optional[str],
        compare_version: Optional[str],
        compare_date: Optional[datetime],
        base_version_date: Optional[datetime],
        compare_version_date: Optional[datetime],
        partner_normalized: Optional[str],
    ) -> Dict[str, Any]:
        if not result or not vtc_entry:
            return result

        data_source = raw_data if raw_data is not None else buffered_data
        df = self._prepare_dataframe(data_source)
        if df.empty:
            return result

        compare_groups = self._extract_penetration_groups(vtc_entry.get("current_penetration"))
        base_groups = self._extract_penetration_groups(vtc_entry.get("base_penetration"))

        compare_total = vtc_entry.get("compare_total_device_count", 0) or 0
        base_total = vtc_entry.get("base_total_device_count", 0) or 0

        base_ts = pd.to_datetime(base_version_date).normalize() if base_version_date is not None else None
        compare_ts = pd.to_datetime(compare_version_date).normalize() if compare_version_date is not None else None
        reference_compare_ts = pd.to_datetime(compare_date).normalize() if compare_date is not None else None

        if compare_ts is None:
            compare_ts = reference_compare_ts
        if base_ts is None:
            base_ts = reference_compare_ts

        compare_aggregated, compare_filtered_total = self._aggregate_for_version(
            df=df,
            version=compare_version,
            total_devices=compare_total,
            target_date=compare_ts,
            allowed_groups=compare_groups,
            partner_normalized=partner_normalized,
        )
        base_aggregated, base_filtered_total = self._aggregate_for_version(
            df=df,
            version=base_version,
            total_devices=base_total,
            target_date=base_ts,
            allowed_groups=base_groups,
            partner_normalized=partner_normalized,
        )

        if base_filtered_total is not None and base_filtered_total > 0:
            base_total = float(base_filtered_total)
        if compare_filtered_total is not None and compare_filtered_total > 0:
            compare_total = float(compare_filtered_total)

        metrics_by_marker = result.get("metrics_by_marker", {}) or {}

        if not base_aggregated or not compare_aggregated or base_total <= 0 or compare_total <= 0:
            self.logger.warning(
                "viper_smart_thumbnail_upload: No penetration-matched data after filtering",
                extra={
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "base_groups": list(base_groups),
                    "compare_groups": list(compare_groups),
                    "partner": partner_normalized,
                    "base_total": base_total,
                    "compare_total": compare_total,
                },
            )
            result.update({
                "raw_details": [],
                "metrics_by_marker": {},
                "status": "no_data",
                "message": "No penetration-matched data available for analysis",
                "base_total_device_count": 0,
                "compare_total_device_count": 0,
            })
            return result

        for detail in result.get("raw_details", []):
            marker = detail.get("marker") or detail.get("code")
            updated = False

            if marker in compare_aggregated:
                agg = compare_aggregated[marker]
                detail["compare_affected_count"] = agg["count"]
                detail["compare_total_devices"] = compare_total
                detail["compare_device_count"] = compare_total
                detail["compare_metrics"] = agg["percentage"]
                detail["compare_percentage"] = agg["percentage"]
                detail["compare_current_percentage"] = agg["percentage"]

                entry = metrics_by_marker.get(marker)
                if entry is not None:
                    entry["compare_affected_count"] = agg["count"]
                    entry["compare_device_count"] = compare_total
                    entry["compare_metrics"] = agg["percentage"]
                    entry["compare_percentage"] = agg["percentage"]
                    entry["compare_current_percentage"] = agg["percentage"]
                updated = True

            if marker in base_aggregated:
                agg = base_aggregated[marker]
                detail["base_affected_count"] = agg["count"]
                detail["base_total_device_count"] = base_total
                detail["base_device_count"] = base_total
                detail["base_metrics"] = agg["percentage"]
                detail["base_percentage"] = agg["percentage"]
                detail["base_current_percentage"] = agg["percentage"]

                entry = metrics_by_marker.get(marker)
                if entry is not None:
                    entry["base_affected_count"] = agg["count"]
                    entry["base_device_count"] = base_total
                    entry["base_metrics"] = agg["percentage"]
                    entry["base_percentage"] = agg["percentage"]
                    entry["base_current_percentage"] = agg["percentage"]
                updated = True

            if updated:
                base_pct = detail.get("base_current_percentage", 0.0) or 0.0
                compare_pct = detail.get("compare_current_percentage", 0.0) or 0.0
                if base_pct:
                    difference = ((compare_pct - base_pct) / base_pct) * 100.0
                else:
                    difference = 100.0 if compare_pct > 0 else 0.0

                detail["difference"] = difference
                detail["metrics_percentage"] = difference

                entry = metrics_by_marker.get(marker)
                if entry is not None:
                    entry["difference"] = difference
                    entry["metrics_percentage"] = difference

        result["base_total_device_count"] = base_total
        result["compare_total_device_count"] = compare_total

        return result

    def _prepare_dataframe(self, data: Any) -> pd.DataFrame:
        if data is None:
            return pd.DataFrame()
        if isinstance(data, pd.DataFrame):
            df = data.copy()
        elif isinstance(data, list):
            if not data:
                return pd.DataFrame()
            df = pd.json_normalize(data)
        else:
            return pd.DataFrame()

        rename_map = {
            "parameters.viper_smart_thumbnail_upload.metrics.device_reported": "device_reported",
            "parameters.viper_smart_thumbnail_upload.metrics.total_reported": "total_reported",
            "parameters.viper_smart_thumbnail_upload.metrics.metrics_average": "metrics_average",
            "parameters.viper_smart_thumbnail_upload.parameter": "marker",
        }
        for source, target in rename_map.items():
            if source in df.columns and target not in df.columns:
                df = df.rename(columns={source: target})

        return df

    def _extract_penetration_groups(self, penetration_value: Optional[str]) -> Iterable[str]:
        if not penetration_value:
            return []
        expanded = expand_penetration_filters([penetration_value])
        return list(expanded)

    def _aggregate_for_version(
        self,
        df: pd.DataFrame,
        version: Optional[str],
        total_devices: int,
        target_date: Optional[datetime],
        allowed_groups: Iterable[str],
        partner_normalized: Optional[str],
    ) -> Tuple[Dict[str, Dict[str, float]], Optional[float]]:
        if not version or df.empty:
            return {}, None

        version_col = next(
            (col for col in ["all_fields", "imageName", "version", "attributes.imageName"] if col in df.columns),
            None,
        )
        if version_col:
            filtered = df[df[version_col] == version].copy()
        else:
            filtered = df.copy()

        if filtered.empty:
            return {}, None

        if target_date is not None and "metrics_date" in filtered.columns:
            compare_ts = pd.to_datetime(target_date).normalize()
            metrics_dates = pd.to_datetime(filtered["metrics_date"], errors="coerce").dt.normalize()
            filtered = filtered[metrics_dates == compare_ts]

        if filtered.empty:
            return {}, None

        if partner_normalized:
            partner_cols = ["partner", "attributes.partner"]
            partner_mask = None
            for col in partner_cols:
                if col in filtered.columns:
                    col_mask = filtered[col].astype(str).str.lower() == partner_normalized
                    partner_mask = col_mask if partner_mask is None else (partner_mask | col_mask)
            if partner_mask is not None:
                filtered = filtered[partner_mask]

        if filtered.empty:
            return {}, None

        allowed_list = [g for g in allowed_groups if g]
        group_col = next((col for col in ["xconf_group", "attributes.xconf_group"] if col in filtered.columns), None)

        if allowed_list:
            if not group_col:
                return {}, None
            filtered = filter_by_penetration(filtered, allowed_list, partner_normalized, column=group_col)

        if filtered.empty:
            return {}, None

        aggregated_df: Optional[pd.DataFrame] = None
        if "_is_aggregated" in filtered.columns:
            try:
                aggregated_mask = filtered["_is_aggregated"].where(filtered["_is_aggregated"].notna(), False).astype(bool)
            except Exception:
                aggregated_mask = None
            else:
                if aggregated_mask.any():
                    aggregated_df = filtered[aggregated_mask].copy()

        if aggregated_df is None:
            component_frames: List[pd.DataFrame] = []
            if group_col and allowed_list:
                allowed_lower = {g.lower() for g in allowed_list}
                for group in allowed_lower:
                    component_df = filtered[filtered[group_col].astype(str).str.lower() == group]
                    if not component_df.empty:
                        component_frames.append(component_df)
            else:
                component_frames.append(filtered)

            if not component_frames:
                return {}, None

            aggregated_df = aggregate_penetration_metrics(
                component_dataframes=component_frames,
                vtc_total_devices=max(total_devices, 0),
                feature_name='viper_smart_thumbnail_upload'
            )

        if aggregated_df is None or aggregated_df.empty:
            return {}, None

        marker_col = next(
            (col for col in ["code", "marker", "parameter", "metric_path"] if col in aggregated_df.columns),
            None,
        )
        if not marker_col:
            return {}, None

        count_col = None
        for candidate in ["count", "device_reported", "reported_count", "device_count"]:
            if candidate in aggregated_df.columns:
                count_col = candidate
                break

        percentage_col = None
        for candidate in ["metrics_average", "metrics_percentage", "percentage", "affected_percentage"]:
            if candidate in aggregated_df.columns:
                percentage_col = candidate
                break

        total_candidates: List[float] = []
        for candidate in ["total_reported", "total_devices", "total_count", "device_total"]:
            if candidate in aggregated_df.columns:
                numeric_series = pd.to_numeric(aggregated_df[candidate], errors="coerce")
                max_val = numeric_series[~numeric_series.isna()].max()
                if pd.notna(max_val) and max_val > 0:
                    total_candidates.append(float(max_val))

        filtered_total_devices: Optional[float] = None
        if total_candidates:
            filtered_total_devices = max(total_candidates)
        elif total_devices > 0:
            filtered_total_devices = float(total_devices)

        aggregated: Dict[str, Dict[str, float]] = {}
        for _, row in aggregated_df.iterrows():
            marker = row.get(marker_col)
            if marker is None:
                continue

            count_val = row.get(count_col, 0.0) if count_col else 0.0
            percentage_val = row.get(percentage_col, 0.0) if percentage_col else 0.0

            if pd.isna(count_val):
                count_val = 0.0
            if pd.isna(percentage_val):
                percentage_val = 0.0

            if (percentage_col is None or pd.isna(row.get(percentage_col))) and filtered_total_devices and filtered_total_devices > 0:
                try:
                    percentage_val = (float(count_val) / float(filtered_total_devices)) * 100.0
                except ZeroDivisionError:
                    percentage_val = 0.0

            aggregated[str(marker)] = {
                "count": float(count_val),
                "percentage": float(percentage_val),
            }

        return aggregated, filtered_total_devices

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
            # self.logger.debug(f"viper_smart_thumbnail_upload {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"viper_smart_thumbnail_upload {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})