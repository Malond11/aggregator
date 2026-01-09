"""
Handles all metric calculations for Subprocess analysis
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
from typing import Dict, Any, Optional, Union
import logging
from ...observability.performance_profiler import profile_operation

from src.utils.logger import logger, log_operation


class SubprocessMetricsCalculator:
    """Handles all metric calculations for Subprocess analysis using legacy methodology"""

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize SubprocessMetricsCalculator with injected dependencies.

        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Statistical window (defaults to 15)
        self.logger = logger or logging.getLogger(__name__)
        self._window_summary = None  # Initialize window summary storage
        self._affected_window_override: Optional[int] = None

    @staticmethod
    def _compute_relative_difference(
        base_percentage: Optional[float], compare_percentage: Optional[float]
    ) -> float:
        """Return relative percentage change; use -9999.0 sentinel for infinite increase."""

        if base_percentage is None or compare_percentage is None:
            return 0.0

        try:
            base_value = float(base_percentage)
            compare_value = float(compare_percentage)
        except (TypeError, ValueError):
            return 0.0

        if base_value <= 0.0:
            if compare_value > 0.0:
                return -9999.0
            return 0.0

        return ((compare_value - base_value) / base_value) * 100.0

    @profile_operation(
        "metrics_calculation", metadata={"component": "subprocess_metrics_calculator"}
    )
    def calculate_metrics(
        self,
        raw_data: pd.DataFrame = None,
        base_version: str = None,
        compare_version: str = None,
        base_version_date=None,
        compare_version_date=None,
        compare_date=None,
        partner: str = None,
        vtc_entry: Dict[str, Any] = None,
        pipeline_parameters: Dict[str, Any] = None,
        buffered_data: pd.DataFrame = None,
        group: str = None,
        device_count_map: Dict[str, int] = None,
    ) -> Dict[str, Any]:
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
            compare_date: Target comparison date (YYYY-MM-DD string or datetime, fallback)
            partner: Partner filter
            vtc_entry: VTC entry containing device counts (Phase 1 approach)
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

        temporal_config = pipeline_parameters.get("comparison_temporal_config")
        affected_window_days = pipeline_parameters.get("affected_device_count_window")
        statistical_window_config = pipeline_parameters.get(
            "statistical_analysis_window"
        )

        # Reset override each invocation
        self._affected_window_override = None

        if statistical_window_config is not None:
            self.window_days = statistical_window_config
            self.logger.info(
                "Using statistical window from pipeline configuration: %s days",
                self.window_days,
            )

        if affected_window_days is not None:
            self._affected_window_override = affected_window_days

        # Extract affected-device window override from pipeline if provided explicitly
        if "time_window" in pipeline_parameters:
            override_window = pipeline_parameters.get("time_window", affected_window_days)
            if override_window is not None:
                self._affected_window_override = override_window
                self.logger.info(
                    "Using configurable affected-device window from pipeline: %s days",
                    self._affected_window_override,
                )

        # Log release type for debugging data processing
        release_type = vtc_entry.get("release_type", "post") if vtc_entry else "unknown"
        self.logger.info(
            "[SUBPROCESS DEBUG] Processing with release_type='%s', statistical_window=%s days, affected_window=%s days, "
            "base_version='%s', compare_version='%s'",
            release_type,
            self.window_days,
            self._affected_window_override,
            base_version,
            compare_version,
        )

        # Resolve version-specific dates with fallback to compare_date
        # Use version-specific dates if available, fallback to compare_date
        if base_version_date:
            if isinstance(base_version_date, str):
                base_version_date = pd.to_datetime(base_version_date)
        else:
            base_version_date = (
                compare_date
                if isinstance(compare_date, datetime)
                else pd.to_datetime(compare_date)
                if compare_date
                else None
            )

        if compare_version_date:
            if isinstance(compare_version_date, str):
                compare_version_date = pd.to_datetime(compare_version_date)
        else:
            compare_version_date = (
                compare_date
                if isinstance(compare_date, datetime)
                else pd.to_datetime(compare_date)
                if compare_date
                else None
            )

        # Convert string date to datetime if needed (for backward compatibility)
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        if isinstance(base_version_date, pd.Timestamp) and base_version_date.tzinfo:
            base_version_date = base_version_date.tz_convert(None)
        if isinstance(compare_version_date, pd.Timestamp) and compare_version_date.tzinfo:
            compare_version_date = compare_version_date.tz_convert(None)

        preseparated_payload = False
        base_day_override = pd.DataFrame()
        compare_day_override = pd.DataFrame()

        if isinstance(raw_data, dict):
            preseparated_payload = True

            def _ensure_dataframe(dataset: Any) -> pd.DataFrame:
                if dataset is None:
                    return pd.DataFrame()
                if isinstance(dataset, pd.DataFrame):
                    return dataset.copy()
                if isinstance(dataset, list):
                    return pd.DataFrame(dataset)
                return pd.DataFrame(dataset)

            base_day_override = _ensure_dataframe(raw_data.get("base"))
            compare_day_override = _ensure_dataframe(raw_data.get("compare"))
            combined_override = _ensure_dataframe(raw_data.get("combined"))

            if not combined_override.empty:
                raw_data = combined_override
            else:
                frames_for_combined = []
                if not base_day_override.empty:
                    frames_for_combined.append(base_day_override)
                if not compare_day_override.empty:
                    frames_for_combined.append(compare_day_override)
                raw_data = (
                    pd.concat(frames_for_combined, ignore_index=True)
                    if frames_for_combined
                    else pd.DataFrame()
                )

        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(
                f"No data available for performance metrics analysis window"
            )
            return {}

        # Ensure metrics_date column exists
        if "metrics_date" not in raw_data.columns:
            self.logger.warning(f"No 'metrics_date' column found in data")
            return {}

        def _normalize_metrics_dates(df: pd.DataFrame) -> pd.DataFrame:
            if df is None or df.empty or "metrics_date" not in df.columns:
                return df
            converted = pd.to_datetime(df["metrics_date"], utc=True, errors="coerce")
            normalized = converted.dt.tz_convert(None)
            df = df.copy()
            df.drop(columns=["metrics_date"], inplace=True)
            df.loc[:, "metrics_date"] = normalized
            return df

        raw_data = _normalize_metrics_dates(raw_data)
        if preseparated_payload:
            base_day_override = _normalize_metrics_dates(base_day_override)
            compare_day_override = _normalize_metrics_dates(compare_day_override)

        # Reset schema attributes for each calculation run
        self.code_col = None
        self.version_col = None
        self.count_col = None
        self._version_candidates = []
        self._is_aggregated_dataset = False

        # Schema detection and field mapping
        if (
            "metric_path" in raw_data.columns
            and "device_reported" in raw_data.columns
            and (
                "version" in raw_data.columns
                or "all_fields" in raw_data.columns
                or "attributes.imageName" in raw_data.columns
            )
        ):
            # Hierarchical flattened schema (after hierarchical processing)
            self.code_col = "metric_path"
            if "version" in raw_data.columns:
                self.version_col = "version"
                self.logger.info(
                    "Subprocess: Detected schema with 'metric_path' and 'version' columns"
                )
            elif "all_fields" in raw_data.columns:
                self.version_col = "all_fields"
                self.logger.info(
                    "Subprocess: Detected schema with 'metric_path' and 'all_fields' columns"
                )
            else:
                self.version_col = "attributes.imageName"
                self.logger.info(
                    "Subprocess: Detected schema with 'metric_path' and 'attributes.imageName' columns"
                )
            self.count_col = "device_reported"
        elif (
            "code" in raw_data.columns
            and "all_fields" in raw_data.columns
            and "count" in raw_data.columns
        ):
            # Legacy flat schema - check which version column is actually present
            self.code_col = "code"
            # SchemaTransformer outputs 'version' column, not 'all_fields' for version data
            # Check which column actually exists for version data
            if "version" in raw_data.columns:
                self.version_col = "version"
                self.logger.info(
                    f"Subprocess: Detected legacy schema with 'version' column (SchemaTransformer output)"
                )
            else:
                self.version_col = (
                    "all_fields"  # Fallback to original if version column doesn't exist
                )
                self.logger.info(
                    f"Subprocess: Detected legacy schema with 'all_fields' column (raw format)"
                )
            self.count_col = "count"
        else:
            # Unknown schema - log available columns for debugging
            self.logger.error(
                f"Subprocess: Unknown schema type. Available columns: {list(raw_data.columns)}"
            )
            self.logger.error(
                f"Expected either (metric_path, version, device_reported) or (code, all_fields, count)"
            )
            return {}

        self._version_candidates.append(self.version_col)

        # Detect aggregated datasets produced by combined penetration handling
        if "_is_aggregated" in raw_data.columns and raw_data["_is_aggregated"].any():
            self._is_aggregated_dataset = True
            self.logger.info(
                "Subprocess: Detected aggregated dataset from combined penetrations"
            )

        # Extend version candidates with any other known columns present in the data
        for candidate in ["version", "all_fields", "attributes.imageName"]:
            if (
                candidate in raw_data.columns
                and candidate not in self._version_candidates
            ):
                self._version_candidates.append(candidate)

        resolved_version_column = self._resolve_version_column(
            raw_data, base_version, compare_version
        )

        if resolved_version_column and resolved_version_column != self.version_col:
            self.logger.info(
                f"Subprocess: Switching version column to '{resolved_version_column}' (previously '{self.version_col}')"
            )
            self.version_col = resolved_version_column

        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get("base_total_device_count", 0)
            compare_total_device_count = vtc_entry.get("compare_total_device_count", 0)
            self.logger.info(
                f"Subprocess Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}"
            )
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or "general_population").lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(
                f"Subprocess legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}"
            )
        else:
            # No device count source available
            self.logger.error(
                "Subprocess: No device count source available: vtc_entry and device_count_map both missing"
            )
            return {}

        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Subprocess: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'"
            )
            return {}

        # Filter data for legacy analysis using version-specific dates
        if preseparated_payload and not base_day_override.empty:
            base_day_data = base_day_override.copy()
        else:
            base_day_data = self._filter_compare_day_data(
                raw_data,
                base_version_date,
                partner,
                expected_version=base_version,
                label="base",
            )
        if base_day_data.empty:
            self.logger.warning(
                f"Subprocess: No base day data for version '{base_version}' on {base_version_date}"
            )
            if release_type != "pre":
                return {}

        if preseparated_payload and not compare_day_override.empty:
            compare_day_data = compare_day_override.copy()
        else:
            compare_day_data = self._filter_compare_day_data(
                raw_data,
                compare_version_date,
                partner,
                expected_version=compare_version,
                label="compare",
            )
        if compare_day_data.empty:
            self.logger.warning(
                f"Subprocess: No compare day data for version '{compare_version}' on {compare_version_date}"
            )
            return {}

        base_day_data = self._add_data_source_identifiers(base_day_data, "base")
        compare_day_data = self._add_data_source_identifiers(
            compare_day_data, "compare"
        )

        historical_data = self._filter_historical_data(
            raw_data, base_version_date, partner
        )

        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and "metrics_date" in raw_data.columns:
            total_data_days = len(raw_data["metrics_date"].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(
                f"Subprocess: No valid data days found in {self.window_days}-day window for analysis"
            )
            return {}

        # Legacy calculations: use dedicated datasets to prevent contamination
        pre_release_window_days = None
        base_pre_window_data = None
        if release_type == "pre":
            pre_release_window_days = self._determine_pre_release_window_days(
                affected_window_days
            )
            base_pre_window_data = self._filter_pre_release_window_data(
                raw_data,
                target_date=base_version_date or compare_version_date or compare_date,
                partner=partner,
                version=base_version,
                window_days=pre_release_window_days,
            )

            if base_pre_window_data.empty:
                self.logger.warning(
                    "Subprocess: No base data found within %s-day pre-release window",
                    pre_release_window_days,
                )
            else:
                base_pre_window_data = self._add_data_source_identifiers(
                    base_pre_window_data, "base"
                )
                self.logger.info(
                    "Subprocess: Using %s-day pre-release window with %s rows for base version '%s'",
                    pre_release_window_days,
                    len(base_pre_window_data),
                    base_version,
                )

        if release_type == "pre" and base_pre_window_data is not None:
            base_affected_metrics_current = self._calculate_pre_release_affected_counts(
                base_pre_window_data, base_version
            )
            if pre_release_window_days is not None:
                affected_window_days = pre_release_window_days
        else:
            if base_day_data.empty:
                return {}
            base_affected_metrics_current = self._calculate_affected_counts(
                base_day_data, base_version
            )
        compare_affected_metrics_current = self._calculate_affected_counts(
            compare_day_data, compare_version
        )

        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(
            historical_data, base_version, base_total_device_count
        )

        # Debug: Log summary of base_historical_stats (following pa_events pattern)
        if base_historical_stats:
            codes_with_nonzero_std = [
                code
                for code, stats in base_historical_stats.items()
                if stats.get("standard_deviation", 0) > 0
            ]
            codes_with_zero_std = [
                code
                for code, stats in base_historical_stats.items()
                if stats.get("standard_deviation", 0) == 0
            ]
            codes_with_nonzero_avg = [
                code
                for code, stats in base_historical_stats.items()
                if stats.get("moving_average", 0) > 0
            ]
            self.logger.info(
                f"Subprocess HISTORICAL_STATS_SUMMARY: total_codes={len(base_historical_stats)}, "
                f"with_nonzero_std={len(codes_with_nonzero_std)}, with_zero_std={len(codes_with_zero_std)}, "
                f"with_nonzero_avg={len(codes_with_nonzero_avg)}"
            )
            if codes_with_nonzero_std:
                self.logger.info(
                    f"Subprocess CODES_WITH_NONZERO_STD: {codes_with_nonzero_std[:5]}"
                )
            if codes_with_zero_std[:5]:
                self.logger.info(
                    f"Subprocess SAMPLE_CODES_WITH_ZERO_STD: {codes_with_zero_std[:5]}"
                )
            # Log sample values for debugging
            for code in list(base_historical_stats.keys())[:3]:
                stats = base_historical_stats[code]
                self.logger.debug(
                    f"Subprocess SAMPLE_STATS {code}: moving_avg={stats.get('moving_average', 0):.4f}, "
                    f"std_dev={stats.get('standard_deviation', 0):.4f}, data_points={stats.get('data_points', 0)}"
                )
        else:
            self.logger.warning(
                f"Subprocess: No historical stats calculated for base version {base_version}"
            )

        # Process all unique error codes from both current day and historical data
        all_error_codes = (
            set(base_affected_metrics_current.keys())
            .union(set(compare_affected_metrics_current.keys()))
            .union(set(base_historical_stats.keys()))
        )

        raw_details = []

        for error_code in all_error_codes:
            # Current day metrics (counts and potentially percentages)
            base_metrics = base_affected_metrics_current.get(error_code, {})
            compare_metrics = compare_affected_metrics_current.get(error_code, {})

            # Extract counts (backward compatibility)
            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get("count", 0)
                base_percentage_from_avg = base_metrics.get("percentage", None)
            else:
                # Old format compatibility (shouldn't happen with new code)
                base_affected_count = base_metrics
                base_percentage_from_avg = None

            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get("count", 0)
                compare_percentage_from_avg = compare_metrics.get("percentage", None)
            else:
                # Old format compatibility (shouldn't happen with new code)
                compare_affected_count = compare_metrics
                compare_percentage_from_avg = None

            # Legacy 15-day statistics for base version
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_count = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)

            # Calculate percentages
            # Use metrics_average if available, otherwise calculate from counts
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
                self.logger.debug(
                    f"Subprocess: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%"
                )
                # Preserve actual device-reported counts from data
                compare_affected_count = int(round(compare_affected_count))
            else:
                compare_percentage = (
                    (compare_affected_count / compare_total_device_count) * 100
                    if compare_total_device_count > 0
                    else 0.0
                )

            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(
                    f"Subprocess: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%"
                )
                base_affected_count = int(round(base_affected_count))
            else:
                base_current_percentage = (
                    (base_affected_count / base_total_device_count) * 100
                    if base_total_device_count > 0
                    else 0.0
                )

            # _calculate_legacy_rolling_statistics now returns percentages directly (after fix)
            # No conversion needed - these are already in percentage terms (0-100 scale)
            base_moving_average_percentage = base_moving_average_count
            base_standard_deviation_percentage = base_standard_deviation

            # Calculate relative frequency difference without fallbacks
            r_freq_diff = self._compute_relative_difference(
                base_current_percentage, compare_percentage
            )

            # Build legacy metrics object with proper percentages for decision engine
            raw_details.append(
                {
                    "marker": error_code,
                    "base_affected_count": base_affected_count,
                    "compare_affected_count": compare_affected_count,
                    "base_metrics": base_current_percentage,
                    "compare_metrics": compare_percentage,
                    "difference": r_freq_diff,  # R.Freq.Diff as difference (can be None)
                    "moving_average": base_moving_average_count,  # Percentage (same as base_moving_average)
                    "std_dev": base_standard_deviation,  # Percentage (same as base_standard_deviation)
                    "base_moving_average": base_moving_average_percentage,  # Percentage for decision
                    "base_standard_deviation": base_standard_deviation_percentage,  # Percentage for decision
                    "base_total_device_count": base_total_device_count,  # Added for decision engine
                    "compare_total_devices": compare_total_device_count,
                    "calculation_mode": "legacy",
                    "vtc_entry": vtc_entry,  # Include VTC entry for decision mode selection
                }
            )

        # Raw details processing completed

        # Log result summary (following pa_events pattern)
        if raw_details:
            codes_with_nonzero_moving_avg = [
                d["marker"]
                for d in raw_details
                if d.get("moving_average", 0) > 0 or d.get("base_moving_average", 0) > 0
            ]
            codes_with_nonzero_std = [
                d["marker"]
                for d in raw_details
                if d.get("std_dev", 0) > 0 or d.get("base_standard_deviation", 0) > 0
            ]
            codes_with_zero_both = [
                d["marker"]
                for d in raw_details
                if (
                    d.get("moving_average", 0) == 0
                    and d.get("std_dev", 0) == 0
                    and d.get("base_moving_average", 0) == 0
                    and d.get("base_standard_deviation", 0) == 0
                )
            ]

            self.logger.info(
                f"Subprocess RESULT_SUMMARY: total_codes={len(raw_details)}, "
                f"with_nonzero_moving_avg={len(codes_with_nonzero_moving_avg)}, "
                f"with_nonzero_std={len(codes_with_nonzero_std)}, "
                f"with_zero_both={len(codes_with_zero_both)}"
            )

            # Log samples of each category
            if codes_with_nonzero_moving_avg:
                self.logger.info(
                    f"Subprocess CODES_WITH_NONZERO_MOVING_AVG (first 5): {codes_with_nonzero_moving_avg[:5]}"
                )
            if codes_with_nonzero_std:
                self.logger.info(
                    f"Subprocess CODES_WITH_NONZERO_STD_DEV (first 5): {codes_with_nonzero_std[:5]}"
                )
            if codes_with_zero_both[:5]:
                self.logger.info(
                    f"Subprocess CODES_WITH_ZERO_STATS (first 5): {codes_with_zero_both[:5]}"
                )

            # Log specific values for debugging
            for d in raw_details[:3]:
                self.logger.debug(
                    f"Subprocess FINAL_VALUES {d['marker']}: "
                    f"moving_avg={d.get('moving_average', 0):.4f}, "
                    f"std_dev={d.get('std_dev', 0):.4f}, "
                    f"base_moving_avg={d.get('base_moving_average', 0):.4f}, "
                    f"base_std_dev={d.get('base_standard_deviation', 0):.4f}"
                )

        # Log 15-day window summary at end of calculation
        self._log_window_summary()

        if affected_window_days is None:
            if self._affected_window_override is not None:
                affected_window_days = self._affected_window_override
            else:
                affected_window_days = self.window_days if release_type == "pre" else 1

        return {
            "raw_details": raw_details,
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "analysis_days_available": total_data_days,
            "calculation_mode": "legacy",
            "vtc_entry": vtc_entry,  # Include VTC entry for decision mode selection
            "analysis_settings": {
                "statistical_window_days": self.window_days,
                "affected_window_days": affected_window_days,
                "temporal_config": temporal_config,
            },
            "comparison_type": pipeline_parameters.get(
                "comparison_type", "Date Wise Comparison"
            ),
        }

    def _resolve_version_column(
        self,
        data: pd.DataFrame,
        base_version: Optional[str],
        compare_version: Optional[str],
    ) -> Optional[str]:
        """Select the most appropriate version column available in the dataset."""
        if data is None or data.empty:
            return None

        candidates = list(getattr(self, "_version_candidates", []) or [])
        for fallback in ["version", "all_fields", "attributes.imageName"]:
            if fallback not in candidates:
                candidates.append(fallback)

        preferred_match = None
        generic_fallback = None

        for column in candidates:
            if column not in data.columns:
                continue

            column_series = data[column].dropna()
            if column_series.empty:
                continue

            # Record first non-empty column as generic fallback
            if generic_fallback is None:
                generic_fallback = column

            normalized_values = column_series.astype(str).unique()

            if base_version and str(base_version) in normalized_values:
                preferred_match = column
                break
            if compare_version and str(compare_version) in normalized_values:
                preferred_match = column
                break

        return preferred_match or generic_fallback

    def _filter_compare_day_data(
        self,
        raw_data: pd.DataFrame,
        target_date: datetime,
        partner: str,
        expected_version: Optional[str] = None,
        label: str = "compare",
    ) -> pd.DataFrame:
        if raw_data.empty or "metrics_date" not in raw_data.columns:
            self.logger.warning(
                "Subprocess: Empty data or missing metrics_date column in day filtering"
            )
            return pd.DataFrame()

        self.logger.info(
            "[FILTER_DAY_DEBUG] Filtering %s day data",
            label,
            extra={
                "target_date": str(target_date),
                "expected_version": expected_version,
                "data_shape": raw_data.shape,
                "has_metrics_date": "metrics_date" in raw_data.columns,
                "sample_dates": raw_data["metrics_date"].dropna().unique().tolist()[:5]
                if "metrics_date" in raw_data.columns
                else None,
                "version_column": self.version_col,
                "sample_versions": raw_data[self.version_col].dropna().unique().tolist()[:3]
                if self.version_col in raw_data.columns
                else None,
            },
        )

        target_timestamp = (
            pd.to_datetime(target_date, errors="coerce")
            if target_date is not None
            else None
        )
        if target_timestamp is not None and not pd.isna(target_timestamp):
            if not isinstance(target_timestamp, pd.Timestamp):
                target_timestamp = pd.Timestamp(target_timestamp)
            if getattr(target_timestamp, "tzinfo", None) is not None:
                target_timestamp = target_timestamp.tz_convert(None)
            target_timestamp = target_timestamp.normalize()
        else:
            target_timestamp = None

        metrics_series = pd.to_datetime(
            raw_data["metrics_date"], utc=True, errors="coerce"
        ).dt.tz_convert(None)
        normalized_series = metrics_series.dt.normalize()

        if target_timestamp is not None:
            comparison_mask = normalized_series == target_timestamp
        else:
            comparison_mask = pd.Series(True, index=raw_data.index)

        filtered_data = raw_data[comparison_mask].copy()

        if partner and partner.strip() and "partner" in filtered_data.columns:
            partner_lower = partner.lower()
            filtered_data = filtered_data[
                filtered_data["partner"].astype(str).str.lower() == partner_lower
            ]

        if expected_version:
            version_column = self.version_col
            if (
                version_column not in filtered_data.columns
                or filtered_data[version_column].isna().all()
            ):
                fallback_column = self._resolve_version_column(
                    filtered_data, expected_version, expected_version
                )
                if fallback_column:
                    if version_column != fallback_column:
                        self.logger.info(
                            f"Subprocess: Using fallback version column '{fallback_column}' for {label} data filtering"
                        )
                    self.version_col = fallback_column
                    version_column = fallback_column
                else:
                    available_columns = list(filtered_data.columns)
                    self.logger.warning(
                        "Subprocess: Unable to resolve version column for %s data",
                        label,
                        extra={
                            "expected_version": expected_version,
                            "candidate_columns": list(self._version_candidates or []),
                            "available_columns": available_columns,
                        },
                    )
                    return pd.DataFrame()

            filtered_data = filtered_data[
                filtered_data[version_column] == expected_version
            ]

        if filtered_data.empty:
            sample_dates = (
                raw_data["metrics_date"].dropna().astype(str).unique().tolist()[:5]
                if "metrics_date" in raw_data.columns
                else []
            )
            sample_versions = (
                raw_data.get(self.version_col)
                if isinstance(raw_data, pd.DataFrame) and self.version_col in raw_data.columns
                else pd.Index([])
            )
            version_samples = (
                sample_versions.dropna().unique().tolist()[:5]
                if isinstance(sample_versions, pd.Series)
                else []
            )
            self.logger.warning(
                "Subprocess: No %s day data found",
                label,
                extra={
                    "target_date": str(target_date),
                    "expected_version": expected_version,
                    "partner": partner,
                    "available_dates_sample": sample_dates,
                    "available_versions_sample": version_samples,
                },
            )

        return filtered_data

    def _determine_pre_release_window_days(
        self, configured_window: Optional[int]
    ) -> int:
        """Resolve affected window days for pre-release averaging."""

        if configured_window is not None and configured_window > 0:
            return int(configured_window)

        if self._affected_window_override is not None and self._affected_window_override > 0:
            return int(self._affected_window_override)

        if self.window_days and self.window_days > 0:
            return int(self.window_days)

        # Fallback to 1 day to avoid zero/negative windows
        return 1

    def _filter_pre_release_window_data(
        self,
        raw_data: pd.DataFrame,
        target_date: Optional[Union[pd.Timestamp, datetime, str]],
        partner: Optional[str],
        version: Optional[str],
        window_days: int,
    ) -> pd.DataFrame:
        """Return slice of data spanning the configured pre-release window."""

        if (
            raw_data is None
            or not isinstance(raw_data, pd.DataFrame)
            or raw_data.empty
            or "metrics_date" not in raw_data.columns
            or not version
        ):
            return pd.DataFrame()

        try:
            target_timestamp = pd.to_datetime(target_date, errors="coerce")
        except Exception:
            target_timestamp = None

        if target_timestamp is None or pd.isna(target_timestamp):
            # Fallback to latest available date in dataset
            target_timestamp = pd.to_datetime(
                raw_data["metrics_date"], errors="coerce"
            ).dropna()
            target_timestamp = (
                target_timestamp.max() if not target_timestamp.empty else None
            )

        if target_timestamp is None or pd.isna(target_timestamp):
            return pd.DataFrame()

        if isinstance(target_timestamp, pd.Timestamp) and target_timestamp.tzinfo:
            target_timestamp = target_timestamp.tz_convert(None)
        target_timestamp = target_timestamp.normalize()

        window_days = max(int(window_days or 1), 1)
        start_timestamp = target_timestamp - timedelta(days=window_days - 1)

        working = raw_data.copy()
        normalized_dates = pd.to_datetime(
            working["metrics_date"], errors="coerce", utc=True
        ).dt.tz_convert(None)
        working.loc[:, "_normalized_metrics_day"] = normalized_dates.dt.normalize()

        mask = (working["_normalized_metrics_day"] >= start_timestamp) & (
            working["_normalized_metrics_day"] <= target_timestamp
        )
        filtered = working.loc[mask].copy()

        if filtered.empty:
            return pd.DataFrame()

        if partner and partner.strip() and "partner" in filtered.columns:
            partner_lower = partner.lower()
            filtered = filtered[
                filtered["partner"].astype(str).str.lower() == partner_lower
            ]

        version_column = self.version_col
        if (
            version_column not in filtered.columns
            or filtered[version_column].isna().all()
        ):
            fallback_column = self._resolve_version_column(
                filtered, version, version
            )
            if fallback_column:
                version_column = fallback_column
            else:
                self.logger.debug(
                    "Subprocess: Pre-release window filtering could not resolve version column for '%s'",
                    version,
                )
                return pd.DataFrame()

        filtered = filtered[filtered[version_column] == version]
        filtered = filtered.drop(columns=["_normalized_metrics_day"], errors="ignore")
        return filtered

    def _calculate_pre_release_affected_counts(
        self, data: pd.DataFrame, version: str
    ) -> Dict[str, Any]:
        """Average affected counts across the pre-release window for each marker."""

        if data.empty:
            self.logger.warning(
                "Subprocess: Empty pre-release window data for version '%s'",
                version,
            )
            return {}

        version_column = self.version_col
        if version_column not in data.columns or data[version_column].isna().all():
            fallback_column = self._resolve_version_column(data, version, version)
            if fallback_column:
                version_column = fallback_column
            else:
                self.logger.warning(
                    "Subprocess: No version column available for pre-release averaging of '%s'",
                    version,
                )
                return {}

        if self.code_col not in data.columns or self.count_col not in data.columns:
            self.logger.error(
                "Subprocess: Missing required columns for pre-release averaging. Available: %s",
                list(data.columns),
            )
            return {}

        version_data = data[data[version_column] == version]
        if version_data.empty:
            self.logger.warning(
                "Subprocess: No data matched version '%s' within pre-release window",
                version,
            )
            return {}

        metrics_available = "metrics_average" in version_data.columns

        results: Dict[str, Any] = {}
        grouped = version_data.groupby(self.code_col)

        for error_code, code_data in grouped:
            # PRE: Average COUNTS across days (all_issues pattern)
            # Percentage calculated later as avg_count / total_device_count * 100
            if "metrics_date" in code_data.columns:
                daily_counts = (
                    code_data.groupby("metrics_date")[self.count_col]
                    .sum()
                    .astype(float)
                )
                average_count = daily_counts.mean()
            else:
                average_count = code_data[self.count_col].astype(float).mean()

            average_count = 0.0 if pd.isna(average_count) else average_count

            results[str(error_code)] = {
                "count": int(round(average_count)),
                "percentage": None,  # Calculated later from count / total_device_count * 100
            }

        return results

    def _filter_historical_data(
        self, raw_data: pd.DataFrame, compare_date: datetime, partner: str
    ) -> pd.DataFrame:
        if raw_data.empty or "metrics_date" not in raw_data.columns:
            self.logger.warning(
                f"Subprocess: Empty data or missing metrics_date column in historical_data filtering"
            )
            return pd.DataFrame()

        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[
            (raw_data["metrics_date"] < compare_date)
            & (raw_data["metrics_date"] >= start_date)
        ]
        if partner and partner.strip():
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]

        # Enhanced logging: Compact daily breakdown summary
        if not filtered_data.empty:
            # Overall summary
            total_unique_days = filtered_data["metrics_date"].nunique()
            total_records = len(filtered_data)
            date_range = f"{filtered_data['metrics_date'].min()} to {filtered_data['metrics_date'].max()}"

            # Create compact daily breakdown for JSON summary
            daily_stats = (
                filtered_data.groupby("metrics_date")
                .agg(
                    {
                        self.code_col: "nunique",  # unique error codes per day
                        "metrics_date": "count",  # total records per day
                    }
                )
                .rename(
                    columns={
                        self.code_col: "error_codes",
                        "metrics_date": "total_records",
                    }
                )
            )

            # Convert to compact dictionary format
            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime("%Y-%m-%d")
                daily_breakdown[date_str] = {
                    "records": int(stats["total_records"]),
                    "error_codes": int(stats["error_codes"]),
                }

            # Store summary for later logging (at end of ATA processing)
            self._window_summary = {
                "unique_days": total_unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown,
            }

            self.logger.info(
                f"Subprocess {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}"
            )
        else:
            self.logger.warning(
                f"Subprocess: No historical data found for date range: {start_date} to {compare_date}, partner: {partner}"
            )
            self._window_summary = None

        return filtered_data

    def _calculate_affected_counts(
        self, data: pd.DataFrame, version: str
    ) -> Dict[str, Any]:
        """
        Calculate affected counts and percentages using metrics_average when available

        Following PA Events pattern to use pre-calculated metrics_average from daily_metrics
        for more accurate percentage values.

        Args:
            data: DataFrame with schema-aware columns
            version: Exact version string to match (must match daily_metrics imageName exactly)

        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float or None}
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(
                f"Subprocess: Empty data passed for version '{version}'"
            )
            return {}

        # Check if this is aggregated data from combined penetrations
        is_aggregated = (
            "_is_aggregated" in data.columns and data["_is_aggregated"].any()
        )

        if is_aggregated:
            self.logger.info(
                f"[COMBINED_PENETRATION] Processing aggregated data for version '{version}'"
            )
            # For aggregated data, counts are already summed across components
            # Just extract the counts directly without additional summing
            if self.code_col in data.columns and self.count_col in data.columns:
                # Group by code and take the first value (already aggregated per day)
                affected_metrics = {}
                unique_codes = data[self.code_col].unique()

                for code in unique_codes:
                    code_data = data[data[self.code_col] == code]

                    if "metrics_date" in code_data.columns:
                        # Group by date and take first (already aggregated)
                        daily_counts = code_data.groupby("metrics_date")[
                            self.count_col
                        ].first()
                        affected_count = daily_counts.sum()
                    else:
                        # If no date, just take the first value (already aggregated)
                        affected_count = (
                            code_data[self.count_col].iloc[0]
                            if len(code_data) > 0
                            else 0
                        )

                    # Get percentage from metrics_average if available
                    has_metrics_average = "metrics_average" in code_data.columns
                    if has_metrics_average and not code_data.empty:
                        percentage = (
                            code_data["metrics_average"].mean()
                            if len(code_data) > 1
                            else code_data["metrics_average"].iloc[0]
                        )
                    else:
                        percentage = None

                    affected_metrics[code] = {
                        "count": int(affected_count),
                        "percentage": percentage,
                    }

                self.logger.info(
                    f"[COMBINED_PENETRATION] Extracted {len(affected_metrics)} pre-aggregated codes"
                )
                return affected_metrics
            else:
                self.logger.error(
                    f"Aggregated data missing required columns. Available: {list(data.columns)}"
                )
                return {}

        # CRITICAL: Validate data source separation to prevent contamination
        # Determine if this is base or compare based on version name
        # This helps detect if wrong data is being processed
        if "_data_source" in data.columns:
            unique_sources = data["_data_source"].unique()
            if len(unique_sources) > 1:
                self.logger.error(
                    f"[SUBPROCESS_CONTAMINATION] Multiple data sources in _calculate_affected_counts for version '{version}': {list(unique_sources)}"
                )
                # This should never happen if separation is working correctly
            elif len(unique_sources) == 1:
                self.logger.debug(
                    f"[SUBPROCESS_IDENTIFIERS] Processing data for version '{version}' with source '{unique_sources[0]}'"
                )
        else:
            self.logger.debug(
                f"[SUBPROCESS_IDENTIFIERS] No _data_source column found while processing version '{version}'"
            )

        # Use schema-aware column names
        version_column = self.version_col
        if version_column not in data.columns or data[version_column].isna().all():
            fallback_column = self._resolve_version_column(data, version, version)
            if fallback_column:
                if version_column != fallback_column:
                    self.logger.info(
                        f"Subprocess: Using fallback version column '{fallback_column}' while processing version '{version}'"
                    )
                self.version_col = fallback_column
                version_column = fallback_column
            else:
                self.logger.error(
                    f"Subprocess: Missing '{self.version_col}' column. Available: {list(data.columns)}"
                )
                return {}

        if self.code_col not in data.columns:
            self.logger.error(
                f"Subprocess: Missing '{self.code_col}' column. Available: {list(data.columns)}"
            )
            return {}

        if self.count_col not in data.columns:
            self.logger.error(
                f"Subprocess: Missing '{self.count_col}' column. Available: {list(data.columns)}"
            )
            return {}

        # Check if metrics_average is available
        has_metrics_average = "metrics_average" in data.columns
        if has_metrics_average:
            self.logger.info(
                "Subprocess: Using metrics_average from daily_metrics for percentage values"
            )
        else:
            self.logger.info(
                "Subprocess: metrics_average not available, will calculate percentages from counts"
            )

        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data[version_column] == version]

        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data[self.version_col].unique()
            self.logger.warning(
                f"Subprocess: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total"
            )
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(
                    f"Subprocess: Available versions: {list(unique_versions)}"
                )
            else:
                self.logger.warning(
                    f"Subprocess: Available versions (first 5): {list(unique_versions)[:5]}"
                )
            return {}

        # Extract affected counts and percentages
        affected_metrics = {}
        unique_codes = version_data[self.code_col].unique()

        for code in unique_codes:
            # Replicate exact legacy logic with schema-aware columns
            code_data = version_data[version_data[self.code_col] == code]
            # Group by date first to handle potential duplicates from grouped bulk fetch
            if not code_data.empty and "metrics_date" in code_data.columns:
                # CRITICAL FIX: Use max() instead of first() to get the correct aggregated value
                # This ensures we get the actual count (557149) instead of partial count (1)
                daily_counts = code_data.groupby("metrics_date")[self.count_col].max()
                affected_count = daily_counts.sum()

                # Debug logging for APPSSERVICED_MEMORY issue
                if "APPSSERVICED_MEMORY" in str(code) and "25" in str(code):
                    self.logger.warning(
                        f"[APPSSERVICED_MEMORY DEBUG] Code: {code}, Version: {version}"
                    )
                    self.logger.warning(
                        f"[APPSSERVICED_MEMORY DEBUG] Raw code_data shape: {code_data.shape}"
                    )
                    self.logger.warning(
                        f"[APPSSERVICED_MEMORY DEBUG] Daily counts: {daily_counts.to_dict() if len(daily_counts) < 5 else f'{len(daily_counts)} days'}"
                    )
                    self.logger.warning(
                        f"[APPSSERVICED_MEMORY DEBUG] Final affected_count: {affected_count}"
                    )
                    # Log duplicate detection
                    duplicates = code_data.groupby("metrics_date")[
                        self.count_col
                    ].count()
                    if (duplicates > 1).any():
                        self.logger.warning(
                            f"[APPSSERVICED_MEMORY DEBUG] DUPLICATES DETECTED: {duplicates[duplicates > 1].to_dict()}"
                        )
            else:
                affected_count = code_data[
                    self.count_col
                ].sum()  # Legacy: version_data['count'].sum()

            # Get percentage from metrics_average if available
            if has_metrics_average and not code_data.empty:
                # Use metrics_average directly as percentage (already in 0-100 scale)
                percentage = (
                    code_data["metrics_average"].mean()
                    if len(code_data) > 1
                    else code_data["metrics_average"].iloc[0]
                )
                self.logger.debug(
                    f"Subprocess: Code '{code}' using metrics_average percentage: {percentage:.4f}%"
                )
            else:
                # Will be calculated later when we have total device count
                percentage = None

            affected_metrics[code] = {
                "count": int(affected_count),
                "percentage": percentage,
            }

            # Additional debug logging for problematic markers
            if affected_count > 100000 or "APPSSERVICED_MEMORY" in str(code):
                self.logger.debug(
                    f"[SUBPROCESS MAPPING] Code: {code}, Count: {affected_count}, Percentage: {percentage}"
                )

        # Log final results (essential for debugging)
        return affected_metrics

    def _calculate_rolling_statistics(
        self, data: pd.DataFrame
    ) -> Dict[str, Dict[str, float]]:
        """Legacy rolling statistics calculation (delegates to _calculate_legacy_rolling_statistics)"""
        # For backward compatibility, delegate to legacy implementation
        return self._calculate_legacy_rolling_statistics(data, None)

    def _calculate_legacy_rolling_statistics(
        self, data: pd.DataFrame, version: str, total_device_count: int = None
    ) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics to match SQL logic:
        - For each error code, for each day, calculate daily affected percentage for the version.
        - Then, compute mean and stddev of these daily percentages (one per day, not per event).
        Args:
            data: Historical data DataFrame (last 15 days before compare_date)
            version: Version to calculate statistics for (None for all versions)
            total_device_count: Total device count for percentage calculation (required for accuracy)
        Returns:
            Dict mapping error_code -> {moving_average, standard_deviation, data_points}
        """
        if (
            data.empty
            or self.code_col not in data.columns
            or self.count_col not in data.columns
            or "metrics_date" not in data.columns
        ):
            self.logger.warning(
                f"Subprocess: Empty data or missing required columns for statistical calculation"
            )
            return {}

        # Validate total_device_count for percentage-based statistics
        if total_device_count is None or total_device_count <= 0:
            self.logger.warning(
                f"Subprocess: total_device_count not provided or invalid ({total_device_count}). "
                f"Statistics will use fallback method which may produce large values."
            )

        # Log the version column being used for filtering
        self.logger.debug(
            f"Subprocess: Using version column '{self.version_col}' for statistical filtering"
        )

        # Filter for specific version if provided
        if version and self.version_col in data.columns:
            # Log the unique versions in the data for debugging
            unique_versions = data[self.version_col].unique()
            self.logger.debug(
                f"Subprocess: Unique versions in historical data: {list(unique_versions)[:5]}... (showing first 5)"
            )
            self.logger.debug(f"Subprocess: Looking for version: '{version}'")

            version_data = data[data[self.version_col] == version]
            if version_data.empty:
                self.logger.warning(
                    f"Subprocess: No historical data found for version '{version}' using column '{self.version_col}'"
                )
                self.logger.warning(
                    f"Subprocess: Available versions: {list(unique_versions)[:10]}"
                )
                return {}
            else:
                self.logger.info(
                    f"Subprocess: Found {len(version_data)} rows of historical data for version '{version}'"
                )
        else:
            version_data = data
            self.logger.info(
                f"Subprocess: Using all {len(version_data)} rows of historical data (no version filter)"
            )

        # Group by error code and day, then calculate daily affected percentage
        legacy_stats = {}
        for error_code in version_data[self.code_col].unique():
            code_data = version_data[version_data[self.code_col] == error_code]
            if code_data.empty:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                }
                continue

            # Group by day: sum marker_count and total_count for each day
            if "total_count" in code_data.columns:
                # If total_count is present, use it (per-day device counts)
                daily = code_data.groupby("metrics_date").agg(
                    {self.count_col: "sum", "total_count": "sum"}
                )
                # Calculate daily percentage for each day
                daily["daily_percentage"] = (
                    daily[self.count_col] / daily["total_count"]
                ) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily["total_count"] > 0]
                daily_percentages = daily["daily_percentage"].values
            elif total_device_count and total_device_count > 0:
                # Use total_device_count for percentage calculation (matches all_issues pattern)
                daily = code_data.groupby("metrics_date").agg({self.count_col: "sum"})
                daily_percentages = (daily[self.count_col] / total_device_count) * 100
                daily_percentages = daily_percentages.values
            else:
                # Last resort fallback with warning - should rarely happen
                self.logger.warning(
                    f"Subprocess: No total_count column and no total_device_count provided for '{error_code}'. "
                    f"Using raw counts - this may produce inflated statistics."
                )
                daily = code_data.groupby("metrics_date").agg({self.count_col: "sum"})
                daily_percentages = daily[self.count_col].values

            if len(daily_percentages) > 0:
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))

                # Debug logging to understand std_dev = 0 (following pa_events pattern)
                # Track specific subprocess codes that commonly appear
                subprocess_debug_codes = [
                    "wpe_process_cpu",
                    "wpe_process_mem",
                    "wpe_web_process_cpu",
                    "receiver_cpu",
                    "receiver_mem",
                    "mem_appsserviced",
                    "mem_ripple",
                    "netflix_memory",
                    "netflix_cpu",
                    "cobalt_memory",
                    "cobalt_cpu",
                ]

                # Check if this is a code we want to debug or if it has interesting values
                should_debug = (
                    error_code in subprocess_debug_codes
                    or standard_deviation == 0.0
                    or error_code.startswith("mem_")
                    or error_code.endswith("_cpu")
                    or error_code.endswith("_mem")
                )

                if should_debug:
                    self.logger.info(
                        f"Subprocess STATS_DEBUG {error_code}: data_points={len(daily_percentages)}, "
                        f"moving_avg={moving_average:.4f}, std_dev={standard_deviation:.4f}, "
                        f"daily_values={[f'{v:.4f}' for v in daily_percentages[:10]]}, "
                        f"unique_values={len(set(daily_percentages))}, "
                        f"min={min(daily_percentages):.4f}, max={max(daily_percentages):.4f}"
                    )

                legacy_stats[error_code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(daily_percentages),
                }
            else:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                }
                self.logger.debug(
                    f"Subprocess: Code '{error_code}' - No daily percentages, defaulting to 0.0"
                )

        self.logger.info(
            f"Subprocess: Statistical calculation complete for {len(legacy_stats)} error codes"
        )
        return legacy_stats

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Subprocess: Error in percentage calculation: {e}")
            return 0.0

    def calculate_aggregated_metrics(self, raw_details: list) -> dict:
        """Calculate aggregated statistics across all markers"""
        import numpy as np

        if not raw_details:
            return {}
        base_metrics = [d["base_metrics"] for d in raw_details if "base_metrics" in d]
        compare_metrics = [
            d["compare_metrics"] for d in raw_details if "compare_metrics" in d
        ]
        differences = [d["difference"] for d in raw_details if "difference" in d]
        return {
            "base_metrics_mean": float(np.mean(base_metrics)) if base_metrics else 0.0,
            "compare_metrics_mean": float(np.mean(compare_metrics))
            if compare_metrics
            else 0.0,
            "difference_mean": float(np.mean(differences)) if differences else 0.0,
            "base_metrics_std": float(np.std(base_metrics)) if base_metrics else 0.0,
            "compare_metrics_std": float(np.std(compare_metrics))
            if compare_metrics
            else 0.0,
            "difference_std": float(np.std(differences)) if differences else 0.0,
        }

    def _log_window_summary(self):
        """
        Log compact JSON summary of window analysis.
        The full summary is logged at DEBUG level, while a notice for no data
        is logged at INFO level.
        """
        if hasattr(self, "_window_summary") and self._window_summary:
            # The concise summary is already logged at INFO level in _filter_historical_data.
            # This detailed JSON summary should only be logged in DEBUG mode.
            import json

            summary_json = json.dumps(self._window_summary, separators=(",", ":"))
            self.logger.debug(
                f"Subprocess {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}"
            )
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(
                f"Subprocess {self.window_days}DAY_WINDOW_SUMMARY: No window data available"
            )

    def _add_data_source_identifiers(self, data_list, source_type: str):
        """
        Add unique identifiers to track data source and prevent contamination.

        This follows the web_config pattern to ensure complete data separation
        between base and compare versions.

        Args:
            data_list: List of documents or DataFrame to add identifiers to
            source_type: 'base' or 'compare' to identify the data source

        Returns:
            Modified data with identifiers added
        """
        import uuid

        if data_list is None:
            return data_list

        # Handle DataFrame input
        if isinstance(data_list, pd.DataFrame):
            data_list = data_list.copy()
            data_list["_data_source"] = source_type
            data_list["_doc_id"] = [
                f"{source_type}_{uuid.uuid4().hex[:8]}" for _ in range(len(data_list))
            ]
            self.logger.debug(
                f"[SUBPROCESS_IDENTIFIERS] Added identifiers to DataFrame: {len(data_list)} rows marked as '{source_type}'"
            )
            return data_list

        # Handle list of dictionaries
        if isinstance(data_list, list):
            for doc in data_list:
                if isinstance(doc, dict):
                    doc["_data_source"] = source_type
                    doc["_doc_id"] = f"{source_type}_{uuid.uuid4().hex[:8]}"
            self.logger.debug(
                f"[SUBPROCESS_IDENTIFIERS] Added identifiers to {len(data_list)} {source_type} documents"
            )
            return data_list

        return data_list

    def _validate_single_source(
        self, df: pd.DataFrame, expected_source: str
    ) -> pd.DataFrame:
        """
        Validate that DataFrame contains data from only one source (base or compare).

        This prevents cross-contamination between base and compare data that could
        lead to incorrect device counts.

        Args:
            df: DataFrame to validate
            expected_source: Expected source ('base' or 'compare')

        Returns:
            Validated DataFrame, filtered if contamination detected
        """
        if df is None or df.empty:
            return df

        if "_data_source" in df.columns:
            sources = df["_data_source"].unique()

            if len(sources) > 1:
                # DATA CONTAMINATION DETECTED - this should never happen
                self.logger.error(
                    f"[SUBPROCESS_CONTAMINATION] DATA CONTAMINATION DETECTED: Multiple sources {list(sources)} in single DataFrame"
                )
                self.logger.error(
                    f"[SUBPROCESS_CONTAMINATION] Expected only '{expected_source}' data"
                )

                # Log sample of contaminated data for debugging
                for source in sources:
                    count = len(df[df["_data_source"] == source])
                    self.logger.error(
                        f"[SUBPROCESS_CONTAMINATION]   - {source}: {count} rows"
                    )

                # Filter to correct source to prevent incorrect results
                filtered_df = df[df["_data_source"] == expected_source].copy()
                self.logger.warning(
                    f"[SUBPROCESS_CONTAMINATION] Filtered to {len(filtered_df)} rows of '{expected_source}' data"
                )
                return filtered_df

            elif len(sources) == 1 and sources[0] != expected_source:
                # Wrong source detected
                actual_source = sources[0]
                self.logger.error(
                    f"[SUBPROCESS_CONTAMINATION] WRONG SOURCE: Expected '{expected_source}', got '{actual_source}'"
                )
                self.logger.error(
                    f"[SUBPROCESS_CONTAMINATION] This indicates data routing error in the pipeline"
                )
                # Return empty DataFrame to prevent using wrong data
                return pd.DataFrame()

            else:
                # Correct source, validation passed
                self.logger.debug(
                    f"[SUBPROCESS_IDENTIFIERS] Validation passed: {len(df)} rows correctly marked as '{expected_source}'"
                )

        else:
            # No source column - this is concerning but we'll log and continue
            self.logger.warning(
                f"[SUBPROCESS_IDENTIFIERS] No '_data_source' column found - cannot validate data separation"
            )

        return df
