"""
XfinityWifi_Tonnage Metrics Calculator

This module handles all metric calculations for XfinityWifi_Tonnage analysis,
achieving full parity with all_issues_error_compare feature.

Key responsibilities:
- Percentage-based historical statistics (moving average, std dev)
- Current affected counts for base and compare versions
- Pre-release averaging over configured window
- Complete data separation with source tagging
- Support for both simplified and 3-sigma analysis modes
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List, Union, Tuple
import uuid

from src.utils.logger import logger as powertools_logger, log_operation
from ...observability.performance_profiler import profile_operation
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets


class XfinityWifiTonnageMetricsCalculator:
    """
    Handles all metric calculations for XfinityWifi_Tonnage analysis.
    Implements identical behavior to all_issues_error_compare with feature-specific adaptations.
    """

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize XfinityWifiTonnageMetricsCalculator with injected dependencies.

        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window
        self.logger = logger or powertools_logger
        self._window_summary = None
        self._slice_diagnostics: List[Dict[str, Any]] = []

        # Time window configuration (will be updated from pipeline parameters)
        self.affected_window_days = 1
        self.statistical_window_days = 15

    @profile_operation("xfinitywifi_tonnage_metrics", metadata={"component": "metrics_calculator"})
    def calculate_metrics_separated(self,
                                   base_data: pd.DataFrame,
                                   compare_data: pd.DataFrame,
                                   base_version: str,
                                   compare_version: str,
                                   base_version_date: datetime,
                                   compare_version_date: datetime,
                                   compare_date: datetime,
                                   partner: str = None,
                                   platform: str = None,
                                   vtc_entry: Dict[str, Any] = None,
                                   pipeline_parameters: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate metrics with complete data separation following all_issues_error_compare pattern.

        This method expects pre-separated and tagged data from the coordinator:
        - base_data: Contains only base version data with _data_source='base'
        - compare_data: Contains only compare version data with _data_source='compare'

        Args:
            base_data: DataFrame with base version daily metrics (pre-tagged)
            compare_data: DataFrame with compare version daily metrics (pre-tagged)
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version deployment date
            compare_version_date: Compare version deployment date
            compare_date: Target comparison date
            partner: Partner filter
            platform: Platform filter
            vtc_entry: VTC entry containing metadata
            pipeline_parameters: Configuration parameters from pipeline

        Returns:
            Dict with metrics for each marker, following all_issues structure
        """

        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for xfinitywifi_tonnage metrics calculation")

        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        affected_override = pipeline_parameters.get('affected_device_count_window')
        statistical_override = pipeline_parameters.get('statistical_analysis_window')

        if affected_override is not None:
            self.affected_window_days = affected_override
        else:
            self.affected_window_days = 60 if release_type == 'pre' else 1

        if statistical_override is not None:
            self.statistical_window_days = statistical_override
        else:
            self.statistical_window_days = 15

        self.window_days = self.statistical_window_days

        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        self.logger.info(
            f"XfinityWifi_Tonnage: Using time windows - affected={self.affected_window_days} days, "
            f"statistical={self.statistical_window_days} days (release_type='{release_type}')"
        )

        # Validate data separation
        self._validate_data_separation(base_data, compare_data)

        # Handle different return types from bulk_enhanced
        base_data = self._normalize_data_type(base_data, "base")
        compare_data = self._normalize_data_type(compare_data, "compare")

        # Check and populate missing platform fields
        if not base_data.empty and ('platform' not in base_data.columns or base_data['platform'].isna().all()):
            base_data['platform'] = platform
            self.logger.debug(f"Populated missing platform field in base_data with '{platform}'", extra={})

        if not compare_data.empty and ('platform' not in compare_data.columns or compare_data['platform'].isna().all()):
            compare_data['platform'] = platform
            self.logger.debug(f"Populated missing platform field in compare_data with '{platform}'", extra={})

        # Enhanced logging for debugging
        self._log_data_summary(base_data, compare_data, base_version, compare_version)

        # Normalize version-specific dates with fallback to compare_date
        compare_date_ts = self._coerce_timestamp(compare_date)
        base_version_date = self._coerce_timestamp(base_version_date) or compare_date_ts
        compare_version_date = self._coerce_timestamp(compare_version_date) or compare_date_ts

        # Normalize partner for filtering
        partner_normalized = partner.lower().strip() if isinstance(partner, str) else None

        # Prepare penetration filters using centralized helper (no compare fallback)
        strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')
        penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)

        base_penetration_filters = penetration_context.get('base_filters', []) or []
        compare_penetration_filters = penetration_context.get('compare_filters', base_penetration_filters) or base_penetration_filters
        effective_base_penetration = penetration_context.get('effective_base_penetration') or (vtc_entry.get('base_penetration') if vtc_entry else None)
        effective_compare_penetration = penetration_context.get('effective_compare_penetration') or (vtc_entry.get('current_penetration') if vtc_entry else None)

        self._slice_diagnostics = []

        base_data = self._prepare_filtered_dataset(
            data=base_data,
            dataset_name='base',
            partner=partner_normalized,
            penetration_filters=base_penetration_filters,
            penetration_value=effective_base_penetration,
            target_date=base_version_date,
        )

        compare_data = self._prepare_filtered_dataset(
            data=compare_data,
            dataset_name='compare',
            partner=partner_normalized,
            penetration_filters=compare_penetration_filters,
            penetration_value=effective_compare_penetration,
            target_date=compare_version_date,
        )

        # Extract device counts from VTC
        base_total_device_count = vtc_entry.get('base_total_device_count', 0) if vtc_entry else 0
        compare_total_device_count = vtc_entry.get('compare_total_device_count', 0) if vtc_entry else 0

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"XfinityWifi_Tonnage: Zero device counts detected - "
                f"base={base_total_device_count}, compare={compare_total_device_count}"
            )

        # Process markers/parameters
        markers = self._extract_markers(base_data, compare_data)
        analysis_settings = {
            "statistical_window_days": self.statistical_window_days,
            "affected_window_days": self.affected_window_days,
            "temporal_config": temporal_config
        }

        if not markers:
            self.logger.warning("XfinityWifi_Tonnage: No markers found in data", extra={})
            return {
                "status": "no_data",
                "raw_details": [],
                "vtc_entry": vtc_entry,
                "metadata": {
                    "affected_window": self.affected_window_days,
                    "statistical_window": self.statistical_window_days,
                    "release_type": release_type
                },
                "analysis_settings": analysis_settings,
                "calculation_mode": "strategy_aligned",
                "comparison_type": comparison_type
            }

        # Calculate metrics for each marker
        raw_details = []
        for marker in markers:
            marker_metrics = self._calculate_marker_metrics(
                marker=marker,
                base_data=base_data,
                compare_data=compare_data,
                base_version=base_version,
                compare_version=compare_version,
                base_version_date=base_version_date,
                compare_version_date=compare_version_date,
                compare_date=compare_date,
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                release_type=release_type
            )

            if marker_metrics:
                raw_details.append(marker_metrics)

        # Log summary
        self.logger.info(
            f"✅ XfinityWifi_Tonnage metrics calculated: {len(raw_details)} markers processed "
            f"(base={base_version}, compare={compare_version})"
        )

        return {
            "status": "success",
            "raw_details": raw_details,
            "vtc_entry": vtc_entry,
            "metadata": {
                "affected_window": self.affected_window_days,
                "statistical_window": self.statistical_window_days,
                "release_type": release_type,
                "base_total_device_count": base_total_device_count,
                "compare_total_device_count": compare_total_device_count,
                "penetration_filters": {
                    "base": base_penetration_filters,
                    "compare": compare_penetration_filters,
                    "effective_base": effective_base_penetration,
                    "effective_compare": effective_compare_penetration,
                },
                "slice_diagnostics": self._slice_diagnostics,
            },
            "analysis_settings": analysis_settings,
            "calculation_mode": "strategy_aligned",
            "comparison_type": comparison_type
        }

    def _normalize_data_type(self, data: Union[pd.DataFrame, List[dict], None], source: str) -> pd.DataFrame:
        """
        Normalize data to DataFrame, handling different return types from fetch_daily_metrics_bulk_enhanced.

        Args:
            data: Data from fetcher (can be DataFrame, List[dict], or None)
            source: Data source identifier ('base' or 'compare')

        Returns:
            Normalized DataFrame
        """
        if isinstance(data, list):
            if data:
                df = pd.DataFrame(data)
                self.logger.debug(f"Converted {len(data)} {source} records from list to DataFrame")
                return df
            else:
                self.logger.debug(f"Empty list for {source} data, returning empty DataFrame")
                return pd.DataFrame()
        elif data is None:
            self.logger.debug(f"None data for {source}, returning empty DataFrame")
            return pd.DataFrame()
        elif isinstance(data, pd.DataFrame):
            return data
        else:
            self.logger.warning(f"Unexpected data type for {source}: {type(data)}")
            return pd.DataFrame()

    def _validate_data_separation(self, base_data: pd.DataFrame, compare_data: pd.DataFrame):
        """
        Validate that data is properly separated and tagged.

        Args:
            base_data: Base version data
            compare_data: Compare version data

        Raises:
            ValueError: If data separation is compromised
        """
        # Handle different input types
        if isinstance(base_data, list):
            base_data = pd.DataFrame(base_data) if base_data else pd.DataFrame()
        if isinstance(compare_data, list):
            compare_data = pd.DataFrame(compare_data) if compare_data else pd.DataFrame()

        if not base_data.empty and '_data_source' in base_data.columns:
            base_sources = base_data['_data_source'].unique()
            if len(base_sources) != 1 or base_sources[0] != 'base':
                self.logger.warning(f"⚠️ Base data contamination detected: sources={list(base_sources)}")

        if not compare_data.empty and '_data_source' in compare_data.columns:
            compare_sources = compare_data['_data_source'].unique()
            if len(compare_sources) != 1 or compare_sources[0] != 'compare':
                self.logger.warning(f"⚠️ Compare data contamination detected: sources={list(compare_sources)}")

    def _log_data_summary(self, base_data: pd.DataFrame, compare_data: pd.DataFrame,
                         base_version: str, compare_version: str):
        """
        Log enhanced data summary for debugging.

        Args:
            base_data: Base version data
            compare_data: Compare version data
            base_version: Base version identifier
            compare_version: Compare version identifier
        """
        base_sample = base_data.iloc[0].to_dict() if not base_data.empty else {}
        compare_sample = compare_data.iloc[0].to_dict() if not compare_data.empty else {}

        self.logger.info(
            "📊 [XfinityWifi_Tonnage DEBUG] Data fetched successfully",
            extra={
                "base_records": len(base_data),
                "compare_records": len(compare_data),
                "base_version": base_version,
                "compare_version": compare_version,
                "base_columns": list(base_data.columns) if not base_data.empty else [],
                "compare_columns": list(compare_data.columns) if not compare_data.empty else [],
                "has_parameters": ('parameters' in base_data.columns if not base_data.empty else False),
                "sample_parameters": (
                    list(base_sample.get('parameters', {}).keys())
                    if base_sample and 'parameters' in base_sample else "N/A"
                ),
                "platforms_in_data": (
                    list(base_data['platform'].unique())
                    if not base_data.empty and 'platform' in base_data.columns else "N/A"
                )
            }
        )

    def _extract_markers(self, base_data: pd.DataFrame, compare_data: pd.DataFrame) -> List[str]:
        """
        Extract unique markers from both datasets.
        Supports both nested parameters format and flat schema (like CIR).

        Args:
            base_data: Base version data
            compare_data: Compare version data

        Returns:
            List of unique marker names
        """
        markers = set()

        # Debug logging
        self.logger.info(f"[XfinityWifi DEBUG] _extract_markers called", extra={})
        self.logger.info(f"[XfinityWifi DEBUG] Base data shape: {base_data.shape if not base_data.empty else 'empty'}", extra={})
        self.logger.info(f"[XfinityWifi DEBUG] Base data columns: {list(base_data.columns) if not base_data.empty else 'N/A'}")
        self.logger.info(f"[XfinityWifi DEBUG] Compare data shape: {compare_data.shape if not compare_data.empty else 'empty'}", extra={})
        self.logger.info(f"[XfinityWifi DEBUG] Compare data columns: {list(compare_data.columns) if not compare_data.empty else 'N/A'}")

        # Determine schema type by checking columns
        use_flat_schema = False
        if not base_data.empty:
            # Check for flat schema columns (like CIR)
            if 'code' in base_data.columns or 'metric_path' in base_data.columns:
                use_flat_schema = True
        elif not compare_data.empty:
            if 'code' in compare_data.columns or 'metric_path' in compare_data.columns:
                use_flat_schema = True

        if use_flat_schema:
            # Flat schema extraction (like CIR)
            code_col = 'code' if 'code' in base_data.columns else 'metric_path'

            self.logger.info(f"[XfinityWifi DEBUG] Using flat schema with column '{code_col}'", extra={})

            # Extract from base data
            if not base_data.empty and code_col in base_data.columns:
                base_markers = base_data[code_col].unique()
                markers.update(base_markers)
                self.logger.info(f"[XfinityWifi DEBUG] Base data markers: {list(base_markers)[:5]}")

            # Extract from compare data
            if not compare_data.empty:
                code_col = 'code' if 'code' in compare_data.columns else 'metric_path'
                if code_col in compare_data.columns:
                    compare_markers = compare_data[code_col].unique()
                    markers.update(compare_markers)
                    self.logger.info(f"[XfinityWifi DEBUG] Compare data markers: {list(compare_markers)[:5]}")
        else:
            # Nested parameters format (original)
            # Extract from base data
            if not base_data.empty and 'parameters' in base_data.columns:
                for _, row in base_data.iterrows():
                    if isinstance(row['parameters'], dict):
                        markers.update(row['parameters'].keys())

            # Extract from compare data
            if not compare_data.empty and 'parameters' in compare_data.columns:
                for _, row in compare_data.iterrows():
                    if isinstance(row['parameters'], dict):
                        markers.update(row['parameters'].keys())

        return sorted(list(markers))

    def _prepare_filtered_dataset(
        self,
        data: pd.DataFrame,
        dataset_name: str,
        partner: Optional[str],
        penetration_filters: List[str],
        penetration_value: Optional[str],
        target_date: Optional[pd.Timestamp],
    ) -> pd.DataFrame:
        """Normalize dates and apply partner/penetration filters with diagnostics."""

        diagnostics: Dict[str, Any] = {
            "dataset": dataset_name,
            "rows_before": int(len(data)) if isinstance(data, pd.DataFrame) else 0,
            "partner": partner,
            "penetration_value": penetration_value,
            "penetration_filters": penetration_filters,
            "target_date": str(target_date.date()) if isinstance(target_date, pd.Timestamp) else None,
        }

        if data is None or (isinstance(data, pd.DataFrame) and data.empty):
            diagnostics.update({
                "status": "empty_input",
                "rows_after": 0,
            })
            self._slice_diagnostics.append(diagnostics)
            return pd.DataFrame()

        df = data.copy()

        # Normalize metrics_date column
        df, date_context = self._coerce_metrics_date_column(df)
        diagnostics.update(date_context)

        # Apply partner filter when possible
        df, partner_context = self._apply_partner_filter(df, partner)
        diagnostics["partner_filter"] = partner_context

        # Apply penetration filters - no fallback
        df, penetration_context = self._apply_penetration_filter(
            df,
            penetration_filters,
            dataset_name,
            penetration_value,
        )
        diagnostics.update(penetration_context)
        diagnostics["rows_after"] = int(len(df))

        self._slice_diagnostics.append(diagnostics)

        return df

    def _coerce_metrics_date_column(self, df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """Ensure metrics_date column is timezone-naive Timestamp and drop NaT rows."""

        context: Dict[str, Any] = {
            "metrics_date_present": 'metrics_date' in df.columns,
        }

        if 'metrics_date' not in df.columns or df.empty:
            context["rows_after_date_coercion"] = int(len(df))
            if 'metrics_date' not in df.columns:
                context["missing_metrics_date"] = True
            return df, context

        coerced = pd.to_datetime(df['metrics_date'], errors='coerce')
        if hasattr(coerced, 'dt'):
            try:
                coerced = coerced.dt.tz_localize(None)
            except (TypeError, AttributeError):
                pass
        df = df.copy()
        df['metrics_date'] = coerced
        before_drop = len(df)
        df = df[df['metrics_date'].notna()]
        if not df.empty:
            df['metrics_date'] = df['metrics_date'].dt.normalize()

        context["rows_after_date_coercion"] = int(len(df))
        context["rows_dropped_due_to_nat"] = int(before_drop - len(df))

        return df, context

    def _apply_partner_filter(self, df: pd.DataFrame, partner: Optional[str]) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """Filter DataFrame by partner when partner column exists."""

        context: Dict[str, Any] = {
            "applied": False,
            "rows_before": int(len(df)),
        }

        if not partner or df.empty:
            context["reason"] = "no_partner" if not partner else "empty_df"
            context["rows_after"] = int(len(df))
            return df, context

        partner_columns = [col for col in df.columns if col.lower() == 'partner']
        if not partner_columns:
            context["reason"] = "column_missing"
            context["rows_after"] = int(len(df))
            return df, context

        column = partner_columns[0]
        mask = df[column].astype(str).str.lower() == partner
        filtered = df[mask]

        context.update({
            "applied": True,
            "column": column,
            "rows_after": int(len(filtered)),
        })

        if filtered.empty:
            self.logger.warning(
                "XfinityWifi_Tonnage: Partner filter removed all rows",
                extra={
                    "dataset": column,
                    "partner": partner,
                }
            )

        return filtered, context

    def _apply_penetration_filter(
        self,
        df: pd.DataFrame,
        penetration_filters: List[str],
        dataset_name: str,
        penetration_value: Optional[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """Filter by penetration - no fallback to general_population."""

        context: Dict[str, Any] = {
            "available_penetrations": (
                df['xconf_group'].dropna().unique().tolist() if 'xconf_group' in df.columns else "missing_column"
            ),
            "filters_applied": penetration_filters or [],
        }

        if df.empty or not penetration_filters or 'xconf_group' not in df.columns:
            context["reason"] = "no_filter_applied"
            return df, context

        mask = df['xconf_group'].isin(penetration_filters)
        filtered = df[mask]

        if filtered.empty:
            self.logger.warning(
                "XfinityWifi_Tonnage: No data after penetration filter",
                extra={
                    "dataset": dataset_name,
                    "requested_penetration": penetration_value,
                    "filters": penetration_filters,
                    "available": context["available_penetrations"],
                }
            )

        return filtered, context

    def _coerce_timestamp(self, value: Any) -> Optional[pd.Timestamp]:
        """Coerce various timestamp inputs to pandas Timestamp without timezone."""

        if value in (None, ""):
            return None

        if isinstance(value, pd.Timestamp):
            return value.tz_localize(None) if value.tzinfo else value

        if isinstance(value, datetime):
            ts = pd.Timestamp(value)
            return ts.tz_localize(None) if ts.tzinfo else ts

        try:
            ts = pd.to_datetime(value, errors='coerce')
        except Exception:
            return None

        if pd.isna(ts):
            return None

        return ts.tz_localize(None) if getattr(ts, 'tzinfo', None) else ts

    def _calculate_marker_metrics(self,
                                 marker: str,
                                 base_data: pd.DataFrame,
                                 compare_data: pd.DataFrame,
                                 base_version: str,
                                 compare_version: str,
                                 base_version_date: datetime,
                                 compare_version_date: datetime,
                                 compare_date: datetime,
                                 base_total_device_count: int,
                                 compare_total_device_count: int,
                                 release_type: str) -> Optional[Dict[str, Any]]:
        """
        Calculate metrics for a specific marker.

        Args:
            marker: Marker/parameter name
            base_data: Base version data
            compare_data: Compare version data
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version deployment date
            compare_version_date: Compare version deployment date
            compare_date: Target comparison date
            base_total_device_count: Total devices for base version
            compare_total_device_count: Total devices for compare version
            release_type: Release type (pre/post)

        Returns:
            Dict with marker metrics or None if no data
        """
        base_version_date = base_version_date or compare_date
        compare_version_date = compare_version_date or compare_date

        # Calculate historical statistics for base version
        stats = self._calculate_statistical_metrics(
            data=base_data,
            marker=marker,
            version_date=base_version_date,
            total_device_count=base_total_device_count
        )

        # Calculate affected counts
        if release_type == 'pre':
            # Pre-release: Average over window
            base_affected = self._calculate_average_affected_count(
                data=base_data,
                marker=marker,
                start_date=base_version_date,
                window_days=self.affected_window_days
            )
            compare_affected = self._calculate_average_affected_count(
                data=compare_data,
                marker=marker,
                start_date=compare_version_date,
                window_days=self.affected_window_days
            )
            base_percentiles = self._calculate_average_percentiles(base_data, marker, base_version_date, self.affected_window_days)
            compare_percentiles = self._calculate_average_percentiles(compare_data, marker, compare_version_date, self.affected_window_days)
        else:
            # Post-release: Single day counts
            base_affected = self._get_single_day_count(
                data=base_data,
                marker=marker,
                target_date=base_version_date
            )
            compare_affected = self._get_single_day_count(
                data=compare_data,
                marker=marker,
                target_date=compare_version_date
            )
            base_percentiles = self._get_single_day_percentiles(base_data, marker, base_version_date)
            compare_percentiles = self._get_single_day_percentiles(compare_data, marker, compare_version_date)

        # Map metrics_average directly from daily_metrics if available
        # These are not percentages but raw metrics_average values that need to be mapped directly
        base_metrics_avg = self._get_metrics_average(base_data, marker, base_version_date)
        compare_metrics_avg = self._get_metrics_average(compare_data, marker, compare_version_date)

        # Use metrics_average directly if available, otherwise calculate from counts
        if base_metrics_avg is not None:
            base_percentage = base_metrics_avg  # Direct mapping, not a percentage
        else:
            base_percentage = (base_affected / base_total_device_count * 100) if base_total_device_count > 0 else 0.0

        if compare_metrics_avg is not None:
            compare_percentage = compare_metrics_avg  # Direct mapping, not a percentage
        else:
            compare_percentage = (compare_affected / compare_total_device_count * 100) if compare_total_device_count > 0 else 0.0

        # Calculate relative difference using sentinel value for undefined cases
        # Matches unscheduled_reboots/wifi_blaster pattern for consistency across features
        # (Issue #9 fix)
        if base_percentage > 0:
            difference = ((compare_percentage - base_percentage) / base_percentage) * 100
            difference_raw = difference / 100
        else:
            # Sentinel value -9999.0 indicates mathematically undefined relative change
            # (infinite increase when base=0 but compare>0)
            difference = -9999.0 if compare_percentage > 0 else 0.0
            difference_raw = difference / 100

        return {
            "marker": marker,
            "base_version": base_version,
            "compare_version": compare_version,
            "base_affected_count": int(base_affected),
            "compare_affected_count": int(compare_affected),
            "base_total_device_count": base_total_device_count,
            "compare_total_devices": compare_total_device_count,
            "base_metrics": round(base_percentage, 4),
            "compare_metrics": round(compare_percentage, 4),
            "base_percentage": round(base_percentage, 4),
            "compare_percentage": round(compare_percentage, 4),
            "difference": difference,
            "difference_raw": difference_raw,
            "moving_average": round(stats['moving_average'], 4),
            "std_dev": round(stats['std_dev'], 4),
            "base_moving_average": round(stats['moving_average'], 4),
            "base_standard_deviation": round(stats['std_dev'], 4),
            "comparison_type": "Date Wise Comparison",
            "base_25_percentile": round(float(base_percentiles.get('metrics_25_percentile', 0.0)), 4),
            "base_50_percentile": round(float(base_percentiles.get('metrics_50_percentile', 0.0)), 4),
            "base_75_percentile": round(float(base_percentiles.get('metrics_75_percentile', 0.0)), 4),
            "base_90_percentile": round(float(base_percentiles.get('metrics_90_percentile', 0.0)), 4),
            "base_95_percentile": round(float(base_percentiles.get('metrics_95_percentile', 0.0)), 4),
            "base_99_percentile": round(float(base_percentiles.get('metrics_99_percentile', 0.0)), 4),
            "compare_25_percentile": round(float(compare_percentiles.get('metrics_25_percentile', 0.0)), 4),
            "compare_50_percentile": round(float(compare_percentiles.get('metrics_50_percentile', 0.0)), 4),
            "compare_75_percentile": round(float(compare_percentiles.get('metrics_75_percentile', 0.0)), 4),
            "compare_90_percentile": round(float(compare_percentiles.get('metrics_90_percentile', 0.0)), 4),
            "compare_95_percentile": round(float(compare_percentiles.get('metrics_95_percentile', 0.0)), 4),
            "compare_99_percentile": round(float(compare_percentiles.get('metrics_99_percentile', 0.0)), 4)
        }

    def _calculate_statistical_metrics(self,
                                      data: pd.DataFrame,
                                      marker: str,
                                      version_date: datetime,
                                      total_device_count: int) -> Dict[str, float]:
        """
        Calculate moving average and standard deviation for a marker.
        Supports both nested and flat schema.

        Args:
            data: Daily metrics data
            marker: Marker name
            version_date: Version deployment date
            total_device_count: Total device count

        Returns:
            Dict with moving_average and std_dev (as percentages)
        """
        if data.empty or total_device_count == 0:
            return {"moving_average": 0.0, "std_dev": 0.0}

        # Calculate window boundaries
        window_end = version_date
        window_start = window_end - timedelta(days=self.statistical_window_days)

        # Convert metrics_date to datetime if it's not already
        if 'metrics_date' in data.columns and not data.empty:
            data['metrics_date'] = pd.to_datetime(data['metrics_date'])

        # Filter data for window
        try:
            mask = (data['metrics_date'] >= window_start) & (data['metrics_date'] <= window_end)
            window_data = data[mask]
        except TypeError as e:
            self.logger.error(f"Type error in date comparison: {e}", extra={})
            self.logger.error(f"  metrics_date dtype: {data['metrics_date'].dtype if 'metrics_date' in data.columns else 'N/A'}", extra={})
            self.logger.error(f"  window_start type: {type(window_start)}, value: {window_start}")
            self.logger.error(f"  window_end type: {type(window_end)}, value: {window_end}")
            if not data.empty and 'metrics_date' in data.columns:
                self.logger.error(f"  Sample metrics_date: {data['metrics_date'].iloc[0]}, type: {type(data['metrics_date'].iloc[0])}")
            raise

        if window_data.empty:
            return {"moving_average": 0.0, "std_dev": 0.0}

        # Determine schema type
        use_flat_schema = 'code' in window_data.columns or 'metric_path' in window_data.columns

        # Extract daily counts for marker
        daily_values = []

        if use_flat_schema:
            # Flat schema (like CIR)
            code_col = 'code' if 'code' in window_data.columns else 'metric_path'
            count_col = 'count' if 'count' in window_data.columns else 'device_reported'

            # Filter to specific marker
            marker_data = window_data[window_data[code_col] == marker]

            if not marker_data.empty:
                # Group by date and calculate percentage for each day
                daily_data = marker_data.groupby(marker_data['metrics_date'].dt.date)[count_col].sum()
                daily_percentages = (daily_data / total_device_count) * 100
                daily_values = daily_percentages.tolist()
        else:
            # Nested parameters format (original)
            for _, row in window_data.iterrows():
                if isinstance(row.get('parameters'), dict) and marker in row['parameters']:
                    metrics = row['parameters'][marker].get('metrics', {})
                    count = metrics.get('device_reported', 0)
                    percentage = (count / total_device_count * 100) if total_device_count > 0 else 0.0
                    daily_values.append(percentage)

        if not daily_values:
            return {"moving_average": 0.0, "std_dev": 0.0}

        # Calculate statistics on percentages
        return {
            "moving_average": float(np.mean(daily_values)),
            "std_dev": float(np.std(daily_values)) if len(daily_values) > 1 else 0.0
        }

    def _calculate_average_affected_count(self,
                                         data: pd.DataFrame,
                                         marker: str,
                                         start_date: datetime,
                                         window_days: int) -> float:
        """
        Calculate average affected count over a time window (for pre-release).
        Supports both nested and flat schema.

        Args:
            data: Daily metrics data
            marker: Marker name
            start_date: Window start date
            window_days: Number of days in window

        Returns:
            Average affected count
        """
        if data.empty:
            return 0.0

        # Convert metrics_date to datetime if it's not already
        if 'metrics_date' in data.columns and not data.empty:
            data['metrics_date'] = pd.to_datetime(data['metrics_date'])

        # Calculate window
        window_end = start_date + timedelta(days=window_days)
        try:
            mask = (data['metrics_date'] >= start_date) & (data['metrics_date'] < window_end)
            window_data = data[mask]
        except TypeError as e:
            self.logger.error(f"Type error in _calculate_average_affected_count: {e}", extra={})
            self.logger.error(f"  metrics_date dtype: {data['metrics_date'].dtype if 'metrics_date' in data.columns else 'N/A'}", extra={})
            self.logger.error(f"  start_date type: {type(start_date)}, value: {start_date}")
            self.logger.error(f"  window_end type: {type(window_end)}, value: {window_end}")
            if not data.empty and 'metrics_date' in data.columns:
                self.logger.error(f"  Sample metrics_date: {data['metrics_date'].iloc[0]}, type: {type(data['metrics_date'].iloc[0])}")
            raise

        if window_data.empty:
            return 0.0

        # Determine schema type
        use_flat_schema = 'code' in window_data.columns or 'metric_path' in window_data.columns

        # Collect daily counts
        daily_counts = []

        if use_flat_schema:
            # Flat schema (like CIR)
            code_col = 'code' if 'code' in window_data.columns else 'metric_path'
            count_col = 'count' if 'count' in window_data.columns else 'device_reported'

            # Filter to specific marker
            marker_data = window_data[window_data[code_col] == marker]

            if not marker_data.empty:
                # Group by date and get daily counts
                daily_data = marker_data.groupby(marker_data['metrics_date'].dt.date)[count_col].sum()
                daily_counts = daily_data.tolist()
        else:
            # Nested parameters format (original)
            for _, row in window_data.iterrows():
                if isinstance(row.get('parameters'), dict) and marker in row['parameters']:
                    metrics = row['parameters'][marker].get('metrics', {})
                    count = metrics.get('device_reported', 0)
                    daily_counts.append(count)

        if not daily_counts:
            return 0.0

        # Return average
        return float(np.mean(daily_counts))

    def _get_single_day_count(self,
                             data: pd.DataFrame,
                             marker: str,
                             target_date: datetime) -> int:
        """
        Get single day count for a marker (for post-release).
        Supports both nested and flat schema.

        Args:
            data: Daily metrics data
            marker: Marker name
            target_date: Target date

        Returns:
            Count for the specific day
        """
        if data.empty:
            return 0

        if target_date is None:
            return 0

        # Filter for specific date
        mask = data['metrics_date'] == target_date
        day_data = data[mask]

        if day_data.empty:
            return 0

        # Determine schema type
        use_flat_schema = 'code' in day_data.columns or 'metric_path' in day_data.columns

        if use_flat_schema:
            # Flat schema (like CIR)
            code_col = 'code' if 'code' in day_data.columns else 'metric_path'
            count_col = 'count' if 'count' in day_data.columns else 'device_reported'

            # Filter to specific marker and sum counts
            marker_data = day_data[day_data[code_col] == marker]
            if not marker_data.empty:
                return int(marker_data[count_col].sum())
        else:
            # Nested parameters format (original)
            for _, row in day_data.iterrows():
                if isinstance(row.get('parameters'), dict) and marker in row['parameters']:
                    metrics = row['parameters'][marker].get('metrics', {})
                    return int(metrics.get('device_reported', 0))

        return 0

    def _get_single_day_percentiles(self, data: pd.DataFrame, marker: str, target_date: datetime) -> Dict[str, float]:
        if data.empty or target_date is None:
            return {}
        mask = data['metrics_date'] == target_date
        day_data = data[mask]
        if day_data.empty:
            return {}
        code_col = 'code' if 'code' in day_data.columns else 'metric_path'
        marker_data = day_data[day_data[code_col] == marker] if code_col in day_data.columns else day_data
        fields = ['metrics_25_percentile','metrics_50_percentile','metrics_75_percentile','metrics_90_percentile','metrics_95_percentile','metrics_99_percentile']
        result: Dict[str, float] = {}
        for f in fields:
            if f in marker_data.columns and not marker_data[f].dropna().empty:
                result[f] = float(marker_data[f].dropna().iloc[0])
        return result

    def _calculate_average_percentiles(self, data: pd.DataFrame, marker: str, start_date: datetime, window_days: int) -> Dict[str, float]:
        if data.empty or start_date is None:
            return {}
        window_end = start_date + timedelta(days=window_days)
        try:
            mask = (data['metrics_date'] >= start_date) & (data['metrics_date'] < window_end)
            window_data = data[mask]
        except Exception:
            return {}
        code_col = 'code' if 'code' in window_data.columns else 'metric_path'
        marker_data = window_data[window_data[code_col] == marker] if code_col in window_data.columns else window_data
        fields = ['metrics_25_percentile','metrics_50_percentile','metrics_75_percentile','metrics_90_percentile','metrics_95_percentile','metrics_99_percentile']
        result: Dict[str, float] = {}
        for f in fields:
            if f in marker_data.columns:
                vals = marker_data.groupby('metrics_date')[f].mean().dropna()
                if not vals.empty:
                    result[f] = float(vals.mean())
        return result

    def _get_metrics_average(self,
                            data: pd.DataFrame,
                            marker: str,
                            target_date: datetime) -> Optional[float]:
        """
        Get metrics_average value from daily_metrics data if available.
        This follows the pattern from all_issues_error_compare of using pre-calculated percentages.

        Args:
            data: Daily metrics data
            marker: Marker name (for flat schema)
            target_date: Target date

        Returns:
            metrics_average value if available, None otherwise
        """
        if data.empty:
            return None

        if target_date is None:
            return None

        # Filter for specific date
        mask = data['metrics_date'] == target_date
        day_data = data[mask]

        if day_data.empty:
            return None

        # Check if metrics_average field exists
        if 'metrics_average' not in day_data.columns:
            return None

        # Determine schema type
        use_flat_schema = 'code' in day_data.columns or 'metric_path' in day_data.columns

        if use_flat_schema:
            # Flat schema - filter by marker/code
            code_col = 'code' if 'code' in day_data.columns else 'metric_path'
            marker_data = day_data[day_data[code_col] == marker]

            if not marker_data.empty and 'metrics_average' in marker_data.columns:
                # Get the metrics_average value
                metrics_avg = marker_data['metrics_average'].iloc[0]
                if pd.notna(metrics_avg):
                    return float(metrics_avg)
        else:
            # For nested schema, metrics_average might be at document level
            # or within parameters - check both
            if not day_data.empty:
                # Document-level metrics_average
                metrics_avg = day_data['metrics_average'].iloc[0]
                if pd.notna(metrics_avg):
                    return float(metrics_avg)

        return None

    # Backward compatibility method (delegates to calculate_metrics_separated)
    def calculate_metrics(self, **kwargs) -> Dict[str, Any]:
        """
        Legacy entry point that delegates to calculate_metrics_separated.
        Maintains backward compatibility with pipeline calls.
        """
        # For legacy calls, raw_data contains both versions
        raw_data = kwargs.get('raw_data') or kwargs.get('buffered_data')

        if raw_data is not None:
            # Split data by version for separated processing
            base_version = kwargs.get('base_version')
            compare_version = kwargs.get('compare_version')

            # Simple split based on version field
            if isinstance(raw_data, pd.DataFrame) and not raw_data.empty:
                # Try to identify version field
                version_field = None
                if 'attributes.imageName' in raw_data.columns:
                    version_field = 'attributes.imageName'
                elif 'version' in raw_data.columns:
                    version_field = 'version'
                elif 'all_fields' in raw_data.columns:
                    version_field = 'all_fields'

                if version_field:
                    base_data = raw_data[raw_data[version_field] == base_version].copy()
                    compare_data = raw_data[raw_data[version_field] == compare_version].copy()
                    base_data['_data_source'] = 'base'
                    compare_data['_data_source'] = 'compare'
                else:
                    # Fallback: tag with source if not already tagged
                    base_data = raw_data.copy()
                    compare_data = raw_data.copy()
                    base_data['_data_source'] = 'base'
                    compare_data['_data_source'] = 'compare'
            else:
                base_data = pd.DataFrame()
                compare_data = pd.DataFrame()

            # Call separated method
            return self.calculate_metrics_separated(
                base_data=base_data,
                compare_data=compare_data,
                base_version=kwargs.get('base_version'),
                compare_version=kwargs.get('compare_version'),
                base_version_date=kwargs.get('base_version_date'),
                compare_version_date=kwargs.get('compare_version_date'),
                compare_date=kwargs.get('compare_date'),
                partner=kwargs.get('partner'),
                platform=kwargs.get('platform'),
                vtc_entry=kwargs.get('vtc_entry'),
                pipeline_parameters=kwargs.get('pipeline_parameters')
            )
        else:
            self.logger.error("No data provided to calculate_metrics", extra={})
            pipeline_parameters = kwargs.get('pipeline_parameters', {}) or {}
            vtc_entry = kwargs.get('vtc_entry')
            return {
                "status": "error",
                "raw_details": [],
                "vtc_entry": vtc_entry,
                "analysis_settings": {
                    "statistical_window_days": pipeline_parameters.get('statistical_analysis_window'),
                    "affected_window_days": pipeline_parameters.get('affected_device_count_window'),
                    "temporal_config": pipeline_parameters.get('comparison_temporal_config')
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": pipeline_parameters.get(
                    'comparison_type',
                    vtc_entry.get('comparison_type', 'Date Wise Comparison') if isinstance(vtc_entry, dict) else 'Date Wise Comparison'
                )
            }
