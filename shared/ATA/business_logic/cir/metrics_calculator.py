"""
CIR Metrics Calculator with Full Parity to all_issues_error_compare

This module calculates Call-In Rate (CIR) metrics following the exact patterns
from all_issues_error_compare, including:
- Data separation between base and compare versions
- Percentage-based rolling statistics (moving average and std dev)
- Pre-release averaging logic
- Vectorized marker processing
- Complete data traceability with source tags

Key differences from all_issues_error_compare:
- CIR uses absolute difference calculation instead of relative percentage
- Threshold of 5% (absolute) for CIR-specific logic
"""

import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List, Tuple, Union
from ...observability.performance_profiler import profile_operation
from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets


class CirMetricsCalculator:
    """
    Handles CIR metric calculations with full parity to all_issues_error_compare.
    Implements percentage-based rolling statistics and complete data separation.
    """

    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize CirMetricsCalculator with injected dependencies.

        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Configurable via pipeline
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage
        self._slice_diagnostics: List[Dict[str, Any]] = []

        # Percentage metadata cache (mirrors all_issues_error_compare behaviour)
        self._last_base_metadata: Dict[str, Any] = {
            "aggregated_markers": set(),
            "precomputed_percentages": {},
        }
        self._last_compare_metadata: Dict[str, Any] = {
            "aggregated_markers": set(),
            "precomputed_percentages": {},
        }

        # Time windows will be set dynamically based on release type
        self.affected_window_days = 1
        self.statistical_window_days = 15

    @profile_operation("cir_metrics_calculation", metadata={"component": "cir_metrics_calculator"})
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
        Calculate CIR metrics using SEPARATED base and compare data to prevent contamination.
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
            affected_window_days: Time window for affected counts (1 for post, 60 for pre)
            statistical_window_days: Time window for statistical calculations (always 15)
            **kwargs: Additional parameters

        Returns:
            Dict with separated metrics for each CIR marker
        """
        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for cir metrics calculation")

        self._slice_diagnostics = []
        self.logger.info("✅ [CIR PARITY] Calculating metrics with SEPARATED base and compare data", extra={})

        base_df = self._ensure_dataframe(base_raw_data)
        compare_df = self._ensure_dataframe(compare_raw_data)
        statistical_df = self._ensure_dataframe(base_statistical_data)

        if base_df.empty and compare_df.empty:
            self.logger.warning("⚠️ Missing base and compare data after normalization", extra={})

        # Set time windows based on release type
        release_type = pipeline_parameters.get('release_type') or (
            vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        )

        if affected_window_days:
            self.affected_window_days = affected_window_days
        else:
            self.affected_window_days = 60 if release_type == 'pre' else 1

        if statistical_window_days:
            self.statistical_window_days = statistical_window_days
        else:
            self.statistical_window_days = 15

        self.logger.info(
            "✅ [CIR PARITY] Time windows - affected: %s days, statistical: %s days (release_type: %s)",
            self.affected_window_days,
            self.statistical_window_days,
            release_type,
        )

        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )
        temporal_config = pipeline_parameters.get('comparison_temporal_config')

        base_date_ts = self._coerce_timestamp(base_version_date) or self._coerce_timestamp(compare_date)
        compare_date_ts = self._coerce_timestamp(compare_version_date) or self._coerce_timestamp(compare_date)

        base_date_str = base_date_ts.strftime('%Y-%m-%d') if base_date_ts is not None else None
        compare_date_str = compare_date_ts.strftime('%Y-%m-%d') if compare_date_ts is not None else None

        if base_date_ts is None or compare_date_ts is None:
            message = (
                "Missing version-specific dates for CIR Gate Wise analysis"
            )
            self.logger.error(message, extra={
                "base_version_date": base_version_date,
                "compare_version_date": compare_version_date,
                "compare_date": compare_date,
            })
            return self._build_no_data_result(
                comparison_type=comparison_type,
                temporal_config=temporal_config,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': [], 'compare': []},
                message=message,
                vtc_entry=vtc_entry,
            )

        partner_normalized = self._normalize_partner(partner)

        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

        penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)
        base_filters = penetration_context.get('base_filters', [])
        compare_filters = penetration_context.get('compare_filters', base_filters)

        existing_filters = None
        if isinstance(pipeline_parameters, dict):
            existing_filters = pipeline_parameters.get('penetration_filters')

        if isinstance(existing_filters, dict):
            override_base = existing_filters.get('base_filters') or existing_filters.get('base')
            override_compare = existing_filters.get('compare_filters') or existing_filters.get('compare')
            if isinstance(override_base, list) and override_base:
                base_filters = override_base
            if isinstance(override_compare, list) and override_compare:
                compare_filters = override_compare

        effective_base = penetration_context.get('effective_base_penetration')
        effective_compare = penetration_context.get('effective_compare_penetration')

        penetration_context.update({
            'base_filters': base_filters,
            'compare_filters': compare_filters,
            'effective_base': effective_base,
            'effective_compare': effective_compare,
        })

        self.logger.info(
            "CIR: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": effective_base,
                "effective_compare": effective_compare,
                "comparison_type": vtc_entry.get('comparison_type') if vtc_entry else None,
            },
        )

        penetration_filters_context = {
            'base': base_filters,
            'compare': compare_filters,
        }

        # Validate data source tags prior to filtering
        self._validate_data_separation(base_df, compare_df)

        base_day_slice, base_day_diag = self._prepare_filtered_slice(
            base_df,
            dataset_name='base_day',
            target_date=base_date_ts,
            partner_normalized=partner_normalized,
            filters=base_filters,
            penetration_value=penetration_context.get('effective_base'),
        )
        compare_day_slice, compare_day_diag = self._prepare_filtered_slice(
            compare_df,
            dataset_name='compare_day',
            target_date=compare_date_ts,
            partner_normalized=partner_normalized,
            filters=compare_filters,
            penetration_value=penetration_context.get('effective_compare'),
        )

        self._slice_diagnostics.extend([base_day_diag, compare_day_diag])

        slice_status = {
            'base_day_missing': base_day_slice.empty,
            'compare_day_missing': compare_day_slice.empty,
            'base_window_missing': False,
            'compare_window_missing': False,
        }

        if slice_status['base_day_missing'] and slice_status['compare_day_missing']:
            message = (
                "No base or compare data available after filtering; skipping CIR analysis"
            )
            self.logger.warning(message, extra={
                'base_diagnostics': base_day_diag,
                'compare_diagnostics': compare_day_diag,
            })
            return self._build_no_data_result(
                comparison_type=comparison_type,
                temporal_config=temporal_config,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters=penetration_filters_context,
                message=message,
                vtc_entry=vtc_entry,
            )

        if slice_status['base_day_missing']:
            self.logger.warning(
                "CIR: No base day data after filtering – continuing with zeroed base metrics",
                extra={'diagnostics': base_day_diag},
            )

        if slice_status['compare_day_missing']:
            self.logger.warning(
                "CIR: No compare day data after filtering – continuing with zeroed compare metrics",
                extra={'diagnostics': compare_day_diag},
            )

        if release_type == 'pre':
            base_window_slice, base_window_diag = self._prepare_filtered_slice(
                base_df,
                dataset_name='base_window',
                target_date=base_date_ts,
                partner_normalized=partner_normalized,
                filters=base_filters,
                penetration_value=penetration_context.get('effective_base'),
                window_days=self.affected_window_days,
                include_anchor=True,
            )
            compare_window_slice, compare_window_diag = self._prepare_filtered_slice(
                compare_df,
                dataset_name='compare_window',
                target_date=compare_date_ts,
                partner_normalized=partner_normalized,
                filters=compare_filters,
                penetration_value=penetration_context.get('effective_compare'),
                window_days=self.affected_window_days,
                include_anchor=True,
            )
            self._slice_diagnostics.extend([base_window_diag, compare_window_diag])

            slice_status['base_window_missing'] = base_window_slice.empty
            slice_status['compare_window_missing'] = compare_window_slice.empty

            if slice_status['base_window_missing'] and slice_status['compare_window_missing']:
                message = "Pre-release window filtering returned no data for base and compare"
                self.logger.warning(message, extra={
                    'base_window_diagnostics': base_window_diag,
                    'compare_window_diagnostics': compare_window_diag,
                })
                return self._build_no_data_result(
                    comparison_type=comparison_type,
                    temporal_config=temporal_config,
                    base_date=base_date_str,
                    compare_date=compare_date_str,
                    penetration_filters=penetration_filters_context,
                    message=message,
                    vtc_entry=vtc_entry,
                )

            if slice_status['base_window_missing']:
                self.logger.warning(
                    "CIR: Pre-release base window slice missing – defaulting to zero averages",
                    extra={'base_window_diagnostics': base_window_diag},
                )

            if slice_status['compare_window_missing']:
                self.logger.warning(
                    "CIR: Pre-release compare window slice missing – defaulting to zero averages",
                    extra={'compare_window_diagnostics': compare_window_diag},
                )
        else:
            base_window_slice = base_day_slice
            compare_window_slice = compare_day_slice

        # Capture percentage metadata for later vectorized processing
        if release_type == 'pre':
            metadata_source_base = base_window_slice
            metadata_source_compare = compare_window_slice
        else:
            metadata_source_base = base_day_slice
            metadata_source_compare = compare_day_slice

        self._reset_percentage_metadata()
        base_metadata = self._capture_percentage_metadata(metadata_source_base)
        compare_metadata = self._capture_percentage_metadata(metadata_source_compare)
        self._store_percentage_metadata(base_metadata, compare_metadata)

        base_stat_slice = pd.DataFrame()
        if not statistical_df.empty:
            base_stat_slice, base_stat_diag = self._prepare_filtered_slice(
                statistical_df,
                dataset_name='base_statistical',
                target_date=base_date_ts,
                partner_normalized=partner_normalized,
                filters=base_filters,
                penetration_value=penetration_context.get('effective_base'),
                window_days=self.statistical_window_days,
                include_anchor=False,
            )
            self._slice_diagnostics.append(base_stat_diag)
        else:
            base_stat_diag = {
                'dataset': 'base_statistical',
                'status': 'empty_input',
                'rows_before': 0,
                'target_date': base_date_str,
                'penetration_filters': base_filters,
                'penetration_value': penetration_context.get('effective_base'),
                'partner': partner,
            }
            self._slice_diagnostics.append(base_stat_diag)

        base_total_device_count = self._calculate_total_device_count(base_day_slice)
        compare_total_device_count = self._calculate_total_device_count(compare_day_slice)

        base_count_source = 'data'
        compare_count_source = 'data'

        if base_total_device_count == 0 and vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            base_count_source = 'vtc_fallback' if base_total_device_count else 'missing'
            self.logger.warning(
                "CIR base device count falling back to VTC value",
                extra={'vtc_base_total_device_count': base_total_device_count},
            )

        if base_total_device_count == 0:
            base_count_source = 'missing'

        if compare_total_device_count == 0 and vtc_entry:
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            compare_count_source = 'vtc_fallback' if compare_total_device_count else 'missing'
            self.logger.warning(
                "CIR compare device count falling back to VTC value",
                extra={'vtc_compare_total_device_count': compare_total_device_count},
            )

        if compare_total_device_count == 0:
            compare_count_source = 'missing'

        if base_total_device_count == 0 and compare_total_device_count == 0:
            message = "Zero device counts detected for both base and compare after Gate Wise filtering"
            self.logger.warning(message, extra={})
            return self._build_no_data_result(
                comparison_type=comparison_type,
                temporal_config=temporal_config,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters=penetration_filters_context,
                message=message,
                vtc_entry=vtc_entry,
            )

        if release_type == 'pre':
            base_affected_counts = self._calculate_pre_release_averaged_counts(
                base_window_slice, base_version, base_date_ts, self.affected_window_days
            )
            compare_affected_counts = self._calculate_pre_release_averaged_counts(
                compare_window_slice, compare_version, compare_date_ts, self.affected_window_days
            )
            self.logger.info(
                "✅ [CIR PARITY] Using PRE-RELEASE averaging (%s days)",
                self.affected_window_days,
            )
        else:
            base_affected_counts = self._calculate_affected_counts(base_day_slice, base_version)
            compare_affected_counts = self._calculate_affected_counts(compare_day_slice, compare_version)
            self.logger.info("✅ [CIR PARITY] Using POST-RELEASE single day counts", extra={})

        if not base_stat_slice.empty and base_total_device_count > 0:
            base_statistical_metrics = self._calculate_percentage_rolling_statistics(
                base_stat_slice, base_version, base_total_device_count
            )
        else:
            base_statistical_metrics = {}
            self.logger.warning(
                "⚠️ No base statistical data available for 15-day analysis",
                extra={'diagnostics': base_stat_diag},
            )

        raw_details = self._vectorized_marker_processing(
            base_affected_counts,
            compare_affected_counts,
            base_statistical_metrics,
            base_total_device_count,
            compare_total_device_count,
            comparison_type,
            base_metadata=self._last_base_metadata,
            compare_metadata=self._last_compare_metadata,
        )

        self.logger.info(
            "✅ [CIR PARITY] Processed %s CIR markers with Gate Wise filtering",
            len(raw_details),
        )
        device_count_context = {
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_count_source': base_count_source,
            'compare_count_source': compare_count_source,
        }

        log_operation(
            "cir_slice_availability",
            details={
                **slice_status,
                **device_count_context,
                'release_type': release_type,
                'run_id': vtc_entry.get('run_id') if isinstance(vtc_entry, dict) else None,
            },
            status="info",
        )

        metadata = {
            'penetration_filters': penetration_filters_context,
            'penetration_context': penetration_context,
            'slice_diagnostics': self._slice_diagnostics,
            'slice_status': slice_status,
            'device_count_context': device_count_context,
            'base_version_date': base_date_str,
            'compare_version_date': compare_date_str,
        }

        return {
            'status': 'success',
            'raw_details': raw_details,
            'markers': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'vtc_entry': vtc_entry,
            'analysis_settings': {
                'statistical_window_days': self.statistical_window_days,
                'affected_window_days': self.affected_window_days,
                'temporal_config': temporal_config,
            },
            'calculation_mode': 'strategy_aligned',
            'comparison_type': comparison_type,
            'metadata': metadata,
        }

    def _validate_data_separation(self, base_data: pd.DataFrame, compare_data: pd.DataFrame):
        """Validate that data sources are properly separated."""
        if '_data_source' in base_data.columns:
            base_sources = base_data['_data_source'].unique()
            if len(base_sources) != 1 or base_sources[0] != 'base':
                self.logger.error(f"⚠️ Base data contamination detected: sources={base_sources}", extra={})

        if '_data_source' in compare_data.columns:
            compare_sources = compare_data['_data_source'].unique()
            if len(compare_sources) != 1 or compare_sources[0] != 'compare':
                self.logger.error(f"⚠️ Compare data contamination detected: sources={compare_sources}", extra={})

    def _reset_percentage_metadata(self) -> None:
        """Reset cached percentage metadata for base and compare slices."""
        self._last_base_metadata = {
            'aggregated_markers': set(),
            'precomputed_percentages': {},
        }
        self._last_compare_metadata = {
            'aggregated_markers': set(),
            'precomputed_percentages': {},
        }

    def _capture_percentage_metadata(self, data: Optional[pd.DataFrame]) -> Dict[str, Any]:
        """Extract aggregated marker flags and precomputed percentages from a slice."""
        metadata: Dict[str, Any] = {
            'aggregated_markers': set(),
            'precomputed_percentages': {},
        }

        if data is None or data.empty:
            return metadata

        marker_columns = ['code', 'marker', 'parameter', 'metric_path']
        marker_col = next((col for col in marker_columns if col in data.columns), None)
        if marker_col is None:
            return metadata

        marker_series = data[marker_col].astype(str)

        if '_is_aggregated' in data.columns:
            aggregated_mask = data['_is_aggregated'].fillna(False).astype(bool)
            metadata['aggregated_markers'] = set(marker_series[aggregated_mask])
        elif '_component_hits' in data.columns:
            hits = pd.to_numeric(data['_component_hits'], errors='coerce')
            metadata['aggregated_markers'] = set(marker_series[hits.fillna(0) > 1])
        elif '_component_groups' in data.columns:
            metadata['aggregated_markers'] = set(marker_series[data['_component_groups'].notna()])

        percentage_columns = [
            'metrics_average',
            'metrics_percentage',
            'percentage',
            'affected_percentage',
            'markers_perc',
        ]
        percentage_col = next((col for col in percentage_columns if col in data.columns), None)
        if percentage_col is None:
            return metadata

        percentage_df = data[[marker_col, percentage_col]].dropna(subset=[percentage_col]).copy()
        if percentage_df.empty:
            return metadata

        percentage_df.loc[:, '_percentage_numeric'] = pd.to_numeric(
            percentage_df[percentage_col],
            errors='coerce',
        )
        percentage_df = percentage_df.dropna(subset=['_percentage_numeric'])
        if percentage_df.empty:
            return metadata

        grouped = percentage_df.groupby(marker_col)['_percentage_numeric'].first()
        metadata['precomputed_percentages'] = grouped.to_dict()
        return metadata

    def _store_percentage_metadata(self, base_metadata: Optional[Dict[str, Any]],
                                   compare_metadata: Optional[Dict[str, Any]]) -> None:
        """Persist captured metadata for downstream processing."""
        default_meta = {'aggregated_markers': set(), 'precomputed_percentages': {}}
        self._last_base_metadata = base_metadata or default_meta
        self._last_compare_metadata = compare_metadata or default_meta

    def _ensure_dataframe(self, data: Optional[Union[pd.DataFrame, List[Dict[str, Any]], Dict[str, Any]]]) -> pd.DataFrame:
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data)
        if isinstance(data, dict):
            return pd.DataFrame([data])
        if data is None:
            return pd.DataFrame()
        self.logger.warning("Unexpected data type for CIR metrics: %s", type(data))
        return pd.DataFrame()

    def _normalize_partner(self, partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_str = str(partner).strip().lower()
        return partner_str or None

    def _prepare_filtered_slice(
        self,
        data: pd.DataFrame,
        dataset_name: str,
        target_date: Optional[pd.Timestamp],
        partner_normalized: Optional[str],
        filters: List[str],
        penetration_value: Optional[str],
        *,
        window_days: Optional[int] = None,
        include_anchor: bool = True,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            'dataset': dataset_name,
            'rows_before': int(len(data)) if isinstance(data, pd.DataFrame) else 0,
            'target_date': target_date.strftime('%Y-%m-%d') if isinstance(target_date, pd.Timestamp) else None,
            'penetration_filters': filters,
            'penetration_value': penetration_value,
        }

        if data is None or not isinstance(data, pd.DataFrame) or data.empty:
            diagnostics['status'] = 'empty_input'
            return pd.DataFrame(), diagnostics

        if target_date is None:
            diagnostics['status'] = 'missing_target_date'
            return pd.DataFrame(), diagnostics

        df = data.copy()
        df, date_context = self._coerce_metrics_date_column(df)
        diagnostics.update(date_context)

        if 'metrics_date' not in df.columns or df.empty:
            diagnostics['status'] = 'missing_metrics_date'
            return df.iloc[0:0], diagnostics

        target_norm = target_date.normalize()
        diagnostics['window_days'] = window_days

        if window_days is None:
            mask = df['metrics_date'] == target_norm
        else:
            span = max(window_days - 1, 0)
            start_date = target_norm - timedelta(days=span)
            if include_anchor:
                mask = (df['metrics_date'] >= start_date) & (df['metrics_date'] <= target_norm)
            else:
                mask = (df['metrics_date'] >= start_date) & (df['metrics_date'] < target_norm)

        df = df[mask]
        diagnostics['rows_after_date'] = int(len(df))

        if df.empty:
            diagnostics['status'] = 'empty_after_date'
            return df, diagnostics

        df, partner_context = self._apply_partner_filter(df, partner_normalized)
        diagnostics['partner_filter'] = partner_context

        if df.empty:
            diagnostics['status'] = 'empty_after_partner'
            return df, diagnostics

        df, penetration_context = self._apply_penetration_filter(
            df,
            filters,
            dataset_name,
        )
        diagnostics.update(penetration_context)

        diagnostics['rows_after'] = int(len(df))
        diagnostics['status'] = 'ok' if not df.empty else penetration_context.get('reason', 'empty_after_penetration')
        return df, diagnostics

    def _coerce_timestamp(self, value: Any) -> Optional[pd.Timestamp]:
        if value in (None, ''):
            return None
        if isinstance(value, pd.Timestamp):
            return value.tz_localize(None) if value.tzinfo else value.normalize()
        if isinstance(value, datetime):
            ts = pd.Timestamp(value)
            return ts.tz_localize(None).normalize() if ts.tzinfo else ts.normalize()
        try:
            ts = pd.to_datetime(value, errors='coerce')
        except Exception:
            return None
        if pd.isna(ts):
            return None
        if hasattr(ts, 'tzinfo') and ts.tzinfo:
            ts = ts.tz_localize(None)
        return ts.normalize()

    def _coerce_metrics_date_column(self, df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {'metrics_date_present': 'metrics_date' in df.columns}

        if 'metrics_date' not in df.columns:
            context['missing_metrics_date'] = True
            context['rows_after_date_coercion'] = int(len(df))
            return df, context

        coerced = pd.to_datetime(df['metrics_date'], errors='coerce')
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

        context['rows_after_date_coercion'] = int(len(df))
        context['rows_dropped_due_to_nat'] = int(before_drop - len(df))
        return df, context

    def _apply_partner_filter(
        self,
        df: pd.DataFrame,
        partner_normalized: Optional[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {
            'applied': False,
            'rows_before': int(len(df)),
        }

        if df.empty:
            context['reason'] = 'empty_df'
            context['rows_after'] = 0
            return df, context

        if not partner_normalized:
            context['reason'] = 'no_partner'
            context['rows_after'] = int(len(df))
            return df, context

        mask = pd.Series(False, index=df.index)
        columns_checked: List[str] = []

        for col in df.columns:
            col_lower = col.lower()
            if col_lower == 'partner':
                columns_checked.append(col)
                mask |= df[col].astype(str).str.lower() == partner_normalized
            elif col_lower == 'attributes.partner':
                columns_checked.append(col)
                mask |= df[col].astype(str).str.lower() == partner_normalized

        if 'attributes' in df.columns:
            columns_checked.append('attributes')
            attr_series = df['attributes'].apply(
                lambda attr: str(attr.get('partner', '')).lower() if isinstance(attr, dict) else ''
            )
            mask |= attr_series == partner_normalized

        context['columns_checked'] = columns_checked

        if not mask.any():
            context['applied'] = True
            context['rows_after'] = 0
            context['reason'] = 'no_match'
            self.logger.warning(
                "CIR: Partner filter removed all rows",
                extra={'partner': partner_normalized, 'columns_checked': columns_checked},
            )
            return df.iloc[0:0], context

        filtered = df[mask]
        context['applied'] = True
        context['rows_after'] = int(len(filtered))
        return filtered, context

    def _apply_penetration_filter(
        self,
        df: pd.DataFrame,
        filters: List[str],
        dataset_name: str,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {
            'penetration_filters_applied': filters,
            'rows_before_penetration': int(len(df)),
        }

        if df.empty:
            context['rows_after_penetration'] = 0
            context['reason'] = 'empty_df'
            return df, context

        if not filters:
            context['rows_after_penetration'] = int(len(df))
            context['reason'] = 'no_filters'
            return df, context

        filters_normalized = [str(value).lower() for value in filters if value]

        series = None
        if 'xconf_group' in df.columns:
            series = df['xconf_group']
        elif 'attributes.xconf_group' in df.columns:
            series = df['attributes.xconf_group']
        elif 'attributes' in df.columns:
            series = df['attributes'].apply(
                lambda attr: attr.get('xconf_group') if isinstance(attr, dict) else None
            )

        if series is None:
            context['rows_after_penetration'] = int(len(df))
            context['reason'] = 'missing_column'
            self.logger.warning(
                "CIR: No xconf_group column available for penetration filtering",
                extra={'dataset': dataset_name},
            )
            return df, context

        values = series.astype(str).str.lower()
        mask = values.isin(filters_normalized)
        filtered = df[mask]

        context['rows_after_penetration'] = int(len(filtered))
        context['available_groups'] = sorted({val for val in values.dropna().unique()})

        if filtered.empty:
            context['reason'] = 'empty_after_penetration'
            self.logger.warning(
                "CIR: Penetration filter removed all rows",
                extra={
                    'dataset': dataset_name,
                    'filters': filters_normalized,
                    'available_groups': context['available_groups'],
                },
            )
            return filtered, context

        return filtered, context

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
            'mac_count',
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

    def _build_no_data_result(
        self,
        *,
        comparison_type: str,
        temporal_config: Optional[Dict[str, Any]],
        base_date: Optional[str],
        compare_date: Optional[str],
        penetration_filters: Dict[str, Any],
        message: str,
        vtc_entry: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return {
            'status': 'no_data',
            'raw_details': [],
            'markers': [],
            'analysis_settings': {
                'statistical_window_days': self.statistical_window_days,
                'affected_window_days': self.affected_window_days,
                'temporal_config': temporal_config,
            },
            'calculation_mode': 'strategy_aligned',
            'comparison_type': comparison_type,
            'metadata': {
                'penetration_filters': penetration_filters,
                'slice_diagnostics': self._slice_diagnostics,
                'base_version_date': base_date,
                'compare_version_date': compare_date,
            },
            'vtc_entry': vtc_entry,
            'message': message,
        }

    def _filter_to_single_day(self, data: pd.DataFrame, target_date) -> pd.DataFrame:
        """Filter data to a single day."""
        if data.empty:
            return data

        if 'metrics_date' in data.columns:
            data.loc[:, 'metrics_date'] = pd.to_datetime(data['metrics_date'], errors='coerce')
            return data[data['metrics_date'].dt.date == pd.to_datetime(target_date).date()].copy()
        return data

    def _calculate_pre_release_averaged_counts(self, data: pd.DataFrame, version: str,
                                              target_date, window_days: int) -> Dict[str, float]:
        """Calculate averaged counts for pre-release analysis."""
        if data.empty:
            return {}

        # Filter to time window
        if 'metrics_date' in data.columns:
            data = data.copy()
            # Ensure metrics_date is datetime
            data.loc[:, 'metrics_date'] = pd.to_datetime(data['metrics_date'], errors='coerce')

            # Ensure target_date is datetime for comparison
            target_date_dt = pd.to_datetime(target_date) if not isinstance(target_date, pd.Timestamp) else target_date
            start_date = target_date_dt - timedelta(days=window_days)

            window_data = data[(data['metrics_date'] >= start_date) &
                              (data['metrics_date'] <= target_date_dt)]
        else:
            window_data = data

        # Determine column names (adaptive for legacy/modern formats)
        version_col = 'all_fields' if 'all_fields' in window_data.columns else 'version'
        code_col = 'code' if 'code' in window_data.columns else 'metric_path'
        count_col = 'count' if 'count' in window_data.columns else 'device_reported'

        # Filter to specific version
        version_data = window_data[window_data[version_col] == version]

        if version_data.empty:
            return {}

        # Calculate daily counts per marker, then average
        affected_counts = {}
        unique_markers = version_data[code_col].unique()

        for marker in unique_markers:
            marker_data = version_data[version_data[code_col] == marker]
            # Group by date and sum counts, then take mean
            if 'metrics_date' in marker_data.columns:
                daily_counts = marker_data.groupby(marker_data['metrics_date'].dt.date)[count_col].sum()
                avg_count = daily_counts.mean()
            else:
                # No date column, just average all counts
                avg_count = marker_data[count_col].mean()

            affected_counts[marker] = int(avg_count)  # Convert to int as per spec

        return affected_counts

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, int]:
        """Calculate affected counts for a specific version."""
        if data.empty:
            return {}

        # Adaptive column mapping
        version_col = 'all_fields' if 'all_fields' in data.columns else 'version'
        code_col = 'code' if 'code' in data.columns else 'metric_path'
        count_col = 'count' if 'count' in data.columns else 'device_reported'

        # Filter to specific version
        version_data = data[data[version_col] == version]

        if version_data.empty:
            return {}

        # Sum counts per marker (handle duplicates from grouped fetch)
        affected_counts = {}
        unique_markers = version_data[code_col].unique()

        for marker in unique_markers:
            marker_data = version_data[version_data[code_col] == marker]
            # Take first value if duplicates exist (from grouped bulk fetch)
            if 'metrics_date' in marker_data.columns:
                # Group by date first to handle duplicates
                count = marker_data.groupby('metrics_date')[count_col].first().sum()
            else:
                count = marker_data[count_col].iloc[0] if len(marker_data) > 0 else 0

            affected_counts[marker] = int(count)

        return affected_counts

    def _calculate_percentage_rolling_statistics(self, data: pd.DataFrame, version: str,
                                                total_device_count: int) -> Dict[str, Dict[str, float]]:
        """
        Calculate percentage-based rolling statistics (moving average and std dev).
        This matches all_issues_error_compare pattern for SQL parity.
        """
        if data.empty or total_device_count == 0:
            return {}

        # Adaptive column mapping
        version_col = 'all_fields' if 'all_fields' in data.columns else 'version'
        code_col = 'code' if 'code' in data.columns else 'metric_path'
        count_col = 'count' if 'count' in data.columns else 'device_reported'

        # Filter to specific version
        version_data = data[data[version_col] == version]

        if version_data.empty:
            return {}

        stats = {}
        unique_markers = version_data[code_col].unique()

        for marker in unique_markers:
            marker_data = version_data[version_data[code_col] == marker]

            # Calculate daily percentages
            if 'metrics_date' in marker_data.columns:
                # Group by date and calculate percentage for each day
                daily_data = marker_data.groupby(marker_data['metrics_date'].dt.date)[count_col].sum()
                daily_percentages = (daily_data / total_device_count) * 100
            else:
                # No date column, use raw percentages
                daily_percentages = pd.Series([(marker_data[count_col].sum() / total_device_count) * 100])

            # Calculate statistics on percentages
            if len(daily_percentages) > 0:
                moving_avg = daily_percentages.mean()
                std_dev = daily_percentages.std() if len(daily_percentages) > 1 else 0.0

                stats[marker] = {
                    'moving_average': moving_avg,
                    'std_dev': std_dev,
                    'base_moving_average': moving_avg,  # Duplicate for compatibility
                    'base_standard_deviation': std_dev  # Duplicate for compatibility
                }

        return stats

    def _vectorized_marker_processing(self, base_counts: Dict[str, int], compare_counts: Dict[str, int],
                                     base_stats: Dict[str, Dict[str, float]],
                                     base_total_devices: int, compare_total_devices: int,
                                     comparison_type: str,
                                     base_metadata: Optional[Dict[str, Any]] = None,
                                     compare_metadata: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """
        Process all markers in a vectorized manner to build result list.
        Follows all_issues_error_compare pattern exactly.
        """
        # Get all unique markers
        all_markers = set(base_counts.keys()) | set(compare_counts.keys())

        # Filter out zero-count markers (both base AND compare must be zero)
        filtered_markers = {
            marker for marker in all_markers
            if not (base_counts.get(marker, 0) == 0 and compare_counts.get(marker, 0) == 0)
        }

        if not filtered_markers:
            return []

        df = pd.DataFrame({'code': list(filtered_markers)})

        df = df.assign(
            base_affected_count=df['code'].map(base_counts).fillna(0).astype(int),
            compare_affected_count=df['code'].map(compare_counts).fillna(0).astype(int),
            moving_average=df['code'].map(lambda x: base_stats.get(x, {}).get('moving_average', 0.0)),
            std_dev=df['code'].map(lambda x: base_stats.get(x, {}).get('std_dev', 0.0)),
        )

        if base_total_devices > 0:
            base_direct = (df['base_affected_count'].astype(float) / float(base_total_devices)) * 100.0
        else:
            base_direct = pd.Series(0.0, index=df.index, dtype=float)

        if compare_total_devices > 0:
            compare_direct = (df['compare_affected_count'].astype(float) / float(compare_total_devices)) * 100.0
        else:
            compare_direct = pd.Series(0.0, index=df.index, dtype=float)

        base_metadata = base_metadata or {}
        compare_metadata = compare_metadata or {}
        base_precomputed = base_metadata.get('precomputed_percentages', {}) or {}
        compare_precomputed = compare_metadata.get('precomputed_percentages', {}) or {}
        base_aggregated = {str(marker) for marker in base_metadata.get('aggregated_markers', set())}
        compare_aggregated = {str(marker) for marker in compare_metadata.get('aggregated_markers', set())}

        marker_strings = df['code'].astype(str)

        base_pre_series = pd.to_numeric(marker_strings.map(base_precomputed), errors='coerce')
        compare_pre_series = pd.to_numeric(marker_strings.map(compare_precomputed), errors='coerce')

        base_force_mask = marker_strings.isin(base_aggregated)
        compare_force_mask = marker_strings.isin(compare_aggregated)

        df.loc[:, 'base_calc_method'] = np.where(base_force_mask, 'direct_from_counts', 'pre_calculated_average')
        df.loc[:, 'compare_calc_method'] = np.where(compare_force_mask, 'direct_from_counts', 'pre_calculated_average')

        df.loc[:, 'base_percentage'] = np.where(
            df['base_calc_method'] == 'direct_from_counts',
            base_direct,
            base_pre_series,
        )
        df.loc[:, 'compare_percentage'] = np.where(
            df['compare_calc_method'] == 'direct_from_counts',
            compare_direct,
            compare_pre_series,
        )

        base_nan_mask = df['base_percentage'].isna()
        if base_nan_mask.any():
            df.loc[base_nan_mask, 'base_percentage'] = base_direct.loc[base_nan_mask]
            df.loc[base_nan_mask, 'base_calc_method'] = 'direct_from_counts'

        compare_nan_mask = df['compare_percentage'].isna()
        if compare_nan_mask.any():
            df.loc[compare_nan_mask, 'compare_percentage'] = compare_direct.loc[compare_nan_mask]
            df.loc[compare_nan_mask, 'compare_calc_method'] = 'direct_from_counts'

        base_pct = df['base_percentage'].fillna(0.0)
        compare_pct = df['compare_percentage'].fillna(0.0)

        df.loc[:, 'difference'] = np.where(
            base_pct > 0,
            ((compare_pct - base_pct) / base_pct) * 100.0,
            compare_pct - base_pct,
        )

        df.loc[:, 'base_metrics'] = base_pct
        df.loc[:, 'compare_metrics'] = compare_pct
        df.loc[:, 'base_moving_average'] = df['moving_average']
        df.loc[:, 'base_standard_deviation'] = df['std_dev']
        df.loc[:, 'base_total_device_count'] = base_total_devices
        df.loc[:, 'compare_total_device_count'] = compare_total_devices
        df.loc[:, 'comparison_type'] = comparison_type
        df.loc[:, 'calculation_mode'] = 'cir_vectorized'

        return df.to_dict('records')

    # Legacy compatibility method for backward compatibility
    def calculate_metrics(self, **kwargs):
        """
        Legacy interface for backward compatibility.
        Routes to calculate_metrics_separated with appropriate data handling.
        """
        # If separated data is provided, use it directly
        if 'base_raw_data' in kwargs and 'compare_raw_data' in kwargs:
            return self.calculate_metrics_separated(**kwargs)

        # Otherwise, this is a legacy call that needs adaptation
        self.logger.warning("⚠️ [CIR] Legacy calculate_metrics called - should use calculate_metrics_separated", extra={})

        # For legacy calls, we would need to split the data appropriately
        # This is a placeholder - actual implementation would depend on legacy data structure
        return {}