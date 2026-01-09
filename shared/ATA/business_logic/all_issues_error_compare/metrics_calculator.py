"""
Handles all metric calculations for ATA analysis
Implements the legacy statistical calculations from backup/ata_logic.py

This is the proven 3-sigma statistical approach from the original implementation.
Replaces previous calculations with the exact legacy methodology.

Key responsibilities:
- Legacy 15-day moving average and standard deviation for base version
- Current day counts for both base and compare versions
- Percentage calculations matching original implementation
- Raw count statistics for legacy decision engine

IMPORTANT: Decision calculations MUST use percentage-based values:
- Use 'base_standard_deviation' (percentage) for 3-sigma calculations  
- The 'moving_average' and 'std_dev' fields now contain PERCENTAGES (matching legacy SQL)
- This ensures consistency with SQL implementation where avg() and stddev_pop() 
  are calculated on daily percentages, not raw counts
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List, Set
import logging
from ...observability.performance_profiler import profile_operation
from ...orchestration.penetration_utils import (
    normalize_penetration_values,
    normalize_xconf_value,
    is_combined_penetration,
)

from src.utils.logger import logger as powertools_logger, log_operation

class AllIssuesErrorCompareMetricsCalculator:
    """Handles all metric calculations for ATA analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize AllIssuesErrorCompareMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage
        self._last_base_metadata: Dict[str, Any] = {
            "aggregated_markers": set(),
            "precomputed_percentages": {}
        }
        self._last_compare_metadata: Dict[str, Any] = {
            "aggregated_markers": set(),
            "precomputed_percentages": {}
        }

    def _reset_percentage_metadata(self) -> None:
        self._last_base_metadata = {
            "aggregated_markers": set(),
            "precomputed_percentages": {}
        }
        self._last_compare_metadata = {
            "aggregated_markers": set(),
            "precomputed_percentages": {}
        }

    def _capture_percentage_metadata(self, data: Optional[pd.DataFrame]) -> Dict[str, Any]:
        metadata = {
            "aggregated_markers": set(),
            "precomputed_percentages": {}
        }

        if data is None or data.empty:
            return metadata

        marker_col = next((col for col in ("code", "marker", "parameter", "metric_path") if col in data.columns), None)
        if marker_col is None:
            return metadata

        if "_is_aggregated" in data.columns:
            aggregated_mask = data["_is_aggregated"].fillna(False)
            if aggregated_mask.any():
                metadata["aggregated_markers"] = set(
                    data.loc[aggregated_mask, marker_col].astype(str).tolist()
                )

        percentage_col = next(
            (col for col in ("metrics_average", "metrics_percentage", "percentage", "affected_percentage", "markers_perc") if col in data.columns),
            None
        )
        if percentage_col is not None:
            valid = data[[marker_col, percentage_col]].dropna(subset=[percentage_col])
            if not valid.empty:
                valid = valid.copy()
                valid["_percentage_numeric"] = pd.to_numeric(valid[percentage_col], errors="coerce")
                valid = valid.dropna(subset=["_percentage_numeric"])
                if not valid.empty:
                    metadata["precomputed_percentages"] = (
                        valid.drop_duplicates(subset=[marker_col])
                        .set_index(marker_col)["_percentage_numeric"]
                        .astype(float)
                        .to_dict()
                    )

        return metadata

    def _store_percentage_metadata(self, metadata: Optional[Dict[str, Any]], context: str) -> None:
        default_metadata = {
            "aggregated_markers": set(),
            "precomputed_percentages": {}
        }
        metadata = metadata or default_metadata

        aggregated_markers = metadata.get("aggregated_markers", set())
        if not isinstance(aggregated_markers, set):
            aggregated_markers = set(aggregated_markers)
        aggregated_markers = {str(marker) for marker in aggregated_markers if marker is not None}

        precomputed = metadata.get("precomputed_percentages", {}) or {}
        normalized_precomputed = {}
        for marker, value in precomputed.items():
            numeric_value = pd.to_numeric(value, errors="coerce")
            if pd.notna(numeric_value):
                normalized_precomputed[str(marker)] = float(numeric_value)

        normalized_metadata = {
            "aggregated_markers": aggregated_markers,
            "precomputed_percentages": normalized_precomputed
        }

        context_lower = (context or "").lower()
        if "base" in context_lower:
            self._last_base_metadata = normalized_metadata
        elif "compare" in context_lower:
            self._last_compare_metadata = normalized_metadata

    def _collect_penetration_tokens(
        self,
        side: str,
        pipeline_filters: Optional[Dict[str, Any]],
        context_filters: Optional[Dict[str, Any]],
        vtc_entry: Optional[Dict[str, Any]],
    ) -> List[str]:
        """Collect normalized penetration tokens for the requested comparison side."""

        pipeline_filters = pipeline_filters or {}
        context_filters = context_filters or {}
        vtc_entry = vtc_entry or {}

        candidates: List[Any] = []
        side_lower = (side or "").lower()

        if side_lower == "base":
            candidates.extend(
                [
                    pipeline_filters.get("base"),
                    context_filters.get("base_filters"),
                    vtc_entry.get("_resolved_base_penetrations"),
                    vtc_entry.get("base_penetration_normalized"),
                    vtc_entry.get("base_penetration"),
                ]
            )
        else:
            candidates.extend(
                [
                    pipeline_filters.get("compare"),
                    context_filters.get("compare_filters"),
                    vtc_entry.get("_resolved_compare_penetrations"),
                    vtc_entry.get("compare_penetration_normalized"),
                    vtc_entry.get("compare_penetration"),
                    vtc_entry.get("current_penetration"),
                ]
            )

        resolved: List[str] = []
        seen: Set[str] = set()

        for candidate in candidates:
            for token in normalize_penetration_values(candidate):
                if not token or token in seen:
                    continue
                seen.add(token)
                resolved.append(token)

        return resolved

    def _should_force_direct_percentages(self, tokens: List[str]) -> bool:
        """Return True when any supplied token represents a combined penetration."""

        if not tokens:
            return False

        for token in tokens:
            if token and is_combined_penetration(token):
                return True

        return False

    def _ensure_normalized_xconf_column(self, data: pd.DataFrame) -> pd.DataFrame:
        """Ensure a lowercase normalized xconf column is present for filtering."""
        if data is None or data.empty:
            return data

        if "xconf_group_normalized" in data.columns or "xconf_group" not in data.columns:
            return data

        working = data.copy()
        working.loc[:, "xconf_group_normalized"] = working["xconf_group"].apply(
            lambda value: "" if pd.isna(value) else normalize_xconf_value(value)
        )
        return working

    def _filter_by_penetration_groups(
        self,
        data: pd.DataFrame,
        normalized_groups: Optional[List[str]],
        context: str,
        version_label: Optional[str] = None,
    ) -> pd.DataFrame:
        """Filter data by normalized penetration groups with consistent logging."""
        if data is None or data.empty or not normalized_groups:
            return data

        working = self._ensure_normalized_xconf_column(data)

        if '_is_aggregated' in working.columns:
            aggregated_mask = working['_is_aggregated'].fillna(False).astype(bool)
            aggregated_rows = working[aggregated_mask]
            non_aggregated_rows = working[~aggregated_mask]
        else:
            aggregated_rows = pd.DataFrame(columns=working.columns)
            non_aggregated_rows = working

        aggregated_count = len(aggregated_rows)

        column_name = None
        if "xconf_group_normalized" in non_aggregated_rows.columns:
            column_name = "xconf_group_normalized"
        elif "xconf_group" in non_aggregated_rows.columns:
            normalized_series = non_aggregated_rows["xconf_group"].apply(
                lambda value: "" if pd.isna(value) else normalize_xconf_value(value)
            )
            non_aggregated_rows = non_aggregated_rows.copy()
            non_aggregated_rows.loc[:, "xconf_group_normalized"] = normalized_series
            column_name = "xconf_group_normalized"

        if not column_name:
            self.logger.debug(
                f"[PENETRATION_FILTER][{context}] Skipped - no xconf_group columns available"
            , extra={})
            combined = pd.concat([non_aggregated_rows, aggregated_rows], ignore_index=True, sort=False)
            return combined

        before = len(non_aggregated_rows)

        normalized_match_tokens: List[str] = []
        for token in normalized_groups:
            if token is None:
                continue
            normalized_token = normalize_xconf_value(token)
            if normalized_token and normalized_token not in normalized_match_tokens:
                normalized_match_tokens.append(normalized_token)

        if not normalized_match_tokens:
            normalized_match_tokens = [""]

        filtered_non_aggregated = non_aggregated_rows[
            non_aggregated_rows[column_name].isin(normalized_match_tokens)
        ].copy()

        version_fragment = f" version='{version_label}'" if version_label is not None else ""
        self.logger.debug(
            f"[PENETRATION_FILTER][{context}]{version_fragment} groups={normalized_groups} "
            f"before={before} after={len(filtered_non_aggregated)} column={column_name} normalized_groups={normalized_match_tokens}"
        )

        if not aggregated_rows.empty:
            self.logger.debug(
                f"[PENETRATION_FILTER][{context}]{version_fragment} preserved_aggregated={len(aggregated_rows)}"
            )
            self.logger.info(
                f"[PENETRATION_FILTER][{context}] Preserved {aggregated_count} aggregated rows (combined penetration data)"
            )

        if not aggregated_rows.empty:
            combined = pd.concat([aggregated_rows, filtered_non_aggregated], ignore_index=True, sort=False)
        else:
            combined = filtered_non_aggregated

        return combined

    def _normalize_metrics_date_column(
        self, data: pd.DataFrame, column: str = "metrics_date"
    ) -> pd.DataFrame:
        """Return a copy with metrics_date converted to tz-naive normalized timestamps."""
        if data is None or data.empty or column not in data.columns:
            return data

        working = data.copy()

        parsed = pd.to_datetime(working[column], errors="coerce", utc=True)
        parsed = parsed.dt.tz_convert(None)
        parsed = parsed.dt.normalize()
        working.loc[:, column] = parsed
        return working

    def _normalize_target_timestamp(self, value: Optional[Any]) -> Optional[pd.Timestamp]:
        """Normalize incoming timestamps to tz-naive midnight precision."""
        if value is None:
            return None
        if not isinstance(value, pd.Timestamp):
            value = pd.to_datetime(value, errors="coerce")
        if value is None or pd.isna(value):
            return None
        if value.tzinfo is not None:
            value = value.tz_convert(None)
        return value.normalize()

    @profile_operation("metrics_calculation", metadata={"component": "metrics_calculator"})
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
            compare_date: Target comparison date (YYYY-MM-DD string or datetime)
            partner: Partner filter
            vtc_entry: VTC entry containing device counts (Phase 1 approach)
            pipeline_parameters: Configuration parameters from pipeline (optional, default: {})
            buffered_data: DataFrame with daily metrics data (legacy mode, fallback for raw_data)
            device_count_map: Version to device count mapping (deprecated, for backward compatibility)
            
        Returns:
            Dict with legacy-formatted metrics for each error code
        """
        self._reset_percentage_metadata()
        
        # Handle parameter compatibility between legacy direct calls and pipeline calls
        if buffered_data is not None and raw_data is None:
            # Legacy direct call using buffered_data parameter
            raw_data = buffered_data
        elif raw_data is None:
            raise ValueError("Either raw_data or buffered_data must be provided")
        
        # Ensure pipeline_parameters has default value
        if pipeline_parameters is None:
            pipeline_parameters = {}

        # Extract pipeline-provided penetration filters when available. These represent the
        # fully normalized filter tokens (including sub-type suffixes) that coordinators used
        # for data fetching. Falling back to raw VTC penetration strings causes subtype runs to
        # drop all rows, so we prioritize the pipeline payload.
        pipeline_filters = pipeline_parameters.get("penetration_filters") or {}
        context_filters = pipeline_filters.get("context") or {}

        base_tokens_initial = self._collect_penetration_tokens("base", pipeline_filters, context_filters, vtc_entry)
        compare_tokens_initial = self._collect_penetration_tokens("compare", pipeline_filters, context_filters, vtc_entry)

        def _resolve_filters(candidate: Any, context_key: str) -> List[str]:
            values: List[str] = []
            if candidate:
                values = normalize_penetration_values(candidate)
            elif context_key in context_filters:
                values = normalize_penetration_values(context_filters.get(context_key))
            return values

        pipeline_base_filters = _resolve_filters(pipeline_filters.get("base"), "base_filters")
        pipeline_compare_filters = _resolve_filters(pipeline_filters.get("compare"), "compare_filters")
        
        # Extract time windows from pipeline parameters if provided
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        # New format: separate windows for different purposes
        if 'affected_device_count_window' in pipeline_parameters:
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.debug(f"Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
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
            self.logger.info(f"No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for legacy analysis window", extra={})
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
            self.logger.debug(f"Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"Legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Zero device counts detected - excluding from legacy analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # OPTIMIZED: Filter both datasets in a single pass
        compare_day_data, historical_data = self._prepare_filtered_datasets(raw_data, compare_date, partner)

        base_penetrations: List[str] = pipeline_base_filters or []
        compare_penetrations: List[str] = pipeline_compare_filters or []
        base_version_ts: Optional[pd.Timestamp] = None
        compare_version_ts: Optional[pd.Timestamp] = None

        if vtc_entry:
            if not base_penetrations:
                base_penetrations = normalize_penetration_values(vtc_entry.get('base_penetration'))
            if not compare_penetrations:
                compare_penetrations = normalize_penetration_values(vtc_entry.get('current_penetration'))

        detection_base_tokens = base_tokens_initial or base_penetrations
        detection_compare_tokens = compare_tokens_initial or compare_penetrations

        force_base_direct = self._should_force_direct_percentages(detection_base_tokens)
        force_compare_direct = self._should_force_direct_percentages(detection_compare_tokens)

        if pipeline_base_filters or pipeline_compare_filters:
            self.logger.debug(
                "[PENETRATION_FILTER_SOURCE] Using pipeline-provided filters",
            )

        if vtc_entry.get('base_version_date'):
            base_version_ts = self._normalize_target_timestamp(vtc_entry['base_version_date'])

        if vtc_entry.get('compare_version_date'):
            compare_version_ts = self._normalize_target_timestamp(vtc_entry['compare_version_date'])

        if compare_version_ts is None:
            compare_version_ts = self._normalize_target_timestamp(compare_date)

        if base_version_ts is None:
            base_version_ts = self._normalize_target_timestamp(compare_date)
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"No valid data days found in 15-day window for legacy analysis", extra={})
            return {}
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        compare_day_data = self._normalize_metrics_date_column(compare_day_data)
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data,
            compare_day_data,
            base_version,
            vtc_entry,
            compare_date,
            base_penetrations=base_penetrations,
            base_version_date=base_version_ts,
        )
        compare_affected_counts_current = self._calculate_affected_counts(
            compare_day_data,
            compare_version,
            penetrations=compare_penetrations,
            target_date=compare_version_ts,
            context="compare",
        )
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # OPTIMIZED: Vectorized processing of all error codes
        comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        base_metadata = self._last_base_metadata or {"aggregated_markers": set(), "precomputed_percentages": {}}
        compare_metadata = self._last_compare_metadata or {"aggregated_markers": set(), "precomputed_percentages": {}}
        raw_details = self._vectorized_error_code_processing(
            base_affected_counts_current,
            compare_affected_counts_current, 
            base_historical_stats,
            base_total_device_count,
            compare_total_device_count,
            comparison_type,
            base_precomputed_percentages=base_metadata.get("precomputed_percentages"),
            compare_precomputed_percentages=compare_metadata.get("precomputed_percentages"),
            base_aggregated_markers=base_metadata.get("aggregated_markers"),
            compare_aggregated_markers=compare_metadata.get("aggregated_markers"),
            force_base_direct_percentages=force_base_direct,
            force_compare_direct_percentages=force_compare_direct,
        )
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()

        # Extract metrics_25_percentile occurrence data if daily_metrics is available
        occurrence_analysis = None
        if raw_data is not None and not raw_data.empty:
            # Check if metrics_25_percentile column exists
            if 'metrics_25_percentile' in raw_data.columns:
                occurrence_analysis = self.extract_metrics_25_percentile_data(
                    daily_data=raw_data,
                    base_version=base_version,
                    compare_version=compare_version,
                    vtc_entry=vtc_entry,
                    compare_date=compare_date,
                    base_version_date=base_version_date,
                    compare_version_date=compare_version_date
                )
            else:
                self.logger.debug("metrics_25_percentile column not found in data - skipping occurrence analysis", extra={})

        result = {
            'raw_details': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_version': base_version,
            'compare_version': compare_version,
            'analysis_days_available': total_data_days,
            'calculation_mode': 'legacy'
        }

        # Include occurrence analysis if available
        if occurrence_analysis:
            result['metrics_25_percentile_analysis'] = occurrence_analysis

        return result

    def _vectorized_error_code_processing(self, 
                                         base_affected_counts_current: Dict[str, int],
                                         compare_affected_counts_current: Dict[str, int],
                                         base_historical_stats: Dict[str, Dict[str, float]],
                                         base_total_device_count: int,
                                         compare_total_device_count: int,
                                         comparison_type: str = 'Date Wise Comparison',
                                         base_precomputed_percentages: Optional[Dict[str, float]] = None,
                                         compare_precomputed_percentages: Optional[Dict[str, float]] = None,
                                         base_aggregated_markers: Optional[Set[str]] = None,
                                         compare_aggregated_markers: Optional[Set[str]] = None,
                                         force_base_direct_percentages: bool = False,
                                         force_compare_direct_percentages: bool = False) -> list:
        """
        OPTIMIZED: Vectorized processing of error codes using pandas operations.
        Replaces the for-loop with DataFrame operations for better performance.
        
        Args:
            base_affected_counts_current: Base version affected counts
            compare_affected_counts_current: Compare version affected counts
            base_historical_stats: Historical statistics for base version
            base_total_device_count: Total devices for base version
            compare_total_device_count: Total devices for compare version
            
        Returns:
            List of dictionaries with metrics for each error code
        """
        # Collect all unique error codes
        all_error_codes = set(base_affected_counts_current.keys()) | \
                         set(compare_affected_counts_current.keys()) | \
                         set(base_historical_stats.keys())
        
        if not all_error_codes:
            return []
        
        # Create DataFrame for vectorized operations
        df = pd.DataFrame({
            'marker': list(all_error_codes)
        })
        
        # Vectorized lookups using map (much faster than iterative get())
        df['base_affected_count'] = df['marker'].map(base_affected_counts_current).fillna(0).astype(int)
        df['compare_affected_count'] = df['marker'].map(compare_affected_counts_current).fillna(0).astype(int)
        
        # Extract historical stats efficiently
        df['moving_average'] = df['marker'].map(
            lambda x: base_historical_stats.get(x, {}).get('moving_average', 0.0)
        )
        df['std_dev'] = df['marker'].map(
            lambda x: base_historical_stats.get(x, {}).get('standard_deviation', 0.0)
        )
        
        base_precomputed_percentages = base_precomputed_percentages or {}
        compare_precomputed_percentages = compare_precomputed_percentages or {}
        base_aggregated_markers = {str(m) for m in (base_aggregated_markers or set())}
        compare_aggregated_markers = {str(m) for m in (compare_aggregated_markers or set())}

        marker_strings = df['marker'].astype(str)

        if base_total_device_count > 0:
            base_direct_series = (df['base_affected_count'].astype(float) / float(base_total_device_count)) * 100.0
        else:
            base_direct_series = pd.Series(0.0, index=df.index, dtype=float)

        if compare_total_device_count > 0:
            compare_direct_series = (df['compare_affected_count'].astype(float) / float(compare_total_device_count)) * 100.0
        else:
            compare_direct_series = pd.Series(0.0, index=df.index, dtype=float)

        base_pre_series = marker_strings.map(base_precomputed_percentages)
        base_pre_series = pd.to_numeric(base_pre_series, errors='coerce')
        compare_pre_series = marker_strings.map(compare_precomputed_percentages)
        compare_pre_series = pd.to_numeric(compare_pre_series, errors='coerce')

        base_force_mask = marker_strings.isin(list(base_aggregated_markers))
        compare_force_mask = marker_strings.isin(list(compare_aggregated_markers))

        if force_base_direct_percentages:
            base_force_mask = pd.Series(True, index=df.index)

        if force_compare_direct_percentages:
            compare_force_mask = pd.Series(True, index=df.index)

        df['base_calc_method'] = np.where(
            base_force_mask,
            'direct_from_counts',
            'pre_calculated_average'
        )
        df['compare_calc_method'] = np.where(
            compare_force_mask,
            'direct_from_counts',
            'pre_calculated_average'
        )

        df['base_metrics'] = np.where(
            df['base_calc_method'] == 'direct_from_counts',
            base_direct_series,
            base_pre_series
        )
        df['compare_metrics'] = np.where(
            df['compare_calc_method'] == 'direct_from_counts',
            compare_direct_series,
            compare_pre_series
        )

        base_fallback_mask = pd.isna(df['base_metrics'])
        if base_fallback_mask.any():
            df.loc[base_fallback_mask, 'base_metrics'] = base_direct_series.loc[base_fallback_mask]
            df.loc[base_fallback_mask, 'base_calc_method'] = 'direct_from_counts'

        compare_fallback_mask = pd.isna(df['compare_metrics'])
        if compare_fallback_mask.any():
            df.loc[compare_fallback_mask, 'compare_metrics'] = compare_direct_series.loc[compare_fallback_mask]
            df.loc[compare_fallback_mask, 'compare_calc_method'] = 'direct_from_counts'

        df['base_metrics'] = df['base_metrics'].fillna(0.0)
        df['compare_metrics'] = df['compare_metrics'].fillna(0.0)
        
        # Vectorized R.Freq.Diff calculation with numpy for efficiency
        # Use -9999.0 when base is 0 but compare > 0 (infinite increase)
        df['difference'] = np.where(
            df['base_metrics'] > 0,
            ((df['compare_metrics'] - df['base_metrics']) / df['base_metrics']) * 100,
            np.where(df['compare_metrics'] > 0, -9999.0, 0.0)
        )
        
        # Add duplicate columns for compatibility
        df['base_moving_average'] = df['moving_average']
        df['base_standard_deviation'] = df['std_dev']
        
        # Add constant columns
        df['base_total_device_count'] = base_total_device_count
        df['compare_total_devices'] = compare_total_device_count
        df['calculation_mode'] = 'legacy'
        df['comparison_type'] = comparison_type  # Add comparison_type for decision engine
        
        # Convert to list of dictionaries (optimized method)
        raw_details = df.to_dict('records')
        
        # Log summary
        if raw_details:
            self.logger.debug(
                f"Vectorized processing completed: {len(raw_details)} error codes processed"
            )
        
        return raw_details

    def _prepare_filtered_datasets(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> tuple:
        """
        OPTIMIZED: Efficiently prepare both compare day and historical datasets in a single pass.
        Uses boolean masking for better performance and returns views instead of copies.
        
        Args:
            raw_data: DataFrame with all data
            compare_date: Target comparison date
            partner: Optional partner filter
            
        Returns:
            Tuple of (compare_day_data, historical_data) DataFrames
        """
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning("Empty data or missing metrics_date column", extra={})
            return pd.DataFrame(), pd.DataFrame()
        
        normalized_raw = self._normalize_metrics_date_column(raw_data)
        
        # Pre-calculate date boundaries
        if not isinstance(compare_date, pd.Timestamp):
            compare_date = pd.to_datetime(compare_date, errors='coerce')
        if isinstance(compare_date, pd.Timestamp) and compare_date.tzinfo is not None:
            compare_date = compare_date.tz_convert(None)
        compare_date = compare_date.normalize() if isinstance(compare_date, pd.Timestamp) else compare_date

        start_date = compare_date - timedelta(days=self.window_days)
        
        # Create boolean masks efficiently (vectorized operations)
        compare_mask = normalized_raw['metrics_date'] == compare_date
        historical_mask = (normalized_raw['metrics_date'] < compare_date) & (normalized_raw['metrics_date'] >= start_date)
        
        # Apply partner filter if needed (once for both masks)
        if partner and partner.strip():
            partner_mask = normalized_raw['partner'] == partner.lower()
            compare_mask = compare_mask & partner_mask
            historical_mask = historical_mask & partner_mask
        
        # Use loc for efficient view-based filtering
        compare_day_data = normalized_raw.loc[compare_mask]
        historical_data = normalized_raw.loc[historical_mask]
        
        # Logging for compare day data
        if compare_day_data.empty:
            self.logger.warning(f"No compare day data found for date: {compare_date}, partner: {partner}")
        
        # Efficient summary for historical data (only if not empty)
        if not historical_data.empty:
            # Use vectorized operations for summary
            unique_days = historical_data['metrics_date'].nunique()
            total_records = len(historical_data)
            date_min = historical_data['metrics_date'].min()
            date_max = historical_data['metrics_date'].max()
            
            self._window_summary = {
                "unique_days": unique_days,
                "total_records": total_records,
                "date_range": f"{date_min} to {date_max}"
            }
            
            self.logger.debug(
                f"{self.window_days}DAY_WINDOW: {unique_days} days, {total_records} records, "
                f"range: {date_min:%Y-%m-%d} to {date_max:%Y-%m-%d}"
            )
        else:
            self.logger.warning(f"No historical data found for range: {start_date:%Y-%m-%d} to {compare_date:%Y-%m-%d}", extra={})
            self._window_summary = None
        
        return compare_day_data, historical_data

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> pd.DataFrame:
        """Deprecated: Use _prepare_filtered_datasets() for better performance"""
        compare_day_data, _ = self._prepare_filtered_datasets(raw_data, compare_date, partner)
        return compare_day_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> pd.DataFrame:
        """Deprecated: Use _prepare_filtered_datasets() for better performance"""
        _, historical_data = self._prepare_filtered_datasets(raw_data, compare_date, partner)
        return historical_data

    def _calculate_affected_counts(
        self,
        data: pd.DataFrame,
        version: str,
        penetrations: Optional[List[str]] = None,
        target_date: Optional[pd.Timestamp] = None,
        context: str = "compare",
    ) -> Dict[str, int]:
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
            self.logger.warning(f"Empty data passed for version '{version}'", extra={})
            return {}

        working = self._normalize_metrics_date_column(data)

        normalized_target: Optional[pd.Timestamp] = None
        if target_date is not None:
            if not isinstance(target_date, pd.Timestamp):
                normalized_target = pd.to_datetime(target_date, errors='coerce')
            else:
                normalized_target = target_date
            if isinstance(normalized_target, pd.Timestamp) and normalized_target.tzinfo is not None:
                normalized_target = normalized_target.tz_convert(None)
            if isinstance(normalized_target, pd.Timestamp):
                normalized_target = normalized_target.normalize()

        target_label = None

        if normalized_target is not None and 'metrics_date' in working.columns:
            before = len(working)
            working = working[working['metrics_date'] == normalized_target]
            target_label = normalized_target.date() if isinstance(normalized_target, pd.Timestamp) else normalized_target
            self.logger.debug(
                f"[DATE_FILTER][{context}] version='{version}' target_date={target_label} before={before} after={len(working)}"
            )

        normalized_groups: List[str] = []
        if penetrations:
            normalized_groups = normalize_penetration_values(penetrations)
        working = self._filter_by_penetration_groups(
            working,
            normalized_groups,
            context=context,
            version_label=version,
        )

        # Check if this is aggregated data from combined penetrations
        is_aggregated = '_is_aggregated' in working.columns and working['_is_aggregated'].any()

        if is_aggregated:
            self.logger.info(f"[COMBINED_PENETRATION] Processing aggregated data for version '{version}'", extra={})
            # For aggregated data, the counts are already summed across components
            # Just extract the counts directly without additional summing
            if 'code' in working.columns and 'count' in working.columns:
                # Group by code and take the first value (already aggregated)
                affected_counts = working.groupby('code')['count'].first().astype(int).to_dict()
                self.logger.info(f"[COMBINED_PENETRATION] Extracted {len(affected_counts)} pre-aggregated error codes")
                return affected_counts
            else:
                self.logger.error(f"Aggregated data missing required columns. Available: {list(working.columns)}")
                return {}

        if 'all_fields' not in working.columns:
            self.logger.error(f"Missing 'all_fields' column. Available: {list(working.columns)}")
            return {}

        if 'code' not in working.columns:
            self.logger.error(f"Missing 'code' column. Available: {list(working.columns)}")
            return {}

        if 'count' not in working.columns:
            self.logger.error(f"Missing 'count' column. Available: {list(working.columns)}")
            return {}

        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = working[working['all_fields'] == version]

        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = working['all_fields'].unique() if 'all_fields' in working.columns else []
            self.logger.warning(f"No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"Available versions (first 5): {list(unique_versions)[:5]}")
            self._store_percentage_metadata(None, context or "")
            return {}

        # OPTIMIZED: Use groupby for vectorized calculation instead of loop
        # This produces the same results but much faster
        affected_counts = version_data.groupby('code')['count'].sum().astype(int).to_dict()

        # Log summary for debugging (moved outside loop for efficiency)
        if affected_counts:
            self.logger.debug(
                f"Calculated affected counts for version '{version}': "
                f"{len(affected_counts)} unique error codes processed"
            )

        metadata = self._capture_percentage_metadata(version_data)
        self._store_percentage_metadata(metadata, context or "")

        return affected_counts
    
    def _calculate_base_affected_with_pre_release_logic(
        self,
        all_data: pd.DataFrame,
        compare_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        compare_date: datetime,
        base_penetrations: Optional[List[str]] = None,
        base_version_date: Optional[pd.Timestamp] = None,
    ) -> Dict[str, int]:
        """
        Calculate base affected counts with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across configured time window days
        For other releases: use standard single-day logic
        
        Args:
            all_data: Complete DataFrame with all days of data
            compare_day_data: DataFrame filtered to just the compare date
            base_version: Base version identifier
            vtc_entry: VTC entry that may contain release_type
            compare_date: Comparison date
            
        Returns:
            Dict mapping error_code -> affected_count
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        normalized_base_penetrations = base_penetrations or normalize_penetration_values(
            vtc_entry.get('base_penetration') if vtc_entry else None
        )

        normalized_all = self._normalize_metrics_date_column(all_data)
        normalized_compare = self._normalize_metrics_date_column(compare_day_data)

        if release_type == 'pre':
            # For pre-releases: use AVERAGE across configured affected device count window
            self.logger.debug(f"PRE-RELEASE detected: Calculating base affected counts using {self.affected_window_days}-day averaging", extra={})
            
            # Filter data to time window
            effective_compare = compare_date
            if not isinstance(effective_compare, pd.Timestamp):
                effective_compare = pd.to_datetime(effective_compare, errors='coerce')
            if isinstance(effective_compare, pd.Timestamp) and effective_compare.tzinfo is not None:
                effective_compare = effective_compare.tz_convert(None)
            if isinstance(effective_compare, pd.Timestamp):
                effective_compare = effective_compare.normalize()

            start_date = effective_compare - timedelta(days=self.affected_window_days - 1)  # -1 because compare_date is included
            if isinstance(start_date, pd.Timestamp):
                self.logger.debug(
                    f"PRE-RELEASE: Using date range {start_date.strftime('%Y-%m-%d')} to {effective_compare.strftime('%Y-%m-%d')} ({self.affected_window_days} days)"
                )
            
            # Filter to time window first
            time_window_data = normalized_all[
                (normalized_all['metrics_date'] >= start_date) &
                (normalized_all['metrics_date'] <= effective_compare)
            ]

            time_window_data = self._filter_by_penetration_groups(
                time_window_data,
                normalized_base_penetrations,
                context="base-pre",
                version_label=base_version,
            )
            
            # Get base version data from time window
            base_data = time_window_data[time_window_data['all_fields'] == base_version]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in pre-release averaging", extra={})
                self._store_percentage_metadata(None, "base-pre")
                return {}
            
            # Calculate daily counts for each error code
            affected_counts = {}
            unique_codes = base_data['code'].unique()
            
            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]
                
                # Group by date and sum, then take average
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()
                    # Removed per-code logging to reduce overhead
                    affected_counts[code] = int(round(avg_count))
                else:
                    # Fallback if metrics_date not available
                    # Still handle potential duplicates even without metrics_date
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    # Removed per-code logging to reduce overhead
                    affected_counts[code] = int(round(avg_count))
            
            metadata = self._capture_percentage_metadata(base_data)
            self._store_percentage_metadata(metadata, "base-pre")
            return affected_counts
        else:
            # Standard logic: use a single day snapshot for base version
            base_target_date = base_version_date or compare_date
            base_day_data = normalized_compare

            if base_target_date is not None and 'metrics_date' in normalized_all.columns:
                effective_target = base_target_date
                if not isinstance(effective_target, pd.Timestamp):
                    effective_target = pd.to_datetime(effective_target, errors='coerce')
                if isinstance(effective_target, pd.Timestamp) and effective_target.tzinfo is not None:
                    effective_target = effective_target.tz_convert(None)
                if isinstance(effective_target, pd.Timestamp):
                    effective_target = effective_target.normalize()

                base_day_data = normalized_all[normalized_all['metrics_date'] == effective_target]

            return self._calculate_affected_counts(
                base_day_data,
                base_version,
                penetrations=normalized_base_penetrations,
                target_date=base_target_date,
                context="base",
            )


    def _calculate_rolling_statistics(self, data: pd.DataFrame) -> Dict[str, Dict[str, float]]:
        """Legacy rolling statistics calculation (delegates to _calculate_legacy_rolling_statistics)"""
        # For backward compatibility, delegate to legacy implementation
        return self._calculate_legacy_rolling_statistics(data, None)

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics to match SQL logic:
        - For each error code, for each day, calculate daily affected percentage for the version.
        - Then, compute mean and stddev of these daily percentages (one per day, not per event).
        
        IMPORTANT: The returned moving_average and standard_deviation are ALREADY PERCENTAGES
        when total_count is available. This matches the SQL implementation.
        
        Args:
            data: Historical data DataFrame (last 15 days before compare_date)
            version: Version to calculate statistics for (None for all versions)
        Returns:
            Dict mapping error_code -> {moving_average (%), standard_deviation (%), data_points}
        """
        if data.empty or 'code' not in data.columns or 'count' not in data.columns or 'metrics_date' not in data.columns:
            return {}

        # Filter for specific version if provided
        if version and 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                # Log only once at end, not per version
                return {}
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
                self.logger.error(f"CRITICAL: No total_count or total_devices column found for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"Available columns: {list(code_data.columns)}")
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

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"{self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"{self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})

    def _average_counts_without_dates(self, code_data: pd.DataFrame) -> int:
        """Average marker counts when metrics_date is unavailable."""
        if code_data is None or code_data.empty or 'count' not in code_data.columns:
            return 0

        observed_days = max(len(code_data), 1)
        avg_count = code_data['count'].sum() / observed_days
        return int(round(avg_count))
    
    def _validate_single_source(self, data: pd.DataFrame, expected_source: str) -> pd.DataFrame:
        """
        Validate that data contains only the expected version/source.
        
        Args:
            data: DataFrame to validate
            expected_source: Expected data source ('base' or 'compare')
            
        Returns:
            Validated DataFrame
        """
        if data.empty:
            return data
            
        # Check if _data_source field exists
        if '_data_source' in data.columns:
            unexpected = data[data['_data_source'] != expected_source]
            if not unexpected.empty:
                self.logger.error(f"Found {len(unexpected)} rows with unexpected source in {expected_source} data")
                # Filter to only expected source
                data = data[data['_data_source'] == expected_source]
        
        return data
    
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
        This method ensures complete data isolation between versions.
        
        Args:
            base_raw_data: Base version data ONLY (for affected counts)
            compare_raw_data: Compare version data ONLY (for affected counts)
            base_statistical_data: Base version data for statistical calculations (15-day window)
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date (for backward compatibility)
            partner: Partner filter
            vtc_entry: VTC entry containing metadata
            pipeline_parameters: Configuration parameters from pipeline
            affected_window_days: Time window for affected counts (1 for post, 15 for pre)
            statistical_window_days: Time window for statistical calculations (always 15)
            **kwargs: Additional parameters
            
        Returns:
            Dict with separated metrics for each error code
        """
        self._reset_percentage_metadata()
        self.logger.info("Calculating metrics with SEPARATED base and compare data", extra={})

        if pipeline_parameters is None:
            pipeline_parameters = {}

        pipeline_filters = pipeline_parameters.get("penetration_filters") or {}
        context_filters = pipeline_filters.get("context") or {}

        base_tokens_initial = self._collect_penetration_tokens("base", pipeline_filters, context_filters, vtc_entry)
        compare_tokens_initial = self._collect_penetration_tokens("compare", pipeline_filters, context_filters, vtc_entry)

        def _normalize_tokens(candidate: Any) -> List[str]:
            if not candidate:
                return []

            primary = normalize_penetration_values(candidate)
            expanded: List[str] = []

            for token in primary:
                token_str = str(token)
                if "_" in token_str:
                    base, _, _ = token_str.rpartition("_")
                    expanded.extend(normalize_penetration_values(base))

            deduped: List[str] = []
            for value in primary + expanded:
                if value and value not in deduped:
                    deduped.append(value)

            return deduped

        pipeline_base_filters = _normalize_tokens(pipeline_filters.get("base"))
        if not pipeline_base_filters and context_filters:
            pipeline_base_filters = _normalize_tokens(context_filters.get("base_filters"))

        pipeline_compare_filters = _normalize_tokens(pipeline_filters.get("compare"))
        if not pipeline_compare_filters and context_filters:
            pipeline_compare_filters = _normalize_tokens(context_filters.get("compare_filters"))

        
        # Validate required data
        if base_raw_data is None or compare_raw_data is None:
            self.logger.error("Missing required separated data: base_raw_data or compare_raw_data", extra={})
            return {}
        
        # Set time windows
        if affected_window_days:
            self.affected_window_days = affected_window_days
        else:
            release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
            self.affected_window_days = 15 if release_type == 'pre' else 1
            
        if statistical_window_days:
            self.statistical_window_days = statistical_window_days
        else:
            self.statistical_window_days = 15
        
        self.window_days = self.statistical_window_days  # For backward compatibility
        
        self.logger.info(f"Time windows - Affected: {self.affected_window_days} days, "
                        f"Statistical: {self.statistical_window_days} days")
        
        # Validate data separation
        base_raw_data = self._validate_single_source(base_raw_data, 'base')
        compare_raw_data = self._validate_single_source(compare_raw_data, 'compare')
        if base_statistical_data is not None:
            base_statistical_data = self._validate_single_source(base_statistical_data, 'base')

        # Convert string dates to datetime if needed
        # Use version-specific dates if available, fallback to compare_date
        using_base_version_date = False
        using_compare_version_date = False

        if base_version_date:
            if isinstance(base_version_date, str):
                base_version_date = pd.to_datetime(base_version_date)
            using_base_version_date = True
            self.logger.info(f"🎯 ALL_ISSUES TIME WINDOW: Using base_version_date={base_version_date.date()} for {base_version}")
        else:
            base_version_date = compare_date if isinstance(compare_date, datetime) else pd.to_datetime(compare_date)
            self.logger.info(f"⚠️ ALL_ISSUES TIME WINDOW: No base_version_date provided, falling back to compare_date={base_version_date.date()}")

        if compare_version_date:
            if isinstance(compare_version_date, str):
                compare_version_date = pd.to_datetime(compare_version_date)
            using_compare_version_date = True
            self.logger.info(f"🎯 ALL_ISSUES TIME WINDOW: Using compare_version_date={compare_version_date.date()} for {compare_version}")
        else:
            compare_version_date = compare_date if isinstance(compare_date, datetime) else pd.to_datetime(compare_date)
            self.logger.info(f"⚠️ ALL_ISSUES TIME WINDOW: No compare_version_date provided, falling back to compare_date={compare_version_date.date()}")

        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        # Log summary of date usage
        if using_base_version_date and using_compare_version_date:
            self.logger.info(f"✅ ALL_ISSUES VERSION-SPECIFIC DATES: Base={base_version_date.date()}, Compare={compare_version_date.date()}")
        elif using_base_version_date or using_compare_version_date:
            self.logger.info(f"⚠️ ALL_ISSUES PARTIAL VERSION DATES: Using specific date for {'base' if using_base_version_date else 'compare'} version only", extra={})
        else:
            self.logger.info(f"⚠️ ALL_ISSUES FALLBACK MODE: Using compare_date={compare_date.date()} for both versions")

        # Extract device counts from VTC
        if vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.debug(f"Device counts from VTC - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            self.logger.error("No VTC entry provided for device counts", extra={})
            return {}
        
        # Validate device counts
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(f"Zero device counts detected: base={base_total_device_count}, compare={compare_total_device_count}")
            return {}
        
        # Calculate affected counts from SEPARATED data
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        resolved_base_penetrations = pipeline_base_filters.copy() if pipeline_base_filters else []
        resolved_compare_penetrations = pipeline_compare_filters.copy() if pipeline_compare_filters else []

        if not resolved_base_penetrations and vtc_entry:
            resolved_base_penetrations = _normalize_tokens(vtc_entry.get('_resolved_base_penetrations'))
        if not resolved_base_penetrations and vtc_entry:
            resolved_base_penetrations = _normalize_tokens(vtc_entry.get('base_penetration'))

        if not resolved_compare_penetrations and vtc_entry:
            resolved_compare_penetrations = _normalize_tokens(vtc_entry.get('_resolved_compare_penetrations'))
        if not resolved_compare_penetrations and vtc_entry:
            resolved_compare_penetrations = _normalize_tokens(vtc_entry.get('current_penetration'))

        if resolved_base_penetrations:
            self.logger.debug("Using resolved base penetration filters", extra={"filters": resolved_base_penetrations})
        if resolved_compare_penetrations:
            self.logger.debug("Using resolved compare penetration filters", extra={"filters": resolved_compare_penetrations})

        detection_base_tokens = base_tokens_initial or resolved_base_penetrations
        detection_compare_tokens = compare_tokens_initial or resolved_compare_penetrations

        force_base_direct = self._should_force_direct_percentages(detection_base_tokens)
        force_compare_direct = self._should_force_direct_percentages(detection_compare_tokens)

        if release_type == 'pre' and self.affected_window_days > 1:
            # For pre-release:
            # - Base version: calculate average across affected window (15 days)
            # - Compare version: use SINGLE DAY only (compare_version_date)
            self.logger.info(f"PRE-RELEASE: Calculating base averages from {self.affected_window_days}-day window", extra={})
            self.logger.info(f"PRE-RELEASE: Using SINGLE DAY for compare version (date: {compare_version_date})")
            base_penetrations = resolved_base_penetrations
            compare_penetrations = resolved_compare_penetrations

            # Base: Average across window
            base_affected_counts = self._calculate_averaged_affected_counts(
                base_raw_data,
                base_version,
                penetrations=base_penetrations,
                context="base-separated-pre",
            )

            # Compare: SINGLE DAY ONLY (not averaged)
            compare_affected_counts = self._calculate_affected_counts(
                compare_raw_data,
                compare_version,
                penetrations=compare_penetrations,
                target_date=compare_version_date,
                context="compare-separated-pre",
            )
        else:
            # For post-release: use single day counts
            self.logger.info("POST-RELEASE: Using single-day affected counts", extra={})
            base_penetrations = resolved_base_penetrations
            compare_penetrations = resolved_compare_penetrations
            base_affected_counts = self._calculate_affected_counts(
                base_raw_data,
                base_version,
                penetrations=base_penetrations,
                target_date=base_version_date,
                context="base-separated",
            )
            compare_affected_counts = self._calculate_affected_counts(
                compare_raw_data,
                compare_version,
                penetrations=compare_penetrations,
                target_date=compare_version_date,
                context="compare-separated",
            )
        
        # Calculate statistical metrics from base statistical data
        if base_statistical_data is not None and not base_statistical_data.empty:
            base_historical_stats = self._calculate_legacy_rolling_statistics(base_statistical_data, base_version)
        else:
            self.logger.warning("No statistical data provided, using base_raw_data as fallback", extra={})
            base_historical_stats = self._calculate_legacy_rolling_statistics(base_raw_data, base_version)
        
        # Log summary of calculations
        self.logger.info(f"Affected counts calculated - Base codes: {len(base_affected_counts)}, "
                        f"Compare codes: {len(compare_affected_counts)}, "
                        f"Statistical metrics: {len(base_historical_stats)}")
        
        # Process all error codes using vectorized operations
        comparison_type = vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        base_metadata = self._last_base_metadata or {"aggregated_markers": set(), "precomputed_percentages": {}}
        compare_metadata = self._last_compare_metadata or {"aggregated_markers": set(), "precomputed_percentages": {}}
        raw_details = self._vectorized_error_code_processing(
            base_affected_counts,
            compare_affected_counts,
            base_historical_stats,
            base_total_device_count,
            compare_total_device_count,
            comparison_type,
            base_precomputed_percentages=base_metadata.get("precomputed_percentages"),
            compare_precomputed_percentages=compare_metadata.get("precomputed_percentages"),
            base_aggregated_markers=base_metadata.get("aggregated_markers"),
            compare_aggregated_markers=compare_metadata.get("aggregated_markers"),
            force_base_direct_percentages=force_base_direct,
            force_compare_direct_percentages=force_compare_direct,
        )
        
        # Calculate total data days from base statistical data
        total_data_days = 0
        if base_statistical_data is not None and not base_statistical_data.empty and 'metrics_date' in base_statistical_data.columns:
            total_data_days = len(base_statistical_data['metrics_date'].dropna().unique())

        # Extract metrics_25_percentile occurrence data if available
        occurrence_analysis = None
        occurrence_frames = []
        if base_raw_data is not None and not base_raw_data.empty:
            occurrence_frames.append(base_raw_data)
        if compare_raw_data is not None and not compare_raw_data.empty:
            occurrence_frames.append(compare_raw_data)

        if occurrence_frames:
            combined_occurrence_data = pd.concat(occurrence_frames, ignore_index=True)
            if 'metrics_25_percentile' in combined_occurrence_data.columns:
                occurrence_analysis = self.extract_metrics_25_percentile_data(
                    daily_data=combined_occurrence_data,
                    base_version=base_version,
                    compare_version=compare_version,
                    vtc_entry=vtc_entry,
                    compare_date=compare_date,
                    base_version_date=base_version_date,
                    compare_version_date=compare_version_date
                )
            else:
                self.logger.debug("metrics_25_percentile column not found in data - skipping occurrence analysis", extra={})

        result = {
            'raw_details': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_version': base_version,
            'compare_version': compare_version,
            'analysis_days_available': total_data_days,
            'calculation_mode': 'separated',
            'data_separation': True
        }

        # Include occurrence analysis if available
        if occurrence_analysis:
            result['metrics_25_percentile_analysis'] = occurrence_analysis

        return result
    
    def _calculate_averaged_affected_counts(
        self,
        data: pd.DataFrame,
        version: str,
        penetrations: Optional[List[str]] = None,
        context: str = "base-pre",
    ) -> Dict[str, int]:
        """
        Calculate averaged affected counts for pre-release logic.

        Args:
            data: DataFrame with data for single version only
            version: Version identifier
            penetrations: Optional list of penetration identifiers to filter by
            context: Debug logging context label

        Returns:
            Dict mapping error_code -> averaged_affected_count
        """
        if data.empty:
            self.logger.warning(f"Empty data for version '{version}'", extra={})
            self._store_percentage_metadata(None, context)
            return {}

        normalized_groups: List[str] = []
        if penetrations:
            normalized_groups = normalize_penetration_values(penetrations)

        working = self._filter_by_penetration_groups(
            data,
            normalized_groups,
            context=context,
            version_label=version,
        )

        # Check if this is aggregated data from combined penetrations
        is_aggregated = '_is_aggregated' in working.columns and working['_is_aggregated'].any()

        if is_aggregated:
            self.logger.info(
                f"[COMBINED_PENETRATION] Processing pre-aggregated data for pre-release averaging for version '{version}'"
            , extra={})
            # For aggregated data, counts are already summed across components
            # We just need to average across days
            if 'code' in working.columns and 'count' in working.columns:
                affected_counts = {}
                unique_codes = working['code'].unique()

                for code in unique_codes:
                    code_data = working[working['code'] == code]

                    if 'metrics_date' in code_data.columns:
                        # Group by date and take first (already aggregated per day)
                        daily_counts = code_data.groupby('metrics_date')['count'].first()
                        avg_count = daily_counts.mean()
                        affected_counts[code] = int(round(avg_count))
                    else:
                        # If no date, just take the first value (already aggregated)
                        avg_count = code_data['count'].first()
                        affected_counts[code] = int(round(avg_count))

                self.logger.info(
                    f"[COMBINED_PENETRATION] Calculated pre-release averages for {len(affected_counts)} codes"
                )
                metadata = self._capture_percentage_metadata(working)
                self._store_percentage_metadata(metadata, context)
                return affected_counts

        # Ensure we're working with single version data
        if 'all_fields' in working.columns:
            version_data = working[working['all_fields'] == version]
        else:
            version_data = working

        if version_data.empty:
            self.logger.warning(f"No data found for version '{version}'", extra={})
            self._store_percentage_metadata(None, context)
            return {}

        affected_counts = {}
        unique_codes = version_data['code'].unique() if 'code' in version_data.columns else []

        for code in unique_codes:
            code_data = version_data[version_data['code'] == code]

            # Group by date and calculate average
            if 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')['count'].sum()
                avg_count = daily_counts.mean()
                affected_counts[code] = int(round(avg_count))
            else:
                # Fallback if no date column
                affected_counts[code] = self._average_counts_without_dates(code_data)

        self.logger.debug(
            f"Calculated averaged counts for {len(affected_counts)} codes (configured window={self.affected_window_days} days)"
        )
        metadata = self._capture_percentage_metadata(version_data)
        self._store_percentage_metadata(metadata, context)
        return affected_counts

    def extract_metrics_25_percentile_data(self,
                                         daily_data: pd.DataFrame,
                                         base_version: str,
                                         compare_version: str,
                                         vtc_entry: Dict[str, Any] = None,
                                         compare_date: datetime = None,
                                         base_version_date: datetime = None,
                                         compare_version_date: datetime = None) -> Dict[str, Any]:
        """Extract aggregated occurrence counts for base and compare versions.

        Args:
            daily_data: DataFrame containing daily_metrics data
            base_version: Base version identifier
            compare_version: Compare version identifier
            vtc_entry: VTC entry containing penetration information
            compare_date: Legacy compare date used when version-specific dates absent
            base_version_date: Optional explicit base version date
            compare_version_date: Optional explicit compare version date

        Returns:
            Dict with occurrence analysis results by error code/marker
        """

        self.logger.info("🔍 METRICS_25_PERCENTILE: Extracting occurrence count data", extra={})

        if daily_data.empty:
            self.logger.warning("No daily data available for metrics_25_percentile analysis", extra={})
            return {}

        required_columns = ['all_fields', 'metrics_date', 'code', 'metrics_25_percentile']
        missing_columns = [col for col in required_columns if col not in daily_data.columns]
        if missing_columns:
            self.logger.error(f"Missing required columns for metrics_25_percentile analysis: {missing_columns}", extra={})
            return {}

        data = daily_data.copy()

        # Ensure metrics_date is datetime for filtering
        data['metrics_date'] = pd.to_datetime(data['metrics_date'], errors='coerce')

        if data['metrics_date'].isna().all():
            self.logger.warning("All metrics_date values are NaT - skipping occurrence analysis", extra={})
            return {}

        def _to_timestamp(value: Optional[datetime]) -> Optional[pd.Timestamp]:
            if value is None:
                return None
            if isinstance(value, pd.Timestamp):
                return value
            return pd.to_datetime(value, errors='coerce')

        base_ts = _to_timestamp(base_version_date) or _to_timestamp(compare_date)
        compare_ts = _to_timestamp(compare_version_date) or _to_timestamp(compare_date)

        # Filter to relevant versions to reduce data volume
        relevant_versions = {base_version, compare_version}
        data = data[data['all_fields'].isin(relevant_versions)]

        if base_ts is not None or compare_ts is not None:
            mask = pd.Series(False, index=data.index)
            if base_ts is not None:
                mask |= (data['all_fields'] == base_version) & (data['metrics_date'] == base_ts)
            if compare_ts is not None:
                mask |= (data['all_fields'] == compare_version) & (data['metrics_date'] == compare_ts)
            data = data[mask]

        if data.empty:
            self.logger.warning("No matching rows found for metrics_25_percentile analysis after filtering", extra={})
            return {}

        # Resolve xconf groups using penetration utilities
        normalized_groups: List[str] = []
        if vtc_entry:
            base_penetration = vtc_entry.get('base_penetration')
            compare_penetration = vtc_entry.get('compare_penetration')
            normalized_groups.extend(normalize_penetration_values(base_penetration))
            normalized_groups.extend(normalize_penetration_values(compare_penetration))
            # Deduplicate while preserving order
            normalized_groups = list(dict.fromkeys([g for g in normalized_groups if g]))

        is_aggregated = False
        if '_is_aggregated' in data.columns:
            is_aggregated = data['_is_aggregated'].fillna(False).any()

        if normalized_groups and not is_aggregated:
            filtered = self._filter_by_penetration_groups(
                data,
                normalized_groups,
                context="metrics_25_percentile",
            )
            if len(filtered) != len(data):
                self.logger.debug(
                    f"🔍 FILTERED_BY_XCONF_GROUPS: {normalized_groups} - {len(filtered)} rows"
                )
            data = filtered

        if data.empty:
            self.logger.warning("No data remaining after xconf_group filtering", extra={})
            return {}

        # Aggregate occurrence counts per marker/version (and xconf_group when present)
        group_columns = ['code', 'all_fields']
        include_group_column = 'xconf_group' in data.columns and not is_aggregated
        if include_group_column:
            group_columns.append('xconf_group')

        aggregated = (
            data.groupby(group_columns, as_index=False)['metrics_25_percentile']
            .sum()
            .rename(columns={'metrics_25_percentile': 'occurrence_count'})
        )

        # Collapse across xconf groups if multiple remain
        base_counts = (
            aggregated[aggregated['all_fields'] == base_version]
            .groupby('code')['occurrence_count']
            .sum()
        )
        compare_counts = (
            aggregated[aggregated['all_fields'] == compare_version]
            .groupby('code')['occurrence_count']
            .sum()
        )

        all_codes = set(base_counts.index) & set(compare_counts.index)
        if not all_codes:
            self.logger.warning("No occurrence counts found for base or compare versions", extra={})
            return {}

        occurrence_results: Dict[str, Dict[str, Any]] = {}

        for code in all_codes:
            base_count = float(base_counts.get(code, 0.0))
            compare_count = float(compare_counts.get(code, 0.0))

            if base_count > 0:
                percentage_diff = ((compare_count - base_count) / base_count) * 100
            else:
                percentage_diff = float('inf') if compare_count > 0 else 0.0

            occurrence_results[code] = {
                'marker': code,
                'base_occurrences': round(base_count, 4),
                'compare_occurrences': round(compare_count, 4),
                'absolute_difference': round(compare_count - base_count, 4),
                'percentage_difference': float('inf') if percentage_diff == float('inf') else round(percentage_diff, 2),
                'xconf_groups': normalized_groups if normalized_groups else None,
                'base_date': base_ts.strftime('%Y-%m-%d') if base_ts is not None else None,
                'compare_date': compare_ts.strftime('%Y-%m-%d') if compare_ts is not None else None
            }

        significant_increases = [r for r in occurrence_results.values()
                                 if r['percentage_difference'] >= 100.0]

        self.logger.info(
            f"🔍 METRICS_25_PERCENTILE_SUMMARY: {len(occurrence_results)} codes analyzed, {len(significant_increases)} with >=100% increase"
        )

        return {
            'occurrence_analysis': occurrence_results,
            'analysis_date': compare_ts.strftime('%Y-%m-%d') if compare_ts is not None else None,
            'base_version': base_version,
            'compare_version': compare_version,
            'xconf_groups': normalized_groups if normalized_groups else None
        }
