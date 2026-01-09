"""
Handles all metric calculations for Pod Offline analysis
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
from typing import Dict, Any, Optional, List, Tuple
from ...observability.performance_profiler import profile_operation

from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets
from src.utils.logger import logger as powertools_logger

class PodOfflineMetricsCalculator:
    """Handles all metric calculations for Pod Offline analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize PodOfflineMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @profile_operation("metrics_calculation", metadata={"component": "pod_offline_calculator"})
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
            self.logger.info(f"Pod Offline: Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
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
            self.logger.warning(f"Pod Offline: Using legacy time_window format: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        else:
            # No time window config at all - use defaults
            self.affected_window_days = 60 if release_type == 'pre' else 1
            self.statistical_window_days = 15
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"Pod Offline: No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        # Normalize analytic dates
        compare_date_ts = self._coerce_timestamp(compare_date)
        base_version_date_ts = self._coerce_timestamp(base_version_date)
        compare_version_date_ts = self._coerce_timestamp(compare_version_date)

        if compare_date_ts is None:
            compare_date_ts = base_version_date_ts

        partner_normalized = self._normalize_partner(partner)

        penetration_context: Dict[str, Any] = {}
        if isinstance(pipeline_parameters, dict):
            provided_filters = pipeline_parameters.get('penetration_filters')
            if isinstance(provided_filters, dict):
                penetration_context = provided_filters.copy()

        strategy_metadata = None
        if not penetration_context and isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

        if not penetration_context:
            penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)

        base_filters = penetration_context.get('base_filters') or penetration_context.get('base') or []
        compare_filters = penetration_context.get('compare_filters') or penetration_context.get('compare') or base_filters

        penetration_filters = {
            'base': base_filters,
            'compare': compare_filters,
            'effective_base': penetration_context.get('effective_base_penetration') or penetration_context.get('effective_base'),
            'effective_compare': penetration_context.get('effective_compare_penetration') or penetration_context.get('effective_compare'),
        }

        self.logger.info(
            "Pod Offline: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": penetration_context.get('effective_base_penetration') or penetration_context.get('effective_base'),
                "effective_compare": penetration_context.get('effective_compare_penetration') or penetration_context.get('effective_compare'),
                "comparison_type": penetration_context.get('comparison_type') or (vtc_entry.get('comparison_type') if vtc_entry else None),
            },
        )

        data_frame = self._ensure_dataframe(raw_data)
        if data_frame.empty:
            self.logger.warning("Pod Offline: No data available for analysis window", extra={})
            return self._build_no_data_result(
                message="No data available for analysis window",
                base_date=self._format_date(base_version_date_ts),
                compare_date=self._format_date(compare_version_date_ts or compare_date_ts),
                penetration_filters=penetration_filters,
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        data_frame, date_context = self._coerce_metrics_date_column(data_frame)

        base_day_data = self._filter_version_day_data(
            data_frame,
            version=base_version,
            target_date=base_version_date_ts or compare_date_ts,
            partner=partner_normalized,
            penetration_filters=base_filters,
        )

        compare_day_data = self._filter_version_day_data(
            data_frame,
            version=compare_version,
            target_date=compare_version_date_ts or compare_date_ts,
            partner=partner_normalized,
            penetration_filters=compare_filters,
        )

        historical_data = self._filter_historical_data(
            data_frame,
            version=base_version,
            anchor_date=base_version_date_ts or compare_date_ts,
            window_days=getattr(self, 'statistical_window_days', 15),
            partner=partner_normalized,
            penetration_filters=base_filters,
        )

        if base_day_data.empty or compare_day_data.empty:
            message = "No base or compare data after filtering"
            self.logger.warning(
                message,
                extra={
                    'base_rows': len(base_day_data),
                    'compare_rows': len(compare_day_data),
                    'base_filters': base_filters,
                    'compare_filters': compare_filters,
                    'partner': partner_normalized,
                },
            )
            return self._build_no_data_result(
                message=message,
                base_date=self._format_date(base_version_date_ts),
                compare_date=self._format_date(compare_version_date_ts or compare_date_ts),
                penetration_filters=penetration_filters,
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        base_total_device_count = self._calculate_total_device_count(base_day_data)
        compare_total_device_count = self._calculate_total_device_count(compare_day_data)

        if base_total_device_count == 0 or compare_total_device_count == 0:
            message = "Zero device counts after Gate Wise filtering"
            self.logger.warning(
                message,
                extra={
                    'base_total_device_count': base_total_device_count,
                    'compare_total_device_count': compare_total_device_count,
                    'base_filters': base_filters,
                    'compare_filters': compare_filters,
                },
            )
            return self._build_no_data_result(
                message=message,
                base_date=self._format_date(base_version_date_ts),
                compare_date=self._format_date(compare_version_date_ts or compare_date_ts),
                penetration_filters={
                    'base': base_filters,
                    'compare': compare_filters,
                },
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )
        
        # Calculate total data days available
        total_data_days = 0
        if 'metrics_date' in data_frame.columns:
            total_data_days = data_frame['metrics_date'].dropna().nunique()

        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            data_frame,
            base_day_data,
            base_version,
            vtc_entry,
            base_version_date_ts or compare_date_ts,
        )
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Debug: Log summary of base_historical_stats
        if base_historical_stats:
            codes_with_nonzero_std = [code for code, stats in base_historical_stats.items() if stats.get('standard_deviation', 0) > 0]
            codes_with_zero_std = [code for code, stats in base_historical_stats.items() if stats.get('standard_deviation', 0) == 0]
            self.logger.info(f"Pod Offline HISTORICAL_STATS_SUMMARY: total_codes={len(base_historical_stats)}, "
                           f"with_nonzero_std={len(codes_with_nonzero_std)}, with_zero_std={len(codes_with_zero_std)}")
            if codes_with_nonzero_std:
                self.logger.info(f"Pod Offline CODES_WITH_NONZERO_STD: {codes_with_nonzero_std[:5]}", extra={})
            if codes_with_zero_std[:5]:
                self.logger.info(f"Pod Offline SAMPLE_CODES_WITH_ZERO_STD: {codes_with_zero_std[:5]}", extra={})
        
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
                self.logger.debug(f"Pod Offline: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                
            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(f"Pod Offline: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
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
        
        def _build_slice_diag(name: str, frame: Optional[pd.DataFrame], window: Optional[int] = None) -> Dict[str, Any]:
            rows = int(len(frame)) if frame is not None else 0
            unique_codes = (
                int(frame['code'].nunique())
                if frame is not None and not frame.empty and 'code' in frame.columns
                else 0
            )

            diag = {
                'dataset': name,
                'rows': rows,
                'unique_codes': unique_codes,
            }
            if window is not None:
                diag['window_days'] = int(window)
            return diag

        slice_diagnostics = [
            _build_slice_diag(
                'base_day',
                base_day_data,
                60 if release_type == 'pre' else 1,
            ),
            _build_slice_diag('compare_day', compare_day_data, 1),
            _build_slice_diag(
                'historical_window',
                historical_data,
                getattr(self, 'statistical_window_days', 15),
            ),
        ]

        comparison_type = pipeline_parameters.get('comparison_type', 'Date Wise Comparison')
        analysis_settings = {
            'statistical_window_days': getattr(self, 'statistical_window_days', 15),
            'affected_window_days': getattr(self, 'affected_window_days', 60 if release_type == 'pre' else 1),
            'temporal_config': pipeline_parameters.get('comparison_temporal_config'),
        }

        return {
            'status': 'success',
            'raw_details': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_version': base_version,
            'compare_version': compare_version,
            'analysis_days_available': total_data_days,
            'analysis_settings': analysis_settings,
            'calculation_mode': 'strategy_aligned',
            'comparison_type': comparison_type,
            'metadata': {
                'penetration_filters': penetration_filters,
                'slice_context': {
                    'base_rows': len(base_day_data),
                    'compare_rows': len(compare_day_data),
                    'historical_rows': len(historical_data) if isinstance(historical_data, pd.DataFrame) else 0,
                },
                'slice_diagnostics': slice_diagnostics,
            },
            'vtc_entry': vtc_entry or {},
        }

    def calculate_metrics_separated(
        self,
        *,
        base_raw_data: Optional[pd.DataFrame],
        base_statistical_data: Optional[pd.DataFrame],
        compare_raw_data: Optional[pd.DataFrame],
        base_version: str,
        compare_version: str,
        base_version_date: Any,
        compare_version_date: Any,
        compare_date: Any,
        partner: Optional[str],
        vtc_entry: Dict[str, Any],
        pipeline_parameters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Accept pre-filtered coordinator slices and delegate to legacy calculator."""

        frames: List[pd.DataFrame] = []

        for label, frame in (
            ("base", base_raw_data),
            ("compare", compare_raw_data),
            ("base_statistical", base_statistical_data),
        ):
            df = self._ensure_dataframe(frame)
            if df.empty:
                continue
            prepared = df.copy()
            data_source = "base" if label.startswith("base") else "compare"
            if "_data_source" not in prepared.columns:
                prepared["_data_source"] = data_source
            frames.append(prepared)

        combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if not combined.empty:
            combined = combined.drop_duplicates()

        merged_parameters = dict(pipeline_parameters or {})

        return self.calculate_metrics(
            raw_data=combined,
            base_version=base_version,
            compare_version=compare_version,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            compare_date=compare_date,
            partner=partner,
            vtc_entry=vtc_entry,
            pipeline_parameters=merged_parameters,
        )

    def _ensure_dataframe(self, data: Optional[Any]) -> pd.DataFrame:
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data) if data else pd.DataFrame()
        if isinstance(data, dict):
            return pd.DataFrame([data])
        if data is None:
            return pd.DataFrame()
        return pd.DataFrame(data)

    def _coerce_metrics_date_column(self, df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {'metrics_date_present': 'metrics_date' in df.columns}

        if 'metrics_date' not in df.columns:
            context['rows_after_date_coercion'] = len(df)
            return df, context

        coerced = pd.to_datetime(df['metrics_date'], errors='coerce')
        try:
            coerced = coerced.dt.tz_localize(None)
        except (AttributeError, TypeError):
            pass

        working = df.copy()
        working['metrics_date'] = coerced
        before = len(working)
        working = working[working['metrics_date'].notna()]
        if not working.empty:
            working['metrics_date'] = working['metrics_date'].dt.normalize()

        context['rows_after_date_coercion'] = len(working)
        context['rows_dropped_due_to_nat'] = before - len(working)
        return working, context

    def _filter_version_day_data(
        self,
        df: pd.DataFrame,
        *,
        version: Optional[str],
        target_date: Optional[pd.Timestamp],
        partner: Optional[str],
        penetration_filters: List[str],
    ) -> pd.DataFrame:
        if df.empty or version is None:
            return pd.DataFrame()

        working = df.copy()
        version_column = 'all_fields' if 'all_fields' in working.columns else 'version' if 'version' in working.columns else None
        if version_column is None:
            return pd.DataFrame()

        working = working[working[version_column] == version]
        if working.empty:
            return working

        target_ts = self._coerce_timestamp(target_date)
        if target_ts is not None and 'metrics_date' in working.columns:
            working = working[working['metrics_date'] == target_ts.normalize()]

        if partner and 'partner' in working.columns:
            working = working[working['partner'].astype(str).str.lower() == partner]

        working = self._apply_penetration_filter(working, penetration_filters)
        return working

    def _filter_historical_data(
        self,
        df: pd.DataFrame,
        *,
        version: Optional[str],
        anchor_date: Optional[pd.Timestamp],
        window_days: int,
        partner: Optional[str],
        penetration_filters: List[str],
    ) -> pd.DataFrame:
        if df.empty or version is None:
            return pd.DataFrame()

        working = df.copy()
        version_column = 'all_fields' if 'all_fields' in working.columns else 'version' if 'version' in working.columns else None
        if version_column is None:
            return pd.DataFrame()

        anchor_ts = self._coerce_timestamp(anchor_date)
        if anchor_ts is None or 'metrics_date' not in working.columns:
            return pd.DataFrame()

        start_date = anchor_ts - timedelta(days=max(window_days, 1))
        working = working[
            (working[version_column] == version)
            & (working['metrics_date'] < anchor_ts)
            & (working['metrics_date'] >= start_date)
        ]

        if partner and 'partner' in working.columns:
            working = working[working['partner'].astype(str).str.lower() == partner]

        working = self._apply_penetration_filter(working, penetration_filters)

        if working.empty:
            self._window_summary = None
            return working

        total_unique_days = working['metrics_date'].nunique()
        total_records = len(working)
        date_range = f"{working['metrics_date'].min()} to {working['metrics_date'].max()}"

        daily_stats = working.groupby('metrics_date').agg({
            'code': 'nunique',
            'metrics_date': 'count',
        }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})

        daily_breakdown = {
            date.strftime('%Y-%m-%d'): {
                'records': int(stats['total_records']),
                'error_codes': int(stats['error_codes']),
            }
            for date, stats in daily_stats.iterrows()
        }

        self._window_summary = {
            'unique_days': int(total_unique_days),
            'total_records': int(total_records),
            'date_range': date_range,
            'daily_breakdown': daily_breakdown,
        }

        return working

    def _apply_penetration_filter(self, df: pd.DataFrame, filters: List[str]) -> pd.DataFrame:
        if df.empty or not filters:
            return df

        if 'xconf_group' not in df.columns:
            return df

        normalized_filters = {str(value).lower() for value in filters if value}
        if not normalized_filters:
            return df

        series = df['xconf_group'].astype(str).str.lower()
        return df[series.isin(normalized_filters)]

    def _calculate_total_device_count(self, df: pd.DataFrame) -> int:
        if df is None or df.empty:
            return 0

        candidate_columns = [
            'total_devices',
            'total_device_count',
            'metrics_total',
            'total_count',
            'device_reported',
            'count',
        ]

        for column in candidate_columns:
            if column not in df.columns:
                continue
            series = pd.to_numeric(df[column], errors='coerce').dropna()
            if series.empty:
                continue
            value = int(series.max()) if series.nunique() > 1 else int(series.iloc[0])
            if value > 0:
                return value
        return 0

    def _format_date(self, value: Optional[pd.Timestamp]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, pd.Timestamp):
            return value.strftime('%Y-%m-%d')
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d')
        return str(value)

    def _normalize_partner(self, partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_str = str(partner).strip().lower()
        return partner_str or None

    def _build_no_data_result(
        self,
        *,
        message: str,
        base_date: Optional[str],
        compare_date: Optional[str],
        penetration_filters: Dict[str, List[str]],
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        statistical_window = getattr(self, 'statistical_window_days', 15)
        affected_window = getattr(self, 'affected_window_days', 1)
        comparison_type = (pipeline_parameters or {}).get('comparison_type', 'Date Wise Comparison')

        return {
            'status': 'no_data',
            'raw_details': [],
            'analysis_settings': {
                'statistical_window_days': statistical_window,
                'affected_window_days': affected_window,
                'temporal_config': (pipeline_parameters or {}).get('comparison_temporal_config'),
            },
            'calculation_mode': 'strategy_aligned',
            'comparison_type': comparison_type,
            'metadata': {
                'penetration_filters': penetration_filters,
                'base_version_date': base_date,
                'compare_version_date': compare_date,
            },
            'vtc_entry': vtc_entry,
            'message': message,
        }

    def _coerce_timestamp(self, value: Any) -> Optional[pd.Timestamp]:
        if value in (None, ''):
            return None
        if isinstance(value, pd.Timestamp):
            return value.normalize()
        if isinstance(value, datetime):
            return pd.Timestamp(value).normalize()
        try:
            ts = pd.to_datetime(value, errors='coerce')
        except Exception:
            return None
        if pd.isna(ts) or isinstance(ts, pd.Series):
            return None
        if getattr(ts, 'tzinfo', None):
            ts = ts.tz_localize(None)
        return ts.normalize()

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
            self.logger.warning(f"Pod Offline: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"Pod Offline: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"Pod Offline: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"Pod Offline: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("Pod Offline: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("Pod Offline: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"Pod Offline: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"Pod Offline: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"Pod Offline: Available versions (first 5): {list(unique_versions)[:5]}")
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
                self.logger.debug(f"Pod Offline: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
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
                self.logger.warning(f"Pod Offline: No historical data found for version {version} in legacy rolling statistics", extra={})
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
                self.logger.error(f"Pod Offline CRITICAL: No total_count or total_devices column found for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"Pod Offline Available columns: {list(code_data.columns)}")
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
                if error_code == 'pod_offline':
                    self.logger.info(f"Pod Offline STATS_DEBUG {error_code}: data_points={len(daily_percentages)}, "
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
        anchor_date: Optional[datetime],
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
            self.logger.info(f"PRE-RELEASE detected: Calculating Pod Offline base affected counts using averaging over {affected_window_days} days", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in all_data.columns
            if has_metrics_average:
                self.logger.info("Pod Offline PRE-RELEASE: Using metrics_average for percentage averaging", extra={})
            
            # Filter data to the affected time window
            if 'metrics_date' in all_data.columns:
                anchor_ts = self._coerce_timestamp(anchor_date)
                if anchor_ts is None and not all_data['metrics_date'].empty:
                    anchor_ts = all_data['metrics_date'].max()
                window_start = (anchor_ts - timedelta(days=affected_window_days)) if anchor_ts is not None else None
                filtered_data = all_data[all_data['metrics_date'] >= window_start]
            else:
                filtered_data = all_data
            
            # Get base version data within the time window
            base_data = filtered_data[filtered_data['all_fields'] == base_version]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in Pod Offline pre-release averaging", extra={})
                return {}
            
            # Calculate daily counts and percentages for each error code
            affected_metrics = {}
            unique_codes = base_data['code'].unique()
            
            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]
                
                # PRE: Average COUNTS across days (all_issues pattern)
                # Percentage calculated later as avg_count / total_device_count * 100
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()
                    
                    self.logger.info(f"PRE-RELEASE Pod Offline: Code '{code}' - Average count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None  # Calculated later from count / total_device_count * 100
                    }
                else:
                    # Fallback if metrics_date not available
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    
                    self.logger.info(f"PRE-RELEASE Pod Offline: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None  # Calculated later from count / total_device_count * 100
                    }
            
            return affected_metrics
        else:
            # Standard logic: use only compare day
            self.logger.debug(f"Standard Pod Offline release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(base_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Pod Offline: Error in percentage calculation: {e}", extra={})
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
            self.logger.info(f"Pod Offline {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})