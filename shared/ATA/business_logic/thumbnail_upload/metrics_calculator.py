"""
Handles all metric calculations for Thumbnail Upload analysis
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
from typing import Dict, Any, Optional, List, Iterable
from ...observability.performance_profiler import profile_operation

from shared.ATA.orchestration.penetration_utils import (
    build_penetration_filter_sets,
    expand_penetration_filters,
    filter_by_penetration,
)

from src.utils.logger import logger as powertools_logger, log_operation

class ThumbnailUploadMetricsCalculator:
    """Handles all metric calculations for Thumbnail Upload analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize ThumbnailUploadMetricsCalculator with injected dependencies.
        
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
        partner_clean = str(partner).strip()
        return partner_clean.lower() if partner_clean else None

    @staticmethod
    def _coerce_to_timestamp(value: Any) -> Optional[pd.Timestamp]:
        if value is None or value == "":
            return None
        if isinstance(value, pd.Timestamp):
            return value
        try:
            return pd.to_datetime(value)
        except Exception:
            return None

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, List[str]]:
        if not vtc_entry:
            return {"base": [], "compare": []}

        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get("comparison_strategy_metadata")

        context = build_penetration_filter_sets(vtc_entry, strategy_metadata)
        base_filters = context.get("base_filters", []) or []
        compare_filters = context.get("compare_filters", base_filters) or base_filters

        self.logger.info(
            "Thumbnail Upload: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": context.get("effective_base_penetration"),
                "effective_compare": context.get("effective_compare_penetration"),
                "comparison_type": vtc_entry.get("comparison_type"),
            },
        )

        return {
            "base": base_filters,
            "compare": compare_filters,
            "effective_base": context.get("effective_base_penetration"),
            "effective_compare": context.get("effective_compare_penetration"),
        }

    @staticmethod
    def _compute_total_devices(data: pd.DataFrame, version: Optional[str]) -> float:
        if data is None or data.empty:
            return 0.0

        version_data = data
        if version and "all_fields" in version_data.columns:
            version_data = version_data[version_data["all_fields"] == version]
        if version_data.empty:
            return 0.0

        for column in ("total_reported", "total_devices", "total_count"):
            if column in version_data.columns:
                values = pd.to_numeric(version_data[column], errors="coerce").dropna()
                if not values.empty:
                    return float(values.max() if len(values) > 1 else values.iloc[0])

        for column in ("device_reported", "reported_count", "device_count"):
            if column in version_data.columns:
                values = pd.to_numeric(version_data[column], errors="coerce").dropna()
                if not values.empty:
                    return float(values.sum())

        if "count" in version_data.columns:
            values = pd.to_numeric(version_data["count"], errors="coerce").dropna()
            if not values.empty:
                return float(values.sum())

        return 0.0

    @profile_operation("metrics_calculation", metadata={"component": "thumbnail_upload_metrics_calculator"})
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
            raise ValueError("pipeline_parameters are required for thumbnail_upload metrics calculation")

        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        partner_normalized = self._normalize_partner(partner or (vtc_entry.get('partner') if vtc_entry else None))
        penetration_filters = self._resolve_penetration_filters(vtc_entry, pipeline_parameters)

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
                    'statistical_window_days': getattr(self, 'statistical_window_days', None),
                    'affected_window_days': getattr(self, 'affected_window_days', None),
                    'temporal_config': temporal_config,
                },
                'calculation_mode': 'strategy_aligned',
                'comparison_type': comparison_type,
                'vtc_entry': vtc_entry or {},
                'penetration_filters': penetration_filters,
            }

            if extra_fields:
                response.update({k: v for k, v in extra_fields.items() if v is not None})
            return response
        
        # Extract time windows from pipeline parameters if provided
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        # New format: separate windows for different purposes
        if 'affected_device_count_window' in pipeline_parameters:
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"Thumbnail Upload: Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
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
            self.logger.warning(f"Thumbnail Upload: Using legacy time_window format: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        else:
            # No time window config at all - use defaults
            self.affected_window_days = 60 if release_type == 'pre' else 1
            self.statistical_window_days = 15
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"Thumbnail Upload: No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for Thumbnail Upload analysis window", extra={})
            return build_result("no_data", message="No data available for thumbnail_upload analysis window")
        
        # Ensure metrics_date column exists
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning(f"No 'metrics_date' column found in data", extra={})
            return build_result("error", message="Missing required column: metrics_date")

        combined_filters = expand_penetration_filters(
            (penetration_filters.get('base') or []) + (penetration_filters.get('compare') or [])
        )
        filtered_raw_data = filter_by_penetration(raw_data, combined_filters, partner_normalized)

        if filtered_raw_data.empty:
            self.logger.warning("Thumbnail Upload: No data after applying Gate Wise filters", extra={})
            return build_result(
                "no_data",
                message="No data after Gate Wise filtering",
                base_total_device_count=0,
                compare_total_device_count=0,
                base_version=base_version,
                compare_version=compare_version,
            )

        raw_data = filtered_raw_data
            
        vtc_base_total = 0
        vtc_compare_total = 0
        if vtc_entry:
            vtc_base_total = vtc_entry.get('base_total_device_count', 0) or 0
            vtc_compare_total = vtc_entry.get('compare_total_device_count', 0) or 0
            self.logger.info(
                "Thumbnail Upload Phase 1 VTC device count extraction - Base: %s, Compare: %s",
                vtc_base_total,
                vtc_compare_total,
            )
        elif device_count_map:
            group_normalized = self._normalize_partner(group or 'general_population') or 'general_population'
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            vtc_base_total = device_count_map.get(base_key, 0) or 0
            vtc_compare_total = device_count_map.get(compare_key, 0) or 0
            self.logger.info(
                "Thumbnail Upload legacy device_count_map extraction - Base: %s, Compare: %s",
                vtc_base_total,
                vtc_compare_total,
            )
        else:
            self.logger.error("Thumbnail Upload: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return build_result("error", message="No device count source available")

        base_target_date = self._coerce_to_timestamp(base_version_date) or self._coerce_to_timestamp(compare_date)
        compare_target_date = self._coerce_to_timestamp(compare_version_date) or self._coerce_to_timestamp(compare_date)

        base_scoped_data = filter_by_penetration(raw_data, penetration_filters.get('base'), partner_normalized)
        compare_scoped_data = filter_by_penetration(raw_data, penetration_filters.get('compare'), partner_normalized)

        compare_day_data = self._filter_compare_day_data(compare_scoped_data, compare_target_date)
        base_day_data = self._filter_compare_day_data(base_scoped_data, base_target_date)
        historical_data = self._filter_historical_data(base_scoped_data, compare_target_date or self._coerce_to_timestamp(compare_date))

        if compare_day_data.empty or base_day_data.empty:
            self.logger.warning(
                "Thumbnail Upload: Missing base or compare slice after Gate Wise filtering (base_rows=%s, compare_rows=%s)",
                len(base_day_data),
                len(compare_day_data),
            )
            return build_result(
                "no_data",
                message="No data after Gate Wise filtering",
                base_total_device_count=0,
                compare_total_device_count=0,
                base_version=base_version,
                compare_version=compare_version,
            )

        base_total_device_count = self._compute_total_devices(base_day_data, base_version)
        compare_total_device_count = self._compute_total_devices(compare_day_data, compare_version)

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                "Thumbnail Upload: Zero device counts after Gate Wise filtering (base=%s, compare=%s)",
                base_total_device_count,
                compare_total_device_count,
            )
            return build_result(
                "no_data",
                message="Zero device counts detected after Gate Wise filtering",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                base_version=base_version,
                compare_version=compare_version,
            )

        self.logger.info(
            "Thumbnail Upload: Device totals after Gate Wise filtering base=%s (vtc=%s) compare=%s (vtc=%s)",
            base_total_device_count,
            vtc_base_total,
            compare_total_device_count,
            vtc_compare_total,
        )

        total_data_days = 0
        if not base_scoped_data.empty and 'metrics_date' in base_scoped_data.columns:
            total_data_days = len(base_scoped_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"Thumbnail Upload: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return build_result(
                "no_data",
                message=f"No valid data days found in {self.window_days}-day window",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                base_version=base_version,
                compare_version=compare_version,
                analysis_days_available=0
            )
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            base_scoped_data,
            base_day_data,
            base_version,
            vtc_entry,
            compare_target_date if compare_target_date is not None else compare_date,
        )
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Debug: Log summary of base_historical_stats
        if base_historical_stats:
            codes_with_nonzero_std = [code for code, stats in base_historical_stats.items() if stats.get('standard_deviation', 0) > 0]
            codes_with_zero_std = [code for code, stats in base_historical_stats.items() if stats.get('standard_deviation', 0) == 0]
            self.logger.info(f"Thumbnail Upload HISTORICAL_STATS_SUMMARY: total_codes={len(base_historical_stats)}, "
                           f"with_nonzero_std={len(codes_with_nonzero_std)}, with_zero_std={len(codes_with_zero_std)}")
            if codes_with_nonzero_std:
                self.logger.info(f"Thumbnail Upload CODES_WITH_NONZERO_STD: {codes_with_nonzero_std[:5]}", extra={})
            if codes_with_zero_std[:5]:
                self.logger.info(f"Thumbnail Upload SAMPLE_CODES_WITH_ZERO_STD: {codes_with_zero_std[:5]}", extra={})
        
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
                self.logger.debug(f"Thumbnail Upload: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                
            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(f"Thumbnail Upload: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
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
                "calculation_mode": "legacy",
                "vtc_entry": vtc_entry  # Include VTC entry for decision mode selection
            })
        
        # Raw details processing completed
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()

        return build_result(
            'success',
            raw_details=raw_details,
            message=f'Calculated {len(raw_details)} thumbnail_upload metrics',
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
            }
        )

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: Optional[pd.Timestamp]) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns or compare_date is None:
            self.logger.warning("Thumbnail Upload: Insufficient data to filter compare-day slice", extra={})
            return pd.DataFrame()
        
        filtered_data = raw_data[raw_data["metrics_date"] == compare_date]

        if filtered_data.empty:
            self.logger.warning("Thumbnail Upload: No compare day data found for date: %s", compare_date)
        
        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: Optional[pd.Timestamp]) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns or compare_date is None:
            self.logger.warning("Thumbnail Upload: Insufficient data to filter historical slice", extra={})
            return pd.DataFrame()
        
        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) & (raw_data["metrics_date"] >= start_date)]
        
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
            
            self.logger.info(f"Thumbnail Upload {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(
                "Thumbnail Upload: No historical data found for date range: %s to %s",
                start_date,
                compare_date,
            )
            self._window_summary = None
        
        return filtered_data

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, Any]:
        """
        Calculate affected counts and percentages using metrics_average when available.

        Now returns both counts and percentages for each error code.

        Args:
            data: DataFrame with columns ['all_fields' or 'version', 'code' or 'metric_path', 'count' or 'device_reported'] and optionally 'metrics_average'
            version: Exact version string to match (must match daily_metrics imageName exactly)

        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float}
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"Thumbnail Upload: Empty data passed for version '{version}'", extra={})
            return {}

        # Adaptive column mapping to handle both legacy and modern formats
        version_col = 'all_fields' if 'all_fields' in data.columns else 'version'
        code_col = 'code' if 'code' in data.columns else 'metric_path'
        count_col = 'count' if 'count' in data.columns else 'device_reported'

        if version_col not in data.columns:
            self.logger.error(f"Thumbnail Upload: Missing version column. Available: {list(data.columns)}")
            return {}

        if code_col not in data.columns:
            self.logger.error(f"Thumbnail Upload: Missing code column. Available: {list(data.columns)}")
            return {}

        if count_col not in data.columns:
            self.logger.error(f"Thumbnail Upload: Missing count column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("Thumbnail Upload: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("Thumbnail Upload: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data[version_col] == version]

        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data[version_col].unique()
            self.logger.warning(f"Thumbnail Upload: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"Thumbnail Upload: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"Thumbnail Upload: Available versions (first 5): {list(unique_versions)[:5]}")
            return {}

        # Extract affected counts and percentages
        affected_metrics = {}
        unique_codes = version_data[code_col].unique()

        for code in unique_codes:
            # Replicate exact legacy logic: data[(data[version_col] == version) & (data[code_col] == code)]
            code_data = version_data[version_data[code_col] == code]
            # Group by date first to handle potential duplicates from grouped bulk fetch
            if not code_data.empty and 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')[count_col].first()
                affected_count = daily_counts.sum()
            else:
                affected_count = code_data[count_col].sum()  # Legacy: version_data[count_col].sum()
            
            # Get percentage from metrics_average if available
            if has_metrics_average and not code_data.empty:
                # Use metrics_average directly as percentage (already in 0-100 scale)
                percentage = code_data['metrics_average'].mean() if len(code_data) > 1 else code_data['metrics_average'].iloc[0]
                self.logger.debug(f"Thumbnail Upload: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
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
        # Adaptive column mapping
        version_col = 'all_fields' if 'all_fields' in data.columns else 'version'
        code_col = 'code' if 'code' in data.columns else 'metric_path'
        count_col = 'count' if 'count' in data.columns else 'device_reported'

        if data.empty or code_col not in data.columns or count_col not in data.columns or 'metrics_date' not in data.columns:
            return {}

        # Filter for specific version if provided
        if version and version_col in data.columns:
            version_data = data[data[version_col] == version]
            if version_data.empty:
                self.logger.warning(f"Thumbnail Upload: No historical data found for version {version} in legacy rolling statistics", extra={})
                return {}
        else:
            version_data = data

        # Group by error code and day, then calculate daily affected percentage
        legacy_stats = {}
        for error_code in version_data[code_col].unique():
            code_data = version_data[version_data[code_col] == error_code]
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
                    count_col: 'sum',
                    total_column: 'sum'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily[count_col] / daily[total_column]) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily[total_column] > 0]
                daily_percentages = daily['daily_percentage'].values
            else:
                # CRITICAL: No total column found - cannot calculate percentages
                # This is a data quality issue that must be fixed
                self.logger.error(f"Thumbnail Upload CRITICAL: No total_count or total_devices column found for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"Thumbnail Upload Available columns: {list(code_data.columns)}")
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
                
                # Debug logging to understand std_dev = 0
                if error_code in ['app_loaded', 'text_search', 'app_launch', 'error', 'device_reset', 'background', 'foreground']:
                    self.logger.info(f"Thumbnail Upload STATS_DEBUG {error_code}: data_points={len(daily_percentages)}, "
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

    def _calculate_base_affected_with_pre_release_logic(
        self,
        base_scoped_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Optional[Dict[str, Any]],
        compare_date: Optional[datetime],
    ) -> Dict[str, Any]:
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
            self.logger.info(f"PRE-RELEASE detected: Calculating Thumbnail Upload base affected counts using averaging over {affected_window_days} days", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in base_scoped_data.columns
            if has_metrics_average:
                self.logger.info("Thumbnail Upload PRE-RELEASE: Using metrics_average for percentage averaging", extra={})
            
            # Filter data to the affected time window
            if 'metrics_date' in base_scoped_data.columns:
                from datetime import datetime, timedelta
                if compare_date is None:
                    self.logger.warning("Thumbnail Upload PRE-RELEASE: compare_date missing; cannot compute averaging window", extra={})
                    return {}
                compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d') if isinstance(compare_date, str) else compare_date
                window_start = compare_date_obj - timedelta(days=affected_window_days)
                filtered_data = base_scoped_data[base_scoped_data['metrics_date'] >= window_start]
            else:
                filtered_data = base_scoped_data
            
            # Adaptive column mapping
            version_col = 'all_fields' if 'all_fields' in filtered_data.columns else 'version'
            code_col = 'code' if 'code' in filtered_data.columns else 'metric_path'
            count_col = 'count' if 'count' in filtered_data.columns else 'device_reported'

            # Get base version data within the time window
            base_data = filtered_data[filtered_data[version_col] == base_version]

            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in Thumbnail Upload pre-release averaging", extra={})
                return {}

            # Calculate daily counts and percentages for each error code
            affected_metrics = {}
            unique_codes = base_data[code_col].unique()

            for code in unique_codes:
                code_data = base_data[base_data[code_col] == code]

                # PRE: Average COUNTS across days (all_issues pattern)
                # Percentage calculated later as avg_count / total_device_count * 100
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')[count_col].sum()
                    avg_count = daily_counts.mean()
                    
                    self.logger.info(f"PRE-RELEASE Thumbnail Upload: Code '{code}' - Average count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None  # Calculated later from count / total_device_count * 100
                    }
                else:
                    # Fallback if metrics_date not available
                    total_count = code_data[count_col].sum()
                    num_days = len(base_scoped_data['metrics_date'].unique()) if 'metrics_date' in base_scoped_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    
                    self.logger.info(f"PRE-RELEASE Thumbnail Upload: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None  # Calculated later from count / total_device_count * 100
                    }
            
            return affected_metrics
        else:
            # Standard logic: use only compare day
            self.logger.debug(f"Standard Thumbnail Upload release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(base_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Thumbnail Upload: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"Thumbnail Upload {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"Thumbnail Upload {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})