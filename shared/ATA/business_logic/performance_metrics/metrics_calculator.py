"""
Handles all metric calculations for Performance Metrics analysis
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

from src.utils.logger import logger as powertools_logger, log_operation
from ...orchestration.penetration_utils import (
    normalize_with_sub_type,
    normalize_penetration_values,
    filter_by_penetration,
)


def _coerce_filter_list(value: Optional[Any]) -> List[str]:
    if not value:
        return []
    if isinstance(value, (list, tuple, set)):
        sequence = [str(item).strip() for item in value if item is not None and str(item).strip()]
    else:
        candidate = str(value).strip()
        sequence = [candidate] if candidate else []
    seen = set()
    ordered: List[str] = []
    for item in sequence:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


def _resolve_penetration_tokens(raw_value: Optional[Any], sub_type: Optional[str]) -> List[str]:
    if not raw_value:
        return []
    tokens = normalize_with_sub_type(raw_value, sub_type) if sub_type else normalize_penetration_values(raw_value)
    return _coerce_filter_list(tokens)


def _extract_penetration_filters(
    pipeline_parameters: Optional[Dict[str, Any]],
    vtc_entry: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if isinstance(pipeline_parameters, dict):
        payload_candidate = (
            pipeline_parameters.get("penetration_filters_payload")
            or pipeline_parameters.get("penetration_filters")
        )
        if isinstance(payload_candidate, dict):
            payload = dict(payload_candidate)

    context = {}
    if isinstance(payload.get("context"), dict):
        context = dict(payload["context"])
    elif isinstance(pipeline_parameters, dict):
        context = dict(pipeline_parameters.get("penetration_context") or {})

    base_filters = _coerce_filter_list(payload.get("base") or payload.get("base_filters"))
    compare_filters = _coerce_filter_list(
        payload.get("compare") or payload.get("compare_filters") or base_filters
    )

    sub_type_name = (
        payload.get("sub_type_name")
        or context.get("sub_type_name")
        or (vtc_entry or {}).get("sub_type_name")
    )
    sub_type_active = (
        bool(payload.get("sub_type_active"))
        or bool(context.get("sub_type_active"))
        or bool(sub_type_name)
    )

    if not base_filters and isinstance(vtc_entry, dict):
        base_filters = _coerce_filter_list(vtc_entry.get("_resolved_base_penetrations"))
    if not compare_filters and isinstance(vtc_entry, dict):
        compare_filters = _coerce_filter_list(vtc_entry.get("_resolved_compare_penetrations"))

    if not base_filters and isinstance(vtc_entry, dict):
        base_filters = _resolve_penetration_tokens(vtc_entry.get("base_penetration"), sub_type_name)
    if not compare_filters and isinstance(vtc_entry, dict):
        compare_filters = _resolve_penetration_tokens(vtc_entry.get("current_penetration"), sub_type_name)

    payload.setdefault("base", list(base_filters))
    payload.setdefault("compare", list(compare_filters or base_filters))
    if sub_type_name and "sub_type_name" not in payload:
        payload["sub_type_name"] = sub_type_name
    payload["sub_type_active"] = sub_type_active

    tag_name = payload.get("tag_name") or context.get("tag_name") or (vtc_entry or {}).get("tag_name")
    tag_active = (
        bool(payload.get("tag_active"))
        or bool(context.get("tag_active"))
        or bool(tag_name)
    )

    return {
        "base_filters": base_filters,
        "compare_filters": compare_filters or base_filters,
        "sub_type_name": sub_type_name,
        "sub_type_active": sub_type_active,
        "tag_name": tag_name,
        "tag_active": tag_active,
        "base_component_filters": payload.get("base_component_filters", []),
        "compare_component_filters": payload.get("compare_component_filters", []),
        "context": context,
        "payload": payload,
    }

class PerformanceMetricsCalculator:
    """Handles all metric calculations for Performance Metrics analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize PerformanceMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @profile_operation("metrics_calculation", metadata={"component": "performance_metrics_calculator"})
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

        # DEBUG: Log what dates were received
        self.logger.info(f"🔍 METRICS_CALC RECEIVED DATES: base_version_date={base_version_date}, compare_version_date={compare_version_date}, compare_date={compare_date}")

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
        
        # Normalize raw inputs
        if buffered_data is not None and raw_data is None:
            raw_data = buffered_data
        if raw_data is None:
            raw_data = pd.DataFrame()
        elif not isinstance(raw_data, pd.DataFrame):
            raw_data = pd.DataFrame(raw_data)

        pipeline_parameters = pipeline_parameters or {}
        release_type = (vtc_entry or {}).get(
            'release_type',
            pipeline_parameters.get('release_type', 'post')
        )
        temporal_config = pipeline_parameters.get('comparison_temporal_config') or {}

        # Read window configuration with sensible defaults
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

        # Normalize key dates
        compare_date_ts = pd.to_datetime(compare_date) if compare_date is not None else None
        base_version_ts = pd.to_datetime(base_version_date) if base_version_date is not None else None
        compare_version_ts = pd.to_datetime(compare_version_date) if compare_version_date is not None else None

        if base_version_ts is None:
            base_version_ts = compare_date_ts
        if compare_version_ts is None:
            compare_version_ts = compare_date_ts
        if compare_date_ts is None:
            compare_date_ts = compare_version_ts or base_version_ts

        # DEBUG: Log final resolved dates
        self.logger.info(f"🔍 METRICS_CALC FINAL DATES: base_version_ts={base_version_ts}, compare_version_ts={compare_version_ts}, compare_date_ts={compare_date_ts}")

        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning("No data available for performance metrics analysis window", extra={})
            return {}

        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning("No 'metrics_date' column found in data", extra={})
            return {}

        # Ensure version column is available for filtering
        if 'all_fields' not in raw_data.columns:
            if 'attributes.imageName' in raw_data.columns:
                raw_data = raw_data.copy()
                raw_data.loc[:, 'all_fields'] = raw_data['attributes.imageName']
            elif 'imageName' in raw_data.columns:
                raw_data = raw_data.copy()
                raw_data.loc[:, 'all_fields'] = raw_data['imageName']
            elif 'attributes' in raw_data.columns:
                # Some datasets embed attributes as dicts per row
                extracted = raw_data['attributes'].apply(lambda attrs: attrs.get('imageName') if isinstance(attrs, dict) else None)
                if extracted.notna().any():
                    raw_data = raw_data.copy()
                    raw_data.loc[:, 'all_fields'] = extracted

            
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"Performance Metrics Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"Performance Metrics legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("Performance Metrics: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Performance Metrics: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # Tag partner column for case-insensitive comparisons
        partner_normalized = partner.lower() if partner and isinstance(partner, str) else None
        if partner_normalized and 'partner' in raw_data.columns:
            raw_data.loc[:, 'partner'] = raw_data['partner'].astype(str).str.lower()

        base_penetration = vtc_entry.get('base_penetration') if vtc_entry else None
        compare_penetration = vtc_entry.get('current_penetration') if vtc_entry else None

        penetration_filters = _extract_penetration_filters(pipeline_parameters, vtc_entry)
        base_filters = penetration_filters.get('base_filters', [])
        compare_filters = penetration_filters.get('compare_filters') or base_filters
        penetration_filters_payload = penetration_filters.get('payload', {})

        self.logger.debug(
            "Performance Metrics penetration context resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "sub_type": penetration_filters.get('sub_type_name'),
                "sub_type_active": penetration_filters.get('sub_type_active'),
            },
        )

        # Prepare filtered datasets using strategy-aligned windows
        base_day_data = self._filter_day_data(
            raw_data,
            base_version_ts,
            source_version=base_version,
            partner=partner_normalized,
            penetration_filters=base_filters,
            fallback_penetration=base_penetration,
            sub_type=penetration_filters.get('sub_type_name')
        )

        compare_day_data = self._filter_day_data(
            raw_data,
            compare_version_ts,
            source_version=compare_version,
            partner=partner_normalized,
            penetration_filters=compare_filters,
            fallback_penetration=compare_penetration,
            sub_type=penetration_filters.get('sub_type_name')
        )

        historical_data = self._filter_historical_data(
            raw_data,
            base_version_ts,
            source_version=base_version,
            partner=partner_normalized,
            window_days=statistical_window_days,
            penetration_filters=base_filters,
            fallback_penetration=base_penetration,
            sub_type=penetration_filters.get('sub_type_name')
        )
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"Performance Metrics: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return {}
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data,
            base_day_data,
            base_version,
            vtc_entry,
            base_version_ts,
            self.affected_window_days,
            penetration_filters=base_filters,
            fallback_penetration=base_penetration,
            sub_type=penetration_filters.get('sub_type_name')
        )
        compare_affected_counts_current = self._calculate_affected_counts(
            compare_day_data,
            compare_version,
            penetration_filters=compare_filters,
            fallback_penetration=compare_penetration,
            sub_type=penetration_filters.get('sub_type_name')
        )
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Process all unique error codes from both current day and historical data
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))
        
        raw_details = []
        
        for error_code in all_error_codes:
            # Current day metrics (counts, percentages, and percentiles)
            base_metrics = base_affected_counts_current.get(error_code, {})
            compare_metrics = compare_affected_counts_current.get(error_code, {})
            
            # Extract counts (backward compatibility)
            if isinstance(base_metrics, dict):
                base_affected_count = base_metrics.get('count', 0)
                base_percentage_value = base_metrics.get('percentage')
                base_percentiles = base_metrics.get('percentiles', {})
            else:
                base_affected_count = base_metrics
                base_percentage_value = None
                base_percentiles = {}
                
            if isinstance(compare_metrics, dict):
                compare_affected_count = compare_metrics.get('count', 0)
                compare_percentage_value = compare_metrics.get('percentage')
                compare_percentiles = compare_metrics.get('percentiles', {})
            else:
                compare_affected_count = compare_metrics
                compare_percentage_value = None
                compare_percentiles = {}
            
            # Legacy 15-day statistics for base version
            base_stats = base_historical_stats.get(error_code, {})
            # Check if these are already percentages or raw counts
            base_moving_average = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)
            is_percentage_stats = base_stats.get("is_percentage", False)
            
            # Percentages must come from metrics_average
            if base_percentage_value is None or compare_percentage_value is None:
                self.logger.warning(
                    "Performance Metrics: Skipping marker '%s' due to missing metrics_average values",
                    error_code,
                )
                continue

            base_current_percentage = float(base_percentage_value)
            compare_percentage = float(compare_percentage_value)
            
            # Handle moving average and standard deviation
            if is_percentage_stats:
                # Already in percentage form from _calculate_legacy_rolling_statistics
                base_moving_average_percentage = base_moving_average
                base_standard_deviation_percentage = base_standard_deviation
                # For compatibility, also store raw count equivalents
                base_moving_average_count = (base_moving_average * base_total_device_count) / 100
                base_standard_deviation_count = (base_standard_deviation * base_total_device_count) / 100
            else:
                # Raw counts, need to convert to percentages
                base_moving_average_count = base_moving_average
                base_standard_deviation_count = base_standard_deviation
                base_moving_average_percentage = (base_moving_average_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
                base_standard_deviation_percentage = (base_standard_deviation_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
            
            # Calculate R.Freq.Diff using relative percentage change
            # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0
            
            # Build legacy metrics object with proper percentages for decision engine
            detail = {
                "marker": error_code,
                "base_affected_count": base_affected_count,
                "compare_affected_count": compare_affected_count,
                "base_metrics": base_current_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,  # R.Freq.Diff as difference
                "moving_average": base_moving_average_count if not is_percentage_stats else base_moving_average,  # Raw count or percentage
                "std_dev": base_standard_deviation_count if not is_percentage_stats else base_standard_deviation,  # Raw or percentage
                "base_moving_average": base_moving_average_percentage,  # Percentage for decision
                "base_standard_deviation": base_standard_deviation_percentage,  # Percentage for decision
                "base_total_device_count": base_total_device_count,  # Added for decision engine
                "compare_total_devices": compare_total_device_count,
                "calculation_mode": "legacy",
            }

            percentile_mapping = {
                'metrics_25_percentile': '25',
                'metrics_50_percentile': '50',
                'metrics_75_percentile': '75',
                'metrics_90_percentile': '90',
                'metrics_95_percentile': '95',
                'metrics_99_percentile': '99',
            }

            for source_field, suffix in percentile_mapping.items():
                base_value = base_percentiles.get(source_field)
                if base_value is not None:
                    detail[f"base_{suffix}_percentile"] = round(float(base_value), 4)

                compare_value = compare_percentiles.get(source_field)
                if compare_value is not None:
                    detail[f"compare_{suffix}_percentile"] = round(float(compare_value), 4)

            raw_details.append(detail)
        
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
            'calculation_mode': 'legacy',
            'vtc_entry': vtc_entry,  # CRITICAL: Pass VTC entry for decision mode selection
            'penetration_filters_payload': penetration_filters_payload,
            'penetration_context': {
                'base_filters': base_filters,
                'compare_filters': compare_filters,
                'sub_type_name': penetration_filters.get('sub_type_name'),
                'sub_type_active': penetration_filters.get('sub_type_active'),
                'context': penetration_filters.get('context', {}),
            },
            'analysis_settings': {
                'statistical_window_days': statistical_window_days,
                'affected_window_days': self.affected_window_days,
                'temporal_config': temporal_config
            }
        }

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
        affected_window_days: int = None,
        statistical_window_days: int = None,
        release_type: str = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        Calculate metrics using SEPARATED base and compare data (all_issues pattern).
        
        This method receives pre-separated, pre-filtered DataFrames from the coordinator.
        NO version filtering is done here - data is already separated.
        NO date filtering is done here - data is already filtered by window.
        
        Args:
            base_raw_data: Base version data ONLY (for affected counts)
            compare_raw_data: Compare version data ONLY (for affected counts)
            base_statistical_data: Base version data for statistical calculations
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date
            compare_version_date: Compare version specific date
            compare_date: Target comparison date
            partner: Partner filter
            vtc_entry: VTC entry containing metadata
            pipeline_parameters: Configuration parameters
            affected_window_days: Time window for affected counts
            statistical_window_days: Time window for statistical calculations
            release_type: 'pre' or 'post' release type
            
        Returns:
            Dict with separated metrics for each error code
        """
        self.logger.info("Calculating performance metrics with SEPARATED base and compare data", extra={})
        
        # Initialize DataFrames if None
        if base_raw_data is None:
            base_raw_data = pd.DataFrame()
        if compare_raw_data is None:
            compare_raw_data = pd.DataFrame()
        if base_statistical_data is None:
            base_statistical_data = pd.DataFrame()
        
        pipeline_parameters = pipeline_parameters or {}
        release_type = release_type or (vtc_entry or {}).get("release_type", "post")
        
        # Get device counts from VTC entry
        if vtc_entry:
            base_total_device_count = vtc_entry.get("base_total_device_count", 0)
            compare_total_device_count = vtc_entry.get("compare_total_device_count", 0)
        else:
            self.logger.error("Performance Metrics: No vtc_entry provided for device counts", extra={})
            return {}
        
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Performance Metrics: Zero device counts - base={base_total_device_count}, compare={compare_total_device_count}"
            )
            return {}
        
        # Calculate affected counts for base (NO version filtering - data already separated)
        base_affected_counts = self._calculate_affected_counts_separated(
            base_raw_data, release_type, affected_window_days
        )
        
        # Calculate affected counts for compare (NO version filtering - data already separated)
        compare_affected_counts = self._calculate_affected_counts_separated(
            compare_raw_data, "post", 1  # Compare always uses single day
        )
        
        # Calculate historical stats from base statistical data
        base_historical_stats = self._calculate_historical_stats_separated(base_statistical_data)
        
        # Process all unique error codes
        all_error_codes = set(base_affected_counts.keys()).union(
            set(compare_affected_counts.keys())
        ).union(set(base_historical_stats.keys()))
        
        raw_details = []
        
        for error_code in all_error_codes:
            base_metrics = base_affected_counts.get(error_code, {})
            compare_metrics = compare_affected_counts.get(error_code, {})
            
            base_affected_count = base_metrics.get("count", 0) if isinstance(base_metrics, dict) else base_metrics
            compare_affected_count = compare_metrics.get("count", 0) if isinstance(compare_metrics, dict) else compare_metrics
            base_percentage_value = base_metrics.get("percentage") if isinstance(base_metrics, dict) else None
            compare_percentage_value = compare_metrics.get("percentage") if isinstance(compare_metrics, dict) else None
            
            base_percentiles = base_metrics.get("percentiles", {}) if isinstance(base_metrics, dict) else {}
            compare_percentiles = compare_metrics.get("percentiles", {}) if isinstance(compare_metrics, dict) else {}
            
            # Historical stats
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)
            is_percentage_stats = base_stats.get("is_percentage", False)
            
            if base_percentage_value is None or compare_percentage_value is None:
                self.logger.warning(
                    "Performance Metrics: Skipping marker '%s' in separated mode due to missing metrics_average",
                    error_code,
                )
                continue

            compare_percentage = float(compare_percentage_value)
            base_current_percentage = float(base_percentage_value)
            
            # Handle moving average and std dev
            if is_percentage_stats:
                base_moving_average_percentage = base_moving_average
                base_standard_deviation_percentage = base_standard_deviation
            else:
                base_moving_average_percentage = (base_moving_average / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
                base_standard_deviation_percentage = (base_standard_deviation / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
            
            # Calculate R.Freq.Diff
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0
            
            detail = {
                "marker": error_code,
                "base_affected_count": int(base_affected_count),
                "compare_affected_count": int(compare_affected_count),
                "base_metrics": base_current_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,
                "moving_average": base_moving_average,
                "std_dev": base_standard_deviation,
                "base_moving_average": base_moving_average_percentage,
                "base_standard_deviation": base_standard_deviation_percentage,
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "calculation_mode": "separated",
            }
            
            # Add percentiles
            percentile_mapping = {
                'metrics_25_percentile': '25',
                'metrics_50_percentile': '50',
                'metrics_75_percentile': '75',
                'metrics_90_percentile': '90',
                'metrics_95_percentile': '95',
                'metrics_99_percentile': '99',
            }
            for source_field, suffix in percentile_mapping.items():
                base_value = base_percentiles.get(source_field)
                if base_value is not None:
                    detail[f"base_{suffix}_percentile"] = round(float(base_value), 4)
                compare_value = compare_percentiles.get(source_field)
                if compare_value is not None:
                    detail[f"compare_{suffix}_percentile"] = round(float(compare_value), 4)
            
            raw_details.append(detail)
        
        self.logger.info(
            f"Performance Metrics calculated {len(raw_details)} markers with separated data"
        )
        
        return {
            "raw_details": raw_details,
            "base_total_device_count": base_total_device_count,
            "compare_total_device_count": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "calculation_mode": "separated",
            "vtc_entry": vtc_entry,
            "analysis_settings": {
                "statistical_window_days": statistical_window_days,
                "affected_window_days": affected_window_days,
            },
        }

    def _calculate_affected_counts_separated(
        self,
        data: pd.DataFrame,
        release_type: str,
        window_days: int,
    ) -> Dict[str, Any]:
        """
        Calculate affected counts from pre-separated data.
        NO version filtering - data is already filtered by coordinator.
        """
        if data.empty or "code" not in data.columns or "count" not in data.columns:
            return {}

        if "metrics_average" not in data.columns:
            self.logger.error("Performance Metrics: metrics_average column missing in separated data", extra={})
            return {}

        affected_metrics: Dict[str, Dict[str, Any]] = {}

        for code in data["code"].unique():
            code_data = data[data["code"] == code]
            if code_data.empty:
                continue

            percentiles = self._extract_percentiles(code_data)

            if "metrics_date" in code_data.columns:
                daily_counts = code_data.groupby("metrics_date")["count"].first()
                daily_percentages = (
                    code_data.groupby("metrics_date")["metrics_average"].mean().dropna()
                )
            else:
                daily_counts = None
                daily_percentages = code_data["metrics_average"].dropna()

            if daily_percentages.empty:
                self.logger.warning(
                    "Performance Metrics: Skipping separated marker '%s' due to missing metrics_average",
                    code,
                )
                continue

            if release_type == "pre":
                total_count = int(daily_counts.sum()) if daily_counts is not None else int(code_data["count"].sum())
                observed_days = (
                    len(daily_counts)
                    if (daily_counts is not None and len(daily_counts) > 0)
                    else max(len(daily_percentages), 1)
                )
                observed_days = max(observed_days, 1)
                avg_count = total_count / observed_days
                avg_percentage = float(daily_percentages.mean())
                affected_metrics[code] = {
                    "count": int(round(avg_count)),
                    "percentage": avg_percentage,
                    "percentiles": percentiles,
                }
            else:
                affected_count = int(daily_counts.sum()) if daily_counts is not None else int(code_data["count"].sum())
                avg_percentage = float(daily_percentages.mean())
                affected_metrics[code] = {
                    "count": affected_count,
                    "percentage": avg_percentage,
                    "percentiles": percentiles,
                }

        return affected_metrics

    def _calculate_historical_stats_separated(
        self,
        data: pd.DataFrame,
    ) -> Dict[str, Dict[str, float]]:
        """
        Calculate historical stats from pre-filtered statistical data.
        NO version filtering - data is already filtered by coordinator.
        Percentages are derived exclusively from metrics_average.
        """
        if data.empty or "code" not in data.columns or "metrics_date" not in data.columns:
            return {}

        if "metrics_average" not in data.columns:
            self.logger.error("Performance Metrics: metrics_average column missing for separated historical stats", extra={})
            return {}

        legacy_stats: Dict[str, Dict[str, float]] = {}

        for error_code in data["code"].unique():
            code_data = data[data["code"] == error_code]
            if code_data.empty:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                    "is_percentage": True,
                }
                continue

            daily_percentages = (
                code_data.groupby("metrics_date")["metrics_average"].mean().dropna()
            )

            if daily_percentages.empty:
                self.logger.warning(
                    "Performance Metrics: Skipping historical separated stats for marker '%s' due to missing metrics_average",
                    error_code,
                )
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                    "is_percentage": True,
                }
                continue

            legacy_stats[error_code] = {
                "moving_average": float(np.mean(daily_percentages.values)),
                "standard_deviation": float(np.std(daily_percentages.values)),
                "data_points": len(daily_percentages),
                "is_percentage": True,
            }

        return legacy_stats

    def _extract_percentiles(self, code_data: pd.DataFrame) -> Dict[str, Optional[float]]:
        """Extract percentile values from code data."""
        percentile_fields = [
            "metrics_25_percentile",
            "metrics_50_percentile",
            "metrics_75_percentile",
            "metrics_90_percentile",
            "metrics_95_percentile",
            "metrics_99_percentile",
        ]
        percentiles = {}
        for field in percentile_fields:
            if field in code_data.columns:
                values = code_data[field].dropna()
                if not values.empty:
                    percentiles[field] = float(values.mean())
        return percentiles

    def _apply_xconf_filter(
        self,
        data: pd.DataFrame,
        penetration_filters: Optional[List[str]],
        source_version: Optional[str] = None,
        target_date: Optional[pd.Timestamp] = None,
        context: str = "",
        fallback_penetration: Optional[Any] = None,
        sub_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """Apply subtype-aware penetration filtering without widening the cohort."""
        if data.empty:
            return data

        filters = _coerce_filter_list(penetration_filters)
        if not filters:
            filters = _resolve_penetration_tokens(fallback_penetration, sub_type)

        if not filters:
            return data

        column = None
        if 'xconf_group' in data.columns:
            column = 'xconf_group'
        elif 'xconf_group_normalized' in data.columns:
            column = 'xconf_group_normalized'

        if not column:
            return data

        filtered = filter_by_penetration(data, filters, column=column)
        if not filtered.empty:
            return filtered

        context_parts: List[str] = []
        if source_version:
            context_parts.append(f"version '{source_version}'")
        if target_date is not None:
            context_parts.append(f"date {target_date.date()}")
        if context:
            context_parts.append(context)
        context_str = " | ".join(context_parts) if context_parts else "performance_metrics"

        available_groups = data[column].dropna().unique().tolist()
        self.logger.warning(
            "Performance Metrics: No data for penetration filters %s (%s). Available groups: %s",
            filters,
            context_str,
            available_groups,
        )
        return pd.DataFrame()

    def _filter_day_data(
        self,
        raw_data: pd.DataFrame,
        target_date: Optional[pd.Timestamp],
        source_version: Optional[str] = None,
        partner: Optional[str] = None,
        penetration_filters: Optional[List[str]] = None,
        fallback_penetration: Optional[Any] = None,
        sub_type: Optional[str] = None,
    ) -> pd.DataFrame:
        if target_date is None or raw_data.empty or 'metrics_date' not in raw_data.columns:
            return pd.DataFrame()

        filtered = raw_data[raw_data['metrics_date'] == target_date].copy()

        if partner and 'partner' in filtered.columns:
            filtered = filtered[filtered['partner'] == partner]

        if source_version and 'all_fields' in filtered.columns:
            filtered = filtered[filtered['all_fields'] == source_version]

        if (penetration_filters or fallback_penetration) and not filtered.empty:
            filtered = self._apply_xconf_filter(
                filtered,
                penetration_filters,
                source_version=source_version,
                target_date=target_date,
                context="day_window",
                fallback_penetration=fallback_penetration,
                sub_type=sub_type,
            )

        return filtered

    def _filter_historical_data(
        self,
        raw_data: pd.DataFrame,
        end_date: Optional[pd.Timestamp],
        source_version: Optional[str],
        partner: Optional[str],
        window_days: Optional[int],
        penetration_filters: Optional[List[str]] = None,
        fallback_penetration: Optional[Any] = None,
        sub_type: Optional[str] = None,
    ) -> pd.DataFrame:
        if end_date is None or raw_data.empty or 'metrics_date' not in raw_data.columns:
            return pd.DataFrame()

        window_days = window_days or self.window_days
        start_date = end_date - timedelta(days=window_days)

        mask = (raw_data['metrics_date'] < end_date) & (raw_data['metrics_date'] >= start_date)
        filtered = raw_data.loc[mask].copy()

        if partner and 'partner' in filtered.columns:
            filtered = filtered[filtered['partner'] == partner]

        if source_version and 'all_fields' in filtered.columns:
            filtered = filtered[filtered['all_fields'] == source_version]

        if (penetration_filters or fallback_penetration) and not filtered.empty:
            filtered = self._apply_xconf_filter(
                filtered,
                penetration_filters,
                source_version=source_version,
                target_date=end_date,
                context=f"historical_{window_days}d",
                fallback_penetration=fallback_penetration,
                sub_type=sub_type,
            )

        if not filtered.empty:
            total_unique_days = filtered['metrics_date'].nunique()
            total_records = len(filtered)
            date_range = f"{filtered['metrics_date'].min()} to {filtered['metrics_date'].max()}"

            daily_stats = filtered.groupby('metrics_date').agg({
                'code': 'nunique',
                'metrics_date': 'count'
            }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})

            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                daily_breakdown[date_str] = {
                    "records": int(stats['total_records']),
                    "error_codes": int(stats['error_codes'])
                }

            self._window_summary = {
                "unique_days": total_unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown
            }

            self.logger.info(
                f"Performance Metrics {window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}"
            )
        else:
            self.logger.warning(
                "Performance Metrics: No historical data found for date range: %s to %s",
                start_date,
                end_date
            )
            self._window_summary = None

        return filtered

    def _calculate_affected_counts(
        self,
        data: pd.DataFrame,
        version: str,
        penetration_filters: Optional[List[str]] = None,
        fallback_penetration: Optional[Any] = None,
        sub_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Calculate affected counts using metrics_average as the sole percentage source."""
        if data.empty:
            self.logger.warning(f"Performance Metrics: Empty data passed for version '{version}'", extra={})
            return {}

        required_columns = {"all_fields", "code", "count", "metrics_average"}
        missing = required_columns.difference(set(data.columns))
        if missing:
            self.logger.error(
                "Performance Metrics: Missing required columns %s for version '%s'",
                sorted(missing),
                version,
            )
            return {}

        percentile_fields = [
            "metrics_25_percentile",
            "metrics_50_percentile",
            "metrics_75_percentile",
            "metrics_90_percentile",
            "metrics_95_percentile",
            "metrics_99_percentile",
        ]

        version_data = data[data["all_fields"] == version]

        filters = _coerce_filter_list(penetration_filters)
        if not filters:
            filters = _resolve_penetration_tokens(fallback_penetration, sub_type)

        if filters and not version_data.empty:
            column = None
            if "xconf_group" in version_data.columns:
                column = "xconf_group"
            elif "xconf_group_normalized" in version_data.columns:
                column = "xconf_group_normalized"

            if column:
                version_data = filter_by_penetration(version_data, filters, column=column)

        if version_data.empty:
            unique_versions = data["all_fields"].unique()
            self.logger.warning(
                "Performance Metrics: No data found after penetration filtering for version '%s'. Available versions: %s",
                version,
                list(unique_versions)[:5],
            )
            return {}

        affected_metrics: Dict[str, Dict[str, Any]] = {}
        code_summaries: List[Dict[str, Any]] = []

        for code in version_data["code"].unique():
            code_data = version_data[version_data["code"] == code]
            if code_data.empty:
                continue

            if "metrics_date" in code_data.columns:
                daily_counts = code_data.groupby("metrics_date")["count"].first()
                daily_percentages = (
                    code_data.groupby("metrics_date")["metrics_average"].mean().dropna()
                )
                affected_count = int(daily_counts.sum())
            else:
                daily_percentages = code_data["metrics_average"].dropna()
                affected_count = int(code_data["count"].sum())

            if daily_percentages.empty:
                self.logger.warning(
                    "Performance Metrics: Skipping marker '%s' for version '%s' due to missing metrics_average",
                    code,
                    version,
                )
                continue

            percentage = float(daily_percentages.mean())

            percentiles: Dict[str, Optional[float]] = {}
            for field in percentile_fields:
                if field in code_data.columns:
                    values = code_data[field].dropna()
                    if not values.empty:
                        percentiles[field] = float(values.mean())

            affected_metrics[code] = {
                "count": affected_count,
                "percentage": percentage,
                "percentiles": percentiles,
            }

            code_summaries.append(
                {
                    "code": code,
                    "rows": int(len(code_data)),
                    "unique_days": int(code_data["metrics_date"].nunique())
                    if "metrics_date" in code_data.columns
                    else None,
                    "affected_sum": affected_count,
                    "percentage_value": percentage,
                }
            )

        log_operation(
            "performance_metrics_affected_counts",
            details={
                "version": version,
                "filters": filters,
                "total_rows": len(version_data),
                "code_count": len(code_summaries),
                "codes_sample": code_summaries[:5],
            },
            status="info",
        )
        return affected_metrics


    def _calculate_rolling_statistics(self, data: pd.DataFrame) -> Dict[str, Dict[str, float]]:
        """Legacy rolling statistics calculation (delegates to _calculate_legacy_rolling_statistics)"""
        # For backward compatibility, delegate to legacy implementation
        return self._calculate_legacy_rolling_statistics(data, None)

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics to match SQL logic:
        - For each error code, compute the daily average of metrics_average.
        - Then compute mean/stddev of those daily percentages (one per day, not per event).
        - metrics_average is mandatory; no count-based fallback is allowed.
        Args:
            data: Historical data DataFrame (last 15 days before compare_date)
            version: Version to calculate statistics for (None for all versions)
        Returns:
            Dict mapping error_code -> {moving_average, standard_deviation, data_points, is_percentage}
        """
        if data.empty or 'code' not in data.columns or 'metrics_date' not in data.columns:
            return {}

        if 'metrics_average' not in data.columns:
            self.logger.error("Performance Metrics: metrics_average column missing for historical stats", extra={})
            return {}

        if version and 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                self.logger.warning(f"Performance Metrics: No historical data found for version {version} in legacy rolling statistics", extra={})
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
                    "data_points": 0,
                    "is_percentage": True,
                }
                continue

            daily_percentages = (
                code_data.groupby('metrics_date')['metrics_average'].mean().dropna()
            )

            if daily_percentages.empty:
                self.logger.warning(
                    "Performance Metrics: Skipping historical stats for marker '%s' due to missing metrics_average",
                    error_code,
                )
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                    "is_percentage": True,
                }
                continue

            legacy_stats[error_code] = {
                "moving_average": float(np.mean(daily_percentages.values)),
                "standard_deviation": float(np.std(daily_percentages.values)),
                "data_points": len(daily_percentages),
                "is_percentage": True,
            }
        return legacy_stats
    
    def _calculate_base_affected_with_pre_release_logic(
        self,
        all_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        base_version_date: Optional[pd.Timestamp],
        affected_window_days: Optional[int],
        penetration_filters: Optional[List[str]] = None,
        fallback_penetration: Optional[Any] = None,
        sub_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Calculate base affected counts and percentages with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        
        Args:
            all_data: Complete DataFrame with all days of data
            compare_day_data: DataFrame filtered to just the compare date
            base_version: Base version identifier
            vtc_entry: VTC entry that may contain release_type
            compare_date: Comparison date
            
        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float}
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        base_penetration = vtc_entry.get('base_penetration') if vtc_entry else None
        filters = _coerce_filter_list(penetration_filters)
        if not filters:
            filters = _resolve_penetration_tokens(fallback_penetration or base_penetration, sub_type)
        
        if release_type == 'pre':
            # For pre-releases: use AVERAGE across affected window days
            affected_window_days = affected_window_days or getattr(self, 'affected_window_days', 60)
            window_denominator = max(int(affected_window_days or 60), 1)
            self.logger.info(
                "PRE-RELEASE detected: Calculating Performance Metrics base affected counts using averaging over %s days",
                window_denominator,
            )
            
            if 'metrics_average' not in all_data.columns:
                self.logger.error("Performance Metrics PRE-RELEASE: metrics_average column missing", extra={})
                return {}
            
            # Filter data to the affected time window
            if 'metrics_date' in all_data.columns:
                if base_version_date is None:
                    self.logger.warning("Performance Metrics PRE-RELEASE: Missing base_version_date; using entire dataset", extra={})
                    filtered_data = all_data
                else:
                    window_start = base_version_date - timedelta(days=affected_window_days)
                    filtered_data = all_data[
                        (all_data['metrics_date'] <= base_version_date)
                        & (all_data['metrics_date'] >= window_start)
                    ]
            else:
                filtered_data = all_data
            
            # Get base version data within the time window
            base_data = filtered_data[filtered_data['all_fields'] == base_version]

            if (filters or base_penetration) and not base_data.empty:
                base_data = self._apply_xconf_filter(
                    base_data,
                    filters,
                    source_version=base_version,
                    context="pre_release_window",
                    fallback_penetration=base_penetration,
                    sub_type=sub_type,
                )
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in Performance Metrics pre-release averaging", extra={})
                return {}
            
            # Calculate daily counts and percentages for each error code
            affected_metrics = {}
            unique_codes = base_data['code'].unique()
            debug_entries: List[Dict[str, Any]] = []

            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]
                
                # Group by date and compute counts/percentages
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].first()
                    total_count = daily_counts.sum()
                    observed_days = max(len(daily_counts), 1)
                    daily_percentages = code_data.groupby('metrics_date')['metrics_average'].mean().dropna()
                else:
                    daily_counts = None
                    total_count = code_data['count'].sum()
                    observed_days = max(len(code_data), 1)
                    daily_percentages = code_data['metrics_average'].dropna()

                if daily_percentages.empty:
                    self.logger.warning(
                        "Performance Metrics PRE: Skipping marker '%s' due to missing metrics_average",
                        code,
                    )
                    continue

                avg_count = total_count / observed_days
                avg_percentage = float(daily_percentages.mean())

                percentiles: Dict[str, Optional[float]] = {}
                for field in ['metrics_25_percentile', 'metrics_50_percentile', 'metrics_75_percentile', 'metrics_90_percentile', 'metrics_95_percentile', 'metrics_99_percentile']:
                    if field in code_data.columns:
                        if 'metrics_date' in code_data.columns:
                            values = code_data.groupby('metrics_date')[field].mean().dropna()
                        else:
                            values = code_data[field].dropna()
                        if not values.empty:
                            percentiles[field] = float(values.mean())

                affected_metrics[code] = {
                    'count': int(round(avg_count)),
                    'percentage': avg_percentage,
                    'percentiles': percentiles
                }

                daily_breakdown_entries: List[Dict[str, Any]] = []
                if daily_counts is not None:
                    for day in sorted(daily_counts.index):
                        day_rows = code_data[code_data['metrics_date'] == day]
                        daily_breakdown_entries.append(
                            {
                                'date': day.strftime('%Y-%m-%d'),
                                'count': int(daily_counts.loc[day]),
                                'metrics_average': float(daily_percentages.loc[day]) if day in daily_percentages.index else None,
                                'partners': sorted(
                                    day_rows['partner'].astype(str).str.lower().unique().tolist()
                                ) if 'partner' in day_rows.columns else [],
                                'xconf_groups': sorted(
                                    day_rows['xconf_group'].astype(str).str.lower().unique().tolist()
                                ) if 'xconf_group' in day_rows.columns else [],
                            }
                        )
                else:
                    daily_breakdown_entries = None

                debug_entries.append(
                    {
                        'code': code,
                        'rows': int(len(code_data)),
                        'unique_days': int(len(daily_counts)) if daily_counts is not None else None,
                        'total_count': int(total_count),
                        'avg_count': float(avg_count),
                        'avg_percentage': avg_percentage,
                        'daily_breakdown': daily_breakdown_entries,
                    }
                )

            log_operation(
                "performance_metrics_pre_release_window",
                details={
                    'version': base_version,
                    'window_days': window_denominator,
                    'total_rows': len(base_data),
                    'code_count': len(debug_entries),
                    'filters': filters,
                    'codes_sample': debug_entries[:5],
                },
                status="info",
            )
            
            return affected_metrics
        else:
            # Standard logic: use only compare day
            self.logger.debug(f"Standard Performance Metrics release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(
                base_day_data,
                base_version,
                penetration_filters=filters,
                fallback_penetration=base_penetration,
                sub_type=sub_type,
            )

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Performance Metrics: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"Performance Metrics {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"Performance Metrics {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})