"""
Handles all metric calculations for PA Events analysis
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
from typing import Dict, Any, Optional, List

from ...observability.performance_profiler import profile_operation
from ...orchestration.penetration_utils import build_penetration_filter_sets

from src.utils.logger import logger as powertools_logger, log_operation

class PaEventsMetricsCalculator:
    """Handles all metric calculations for PA Events analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize PaEventsMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    # ------------------------------------------------------------------
    # calculate_metrics_separated - follows all_issues pattern exactly
    # ------------------------------------------------------------------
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
        **kwargs,
    ) -> Dict[str, Any]:
        """
        Calculate metrics using SEPARATED base and compare data.
        Data is already filtered by date and version in coordinator.
        
        This follows the all_issues_error_compare pattern exactly:
        - base_raw_data contains ONLY base version data (pre-filtered for affected window)
        - compare_raw_data contains ONLY compare version data (pre-filtered)
        - base_statistical_data contains base version data for 15-day statistics
        - NO version filtering needed - each DataFrame has only one version
        - NO date filtering needed - already done in coordinator
        """
        self.logger.info("Calculating PA Events metrics with SEPARATED base and compare data (all_issues pattern)", extra={})

        if pipeline_parameters is None:
            pipeline_parameters = {}

        # Set time windows
        if affected_window_days:
            self.affected_window_days = affected_window_days
        else:
            release_type = release_type or (vtc_entry.get("release_type", "post") if vtc_entry else "post")
            self.affected_window_days = 60 if release_type == "pre" else 1

        if statistical_window_days:
            self.statistical_window_days = statistical_window_days
        else:
            self.statistical_window_days = 15

        self.window_days = self.statistical_window_days

        self.logger.info(
            f"PA Events time windows - Affected: {self.affected_window_days} days, "
            f"Statistical: {self.statistical_window_days} days, release_type: {release_type}"
        )

        # Validate required data
        if base_raw_data is None or compare_raw_data is None:
            self.logger.error("Missing required separated data: base_raw_data or compare_raw_data", extra={})
            return {"status": "no_data", "data": [], "raw_details": [], "message": "Missing separated data"}

        if base_raw_data.empty and compare_raw_data.empty:
            self.logger.warning("Both base and compare data are empty", extra={})
            return {"status": "no_data", "data": [], "raw_details": [], "message": "No data available"}

        # Extract device counts from VTC
        vtc_entry = vtc_entry or {}
        base_total_device_count = vtc_entry.get("base_total_device_count", 0)
        compare_total_device_count = vtc_entry.get("compare_total_device_count", 0)

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"PA Events: Zero device counts - base={base_total_device_count}, compare={compare_total_device_count}"
            )
            return {
                "status": "no_data",
                "data": [],
                "raw_details": [],
                "message": "Zero device counts detected",
                "base_total_device_count": base_total_device_count,
                "compare_total_device_count": compare_total_device_count,
            }

        # Calculate affected counts for base (with PRE release averaging if applicable)
        if release_type == "pre" and not base_raw_data.empty:
            base_affected_counts = self._calculate_pre_release_average_separated(base_raw_data)
        else:
            base_affected_counts = self._calculate_affected_counts_separated(base_raw_data)

        # Calculate affected counts for compare (always single day)
        compare_affected_counts = self._calculate_affected_counts_separated(compare_raw_data)

        # Calculate historical statistics from statistical data
        base_historical_stats = self._calculate_historical_stats_separated(
            base_statistical_data, base_total_device_count
        )

        # Log summary
        self.logger.info(
            f"PA Events SEPARATED: base_error_codes={len(base_affected_counts)}, "
            f"compare_error_codes={len(compare_affected_counts)}, "
            f"historical_codes={len(base_historical_stats)}"
        )

        # Process all unique error codes
        all_error_codes = set(base_affected_counts.keys()).union(
            set(compare_affected_counts.keys())
        ).union(set(base_historical_stats.keys()))

        raw_details = []

        for error_code in all_error_codes:
            # Get metrics for this error code
            base_metrics = base_affected_counts.get(error_code, {"count": 0, "percentage": None})
            compare_metrics = compare_affected_counts.get(error_code, {"count": 0, "percentage": None})
            base_stats = base_historical_stats.get(error_code, {"moving_average": 0.0, "standard_deviation": 0.0})

            base_affected_count = base_metrics.get("count", 0)
            compare_affected_count = compare_metrics.get("count", 0)

            # Calculate percentages
            base_percentage = base_metrics.get("percentage")
            if base_percentage is None:
                base_percentage = (base_affected_count / base_total_device_count * 100) if base_total_device_count > 0 else 0.0

            compare_percentage = compare_metrics.get("percentage")
            if compare_percentage is None:
                compare_percentage = (compare_affected_count / compare_total_device_count * 100) if compare_total_device_count > 0 else 0.0

            # Historical stats (already percentages)
            base_moving_average = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)

            # Calculate R.Freq.Diff
            if base_percentage > 0:
                r_freq_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
            else:
                r_freq_diff = 0.0

            raw_details.append({
                "marker": error_code,
                "base_affected_count": int(base_affected_count),
                "compare_affected_count": int(compare_affected_count),
                "base_metrics": round(base_percentage, 4),
                "compare_metrics": round(compare_percentage, 4),
                "difference": round(r_freq_diff, 4),
                "moving_average": round(base_moving_average, 4),
                "std_dev": round(base_standard_deviation, 4),
                "base_moving_average": round(base_moving_average, 4),
                "base_standard_deviation": round(base_standard_deviation, 4),
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "calculation_mode": "separated",
            })

        if not raw_details:
            self.logger.warning("No metrics calculated for any error code", extra={})
            return {"status": "no_data", "data": [], "raw_details": [], "message": "No metrics calculated"}

        return {
            "status": "success",
            "data": raw_details,
            "raw_details": raw_details,
            "message": f"Calculated {len(raw_details)} pa_events metrics",
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "analysis_settings": {
                "statistical_window_days": self.statistical_window_days,
                "affected_window_days": self.affected_window_days,
            },
            "calculation_mode": "separated",
            "data_separation": True,
        }

    def _calculate_affected_counts_separated(self, data: pd.DataFrame) -> Dict[str, Dict[str, Any]]:
        """
        Calculate affected counts from pre-separated data.
        NO version filtering needed - data already contains only one version.
        """
        if data.empty:
            return {}

        if "code" not in data.columns or "count" not in data.columns:
            self.logger.warning(f"PA Events: Missing required columns. Available: {list(data.columns)}")
            return {}

        has_metrics_average = "metrics_average" in data.columns
        affected_metrics = {}

        for code in data["code"].unique():
            code_data = data[data["code"] == code]

            # Sum counts (handle potential duplicates from grouped bulk fetch)
            if "metrics_date" in code_data.columns and not code_data.empty:
                daily_counts = code_data.groupby("metrics_date")["count"].first()
                affected_count = daily_counts.sum()
            else:
                affected_count = code_data["count"].sum()

            # Get percentage from metrics_average if available
            if has_metrics_average and not code_data.empty:
                percentage = code_data["metrics_average"].mean()
            else:
                percentage = None

            affected_metrics[code] = {
                "count": int(affected_count),
                "percentage": percentage,
            }

        return affected_metrics

    def _calculate_pre_release_average_separated(self, data: pd.DataFrame) -> Dict[str, Dict[str, Any]]:
        """
        Calculate average affected counts for pre-release across all days in data.
        Follows all_issues pattern: average COUNTS across days.
        """
        if data.empty:
            return {}

        if "code" not in data.columns or "count" not in data.columns:
            self.logger.warning(f"PA Events PRE: Missing required columns. Available: {list(data.columns)}")
            return {}

        affected_metrics = {}

        for code in data["code"].unique():
            code_data = data[data["code"] == code]

            if "metrics_date" in code_data.columns and not code_data.empty:
                # PRE: Average COUNTS across days (all_issues pattern)
                # Percentage calculated later as avg_count / total_device_count * 100
                daily_counts = code_data.groupby("metrics_date")["count"].sum()
                avg_count = daily_counts.mean()
                days_found = len(daily_counts)

                self.logger.info(
                    f"[PRE-RELEASE] PA Events code='{code}' days_found={days_found} "
                    f"avg_count={avg_count:.2f}"
                , extra={})
            else:
                avg_count = code_data["count"].sum()

            affected_metrics[code] = {
                "count": int(round(avg_count)),
                "percentage": None,  # Calculated later from count / total_device_count * 100
            }

        return affected_metrics

    def _calculate_historical_stats_separated(
        self, statistical_data: pd.DataFrame, base_total_device_count: int
    ) -> Dict[str, Dict[str, float]]:
        """
        Calculate historical statistics from pre-separated statistical data.
        NO version filtering - data already contains only base version.
        
        IMPORTANT: Uses metrics_average column if available (pre-calculated percentage).
        Falls back to zeros if metrics_average is not available, since count/total_devices
        can produce garbage values when count represents events not devices.
        """
        if statistical_data is None or statistical_data.empty:
            return {}

        if "code" not in statistical_data.columns:
            return {}

        legacy_stats = {}

        # Prefer metrics_average (pre-calculated percentage) over count/total calculation
        has_metrics_average = "metrics_average" in statistical_data.columns

        for error_code in statistical_data["code"].unique():
            code_data = statistical_data[statistical_data["code"] == error_code]

            if code_data.empty:
                legacy_stats[error_code] = {"moving_average": 0.0, "standard_deviation": 0.0}
                continue

            # Use metrics_average if available (already a percentage)
            if has_metrics_average and "metrics_date" in code_data.columns:
                daily_percentages = code_data.groupby("metrics_date")["metrics_average"].mean()
                daily_percentages = daily_percentages.dropna().values
                
                if len(daily_percentages) > 0:
                    legacy_stats[error_code] = {
                        "moving_average": float(np.mean(daily_percentages)),
                        "standard_deviation": float(np.std(daily_percentages)),
                    }
                else:
                    legacy_stats[error_code] = {"moving_average": 0.0, "standard_deviation": 0.0}
            else:
                # No metrics_average - return zeros rather than incorrect values
                # (count/total_devices produces garbage when count=events not devices)
                legacy_stats[error_code] = {"moving_average": 0.0, "standard_deviation": 0.0}

        return legacy_stats

    @profile_operation("metrics_calculation", metadata={"component": "pa_events_calculator"})
    def calculate_metrics(self,
                         raw_data: pd.DataFrame = None,
                         base_version: str = None,
                         compare_version: str = None,
                         base_version_date=None, compare_version_date=None, compare_date=None,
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
        
        # Resolve comparison dates
        target_compare_date = self._coerce_to_timestamp(compare_version_date) or self._coerce_to_timestamp(compare_date)
        target_base_date = self._coerce_to_timestamp(base_version_date) or target_compare_date

        if target_compare_date is None:
            raise ValueError("compare_date or compare_version_date is required for pa_events calculations")

        # Handle parameter compatibility between legacy direct calls and pipeline calls
        if buffered_data is not None and raw_data is None:
            # Legacy direct call using buffered_data parameter
            raw_data = buffered_data
        elif raw_data is None:
            raise ValueError("Either raw_data or buffered_data must be provided")
        
        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for pa_events metrics calculation")

        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        # Extract time windows from pipeline parameters if provided
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

        penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)
        base_penetration_filters = penetration_context.get('base_filters', [])
        compare_penetration_filters = penetration_context.get('compare_filters', base_penetration_filters)

        self.logger.info(
            "PA Events: Penetration filter sets resolved",
            extra={
                "base_filters": base_penetration_filters,
                "compare_filters": compare_penetration_filters,
                "effective_base": penetration_context.get('effective_base_penetration'),
                "effective_compare": penetration_context.get('effective_compare_penetration'),
                "comparison_type": comparison_type,
            },
        )

        # New format: separate windows for different purposes
        if 'affected_device_count_window' in pipeline_parameters:
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"PA Events: Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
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
            self.logger.warning(f"PA Events: Using legacy time_window format: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        else:
            # No time window config at all - use defaults
            self.affected_window_days = 60 if release_type == 'pre' else 1
            self.statistical_window_days = 15
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"PA Events: No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")

        def build_result(status: str, raw_details: Optional[List[Dict[str, Any]]] = None, message: Optional[str] = None, **extra_fields: Any) -> Dict[str, Any]:
            response: Dict[str, Any] = {
                "status": status,
                "raw_details": raw_details or [],
                "data": raw_details or [],
                "message": message,
                "analysis_settings": {
                    "statistical_window_days": self.statistical_window_days,
                    "affected_window_days": getattr(self, 'affected_window_days', None),
                    "temporal_config": temporal_config,
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": comparison_type,
                "vtc_entry": vtc_entry or {}
            }
            if extra_fields:
                response.update({k: v for k, v in extra_fields.items() if v is not None})
            return response
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for PA Events analysis window", extra={})
            return build_result("no_data", message="No data available for pa_events analysis window")
        
        # Ensure metrics_date column exists
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning(f"No 'metrics_date' column found in data", extra={})
            return build_result("error", message="Missing required column: metrics_date")

        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"PA Events Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"PA Events legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("PA Events: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return build_result("error", message="No device count source available")
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"PA Events: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return build_result(
                "no_data",
                message="Zero device counts detected",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                base_version=base_version,
                compare_version=compare_version
            )
        
        compare_day_data = self._filter_day_data(
            raw_data,
            target_compare_date,
            compare_version,
            partner,
            compare_penetration_filters,
        )

        base_day_data = self._filter_day_data(
            raw_data,
            target_base_date,
            base_version,
            partner,
            base_penetration_filters,
        )

        historical_data = self._filter_historical_data(
            raw_data,
            target_compare_date,
            partner,
            base_penetration_filters,
            base_version,
        )
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"PA Events: No valid data days found in {self.window_days}-day window for analysis", extra={})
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
            raw_data,
            base_day_data,
            base_version,
            vtc_entry,
            target_base_date,
            base_penetration_filters,
        )
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Debug: Log summary of base_historical_stats
        if base_historical_stats:
            codes_with_nonzero_std = [code for code, stats in base_historical_stats.items() if stats.get('standard_deviation', 0) > 0]
            codes_with_zero_std = [code for code, stats in base_historical_stats.items() if stats.get('standard_deviation', 0) == 0]
            self.logger.info(f"PA Events HISTORICAL_STATS_SUMMARY: total_codes={len(base_historical_stats)}, "
                           f"with_nonzero_std={len(codes_with_nonzero_std)}, with_zero_std={len(codes_with_zero_std)}")
            if codes_with_nonzero_std:
                self.logger.info(f"PA Events CODES_WITH_NONZERO_STD: {codes_with_nonzero_std[:5]}", extra={})
            if codes_with_zero_std[:5]:
                self.logger.info(f"PA Events SAMPLE_CODES_WITH_ZERO_STD: {codes_with_zero_std[:5]}", extra={})
        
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
                self.logger.debug(f"PA Events: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                
            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(f"PA Events: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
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
                "calculation_mode": "legacy"
            })
        
        # Raw details processing completed
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()
        
        return build_result(
            "success",
            raw_details=raw_details,
            message=f"Calculated {len(raw_details)} pa_events metrics",
            base_total_device_count=base_total_device_count,
            compare_total_device_count=compare_total_device_count,
            base_version=base_version,
            compare_version=compare_version,
            analysis_days_available=total_data_days,
            legacy_calculation_mode='legacy'
        )

    def _filter_day_data(
        self,
        raw_data: pd.DataFrame,
        target_date: Optional[datetime],
        version: Optional[str],
        partner: Optional[str],
        penetration_filters: List[str],
    ) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning("PA Events: Empty data or missing metrics_date column in day filtering", extra={})
            return pd.DataFrame()

        filtered = raw_data.copy()

        if version and 'all_fields' in filtered.columns:
            filtered = filtered[filtered['all_fields'] == version]

        if target_date is not None:
            filtered = filtered[filtered['metrics_date'] == target_date]

        if partner and partner.strip() and 'partner' in filtered.columns:
            filtered = filtered[filtered['partner'] == partner.lower()]

        if penetration_filters and 'xconf_group' in filtered.columns:
            filtered = filtered[filtered['xconf_group'].isin(penetration_filters)]

        return filtered

    def _filter_historical_data(
        self,
        raw_data: pd.DataFrame,
        compare_date: datetime,
        partner: Optional[str],
        penetration_filters: List[str],
        version: Optional[str],
    ) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"PA Events: Empty data or missing metrics_date column in historical_data filtering", extra={})
            return pd.DataFrame()

        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) & (raw_data["metrics_date"] >= start_date)]

        if partner and partner.strip() and 'partner' in filtered_data.columns:
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]

        if version and 'all_fields' in filtered_data.columns:
            filtered_data = filtered_data[filtered_data['all_fields'] == version]

        if penetration_filters and 'xconf_group' in filtered_data.columns:
            filtered_data = filtered_data[filtered_data['xconf_group'].isin(penetration_filters)]
        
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
            
            self.logger.info(f"PA Events {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(f"PA Events: No historical data found for date range: {start_date} to {compare_date}, partner: {partner}")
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
            self.logger.warning(f"PA Events: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"PA Events: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"PA Events: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"PA Events: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("PA Events: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("PA Events: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"PA Events: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"PA Events: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"PA Events: Available versions (first 5): {list(unique_versions)[:5]}")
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
                self.logger.debug(f"PA Events: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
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
                self.logger.warning(f"PA Events: No historical data found for version {version} in legacy rolling statistics", extra={})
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
                self.logger.error(f"PA Events CRITICAL: No total_count or total_devices column found for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"PA Events Available columns: {list(code_data.columns)}")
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
                    self.logger.info(f"PA Events STATS_DEBUG {error_code}: data_points={len(daily_percentages)}, "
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
        all_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        base_date: datetime,
        penetration_filters: List[str],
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
            self.logger.info(f"PRE-RELEASE detected: Calculating PA Events base affected counts using averaging over {affected_window_days} days", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in all_data.columns
            if has_metrics_average:
                self.logger.info("PA Events PRE-RELEASE: Using metrics_average for percentage averaging", extra={})
            
            # Filter data to the affected time window
            filtered_data = all_data.copy()

            if 'metrics_date' in filtered_data.columns and base_date is not None:
                window_start = base_date - timedelta(days=affected_window_days)
                filtered_data = filtered_data[
                    (filtered_data['metrics_date'] >= window_start)
                    & (filtered_data['metrics_date'] <= base_date)
                ]

            if 'all_fields' in filtered_data.columns:
                filtered_data = filtered_data[filtered_data['all_fields'] == base_version]

            if penetration_filters and 'xconf_group' in filtered_data.columns:
                pre_penetration = filtered_data
                filtered_data = filtered_data[filtered_data['xconf_group'].isin(penetration_filters)]
                if filtered_data.empty:
                    available_groups = pre_penetration['xconf_group'].dropna().unique()
                    if (
                        len(available_groups) == 1
                        and available_groups[0] == 'general_population'
                        and 'general_population' not in penetration_filters
                    ):
                        filtered_data = pre_penetration[pre_penetration['xconf_group'] == 'general_population']
                        self.logger.warning(
                            "PA Events PRE-RELEASE: Falling back to general_population due to missing targeted penetration data",
                            extra={"penetration_filters": penetration_filters},
                        )
            
            # Get base version data within the time window
            base_data = filtered_data[filtered_data['all_fields'] == base_version]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in PA Events pre-release averaging", extra={})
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
                        self.logger.info(f"PRE-RELEASE PA Events: Code '{code}' - Average count = {avg_count:.2f}, Average percentage = {avg_percentage:.4f}% (from {len(daily_counts)} days)")
                    else:
                        avg_percentage = None
                        self.logger.info(f"PRE-RELEASE PA Events: Code '{code}' - Average affected count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    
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
                    
                    self.logger.info(f"PRE-RELEASE PA Events: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }
            
            return affected_metrics
        else:
            # Standard logic: use only base day
            self.logger.debug(f"Standard PA Events release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(base_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"PA Events: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"PA Events {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"PA Events {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})

    def _coerce_to_timestamp(self, value: Any) -> Optional[datetime]:
        if value in (None, ''):
            return None

        if isinstance(value, pd.Timestamp):
            return value.tz_localize(None) if value.tzinfo else value

        if isinstance(value, datetime):
            return value

        try:
            parsed = pd.to_datetime(value, errors='coerce')
        except (TypeError, ValueError):
            return None

        if pd.isna(parsed):
            return None

        if isinstance(parsed, pd.Series):
            return None

        return parsed.tz_localize(None) if getattr(parsed, 'tzinfo', None) else parsed