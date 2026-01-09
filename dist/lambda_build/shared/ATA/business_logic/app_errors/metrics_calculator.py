"""
App Error Metrics Calculator

Calculates metrics for hierarchical app_error data with multi-level support.
"""

from src.utils.logger import logger as powertools_logger, log_operation
from typing import Dict, List, Any, Optional, Union, Tuple
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from collections import defaultdict

from shared.ATA.business_logic.base import BaseMetricsCalculator
from shared.ATA.ata_result_schema import SchemaTransformer


class AppErrorMetricsCalculator(BaseMetricsCalculator):
    """
    Calculates app_error metrics with hierarchical support.
    
    Processes multi-level data structures using metric paths
    for proper aggregation and analysis.
    """
    
    def __init__(self, data_fetcher, connection_manager, logger):
        """Initialize the AppError metrics calculator."""
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger or powertools_logger
        self.data_fetcher = data_fetcher
        self.connection_manager = connection_manager
        self.schema_transformer = SchemaTransformer()
        self.window_days = 15  # Default time window for app errors
        
    @staticmethod
    def _normalize_partner(partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_str = str(partner).strip().lower()
        return partner_str or None

    @staticmethod
    def _extract_partner_value(record: Dict[str, Any]) -> Optional[str]:
        if not isinstance(record, dict):
            return None

        partner_value = record.get('partner')
        if partner_value:
            return str(partner_value)

        attributes = record.get('attributes') if isinstance(record.get('attributes'), dict) else {}
        if attributes:
            attr_partner = attributes.get('partner')
            if attr_partner:
                return str(attr_partner)

        return None

    @staticmethod
    def _extract_xconf_group(record: Dict[str, Any]) -> Optional[str]:
        if not isinstance(record, dict):
            return None

        xconf_value = record.get('xconf_group')
        if xconf_value:
            return str(xconf_value)

        attributes = record.get('attributes') if isinstance(record.get('attributes'), dict) else {}
        if attributes:
            attr_value = attributes.get('xconf_group')
            if attr_value:
                return str(attr_value)

        return None

    @staticmethod
    def _normalize_timestamp(value: Optional[Any]) -> Optional[pd.Timestamp]:
        if value is None:
            return None

        ts = pd.to_datetime(value, errors='coerce')
        if isinstance(ts, pd.Series):
            return None
        if ts is None or pd.isna(ts):
            return None
        if getattr(ts, 'tzinfo', None):
            ts = ts.tz_localize(None)
        return ts.normalize()

    def _prepare_filtered_records(
        self,
        records: Optional[List[Dict[str, Any]]],
        dataset_name: str,
        target_date: Optional[pd.Timestamp],
        partner_normalized: Optional[str],
        filters: Optional[List[str]]
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            'dataset': dataset_name,
            'rows_before': len(records) if records else 0,
            'filters': filters or [],
            'partner': partner_normalized,
        }

        if not records:
            diagnostics.update({'status': 'empty_input', 'rows_after': 0, 'rows_on_target_date': 0})
            return [], diagnostics

        normalized_filters = {str(value).strip().lower() for value in (filters or []) if value}
        filtered_records: List[Dict[str, Any]] = []
        rows_on_target_date = 0

        for record in records:
            metrics_date = record.get('metrics_date')
            metrics_ts = None
            if metrics_date is not None:
                metrics_ts = pd.to_datetime(metrics_date, errors='coerce')
                if isinstance(metrics_ts, pd.Series):
                    metrics_ts = None
                if metrics_ts is not None and pd.isna(metrics_ts):
                    metrics_ts = None
                if metrics_ts is not None:
                    if getattr(metrics_ts, 'tzinfo', None):
                        metrics_ts = metrics_ts.tz_localize(None)
                    metrics_ts = metrics_ts.normalize()
                    record['metrics_date'] = metrics_ts.to_pydatetime()

            # Partner filtering
            if partner_normalized:
                partner_value = self._extract_partner_value(record)
                normalized_partner = str(partner_value).strip().lower() if partner_value else ''
                if normalized_partner != partner_normalized:
                    continue

            # Penetration filtering
            if normalized_filters:
                xconf_value = self._extract_xconf_group(record)
                normalized_xconf = str(xconf_value).strip().lower() if xconf_value else ''
                if normalized_xconf not in normalized_filters:
                    continue

            if metrics_ts is not None and target_date is not None and metrics_ts == target_date:
                rows_on_target_date += 1

            filtered_records.append(record)

        diagnostics['rows_after'] = len(filtered_records)
        diagnostics['rows_on_target_date'] = rows_on_target_date
        diagnostics['status'] = 'ok' if filtered_records else 'empty_after_filters'

        return filtered_records, diagnostics

    def calculate_metrics(self, raw_data=None, base_version=None, compare_version=None,
                         compare_date=None, partner=None, vtc_entry=None,
                         pipeline_parameters=None, **kwargs):
        """
        Calculate app_error metrics for the given parameters.

        Handles both flat and hierarchical data structures.
        Now supports version-specific dates for accurate time window calculations.
        """
        vtc_id = str(vtc_entry.get('_id', 'unknown')) if vtc_entry else None

        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for app_errors metrics calculation")

        # CRITICAL: Use separated data from coordinator
        base_raw_data = kwargs.get('base_raw_data')
        compare_raw_data = kwargs.get('compare_raw_data')

        # Extract version-specific dates (with fallback to compare_date)
        base_version_date = kwargs.get('base_version_date')
        compare_version_date = kwargs.get('compare_version_date')

        # Apply fallback logic if version dates not provided
        if not base_version_date:
            base_version_date = compare_date
        if not compare_version_date:
            compare_version_date = compare_date

        self.logger.info(
            f"[APP_ERROR_METRICS] Starting calculation - base: {len(base_raw_data) if base_raw_data else 0}, "
            f"compare: {len(compare_raw_data) if compare_raw_data else 0}"
        )

        # Convert string dates to datetime if needed (like pa_events does)
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        if isinstance(base_version_date, str):
            base_version_date = pd.to_datetime(base_version_date)
        if isinstance(compare_version_date, str):
            compare_version_date = pd.to_datetime(compare_version_date)
        
        try:
            # Validate required parameters
            if not all([compare_date, partner, vtc_entry]):
                return {
                    "status": "error",
                    "data": [],
                    "message": "Missing required parameters",
                    "vtc_entry": vtc_entry or {}
                }

            # Extract time windows based on release type
            release_type = vtc_entry.get('release_type', 'post')
            self._configure_time_windows(pipeline_parameters, release_type)
            temporal_config = pipeline_parameters.get('comparison_temporal_config')
            comparison_type = pipeline_parameters.get('comparison_type', vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison')

            penetration_context = (pipeline_parameters or {}).get('penetration_filters', {})
            base_filters = penetration_context.get('base', [])
            compare_filters = penetration_context.get('compare', [])
            partner_normalized = self._normalize_partner(partner)

            base_target_ts = self._normalize_timestamp(base_version_date)
            compare_target_ts = self._normalize_timestamp(compare_version_date)

            base_records, base_diagnostics = self._prepare_filtered_records(
                base_raw_data or [],
                'base',
                base_target_ts,
                partner_normalized,
                base_filters,
            )
            compare_records, compare_diagnostics = self._prepare_filtered_records(
                compare_raw_data or [],
                'compare',
                compare_target_ts,
                partner_normalized,
                compare_filters,
            )

            self.logger.info(
                "[APP_ERROR_METRICS] Base slice diagnostics",
                extra=base_diagnostics,
            )
            self.logger.info(
                "[APP_ERROR_METRICS] Compare slice diagnostics",
                extra=compare_diagnostics,
            )

            if not base_records or base_diagnostics.get('rows_on_target_date', 0) == 0:
                message = "No base data available after Gate Wise filtering"
                self.logger.warning(message, extra={})
                return {
                    "status": "no_data",
                    "data": [],
                    "message": message,
                    "vtc_entry": vtc_entry or {},
                    "analysis_settings": {
                        "statistical_window_days": self.statistical_window_days,
                        "affected_window_days": self.affected_window_days,
                        "temporal_config": temporal_config
                    },
                    "calculation_mode": "strategy_aligned",
                    "comparison_type": comparison_type
                }

            if not compare_records or compare_diagnostics.get('rows_on_target_date', 0) == 0:
                message = "No compare data available after Gate Wise filtering"
                self.logger.warning(message, extra={})
                return {
                    "status": "no_data",
                    "data": [],
                    "message": message,
                    "vtc_entry": vtc_entry or {},
                    "analysis_settings": {
                        "statistical_window_days": self.statistical_window_days,
                        "affected_window_days": self.affected_window_days,
                        "temporal_config": temporal_config
                    },
                    "calculation_mode": "strategy_aligned",
                    "comparison_type": comparison_type
                }

            # Process separated data
            if base_records or compare_records:
                metrics_data = self._process_hierarchical_separated_data(
                    base_records,
                    compare_records,
                    base_version,
                    compare_version,
                    compare_date,
                    partner,
                    vtc_entry,
                    base_version_date,
                    compare_version_date,
                )

                self.logger.info(f"[APP_ERROR_METRICS] Calculated {len(metrics_data)} metrics")

                return {
                    "status": "success",
                    "data": metrics_data,
                    "message": f"Calculated {len(metrics_data)} metrics",
                    "vtc_entry": vtc_entry or {},
                    "analysis_settings": {
                        "statistical_window_days": self.statistical_window_days,
                        "affected_window_days": self.affected_window_days,
                        "temporal_config": temporal_config
                    },
                    "calculation_mode": "strategy_aligned",
                    "comparison_type": comparison_type
                }
            else:
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "No data provided",
                    "vtc_entry": vtc_entry or {},
                    "analysis_settings": {
                        "statistical_window_days": self.statistical_window_days,
                        "affected_window_days": self.affected_window_days,
                        "temporal_config": pipeline_parameters.get('comparison_temporal_config')
                    },
                    "calculation_mode": "strategy_aligned",
                    "comparison_type": pipeline_parameters.get('comparison_type', vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison')
                }

        except Exception as e:
            self.logger.error(f"[APP_ERROR_METRICS] Error in calculation: {e}", extra={})
            return {
                "status": "error",
                "data": [],
                "message": str(e),
                "vtc_entry": vtc_entry or {},
                "analysis_settings": {
                    "statistical_window_days": getattr(self, 'statistical_window_days', None),
                    "affected_window_days": getattr(self, 'affected_window_days', None),
                    "temporal_config": pipeline_parameters.get('comparison_temporal_config')
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": pipeline_parameters.get('comparison_type', vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison')
            }
    
    def _configure_time_windows(self, pipeline_parameters: Dict, release_type: str):
        """Configure time windows based on release type."""
        affected = pipeline_parameters.get('affected_device_count_window')
        statistical = pipeline_parameters.get('statistical_analysis_window')

        if affected is not None and statistical is not None:
            self.affected_window_days = affected
            self.statistical_window_days = statistical
        else:
            decision_modes = pipeline_parameters.get('decision_modes', {})
            mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))
            self.affected_window_days = mode_config.get('affected_device_count_window', 1)
            self.statistical_window_days = mode_config.get('statistical_analysis_window', 15)

        self.window_days = self.statistical_window_days
        
        self.logger.info(
            f"[APP_ERROR_METRICS] Time windows for {release_type}: "
            f"affected={self.affected_window_days}, statistical={self.statistical_window_days}"
        )
    
    def _process_hierarchical_separated_data(self, base_raw_data: List[Dict],
                                            compare_raw_data: List[Dict],
                                            base_version: str,
                                            compare_version: str,
                                            compare_date: str,
                                            partner: str,
                                            vtc_entry: Dict,
                                            base_version_date: Optional[Any] = None,
                                            compare_version_date: Optional[Any] = None) -> List[Dict]:
        """
        Process hierarchical data with complete version separation.

        CRITICAL: Base and compare data are processed independently.
        """
        metrics_list = []

        # Enhanced debugging
        self.logger.info(f"[APP_ERROR_METRICS DEBUG] ========== PROCESSING DATA ==========", extra={})
        self.logger.info(f"[APP_ERROR_METRICS DEBUG] Base data count: {len(base_raw_data)}")
        self.logger.info(f"[APP_ERROR_METRICS DEBUG] Compare data count: {len(compare_raw_data)}")

        # Log sample of base data
        if base_raw_data:
            sample = base_raw_data[0]
            self.logger.info(f"[APP_ERROR_METRICS DEBUG] Base data sample keys: {list(sample.keys())}")
            if 'parameters' in sample:
                self.logger.info(f"[APP_ERROR_METRICS DEBUG] Base parameters keys: {list(sample['parameters'].keys())}")

        # Log sample of compare data
        if compare_raw_data:
            sample = compare_raw_data[0]
            self.logger.info(f"[APP_ERROR_METRICS DEBUG] Compare data sample keys: {list(sample.keys())}")
            if 'parameters' in sample:
                self.logger.info(f"[APP_ERROR_METRICS DEBUG] Compare parameters keys: {list(sample['parameters'].keys())}")

        # Check if data is hierarchical or flat
        is_hierarchical = self._detect_hierarchical_structure(base_raw_data + compare_raw_data)

        if is_hierarchical:
            self.logger.info("[APP_ERROR_METRICS] Processing hierarchical data", extra={})
            # Flatten hierarchical data for both versions
            base_flattened = self._flatten_and_aggregate_hierarchical(base_raw_data, base_version)
            compare_flattened = self._flatten_and_aggregate_hierarchical(compare_raw_data, compare_version)
        else:
            self.logger.info("[APP_ERROR_METRICS] Processing flat data", extra={})
            # Process flat data
            base_flattened = self._flatten_and_aggregate_flat(base_raw_data, base_version)
            compare_flattened = self._flatten_and_aggregate_flat(compare_raw_data, compare_version)

        self.logger.info(f"[APP_ERROR_METRICS DEBUG] Base flattened count: {len(base_flattened)}")
        self.logger.info(f"[APP_ERROR_METRICS DEBUG] Compare flattened count: {len(compare_flattened)}")
        
        # Get all unique metric paths/error codes from both versions
        all_paths = set()
        all_paths.update(base_flattened.keys())
        all_paths.update(compare_flattened.keys())
        
        self.logger.info(f"[APP_ERROR_METRICS] Processing {len(all_paths)} unique error codes/paths")
        
        # Calculate metrics for each path
        release_type = (vtc_entry.get('release_type', 'post') if vtc_entry else 'post').lower()
        is_pre_release = release_type == 'pre'
        base_day_key = self._normalize_date_key(base_version_date or compare_date)
        compare_day_key = self._normalize_date_key(compare_version_date or compare_date)
        
        for metric_path in sorted(all_paths):
            base_metrics = base_flattened.get(metric_path, {})
            compare_metrics = compare_flattened.get(metric_path, {})

            base_device_count = self._resolve_daily_metric(
                base_metrics,
                map_key='daily_counts',
                date_key=base_day_key,
                average=is_pre_release and self.affected_window_days > 1,
            )
            compare_device_count = self._resolve_daily_metric(
                compare_metrics,
                map_key='daily_counts',
                date_key=compare_day_key,
                average=False,
            )

            base_total_devices = self._resolve_daily_metric(
                base_metrics,
                map_key='daily_totals',
                date_key=base_day_key,
                average=is_pre_release and self.affected_window_days > 1,
            )
            compare_total_devices = self._resolve_daily_metric(
                compare_metrics,
                map_key='daily_totals',
                date_key=compare_day_key,
                average=False,
            )

            base_percentage = self._resolve_daily_metric(
                base_metrics,
                map_key='daily_percentages',
                date_key=base_day_key,
                average=is_pre_release and self.affected_window_days > 1,
            )
            compare_percentage = self._resolve_daily_metric(
                compare_metrics,
                map_key='daily_percentages',
                date_key=compare_day_key,
                average=False,
            )

            # Removed zero-percentage fallback that was overriding averaged PRE values
            # PRE releases: base_percentage is already averaged over window_days
            # POST releases: use direct percentage from daily_percentages map

            base_moving_average = base_metrics.get('moving_average', base_percentage)
            base_std_dev = base_metrics.get('std_dev', 0.0)

            percentage_diff = 0.0
            if base_percentage > 0:
                percentage_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
            
            # Determine hierarchy level from path
            path_parts = metric_path.split('/')
            hierarchy_level = len(path_parts) - 1 if '/' in metric_path else 0
            
            # Build metric entry
            metric_entry = {
                'metric_path': metric_path,
                'error_code': metric_path.split('/')[-1],  # Last part is the error code
                'hierarchy_level': hierarchy_level,
                'parameter': 'app_errors',
                'base_version': base_version,
                'compare_version': compare_version,
                'compare_date': compare_date,
                'partner': partner,
                'base_affected_count': int(round(base_device_count)),
                'compare_affected_count': int(round(compare_device_count)),
                'base_total_devices': int(round(base_total_devices)),
                'compare_total_devices': int(round(compare_total_devices)),
                'base_metrics': round(base_percentage, 4),
                'compare_metrics': round(compare_percentage, 4),
                'percentage_diff': round(percentage_diff, 4),
                'moving_average': round(base_moving_average, 4),
                'std_dev': round(base_std_dev, 4),
                'platform': vtc_entry.get('platform', 'unknown')
            }
            
            metrics_list.append(metric_entry)
        
        return metrics_list

    @staticmethod
    def _normalize_date_key(value: Optional[Any]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        try:
            ts = pd.to_datetime(value, errors='coerce')
        except Exception:
            return None
        if ts is None or pd.isna(ts):
            return None
        if getattr(ts, 'tzinfo', None):
            ts = ts.tz_convert(None)
        return ts.normalize().strftime("%Y-%m-%d")

    def _resolve_daily_metric(
        self,
        metrics: Dict[str, Any],
        *,
        map_key: str,
        date_key: Optional[str],
        average: bool,
    ) -> float:
        """Resolve daily metric value from daily_map.
        
        For PRE releases with average=True: returns mean of all daily values.
        For POST releases or average=False: returns specific date_key value.
        No fallback to root metrics to preserve PRE averaging integrity.
        """
        if not metrics:
            return 0.0
        
        daily_map = metrics.get(map_key) or {}
        if not isinstance(daily_map, dict) or not daily_map:
            # No fallback to root metrics - return 0 if daily_map is empty
            return 0.0

        # PRE release averaging: average all values in the window
        if average and daily_map:
            values = [float(value) for value in daily_map.values() if value is not None]
            if values:
                return float(np.mean(values))
        
        # POST release or non-averaged: use specific date value
        if date_key and date_key in daily_map:
            value = daily_map.get(date_key)
            return float(value) if value is not None else 0.0
        
        return 0.0
    
    def _detect_hierarchical_structure(self, data: List[Dict]) -> bool:
        """Detect if data has hierarchical structure."""
        if not data:
            return False

        for record in data:
            if 'parameters' in record:
                params = record['parameters']
                if isinstance(params, dict):
                    for param_data in params.values():
                        if isinstance(param_data, dict):
                            # Check for level indicators directly in param_data
                            if any(key.startswith('level') for key in param_data.keys()):
                                self.logger.info(f"[APP_ERROR_METRICS] Detected hierarchical structure - found level keys: {[k for k in param_data.keys() if k.startswith('level')][:3]}")
                                return True
                            # Also check inside metrics for backward compatibility
                            metrics = param_data.get('metrics', {})
                            if isinstance(metrics, dict):
                                if any(key.startswith('level') for key in metrics.keys()):
                                    self.logger.info(f"[APP_ERROR_METRICS] Detected hierarchical structure in metrics - found level keys: {[k for k in metrics.keys() if k.startswith('level')][:3]}")
                                    return True
        return False
    
    def _flatten_and_aggregate_hierarchical(self, raw_data: List[Dict], version: str) -> Dict[str, Dict]:
        """
        Flatten hierarchical data and aggregate by metric path.

        Returns dict mapping metric_path -> aggregated metrics.
        """
        if not raw_data:
            self.logger.info(f"[APP_ERROR_FLATTEN] No data to flatten for version {version}", extra={})
            return {}

        self.logger.info(f"[APP_ERROR_FLATTEN] Flattening {len(raw_data)} records for version {version}")

        aggregated = {}

        # Process each record
        for idx, record in enumerate(raw_data):
            if idx == 0:
                self.logger.info(f"[APP_ERROR_FLATTEN] First record structure: {list(record.keys())}")

            if 'parameters' not in record:
                self.logger.warning(f"[APP_ERROR_FLATTEN] Record {idx} has no 'parameters' field", extra={})
                continue

            # Extract date for time window filtering
            metrics_date = record.get('metrics_date')

            # Process parameters
            params = record['parameters']
            if idx == 0:
                self.logger.info(f"[APP_ERROR_FLATTEN] Parameters structure: {list(params.keys()) if isinstance(params, dict) else type(params)}")

            # CRITICAL FIX: app_errors data is stored under application-specific keys (like 'xumo')
            # not under 'app_errors' key. We need to process ALL parameter keys.
            if isinstance(params, dict):
                # Log what parameters we actually have
                if idx == 0:
                    self.logger.info(f"[APP_ERROR_FIX] Processing ALL parameter keys: {list(params.keys())}")

                for param_name, param_data in params.items():
                    # Process each parameter as app_errors data
                    # The actual app_errors data is stored under keys like 'xumo', 'charter_spectrum_tv', etc.
                    if isinstance(param_data, dict):
                        # Log first occurrence of each parameter type
                        if idx == 0:
                            self.logger.info(f"[APP_ERROR_FIX] Processing parameter '{param_name}' with structure: {list(param_data.keys()) if isinstance(param_data, dict) else type(param_data)}")

                        # Process root level
                        self._process_hierarchical_level(
                            aggregated, param_name, param_data, metrics_date
                        )

                        # Process nested levels
                        self._process_nested_levels(
                            aggregated, param_name, param_data, metrics_date, 1
                        )
        
        # Calculate statistics for each path
        for path, data in aggregated.items():
            if 'daily_values' in data:
                daily_percentages = data['daily_values']
                if daily_percentages:
                    data['moving_average'] = np.mean(daily_percentages)
                    data['std_dev'] = np.std(daily_percentages) if len(daily_percentages) > 1 else 0
        
        return aggregated
    
    def _process_hierarchical_level(self, aggregated: Dict, path: str, 
                                   param_data: Dict, metrics_date: Any):
        """Process a single hierarchical level."""
        metrics = param_data.get('metrics', {})
        if metrics:
            if path not in aggregated:
                aggregated[path] = {
                    'affected_count': 0,
                    'total_devices': 0,
                    'percentage': 0.0,
                    'moving_average': 0.0,
                    'std_dev': 0.0,
                    'daily_counts': {},
                    'daily_totals': {},
                    'daily_percentages': {},
                }
            
            # Add to aggregated counts
            affected = metrics.get('device_reported', 0)
            total = metrics.get('total_reported', 0)

            # Use metrics_average if available (priority), otherwise calculate from counts
            percentage = 0.0
            if 'metrics_average' in metrics and metrics.get('metrics_average') is not None:
                percentage = float(metrics.get('metrics_average', 0))
            elif total > 0:
                percentage = (affected / total) * 100

            date_key = self._normalize_date_key(metrics_date)
            if date_key:
                daily_counts = aggregated[path].setdefault('daily_counts', {})
                daily_totals = aggregated[path].setdefault('daily_totals', {})
                daily_percentages = aggregated[path].setdefault('daily_percentages', {})
                daily_counts[date_key] = daily_counts.get(date_key, 0) + affected
                daily_totals[date_key] = daily_totals.get(date_key, 0) + total
                if percentage > 0:
                    daily_percentages[date_key] = percentage

            aggregated[path]['affected_count'] = affected
            aggregated[path]['total_devices'] = max(aggregated[path]['total_devices'], total)

            daily_values = list(aggregated[path].get('daily_percentages', {}).values())
            if daily_values:
                avg_percentage = float(np.mean(daily_values))
                aggregated[path]['percentage'] = avg_percentage
                aggregated[path]['moving_average'] = avg_percentage
                aggregated[path]['std_dev'] = float(np.std(daily_values)) if len(daily_values) > 1 else 0.0
    
    def _process_nested_levels(self, aggregated: Dict, parent_path: str,
                              param_data: Dict, metrics_date: Any, level: int):
        """Recursively process nested hierarchical levels."""
        level_name = f'level{"one" if level == 1 else "two" if level == 2 else "three"}'

        # Check for level in both locations: directly in param_data AND inside metrics
        nested_items = None

        # First check directly in param_data (app_errors pattern)
        if level_name in param_data:
            nested_items = param_data[level_name]
            if level == 1:  # Log only for first level
                self.logger.info(f"[APP_ERROR_HIERARCHICAL] Found {level_name} directly in param_data for {parent_path}", extra={})
        # Then check inside metrics (other features pattern)
        elif level_name in param_data.get('metrics', {}):
            nested_items = param_data['metrics'][level_name]
            if level == 1:  # Log only for first level
                self.logger.info(f"[APP_ERROR_HIERARCHICAL] Found {level_name} inside metrics for {parent_path}", extra={})

        if nested_items and isinstance(nested_items, list):
            for item in nested_items:
                if isinstance(item, dict) and 'parameter' in item:
                    child_name = item['parameter']
                    child_path = f"{parent_path}/{child_name}"

                    # Process this level
                    self._process_hierarchical_level(
                        aggregated, child_path, item, metrics_date
                    )

                    # Process deeper levels
                    if level < 3:  # Max 3 levels
                        self._process_nested_levels(
                            aggregated, child_path, item, metrics_date, level + 1
                        )
    
    def _flatten_and_aggregate_flat(self, raw_data: List[Dict], version: str) -> Dict[str, Dict]:
        """
        Process flat data and aggregate by error code.

        Returns dict mapping error_code -> aggregated metrics.
        """
        if not raw_data:
            self.logger.info(f"[APP_ERROR_FLAT] No data to process for version {version}", extra={})
            return {}

        self.logger.info(f"[APP_ERROR_FLAT] Processing {len(raw_data)} flat records for version {version}")

        # Convert list to DataFrame if needed
        import pandas as pd
        if isinstance(raw_data, list):
            raw_data_df = pd.DataFrame(raw_data)
            self.logger.info(f"[APP_ERROR_FLAT] Converted list to DataFrame with shape: {raw_data_df.shape}", extra={})
            if not raw_data_df.empty:
                self.logger.info(f"[APP_ERROR_FLAT] DataFrame columns: {list(raw_data_df.columns)[:10]}")
        else:
            raw_data_df = raw_data

        # Use schema transformer to convert to DataFrame
        df = self.schema_transformer._transform_modern_to_legacy_schema(raw_data_df)
        self.logger.info(f"[APP_ERROR_FLAT] After schema transform, DataFrame shape: {df.shape if not df.empty else 'empty'}")

        if df.empty:
            self.logger.warning(f"[APP_ERROR_FLAT] DataFrame is empty after transformation", extra={})
            return {}
        
        aggregated = {}
        
        # Group by error code
        for error_code in df['code'].unique():
            error_data = df[df['code'] == error_code]
            
            # Calculate aggregated metrics
            affected_count = error_data['count'].sum()
            
            # Get total devices (should be consistent across records)
            total_devices = error_data['total_devices'].max() if 'total_devices' in error_data.columns else 0
            
            # Calculate percentage
            percentage = (affected_count / total_devices * 100) if total_devices > 0 else 0
            
            # Calculate statistics from daily values
            daily_percentages = []
            for _, row in error_data.iterrows():
                if 'marker_perc' in row and row['marker_perc'] > 0:
                    daily_percentages.append(row['marker_perc'])
            
            moving_average = np.mean(daily_percentages) if daily_percentages else 0
            std_dev = np.std(daily_percentages) if len(daily_percentages) > 1 else 0
            
            aggregated[error_code] = {
                'affected_count': int(affected_count),
                'total_devices': int(total_devices),
                'percentage': percentage,
                'moving_average': moving_average,
                'std_dev': std_dev
            }
        
        return aggregated