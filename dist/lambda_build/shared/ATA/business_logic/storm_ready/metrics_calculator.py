"""
Storm Ready Metrics Calculator with full parity to all_issues_error_compare.

This module analyzes storm readiness metrics across device firmware versions,
calculating percentage-based statistics and maintaining complete data separation.
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Union, Tuple
import uuid
import logging

from shared.ATA.business_logic.base import BaseMetricsCalculator
from shared.ATA.ata_result_schema import SchemaTransformer

from src.utils.logger import logger as powertools_logger

class StormReadyMetricsCalculator(BaseMetricsCalculator):
    """
    Metrics calculator for storm readiness analysis with full parity to all_issues_error_compare.

    Key features:
    - Complete data separation between base and compare versions
    - Percentage-based historical statistics (moving average, std dev)
    - Pre-release averaging over time windows
    - Vectorized marker processing for performance
    - Enhanced logging and validation
    """

    def __init__(self, data_fetcher=None, logger=None):
        """Initialize Storm Ready metrics calculator."""
        super().__init__()  # BaseMetricsCalculator doesn't take parameters

        # Override logger if provided
        if logger is not None:
            self.logger = logger or powertools_logger

        # Store data_fetcher
        self.data_fetcher = data_fetcher
        self.schema_transformer = SchemaTransformer()

        # Initialize hierarchical reconstructor
        from shared.ATA.business_logic.storm_ready.hierarchical_reconstructor import StormReadyHierarchicalReconstructor
        self.reconstructor = StormReadyHierarchicalReconstructor(self.logger)

        self._slice_diagnostics: List[Dict[str, Any]] = []
        self._latest_status: str = "idle"
        self._latest_message: Optional[str] = None
        self._latest_metadata: Dict[str, Any] = {}

    def _reset_execution_state(self) -> None:
        self._slice_diagnostics = []
        self._latest_status = "idle"
        self._latest_message = None
        self._latest_metadata = {}

    def get_latest_status(self) -> str:
        return self._latest_status

    def get_latest_metadata(self) -> Dict[str, Any]:
        return self._latest_metadata

    def get_latest_message(self) -> Optional[str]:
        return self._latest_message

    def calculate_metrics(self, **kwargs) -> List[Dict[str, Any]]:
        """
        Calculate storm ready metrics (required abstract method).

        This method delegates to calculate_metrics_separated for actual implementation.

        Args:
            **kwargs: Keyword arguments passed to calculate_metrics_separated

        Returns:
            List of dictionaries containing calculated metrics
        """
        # Delegate to the separated metrics calculation method
        return self.calculate_metrics_separated(**kwargs) if kwargs else []

    def calculate_metrics_separated(
        self,
        base_data: pd.DataFrame,
        compare_data: pd.DataFrame,
        base_total_device_count: int,
        compare_total_device_count: int,
        release_type: str,
        affected_window_days: int,
        statistical_window_days: int,
        compare_date: datetime,
        base_version_date: Optional[datetime] = None,
        compare_version_date: Optional[datetime] = None,
        pipeline_parameters: Optional[Dict[str, Any]] = None,
        partner: Optional[str] = None,
        vtc_entry: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Calculate storm ready metrics with Gate Wise separation safeguards."""

        self._reset_execution_state()

        pipeline_parameters = pipeline_parameters or {}
        penetration_filters = pipeline_parameters.get('penetration_filters', {})
        base_filters = penetration_filters.get('base', [])
        compare_filters = penetration_filters.get('compare', [])
        penetration_context = {
            'base': base_filters,
            'compare': compare_filters,
            'context': penetration_filters.get('context', {}),
        }

        partner_normalized = self._normalize_partner(partner or pipeline_parameters.get('partner'))

        resolved_dates = pipeline_parameters.get('resolved_dates', {})
        base_date_ts = (
            self._coerce_timestamp(base_version_date)
            or self._coerce_timestamp(resolved_dates.get('base_version_date'))
            or self._coerce_timestamp(compare_date)
        )
        compare_date_ts = (
            self._coerce_timestamp(compare_version_date)
            or self._coerce_timestamp(resolved_dates.get('compare_version_date'))
            or self._coerce_timestamp(compare_date)
        )

        if base_date_ts is None or compare_date_ts is None:
            message = "Missing version-specific dates for storm_ready Gate Wise analysis"
            self.logger.error(
                message,
                extra={
                    "base_version_date": base_version_date,
                    "compare_version_date": compare_version_date,
                    "resolved_dates": resolved_dates,
                },
            )
            self._latest_status = 'no_data'
            self._latest_message = message
            self._latest_metadata = {}
            return []

        self.logger.info(
            "📊 [STORM_READY] Starting separated metrics calculation",
            extra={
                "release_type": release_type,
                "affected_window": affected_window_days,
                "statistical_window": statistical_window_days,
                "base_filters": base_filters,
                "compare_filters": compare_filters,
            },
        )

        # Validate data separation and normalize inputs
        if not self._validate_data_separation(base_data, compare_data):
            self.logger.error(
                "❌ Data separation validation failed",
                extra={
                    "feature": "storm_ready",
                    "base_rows": len(base_data) if hasattr(base_data, '__len__') else 'unknown',
                    "compare_rows": len(compare_data) if hasattr(compare_data, '__len__') else 'unknown',
                }
            )
            self._latest_status = 'error'
            self._latest_message = 'Data separation validation failed'
            self._latest_metadata = {}
            return []

        base_df = self._fix_platform_field(self._normalize_data_format(base_data), 'unknown')
        compare_df = self._fix_platform_field(self._normalize_data_format(compare_data), 'unknown')

        base_filtered, base_diag = self._prepare_filtered_slice(
            base_df,
            dataset_name='base_slice',
            target_date=base_date_ts,
            partner_normalized=partner_normalized,
            filters=base_filters,
        )
        compare_filtered, compare_diag = self._prepare_filtered_slice(
            compare_df,
            dataset_name='compare_slice',
            target_date=compare_date_ts,
            partner_normalized=partner_normalized,
            filters=compare_filters,
        )
        historical_slice, historical_diag = self._prepare_historical_slice(
            base_filtered,
            base_date_ts,
            statistical_window_days,
        )

        self._slice_diagnostics = [base_diag, compare_diag, historical_diag]

        if base_diag.get('rows_on_target_date', 0) == 0:
            message = "No base data available after Gate Wise filtering"
            self.logger.warning(message, extra={'diagnostics': base_diag})
            self._latest_status = 'no_data'
            self._latest_message = message
            self._latest_metadata = {}
            return []

        if compare_diag.get('rows_on_target_date', 0) == 0:
            message = "No compare data available after Gate Wise filtering"
            self.logger.warning(message, extra={'diagnostics': compare_diag})
            self._latest_status = 'no_data'
            self._latest_message = message
            self._latest_metadata = {}
            return []

        base_total_device_count = self._calculate_total_device_count(
            base_filtered,
            base_total_device_count,
            base_date_ts,
            'base_slice',
        )
        compare_total_device_count = self._calculate_total_device_count(
            compare_filtered,
            compare_total_device_count,
            compare_date_ts,
            'compare_slice',
        )

        if base_total_device_count <= 0 or compare_total_device_count <= 0:
            message = "Zero device counts detected after Gate Wise filtering"
            self.logger.warning(
                message,
                extra={
                    'base_total_device_count': base_total_device_count,
                    'compare_total_device_count': compare_total_device_count,
                },
            )
            self._latest_status = 'no_data'
            self._latest_message = message
            self._latest_metadata = {}
            return []

        base_reference_date = base_date_ts
        compare_reference_date = compare_date_ts

        base_affected = self._calculate_affected_counts(
            base_filtered,
            base_total_device_count,
            release_type,
            affected_window_days,
            base_reference_date.to_pydatetime(),
        )

        compare_affected = self._calculate_affected_counts(
            compare_filtered,
            compare_total_device_count,
            release_type,
            affected_window_days,
            compare_reference_date.to_pydatetime(),
        )

        base_stats = self._calculate_historical_statistics(
            base_filtered,
            base_total_device_count,
            statistical_window_days,
            base_reference_date.to_pydatetime(),
        )

        markers = self._build_marker_results(
            base_affected,
            compare_affected,
            base_stats,
            base_total_device_count,
            compare_total_device_count,
            release_type,
        )

        base_date_str = base_reference_date.strftime('%Y-%m-%d')
        compare_date_str = compare_reference_date.strftime('%Y-%m-%d')

        self._latest_status = 'success'
        self._latest_message = None
        self._latest_metadata = {}

        self.logger.info(
            "✅ [STORM_READY] Metrics calculation complete",
            extra={
                'marker_count': len(markers),
                'has_data': len(markers) > 0,
                'base_total_device_count': base_total_device_count,
                'compare_total_device_count': compare_total_device_count,
            },
        )

        return markers

    def _extract_metric_fields(self, metrics: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize metric fields from hierarchical parameters."""

        if not isinstance(metrics, dict):
            return {}

        total_reported = metrics.get('total_reported')
        if total_reported is None:
            total_reported = metrics.get('total_device_count')

        return {
            'device_reported': metrics.get('device_reported', 0),
            'total_reported': total_reported if total_reported is not None else 0,
            'metrics_percentage': metrics.get('metrics_percentage'),
            'metrics_average': metrics.get('metrics_average'),
        }

    def _validate_data_separation(self, base_data: pd.DataFrame, compare_data: pd.DataFrame) -> bool:
        """Validate complete data separation between base and compare."""

        # Check data source tags
        if '_data_source' not in base_data.columns or '_data_source' not in compare_data.columns:
            self.logger.error(
                "Missing _data_source column in data",
                extra={
                    "feature": "storm_ready",
                    "base_columns": list(base_data.columns) if hasattr(base_data, 'columns') else [],
                    "compare_columns": list(compare_data.columns) if hasattr(compare_data, 'columns') else [],
                }
            )
            return False

        # Handle empty DataFrames - they are valid
        if base_data.empty and compare_data.empty:
            self.logger.warning(
                "Both base and compare data are empty",
                extra={"feature": "storm_ready"}
            )
            return True  # Allow empty data to proceed

        # Get unique sources, handling empty DataFrames
        base_sources = base_data['_data_source'].unique() if not base_data.empty else []
        compare_sources = compare_data['_data_source'].unique() if not compare_data.empty else []

        if len(base_sources) > 0 and not all(s == 'base' for s in base_sources):
            self.logger.error(
                f"Base data contains non-base sources: {base_sources}",
                extra={
                    "feature": "storm_ready",
                    "expected_sources": ['base'],
                    "actual_sources": list(base_sources),
                }
            )
            return False

        if len(compare_sources) > 0 and not all(s == 'compare' for s in compare_sources):
            self.logger.error(
                f"Compare data contains non-compare sources: {compare_sources}",
                extra={
                    "feature": "storm_ready",
                    "expected_sources": ['compare'],
                    "actual_sources": list(compare_sources),
                }
            )
            return False

        # Check for doc_id overlap
        if '_doc_id' in base_data.columns and '_doc_id' in compare_data.columns:
            base_ids = set(base_data['_doc_id'])
            compare_ids = set(compare_data['_doc_id'])
            overlap = base_ids & compare_ids

            if overlap:
                self.logger.error(
                    f"Doc ID overlap detected: {len(overlap)} shared IDs",
                    extra={
                        "feature": "storm_ready",
                        "overlap_count": len(overlap),
                        "sample_overlap": list(overlap)[:5] if overlap else [],
                    }
                )
                return False

        self.logger.info(
            "✅ Data separation validation passed",
            extra={"feature": "storm_ready"}
        )
        return True

    def _normalize_data_format(self, data: Union[pd.DataFrame, List, None]) -> pd.DataFrame:
        """Handle different return types from bulk_enhanced fetcher."""

        if isinstance(data, list):
            return pd.DataFrame(data) if data else pd.DataFrame()
        elif data is None:
            return pd.DataFrame()
        # Already a DataFrame
        return data

    def _fix_platform_field(self, data: pd.DataFrame, default_platform: str) -> pd.DataFrame:
        """Check and populate missing platform fields."""

        if data.empty:
            return data

        if 'platform' not in data.columns or data['platform'].isna().all():
            data['platform'] = default_platform
            self.logger.info(
                f"Fixed missing platform field with: {default_platform}",
                extra={
                    "feature": "storm_ready",
                    "default_platform": default_platform,
                    "row_count": len(data)
                }
            )

        return data

    def _calculate_affected_counts(
        self,
        data: pd.DataFrame,
        total_device_count: int,
        release_type: str,
        window_days: int,
        reference_date: datetime
    ) -> Dict[str, Dict[str, Any]]:
        """
        Calculate affected counts with pre-release averaging.

        For pre-release: Average counts over window
        For post-release: Single day counts
        """

        if data.empty:
            return {}

        # Filter to window
        if release_type == 'pre':
            # Pre-release: Use full window for averaging
            start_date = reference_date - timedelta(days=window_days)
            window_data = data[
                (data['metrics_date'] >= start_date) &
                (data['metrics_date'] <= reference_date)
            ]
        else:
            # Post-release: Single day only
            window_data = data[data['metrics_date'] == reference_date]

        if window_data.empty:
            return {}

        # Extract markers from parameters (handling hierarchical data)
        markers: Dict[str, Dict[str, List[float]]] = {}
        for _, row in window_data.iterrows():
            if 'parameters' in row and isinstance(row['parameters'], dict):
                # Flatten hierarchical data if present
                flattened = self._flatten_hierarchical_parameters(row['parameters'])

                for metric_path, metrics in flattened.items():
                    entry = markers.setdefault(
                        metric_path,
                        {'device': [], 'total': [], 'percentage': []}
                    )

                    device_count = metrics.get('device_reported')
                    if device_count is not None:
                        entry['device'].append(float(device_count))

                    total_count = metrics.get('total_reported')
                    if total_count is not None:
                        entry['total'].append(float(total_count))

                    percentage_value = metrics.get('metrics_average')
                    if percentage_value is None:
                        metrics_pct = metrics.get('metrics_percentage')
                        if metrics_pct is not None:
                            percentage_value = float(metrics_pct) / 100.0

                    if percentage_value is None:
                        total_for_ratio = total_count
                        if total_for_ratio:
                            percentage_value = (device_count or 0) / total_for_ratio

                    if percentage_value is not None:
                        entry['percentage'].append(float(percentage_value))

        # Calculate final counts
        result = {}
        for marker, counts in markers.items():
            devices = counts.get('device', [])
            totals = counts.get('total', [])
            percentages = counts.get('percentage', [])

            if marker.startswith('Gateway Failover'):
                self.logger.debug(
                    "[STORM_READY_METRICS] Aggregating %s devices=%s totals=%s percentages=%s",
                    marker,
                    devices,
                    totals,
                    percentages,
                )

            if release_type == 'pre':
                device_val = int(round(np.mean(devices))) if devices else 0
                total_val = int(round(np.mean(totals))) if totals else 0
                if total_val == 0 and total_device_count:
                    total_val = total_device_count
                if percentages:
                    percentage_val = float(np.mean(percentages))
                else:
                    percentage_val = (device_val / total_val) if total_val else 0.0
            else:
                device_val = int(round(np.sum(devices))) if devices else 0
                total_val = int(round(np.sum(totals))) if totals else 0
                if total_val == 0 and total_device_count:
                    total_val = total_device_count
                if percentages:
                    percentage_val = float(np.mean(percentages))
                else:
                    percentage_val = (device_val / total_val) if total_val else 0.0

            result[marker] = {
                'affected_count': device_val,
                'total_count': total_val,
                'percentage': round(percentage_val, 6)
            }

        return result

    def _flatten_hierarchical_parameters(self, parameters: Dict[str, Any]) -> Dict[str, Dict]:
        """
        Flatten hierarchical storm ready parameters.

        Handles both flat and hierarchical (with levelone) structures.
        Returns dict mapping metric_path -> metrics
        """
        flattened = {}

        for param_name, param_data in parameters.items():
            if not isinstance(param_data, dict):
                continue

            # Check if this is hierarchical (has levelone)
            if 'levelone' in param_data and isinstance(param_data['levelone'], list):
                # Process hierarchical data
                # Add root level metrics if present
                if 'metrics' in param_data:
                    # Root level aggregated metrics (usually aggregated from levelone)
                    flattened[param_name] = self._extract_metric_fields(param_data['metrics'])

                # Process levelone entries
                for levelone_entry in param_data['levelone']:
                    if isinstance(levelone_entry, dict):
                        levelone_name = levelone_entry.get('parameter', 'unknown')
                        metric_path = f"{param_name}/{levelone_name}"

                        if 'metrics' in levelone_entry:
                            flattened[metric_path] = self._extract_metric_fields(levelone_entry['metrics'])
            else:
                # Flat structure - just has metrics directly
                if 'metrics' in param_data:
                    flattened[param_name] = self._extract_metric_fields(param_data['metrics'])

        return flattened

    def _calculate_historical_statistics(
        self,
        data: pd.DataFrame,
        total_device_count: int,
        window_days: int,
        reference_date: datetime
    ) -> Dict[str, Dict[str, float]]:
        """
        Calculate percentage-based moving average and standard deviation.

        Statistics are calculated on daily percentages, not raw counts.
        """

        if data.empty or total_device_count == 0:
            return {}

        # Get historical window
        start_date = reference_date - timedelta(days=window_days)
        historical_data = data[
            (data['metrics_date'] >= start_date) &
            (data['metrics_date'] < reference_date)  # Exclude reference date
        ]

        if historical_data.empty:
            return {}

        # Calculate daily percentages per marker (handling hierarchical data)
        daily_percentages = {}
        for _, row in historical_data.iterrows():
            date = row['metrics_date']
            if 'parameters' in row and isinstance(row['parameters'], dict):
                # Flatten hierarchical data if present
                flattened = self._flatten_hierarchical_parameters(row['parameters'])

                for metric_path, metrics in flattened.items():
                    if metric_path not in daily_percentages:
                        daily_percentages[metric_path] = {}
                    percentage = metrics.get('metrics_average')

                    if percentage is None:
                        metrics_pct = metrics.get('metrics_percentage')
                        if metrics_pct is not None:
                            percentage = metrics_pct / 100.0

                    if percentage is None:
                        count = metrics.get('device_reported')
                        total = metrics.get('total_reported') or total_device_count
                        if total:
                            percentage = (count or 0) / total

                    if percentage is not None:
                        daily_percentages[metric_path][date] = float(percentage)

        # Calculate statistics
        stats = {}
        for marker, date_values in daily_percentages.items():
            if date_values:
                percentages = list(date_values.values())
                stats[marker] = {
                    'moving_average': float(np.mean(percentages)),
                    'std_dev': float(np.std(percentages))
                }

        return stats

    def _build_marker_results(
        self,
        base_affected: Dict,
        compare_affected: Dict,
        base_stats: Dict,
        base_total_devices: int,
        compare_total_devices: int,
        release_type: str
    ) -> List[Dict[str, Any]]:
        """Build vectorized marker results matching all_issues pattern."""

        # Get all unique markers
        all_markers = set(base_affected.keys()) | set(compare_affected.keys()) | set(base_stats.keys())

        if not all_markers:
            self.logger.warning(
                "No markers found in data",
                extra={
                    "feature": "storm_ready",
                    "base_markers": len(base_affected),
                    "compare_markers": len(compare_affected),
                    "stats_markers": len(base_stats)
                }
            )
            return []

        results = []
        for marker in sorted(all_markers):
            # Get counts and percentages
            base_data = base_affected.get(marker, {'affected_count': 0, 'total_count': 0, 'percentage': 0})
            compare_data = compare_affected.get(marker, {'affected_count': 0, 'total_count': 0, 'percentage': 0})
            stats = base_stats.get(marker, {'moving_average': 0.0, 'std_dev': 0.0})

            # Calculate difference (relative percentage change)
            base_count = base_data['affected_count']
            compare_count = compare_data['affected_count']
            base_total = base_data.get('total_count', 0)
            compare_total = compare_data.get('total_count', 0)
            base_percentage = base_data.get('percentage', 0.0)
            compare_percentage = compare_data.get('percentage', 0.0)

            if base_count == 0 and compare_count > 0:
                difference = -9999  # Sentinel value for division by zero
            elif base_count > 0:
                difference = ((compare_count - base_count) / base_count) * 100
            else:
                difference = 0.0

            # Build marker result (with metric_path for hierarchical support)
            # Note: Fields like comparison_type, release_type are for internal use only
            # and will be filtered out by the hierarchical reconstructor
            result = {
                'code': marker,
                'marker': marker,
                'metric_path': marker,  # Used for hierarchical reconstruction
                'base_affected_count': base_count,
                'compare_affected_count': compare_count,
                'base_total_count': base_total,
                'compare_total_count': compare_total,
                'base_percentage': round(base_percentage, 6),
                'compare_percentage': round(compare_percentage, 6),
                'moving_average': round(stats['moving_average'], 4),
                'std_dev': round(stats['std_dev'], 4),
                'base_moving_average': round(stats['moving_average'], 4),
                'base_standard_deviation': round(stats['std_dev'], 4),
                'difference': round(difference, 4),
                'metrics_percentage': round(difference, 4),
                # These are internal tracking fields only - not for final output
                '_internal_comparison_type': 'Date Wise Comparison',
                '_internal_release_type': release_type,
                '_internal_base_total_devices': base_total_devices,
                '_internal_compare_total_devices': compare_total_devices
            }

            # SQL parity: Filter out markers where both counts are 0
            # SQL WHERE clause: base_affected_count > 0 OR compare_affected_count > 0
            if base_count > 0 or compare_count > 0:
                results.append(result)
            else:
                self.logger.debug(
                    f"Filtered marker '{marker}': both base and compare counts are 0",
                    extra={
                        "feature": "storm_ready",
                        "marker": marker,
                        "reason": "zero_counts"
                    }
                )

        self.logger.info(
            f"Built {len(results)} marker results (after filtering zero-count markers)",
            extra={
                "feature": "storm_ready",
                "result_count": len(results),
                "filtered_count": len(markers_data) - len(results)
            }
        )
        return results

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
        if isinstance(ts, pd.Series):
            return None
        return ts.tz_localize(None) if getattr(ts, 'tzinfo', None) else ts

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
            self.logger.warning(
                "Partner filter removed all rows",
                extra={'partner': partner_normalized, 'dataset': checked_columns},
            )
            return df.iloc[0:0], context

        filtered = df[mask]
        context.update({'applied': True, 'rows_after': int(len(filtered))})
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
            context['reason'] = 'missing_xconf_group'
            self.logger.warning(
                "No xconf_group information found for penetration filtering",
                extra={'dataset': dataset_name},
            )
            return df, context

        mask = values.isin(filter_set)
        filtered = df[mask]
        context['rows_after_penetration'] = int(len(filtered))
        context['available_groups'] = sorted(set(values.dropna()))

        if filtered.empty:
            context['reason'] = 'empty_after_penetration'
            self.logger.warning(
                "Penetration filter removed all rows",
                extra={'dataset': dataset_name, 'filters': list(filter_set), 'available_groups': context['available_groups']},
            )

        return filtered, context

    def _prepare_filtered_slice(
        self,
        data: pd.DataFrame,
        dataset_name: str,
        target_date: Optional[pd.Timestamp],
        partner_normalized: Optional[str],
        filters: List[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            'dataset': dataset_name,
            'target_date': target_date.strftime('%Y-%m-%d') if isinstance(target_date, pd.Timestamp) else None,
            'filters': filters,
        }

        if data is None or data.empty:
            diagnostics.update({'status': 'empty_input', 'rows_after': 0, 'rows_on_target_date': 0})
            return pd.DataFrame(), diagnostics

        df = data.copy()
        df, coerce_ctx = self._coerce_metrics_date_column(df)
        diagnostics.update(coerce_ctx)

        df, partner_ctx = self._apply_partner_filter(df, partner_normalized)
        diagnostics['partner_filter'] = partner_ctx
        if df.empty:
            diagnostics.update({'status': 'empty_after_partner', 'rows_after': 0, 'rows_on_target_date': 0})
            return df, diagnostics

        df, penetration_ctx = self._apply_penetration_filter(df, filters, dataset_name)
        diagnostics.update(penetration_ctx)

        rows_on_target_date = 0
        if isinstance(target_date, pd.Timestamp) and 'metrics_date' in df.columns:
            rows_on_target_date = int(len(df[df['metrics_date'] == target_date.normalize()]))

        diagnostics['rows_on_target_date'] = rows_on_target_date
        diagnostics['rows_after'] = int(len(df))
        diagnostics.setdefault('status', 'ok' if not df.empty else 'empty_after_penetration')

        return df, diagnostics

    def _prepare_historical_slice(
        self,
        data: pd.DataFrame,
        anchor_date: Optional[pd.Timestamp],
        window_days: int,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            'dataset': 'historical',
            'window_days': window_days,
            'anchor_date': anchor_date.strftime('%Y-%m-%d') if isinstance(anchor_date, pd.Timestamp) else None,
        }

        if data is None or data.empty or anchor_date is None or 'metrics_date' not in data.columns:
            diagnostics.update({'status': 'empty_input', 'rows_after': 0})
            return pd.DataFrame(), diagnostics

        start_date = anchor_date - pd.Timedelta(days=window_days)
        historical = data[(data['metrics_date'] >= start_date) & (data['metrics_date'] < anchor_date)]

        diagnostics['rows_after'] = int(len(historical))
        diagnostics['unique_days'] = int(historical['metrics_date'].nunique()) if not historical.empty else 0
        diagnostics['status'] = 'ok' if not historical.empty else 'empty_after_filters'

        return historical, diagnostics

    def _calculate_total_device_count(
        self,
        data: pd.DataFrame,
        default_total: int,
        target_date: pd.Timestamp,
        dataset_name: str,
    ) -> int:
        if data is None or data.empty:
            return default_total

        candidate_columns = ['total_reported', 'total_device_count', 'device_reported', 'count']
        for column in candidate_columns:
            if column in data.columns:
                series = pd.to_numeric(data[column], errors='coerce').dropna()
                if not series.empty:
                    value = int(series.max())
                    if value > 0:
                        return value

        totals: List[int] = []
        for _, row in data.iterrows():
            params = row.get('parameters')
            if not isinstance(params, dict):
                continue
            for entry in params.values():
                if not isinstance(entry, dict):
                    continue
                metrics = entry.get('metrics', {}) if isinstance(entry.get('metrics'), dict) else {}
                total = (
                    metrics.get('total_reported')
                    or metrics.get('total_device_count')
                    or metrics.get('total_devices')
                )
                if total:
                    totals.append(int(total))
                levelone = entry.get('levelone')
                if isinstance(levelone, list):
                    for child in levelone:
                        if not isinstance(child, dict):
                            continue
                        child_metrics = child.get('metrics', {}) if isinstance(child.get('metrics'), dict) else {}
                        child_total = (
                            child_metrics.get('total_reported')
                            or child_metrics.get('total_device_count')
                            or child_metrics.get('total_devices')
                        )
                        if child_total:
                            totals.append(int(child_total))

        if totals:
            max_total = max(totals)
            if max_total > 0:
                return max_total

        self.logger.debug(
            "Storm Ready: Falling back to default device count for %s",
            dataset_name,
        )
        return default_total