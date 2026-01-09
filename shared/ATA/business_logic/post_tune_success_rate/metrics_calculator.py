"""
Post Tune Success Rate Metrics Calculator

This module implements metrics calculation for post-tune success rate analysis,
achieving full parity with all_issues_error_compare while maintaining feature-specific
inverse logic where drops in success rate are favorable.

Key Features:
- Complete data separation between base and compare versions
- Percentage-based historical statistics (moving average, std dev)
- Pre-release averaging over affected window
- Vectorized marker processing
- Enhanced logging for debugging

IMPORTANT: This implementation follows all_issues_error_compare patterns exactly:
- Uses fetch_daily_metrics_bulk_enhanced for data fetching
- Implements proper datetime handling (not strings)
- Calculates percentage-based statistics
- Maintains complete data separation with tagging
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional, Union, Tuple
import logging
import uuid

from src.utils.logger import logger as global_logger, log_operation
from shared.ATA.data_layer.data_fetcher import DataFetcher


class PostTuneSuccessRateMetricsCalculator:
    """
    Metrics calculator for post-tune success rate analysis.

    Implements full feature parity with AllIssuesErrorCompareMetricsCalculator
    while maintaining feature-specific logic for post-tune success rates.
    """

    def __init__(self, logger: Optional[Any] = None, data_fetcher: Optional[DataFetcher] = None):
        """
        Initialize PostTuneSuccessRateMetricsCalculator.

        Args:
            logger: Logger instance for metrics calculation logging
            data_fetcher: DataFetcher instance for database operations
        """
        self.logger = logger or global_logger
        self.data_fetcher = data_fetcher

        # Default time windows (overridable via pipeline parameters)
        self.affected_window_days = 1  # Post-release default
        self.statistical_window_days = 15  # Historical statistics window

        self.logger.info("PostTuneSuccessRateMetricsCalculator initialized", extra={})
        self._slice_diagnostics: List[Dict[str, Any]] = []

    def calculate_metrics_separated(self,
                                   base_data: pd.DataFrame,
                                   compare_data: pd.DataFrame,
                                   base_version: str,
                                   compare_version: str,
                                   compare_date: Optional[datetime] = None,
                                   vtc_entry: Optional[Dict[str, Any]] = None,
                                   pipeline_parameters: Optional[Dict[str, Any]] = None,
                                   platform: Optional[str] = None,
                                   partner: Optional[str] = None) -> Dict[str, Any]:
        """Calculate post-tune success metrics with Gate Wise safeguards."""

        try:
            pipeline_parameters = pipeline_parameters or {}
            self._slice_diagnostics = []

            base_df = self._ensure_dataframe(base_data)
            compare_df = self._ensure_dataframe(compare_data)

            if '_data_source' not in base_df.columns:
                base_df['_data_source'] = 'base'
            if '_data_source' not in compare_df.columns:
                compare_df['_data_source'] = 'compare'

            resolved_dates = pipeline_parameters.get('resolved_dates', {})
            base_version_date = pipeline_parameters.get('base_version_date') or resolved_dates.get('base_version_date') or compare_date
            compare_version_date = pipeline_parameters.get('compare_version_date') or resolved_dates.get('compare_version_date') or compare_date

            base_date_ts = self._coerce_timestamp(base_version_date)
            compare_date_ts = self._coerce_timestamp(compare_version_date)

            if base_date_ts is None or compare_date_ts is None:
                message = "Missing version-specific dates for post_tune_success_rate Gate Wise analysis"
                self.logger.error(message, extra={
                    "base_version_date": base_version_date,
                    "compare_version_date": compare_version_date,
                    "fallback_compare_date": compare_date,
                })
                return self._build_no_data_result(
                    message=message,
                    pipeline_parameters=pipeline_parameters,
                    vtc_entry=vtc_entry,
                    penetration_filters=pipeline_parameters.get('penetration_filters', {}),
                    base_date=None,
                    compare_date=None,
                )

            release_type = (vtc_entry or {}).get('release_type', 'post')
            decision_modes = pipeline_parameters.get('decision_modes', {})
            if decision_modes:
                mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))
                self.affected_window_days = mode_config.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
                self.statistical_window_days = mode_config.get('statistical_analysis_window', 15)
            else:
                self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
                self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)

            penetration_filters = pipeline_parameters.get('penetration_filters', {})
            base_filters = penetration_filters.get('base', [])
            compare_filters = penetration_filters.get('compare', [])
            partner_normalized = self._normalize_partner(
                partner or pipeline_parameters.get('partner') or (vtc_entry or {}).get('partner')
            )

            base_day_slice, base_day_diag = self._prepare_filtered_slice(
                base_df,
                dataset_name='base_day',
                target_date=base_date_ts,
                partner_normalized=partner_normalized,
                filters=base_filters,
                window_days=None,
                include_anchor=True,
            )
            compare_day_slice, compare_day_diag = self._prepare_filtered_slice(
                compare_df,
                dataset_name='compare_day',
                target_date=compare_date_ts,
                partner_normalized=partner_normalized,
                filters=compare_filters,
                window_days=None,
                include_anchor=True,
            )
            historical_slice, historical_diag = self._prepare_filtered_slice(
                base_df,
                dataset_name='base_historical',
                target_date=base_date_ts,
                partner_normalized=partner_normalized,
                filters=base_filters,
                window_days=self.statistical_window_days,
                include_anchor=False,
            )

            self._slice_diagnostics.extend([base_day_diag, compare_day_diag, historical_diag])

            base_date_str = base_date_ts.strftime('%Y-%m-%d')
            compare_date_str = compare_date_ts.strftime('%Y-%m-%d')

            penetration_context = {
                'base': base_filters,
                'compare': compare_filters,
                'context': penetration_filters.get('context', {}),
            }

            if base_day_slice.empty:
                message = (
                    f"No base data after filtering (date={base_day_diag.get('target_date')}, "
                    f"partner={partner_normalized}, filters={base_filters})"
                )
                self.logger.warning(message, extra={})
                return self._build_no_data_result(
                    message=message,
                    pipeline_parameters=pipeline_parameters,
                    vtc_entry=vtc_entry,
                    penetration_filters=penetration_context,
                    base_date=base_date_str,
                    compare_date=compare_date_str,
                )

            if compare_day_slice.empty:
                message = (
                    f"No compare data after filtering (date={compare_day_diag.get('target_date')}, "
                    f"partner={partner_normalized}, filters={compare_filters})"
                )
                self.logger.warning(message, extra={})
                return self._build_no_data_result(
                    message=message,
                    pipeline_parameters=pipeline_parameters,
                    vtc_entry=vtc_entry,
                    penetration_filters=penetration_context,
                    base_date=base_date_str,
                    compare_date=compare_date_str,
                )

            base_total_device_count = self._calculate_total_device_count(base_day_slice)
            compare_total_device_count = self._calculate_total_device_count(compare_day_slice)

            if base_total_device_count == 0 and vtc_entry:
                fallback_base = vtc_entry.get('base_total_device_count', 0)
                if fallback_base:
                    self.logger.warning("Base slice device count zero after filtering, using VTC fallback",
                                        extra={'fallback_value': fallback_base})
                base_total_device_count = fallback_base

            if compare_total_device_count == 0 and vtc_entry:
                fallback_compare = vtc_entry.get('compare_total_device_count', 0)
                if fallback_compare:
                    self.logger.warning("Compare slice device count zero after filtering, using VTC fallback",
                                        extra={'fallback_value': fallback_compare})
                compare_total_device_count = fallback_compare

            if base_total_device_count == 0 or compare_total_device_count == 0:
                message = "Zero device counts detected after Gate Wise filtering"
                self.logger.warning(message, extra={})
                return self._build_no_data_result(
                    message=message,
                    pipeline_parameters=pipeline_parameters,
                    vtc_entry=vtc_entry,
                    penetration_filters=penetration_context,
                    base_date=base_date_str,
                    compare_date=compare_date_str,
                )

            total_data_days = 0
            if not historical_slice.empty and 'metrics_date' in historical_slice.columns:
                total_data_days = len(historical_slice['metrics_date'].dropna().unique())

            filtered_all = pd.concat([base_day_slice, compare_day_slice], ignore_index=True)

            comparison_type = pipeline_parameters.get(
                'comparison_type',
                vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
            )

            markers_result = self._process_markers_vectorized(
                filtered_all,
                base_version,
                compare_version,
                compare_date_ts,
                vtc_entry,
                platform,
                historical_slice,
                base_total_device_count,
                compare_total_device_count
            )

            if not markers_result:
                return self._build_no_data_result(
                    message="No markers produced after filtering",
                    pipeline_parameters=pipeline_parameters,
                    vtc_entry=vtc_entry,
                    penetration_filters=penetration_context,
                    base_date=base_date_str,
                    compare_date=compare_date_str,
                )

            self.logger.info(
                "✅ Post-tune success rate metrics calculation completed",
                extra={
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "markers_processed": len(markers_result),
                    "base_records": len(base_day_slice),
                    "compare_records": len(compare_day_slice),
                    "affected_window": self.affected_window_days,
                    "statistical_window": self.statistical_window_days,
                }
            )

            analysis_settings = {
                'statistical_window_days': self.statistical_window_days,
                'affected_window_days': self.affected_window_days,
                'temporal_config': pipeline_parameters.get('comparison_temporal_config'),
            }

            result = {
                'status': 'success',
                'data': markers_result,
                'analysis_settings': analysis_settings,
                'calculation_mode': 'strategy_aligned',
                'comparison_type': comparison_type,
                'metadata': {
                    'penetration_filters': penetration_context,
                    'slice_diagnostics': self._slice_diagnostics,
                    'base_version_date': base_date_str,
                    'compare_version_date': compare_date_str,
                    'total_data_days': total_data_days,
                    'base_total_device_count': base_total_device_count,
                    'compare_total_device_count': compare_total_device_count,
                }
            }

            if vtc_entry is not None:
                result['vtc_entry'] = vtc_entry

            return result

        except Exception as e:
            self.logger.error(f"Error in calculate_metrics_separated: {e}", extra={})
            return {"status": "error", "message": str(e)}

    def _process_markers_vectorized(self,
                                   all_data: pd.DataFrame,
                                   base_version: str,
                                   compare_version: str,
                                   compare_date: Optional[pd.Timestamp],
                                   vtc_entry: Optional[Dict[str, Any]],
                                   platform: Optional[str],
                                   historical_data: pd.DataFrame,
                                   base_total_device_count: int,
                                   compare_total_device_count: int) -> List[Dict[str, Any]]:
        """
        Process markers using vectorized operations for efficiency.

        Implements the same marker processing logic as all_issues_error_compare
        but adapted for flat DataFrame schema with columns: all_fields, code, count.

        Args:
            all_data: Combined DataFrame with flat schema (all_fields, code, count columns)
            base_version: Base version identifier
            compare_version: Compare version identifier
            compare_date: Target comparison date
            vtc_entry: VTC entry with metadata
            platform: Platform identifier

        Returns:
            List of marker dictionaries with calculated metrics
        """
        markers_result = []

        # Check if we have flat schema data with required columns
        if all_data.empty:
            self.logger.warning("No data found for processing", extra={})
            return markers_result

        # Validate required flat schema columns
        required_columns = ['all_fields', 'code', 'count']
        missing_columns = [col for col in required_columns if col not in all_data.columns]
        if missing_columns:
            self.logger.error(f"Missing required flat schema columns: {missing_columns}. "
                            f"Available columns: {list(all_data.columns)}")
            return markers_result

        # Discover unique markers from the data (same pattern as all_issues_error_compare)
        unique_markers = all_data['code'].unique() if 'code' in all_data.columns else []

        if len(unique_markers) == 0:
            self.logger.warning("No markers found in data 'code' column", extra={})
            return markers_result

        self.logger.info(f"Processing {len(unique_markers)} discovered markers for post-tune success rate")

        # Process each discovered marker
        for marker in unique_markers:
            try:
                marker_stats = self._calculate_marker_statistics(
                    all_data=all_data,
                    marker=marker,
                    base_version=base_version,
                    compare_version=compare_version,
                    compare_date=compare_date,
                    base_total_device_count=base_total_device_count,
                    compare_total_device_count=compare_total_device_count,
                    historical_data=historical_data,
                )

                if marker_stats:
                    markers_result.append(marker_stats)

            except Exception as e:
                self.logger.warning(f"Error processing marker {marker}: {str(e)}")
                continue

        return markers_result

    def _calculate_marker_statistics(self,
                                    all_data: pd.DataFrame,
                                    marker: str,
                                    base_version: str,
                                    compare_version: str,
                                    compare_date: Optional[pd.Timestamp],
                                    base_total_device_count: int,
                                    compare_total_device_count: int,
                                    historical_data: pd.DataFrame) -> Optional[Dict[str, Any]]:
        """
        Calculate statistics for a single marker using flat schema data.

        Follows all_issues_error_compare pattern with columns: all_fields, code, count.

        Args:
            all_data: DataFrame with flat schema (all_fields, code, count columns)
            marker: Marker name (same as 'code' column value)
            base_version: Base version identifier
            compare_version: Compare version identifier
            compare_date: Target comparison date
            vtc_entry: VTC entry with metadata

        Returns:
            Dict with marker statistics following all_issues_error_compare format
        """
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(f"Zero device counts for marker {marker}: base={base_total_device_count}, compare={compare_total_device_count}")
            return None

        # Filter data to this specific marker (code)
        marker_data = all_data[all_data['code'] == marker].copy()
        if marker_data.empty:
            self.logger.debug(f"No data found for marker {marker}", extra={})
            return None

        # Separate base and compare data using _data_source tags
        base_data = marker_data[marker_data['_data_source'] == 'base'].copy()
        compare_data = marker_data[marker_data['_data_source'] == 'compare'].copy()

        # FOR POST_TUNE_SUCCESS_RATE: Use metrics_average directly (already percentages)
        # This is different from all_issues_error_compare which calculates from counts
        base_percentage = self._extract_metrics_average(base_data, base_version)
        compare_percentage = self._extract_metrics_average(compare_data, compare_version)

        # Calculate device counts for compatibility (but don't use for percentage calculation)
        base_affected_count = self._calculate_affected_counts_flat(base_data, base_version)
        compare_affected_count = self._calculate_affected_counts_flat(compare_data, compare_version)

        # Calculate difference using same formula as all_issues_error_compare
        if base_percentage > 0:
            difference = ((compare_percentage - base_percentage) / base_percentage) * 100
        else:
            difference = -9999.0 if compare_percentage > 0 else 0.0

        # Calculate historical statistics from base data only
        marker_historical = pd.DataFrame()
        if historical_data is not None and not historical_data.empty:
            marker_historical = historical_data.copy()
            if '_data_source' in marker_historical.columns:
                marker_historical = marker_historical[marker_historical['_data_source'] == 'base']
            if 'code' in marker_historical.columns:
                marker_historical = marker_historical[marker_historical['code'] == marker]

        historical_stats = self._calculate_historical_statistics_flat(marker_historical, base_version)

        # Return same format as all_issues_error_compare
        return {
            'marker': marker,
            'base_affected_count': int(base_affected_count),
            'compare_affected_count': int(compare_affected_count),
            'base_metrics': base_percentage,
            'compare_metrics': compare_percentage,
            'difference': round(difference, 4),
            'moving_average': historical_stats.get('moving_average', 0.0),
            'std_dev': historical_stats.get('standard_deviation', 0.0),
            'base_moving_average': historical_stats.get('moving_average', 0.0),
            'base_standard_deviation': historical_stats.get('standard_deviation', 0.0),
            'base_total_device_count': base_total_device_count,
            'compare_total_devices': compare_total_device_count,
            'calculation_mode': 'flat_schema',
            'comparison_type': 'Date Wise Comparison'
        }

    def _ensure_dataframe(self, data: Optional[Union[pd.DataFrame, List[Dict[str, Any]], Dict[str, Any]]]) -> pd.DataFrame:
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data) if data else pd.DataFrame()
        if isinstance(data, dict):
            return pd.DataFrame([data])
        if data is None:
            return pd.DataFrame()
        self.logger.warning("Unexpected data type for metrics calculation", extra={"type": type(data).__name__})
        return pd.DataFrame()

    def _normalize_partner(self, partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_str = str(partner).strip().lower()
        return partner_str or None

    def _coerce_timestamp(self, value: Any) -> Optional[pd.Timestamp]:
        if value in (None, ''):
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
        if getattr(ts, 'tzinfo', None):
            ts = ts.tz_localize(None)
        return ts

    def _prepare_filtered_slice(self,
                                data: pd.DataFrame,
                                dataset_name: str,
                                target_date: Optional[pd.Timestamp],
                                partner_normalized: Optional[str],
                                filters: List[str],
                                *,
                                window_days: Optional[int],
                                include_anchor: bool) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            'dataset': dataset_name,
            'target_date': target_date.strftime('%Y-%m-%d') if isinstance(target_date, pd.Timestamp) else None,
            'filters': filters,
        }

        if data is None or data.empty:
            diagnostics['status'] = 'empty_input'
            diagnostics['rows_after'] = 0
            return pd.DataFrame(), diagnostics

        df = data.copy()
        df, coerce_ctx = self._coerce_metrics_date_column(df)
        diagnostics.update(coerce_ctx)

        if 'metrics_date' not in df.columns:
            diagnostics['status'] = 'missing_metrics_date'
            diagnostics['rows_after'] = 0
            return df.iloc[0:0], diagnostics

        target_norm = target_date.tz_localize(None) if isinstance(target_date, pd.Timestamp) and target_date.tzinfo else target_date

        if isinstance(target_norm, pd.Timestamp):
            if window_days is None:
                mask = df['metrics_date'] == target_norm.normalize()
            else:
                span = max(window_days - 1, 0)
                anchor = target_norm.normalize()
                start_date = anchor - pd.Timedelta(days=span)
                if include_anchor:
                    mask = (df['metrics_date'] >= start_date) & (df['metrics_date'] <= anchor)
                else:
                    mask = (df['metrics_date'] >= start_date) & (df['metrics_date'] < anchor)
            df = df[mask]
        diagnostics['rows_after_date'] = int(len(df))

        if df.empty:
            diagnostics['status'] = 'empty_after_date'
            diagnostics['rows_after'] = 0
            return df, diagnostics

        df, partner_ctx = self._apply_partner_filter(df, partner_normalized)
        diagnostics['partner_filter'] = partner_ctx
        if df.empty:
            diagnostics['status'] = 'empty_after_partner'
            diagnostics['rows_after'] = 0
            return df, diagnostics

        df, penetration_ctx = self._apply_penetration_filter(df, filters, dataset_name)
        diagnostics.update(penetration_ctx)
        diagnostics['rows_after'] = int(len(df))
        diagnostics.setdefault('status', 'ok' if not df.empty else penetration_ctx.get('reason', 'empty_after_penetration'))

        return df, diagnostics

    def _coerce_metrics_date_column(self, df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {'metrics_date_present': 'metrics_date' in df.columns}

        if 'metrics_date' not in df.columns:
            return df, context

        coerced = pd.to_datetime(df['metrics_date'], errors='coerce')
        try:
            coerced = coerced.dt.tz_localize(None)
        except (AttributeError, TypeError):
            pass

        df = df.copy()
        df['metrics_date'] = coerced
        before = len(df)
        df = df[df['metrics_date'].notna()]
        if not df.empty:
            df['metrics_date'] = df['metrics_date'].dt.normalize()

        context['rows_after_date_coercion'] = int(len(df))
        context['rows_dropped_due_to_nat'] = int(before - len(df))
        return df, context

    def _apply_partner_filter(self, df: pd.DataFrame, partner_normalized: Optional[str]) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context = {
            'applied': False,
            'rows_before': int(len(df)),
            'rows_after': int(len(df)),
        }

        if not partner_normalized or df.empty:
            context['reason'] = 'no_partner'
            return df, context

        mask = pd.Series(False, index=df.index)
        checked_columns: List[str] = []

        if 'partner' in df.columns:
            mask |= df['partner'].astype(str).str.lower() == partner_normalized
            checked_columns.append('partner')

        if 'attributes' in df.columns:
            checked_columns.append('attributes')
            mask |= df['attributes'].apply(
                lambda attr: str(attr.get('partner', '')).lower() == partner_normalized if isinstance(attr, dict) else False
            )

        context['columns_checked'] = checked_columns

        if not mask.any():
            context.update({'applied': True, 'rows_after': 0, 'reason': 'no_match'})
            self.logger.warning("Partner filter removed all rows", extra={'partner': partner_normalized, 'dataset': checked_columns})
            return df.iloc[0:0], context

        filtered = df[mask]
        context.update({'applied': True, 'rows_after': int(len(filtered))})
        return filtered, context

    def _apply_penetration_filter(self, df: pd.DataFrame, filters: List[str], dataset_name: str) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {
            'penetration_filters_applied': filters,
            'rows_before_penetration': int(len(df)),
            'rows_after_penetration': int(len(df)),
        }

        if not filters or df.empty:
            context['reason'] = 'no_filters' if filters else 'empty_df'
            return df, context

        filter_set = {str(value).lower() for value in filters if value}
        if not filter_set:
            context['reason'] = 'no_filters'
            return df, context

        values = None
        if 'xconf_group' in df.columns:
            values = df['xconf_group'].astype(str).str.lower()
        elif 'attributes' in df.columns:
            values = df['attributes'].apply(
                lambda attr: str(attr.get('xconf_group', '')).lower() if isinstance(attr, dict) else ''
            )

        if values is None:
            context['reason'] = 'missing_column'
            self.logger.warning("No xconf_group information found for penetration filtering", extra={'dataset': dataset_name})
            return df, context

        mask = values.isin(filter_set)
        filtered = df[mask]
        context['rows_after_penetration'] = int(len(filtered))
        context['available_groups'] = sorted(set(values.dropna()))

        if filtered.empty:
            context['reason'] = 'empty_after_penetration'
            self.logger.warning(
                "Penetration filter removed all rows",
                extra={'dataset': dataset_name, 'filters': list(filter_set), 'available_groups': context['available_groups']}
            )

        return filtered, context

    def _calculate_total_device_count(self, df: pd.DataFrame) -> int:
        if df is None or df.empty:
            return 0

        candidate_columns = [
            'total_devices',
            'total_reported',
            'metrics_total',
            'mac_count',
            'device_reported',
            'count',
        ]

        for column in candidate_columns:
            if column not in df.columns:
                continue
            series = pd.to_numeric(df[column], errors='coerce')
            series = series.dropna()
            if series.empty:
                continue
            value = int(series.max()) if series.nunique() > 1 else int(series.iloc[0])
            if value > 0:
                return value

        return 0

    def _build_no_data_result(self,
                              *,
                              message: str,
                              pipeline_parameters: Dict[str, Any],
                              vtc_entry: Optional[Dict[str, Any]],
                              penetration_filters: Dict[str, Any],
                              base_date: Optional[str],
                              compare_date: Optional[str]) -> Dict[str, Any]:
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        analysis_settings = {
            'statistical_window_days': self.statistical_window_days,
            'affected_window_days': self.affected_window_days,
            'temporal_config': pipeline_parameters.get('comparison_temporal_config'),
        }

        result = {
            'status': 'no_data',
            'data': [],
            'analysis_settings': analysis_settings,
            'calculation_mode': 'strategy_aligned',
            'comparison_type': comparison_type,
            'message': message,
            'metadata': {
                'penetration_filters': penetration_filters,
                'slice_diagnostics': self._slice_diagnostics,
                'base_version_date': base_date,
                'compare_version_date': compare_date,
            }
        }

        if vtc_entry is not None:
            result['vtc_entry'] = vtc_entry

        return result

    def _calculate_affected_counts(self,
                                  data: pd.DataFrame,
                                  marker: str,
                                  is_pre_release: bool = False) -> float:
        """
        Calculate success rate percentage for a marker.

        For post_tune_success_rate, we use metrics_percentage instead of device_reported
        since this feature measures success rates, not failure counts.

        Args:
            data: DataFrame with version data
            marker: Marker to calculate success rate for
            is_pre_release: Whether this is a pre-release version

        Returns:
            Success rate percentage (possibly averaged)
        """
        if data.empty:
            return 0.0

        # Map configuration marker names to actual data parameter names
        marker_mapping = {
            'QAM_LINEAR': 'QAM LINEAR success',
            'QAM_MDVR': 'QAM MDVR success',
            'IP_LINEAR': 'IP LINEAR success',
            'INSTANT_VOD': 'INSTANT VOD success',
            'IP_VOD': 'IP VOD success',
            'IP_EAS': 'IP EAS success',
            'IP_CDVR': 'IP CDVR success'
        }

        # Get the actual parameter name from the mapping
        actual_marker = marker_mapping.get(marker, marker)

        # Filter to affected window
        if self.affected_window_days > 1 and len(data) > 1:
            # Sort by date and take last N days
            data_sorted = data.sort_values('metrics_date')
            data_window = data_sorted.tail(self.affected_window_days)
        else:
            data_window = data

        # Extract marker success rates
        daily_rates = []
        for _, row in data_window.iterrows():
            params = row.get('parameters', {})
            if isinstance(params, dict) and actual_marker in params:
                marker_data = params[actual_marker]
                if isinstance(marker_data, dict):
                    metrics = marker_data.get('metrics', {})
                    if isinstance(metrics, dict):
                        # Use metrics_average for success rate (already as actual percentage)
                        success_rate = metrics.get('metrics_average', 0.0)
                        daily_rates.append(success_rate)

        # Average for pre-release, latest for post-release
        if daily_rates:
            if is_pre_release and len(daily_rates) > 1:
                return np.mean(daily_rates)
            else:
                # For post-release or single day, use the latest value
                return daily_rates[-1] if daily_rates else 0.0

        return 0.0

    def _get_device_count(self,
                         data: pd.DataFrame,
                         marker: str) -> int:
        """
        Get the total_reported device count for a marker.

        Args:
            data: DataFrame with version data
            marker: Marker to get device count for

        Returns:
            Total device count
        """
        if data.empty:
            return 0

        # Map configuration marker names to actual data parameter names
        marker_mapping = {
            'QAM_LINEAR': 'QAM LINEAR success',
            'QAM_MDVR': 'QAM MDVR success',
            'IP_LINEAR': 'IP LINEAR success',
            'INSTANT_VOD': 'INSTANT VOD success',
            'IP_VOD': 'IP VOD success',
            'IP_EAS': 'IP EAS success',
            'IP_CDVR': 'IP CDVR success'
        }

        # Get the actual parameter name from the mapping
        actual_marker = marker_mapping.get(marker, marker)

        # Get the latest device count
        for _, row in data.iterrows():
            params = row.get('parameters', {})
            if isinstance(params, dict) and actual_marker in params:
                marker_data = params[actual_marker]
                if isinstance(marker_data, dict):
                    metrics = marker_data.get('metrics', {})
                    if isinstance(metrics, dict):
                        return metrics.get('total_reported', 0)

        return 0

    def _calculate_historical_statistics(self,
                                        base_data: pd.DataFrame,
                                        marker: str) -> Dict[str, float]:
        """
        Calculate percentage-based historical statistics for a marker.

        Uses the statistical window (typically 15 days) to calculate
        moving average and standard deviation of daily success rate percentages.

        Args:
            base_data: DataFrame with base version data
            marker: Marker to calculate statistics for

        Returns:
            Dict with moving_average and std_dev (percentage-based)
        """
        if base_data.empty:
            return {'moving_average': 0.0, 'std_dev': 0.0}

        # Map configuration marker names to actual data parameter names
        marker_mapping = {
            'QAM_LINEAR': 'QAM LINEAR success',
            'QAM_MDVR': 'QAM MDVR success',
            'IP_LINEAR': 'IP LINEAR success',
            'INSTANT_VOD': 'INSTANT VOD success',
            'IP_VOD': 'IP VOD success',
            'IP_EAS': 'IP EAS success',
            'IP_CDVR': 'IP CDVR success'
        }

        # Get the actual parameter name from the mapping
        actual_marker = marker_mapping.get(marker, marker)

        # Sort by date and take statistical window
        data_sorted = base_data.sort_values('metrics_date')
        data_window = data_sorted.tail(self.statistical_window_days)

        # Extract daily success rate percentages for the marker
        daily_percentages = []
        for _, row in data_window.iterrows():
            params = row.get('parameters', {})
            if isinstance(params, dict) and actual_marker in params:
                marker_data = params[actual_marker]
                if isinstance(marker_data, dict):
                    metrics = marker_data.get('metrics', {})
                    if isinstance(metrics, dict):
                        # Use metrics_average for success rate
                        percentage = metrics.get('metrics_average', 0.0)
                        daily_percentages.append(percentage)

        # Calculate statistics
        if daily_percentages:
            moving_avg = np.mean(daily_percentages)
            std_dev = np.std(daily_percentages, ddof=0)  # Population std dev
            return {
                'moving_average': round(moving_avg, 4),
                'std_dev': round(std_dev, 4)
            }

        return {'moving_average': 0.0, 'std_dev': 0.0}

    def _extract_metrics_average(self, data: pd.DataFrame, version: str) -> float:
        """
        Extract metrics_average from post_tune_success_rate data.

        For post_tune_success_rate, metrics_average contains the actual success rate percentage.
        This is different from all_issues_error_compare which calculates percentages from counts.

        Args:
            data: DataFrame with flat schema (all_fields, code, metrics_average columns)
            version: Version identifier to match against all_fields column

        Returns:
            Average metrics_average value for the version
        """
        if data.empty:
            return 0.0

        # Filter to exact version match
        version_data = data[data['all_fields'] == version]

        if version_data.empty:
            return 0.0

        # Use metrics_average directly (already a percentage)
        if 'metrics_average' in version_data.columns:
            avg_value = version_data['metrics_average'].mean()
            return float(avg_value) if not pd.isna(avg_value) else 0.0
        else:
            self.logger.warning(f"No metrics_average column found for {version}", extra={})
            return 0.0

    def _calculate_affected_counts_flat(self, data: pd.DataFrame, version: str) -> int:
        """
        Calculate affected counts from flat schema data.

        Follows the same pattern as all_issues_error_compare._calculate_affected_counts.

        Args:
            data: DataFrame with flat schema (all_fields, code, count columns)
            version: Version identifier to match against all_fields column

        Returns:
            Sum of counts for the version
        """
        if data.empty:
            return 0

        # Filter to exact version match (same as all_issues_error_compare)
        version_data = data[data['all_fields'] == version]

        if version_data.empty:
            return 0

        # Sum all counts for this version
        return int(version_data['count'].sum())

    def _calculate_historical_statistics_flat(self, data: pd.DataFrame, version: str) -> Dict[str, float]:
        """
        Calculate historical statistics from flat schema data.

        Follows the same pattern as all_issues_error_compare._calculate_legacy_rolling_statistics.

        Args:
            data: DataFrame with flat schema containing historical data
            version: Version identifier

        Returns:
            Dict with moving_average and standard_deviation (percentages)
        """
        if data.empty or 'metrics_date' not in data.columns:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}

        # Filter to specific version
        version_data = data[data['all_fields'] == version]
        if version_data.empty:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}

        # Group by date and calculate daily percentages
        if 'total_count' in version_data.columns:
            # Group by date: sum count and total_count for each day
            daily = version_data.groupby('metrics_date').agg({
                'count': 'sum',
                'total_count': 'sum'
            })
            # Calculate daily percentage for each day
            daily['daily_percentage'] = (daily['count'] / daily['total_count']) * 100
            # Remove days with zero total_count
            daily = daily[daily['total_count'] > 0]
            daily_percentages = daily['daily_percentage'].values
        elif 'total_devices' in version_data.columns:
            # Alternative column name for total devices
            daily = version_data.groupby('metrics_date').agg({
                'count': 'sum',
                'total_devices': 'sum'
            })
            daily['daily_percentage'] = (daily['count'] / daily['total_devices']) * 100
            daily = daily[daily['total_devices'] > 0]
            daily_percentages = daily['daily_percentage'].values
        else:
            # No total count available - cannot calculate percentages
            self.logger.warning("No total_count or total_devices column found - cannot calculate percentages", extra={})
            return {'moving_average': 0.0, 'standard_deviation': 0.0}

        # Calculate statistics
        if len(daily_percentages) > 0:
            moving_average = float(np.mean(daily_percentages))
            standard_deviation = float(np.std(daily_percentages, ddof=0))  # Population std dev
            return {
                'moving_average': moving_average,
                'standard_deviation': standard_deviation
            }

        return {'moving_average': 0.0, 'standard_deviation': 0.0}