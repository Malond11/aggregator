"""
Handles all metric calculations for App Launch Failure analysis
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
from typing import Dict, Any, Optional, List, Tuple, Union
from ...observability.performance_profiler import profile_operation

from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets
from src.utils.logger import logger as powertools_logger, log_operation

class AppLaunchFailureCalculator:
    """Handles all metric calculations for App Launch Failure analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize AppLaunchFailureCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage
        self._slice_diagnostics: List[Dict[str, Any]] = []

    @profile_operation("metrics_calculation", metadata={"component": "app_launch_failure_calculator"})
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
        
        self._slice_diagnostics = []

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
            self.logger.info(f"App Launch Failure: Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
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
            self.logger.warning(f"App Launch Failure: Using legacy time_window format: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        else:
            # No time window config at all - use defaults
            self.affected_window_days = 60 if release_type == 'pre' else 1
            self.statistical_window_days = 15
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"App Launch Failure: No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        
        partner_normalized = self._normalize_partner(partner)

        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        base_date_ts = self._coerce_timestamp(base_version_date) or compare_date
        compare_date_ts = self._coerce_timestamp(compare_version_date) or compare_date

        if base_date_ts is None or compare_date_ts is None:
            message = "App Launch Failure: Missing version-specific dates for Gate Wise analysis"
            self.logger.error(message, extra={
                "base_version_date": base_version_date,
                "compare_version_date": compare_version_date,
                "compare_date": compare_date,
            })
            return self._build_no_data_result(
                message=message,
                base_date=None,
                compare_date=None,
                penetration_filters={'base': [], 'compare': []},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        base_date_str = base_date_ts.strftime('%Y-%m-%d')
        compare_date_str = compare_date_ts.strftime('%Y-%m-%d')

        penetration_context = self._resolve_penetration_filters(vtc_entry, pipeline_parameters)
        base_filters = penetration_context.get('base_filters', [])
        compare_filters = penetration_context.get('compare_filters', [])

        raw_df = self._ensure_dataframe(raw_data)

        if raw_df.empty:
            self.logger.warning("No data available for app launch failure analysis window", extra={})
            return self._build_no_data_result(
                message="No data available for analysis window",
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': base_filters, 'compare': compare_filters},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        raw_df, coerce_ctx = self._coerce_metrics_date_column(raw_df)
        self._slice_diagnostics.append({
            'dataset': 'raw_data',
            **coerce_ctx,
            'rows_before': len(raw_data) if isinstance(raw_data, pd.DataFrame) else len(raw_df),
            'rows_after': len(raw_df),
        })

        base_day_slice, base_day_diag = self._prepare_filtered_slice(
            raw_df,
            dataset_name='base_day',
            target_date=base_date_ts,
            partner_normalized=partner_normalized,
            filters=base_filters,
            penetration_value=penetration_context.get('effective_base'),
            window_days=None,
            include_anchor=True,
        )
        compare_day_slice, compare_day_diag = self._prepare_filtered_slice(
            raw_df,
            dataset_name='compare_day',
            target_date=compare_date_ts,
            partner_normalized=partner_normalized,
            filters=compare_filters,
            penetration_value=penetration_context.get('effective_compare'),
            window_days=None,
            include_anchor=True,
        )
        historical_slice, historical_diag = self._prepare_filtered_slice(
            raw_df,
            dataset_name='base_historical',
            target_date=base_date_ts,
            partner_normalized=partner_normalized,
            filters=base_filters,
            penetration_value=penetration_context.get('effective_base'),
            window_days=self.statistical_window_days,
            include_anchor=False,
        )

        self._slice_diagnostics.extend([base_day_diag, compare_day_diag, historical_diag])

        if base_day_slice.empty:
            message = (
                f"No base data after filtering (date={base_day_diag.get('target_date')}, "
                f"partner={partner}, penetration={penetration_context.get('effective_base')})"
            )
            self.logger.warning(message, extra={'diagnostics': base_day_diag})
            return self._build_no_data_result(
                message=message,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': base_filters, 'compare': compare_filters},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        if compare_day_slice.empty:
            message = (
                f"No compare data after filtering (date={compare_day_diag.get('target_date')}, "
                f"partner={partner}, penetration={penetration_context.get('effective_compare')})"
            )
            self.logger.warning(message, extra={'diagnostics': compare_day_diag})
            return self._build_no_data_result(
                message=message,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': base_filters, 'compare': compare_filters},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )
            
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"App Launch Failure Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"App Launch Failure legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("App Launch Failure: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            message = (
                f"App Launch Failure: Zero device counts from VTC entry - base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'"
            )
            self.logger.warning(message, extra={})
            return self._build_no_data_result(
                message=message,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': base_filters, 'compare': compare_filters},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )
        
        compare_day_data = compare_day_slice
        historical_data = historical_slice

        self._window_summary = self._build_window_summary(historical_data)
        
        # Calculate total data days available
        total_data_days = 0
        if not historical_data.empty and 'metrics_date' in historical_data.columns:
            total_data_days = len(historical_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"App Launch Failure: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return self._build_no_data_result(
                message="No historical data available for analysis window",
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': base_filters, 'compare': compare_filters},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable - now also extracts metrics_average
        base_affected_metrics_current = self._calculate_base_affected_with_pre_release_logic_enhanced(
            raw_df,
            base_day_slice,
            base_version,
            vtc_entry,
            compare_date_str,
            base_date_ts,
            base_filters,
            partner_normalized,
        )
        base_affected_counts_current = {code: data['count'] for code, data in base_affected_metrics_current.items()}
        
        # Extract compare counts and percentages with metrics_average priority
        compare_affected_metrics_current = self._calculate_affected_counts_and_percentages(compare_day_data, compare_version)
        compare_affected_counts_current = {code: data['count'] for code, data in compare_affected_metrics_current.items()}
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Process all unique error codes from both current day and historical data
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))
        
        base_total_device_count = self._calculate_total_device_count(base_day_slice)
        compare_total_device_count = self._calculate_total_device_count(compare_day_slice)

        if base_total_device_count == 0:
            fallback_base = vtc_entry.get('base_total_device_count', 0) if vtc_entry else 0
            if fallback_base > 0:
                self.logger.warning(
                    "App Launch Failure: Base slice device count zero after filtering, falling back to VTC value",
                    extra={'vtc_base_total_device_count': fallback_base},
                )
            base_total_device_count = fallback_base

        if compare_total_device_count == 0:
            fallback_compare = vtc_entry.get('compare_total_device_count', 0) if vtc_entry else 0
            if fallback_compare > 0:
                self.logger.warning(
                    "App Launch Failure: Compare slice device count zero after filtering, falling back to VTC value",
                    extra={'vtc_compare_total_device_count': fallback_compare},
                )
            compare_total_device_count = fallback_compare

        if base_total_device_count == 0 or compare_total_device_count == 0:
            message = "App Launch Failure: Zero device counts detected after Gate Wise filtering"
            self.logger.warning(message, extra={})
            return self._build_no_data_result(
                message=message,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': base_filters, 'compare': compare_filters},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        raw_details = []
        
        for error_code in all_error_codes:
            # Current day counts
            base_affected_count = base_affected_counts_current.get(error_code, 0)
            compare_affected_count = compare_affected_counts_current.get(error_code, 0)
            
            # Legacy 15-day statistics for base version
            base_stats = base_historical_stats.get(error_code, {})
            # IMPORTANT: These values are ALREADY percentages from _calculate_legacy_rolling_statistics
            # when total_count is available (which matches SQL behavior)
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)  # Already percentage
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)  # Already percentage
            
            # Calculate current day percentages with metrics_average priority
            # Compare percentage
            compare_metrics = compare_affected_metrics_current.get(error_code, {'count': 0, 'percentage': None})
            if compare_metrics['percentage'] is not None:
                compare_percentage = compare_metrics['percentage']
                self.logger.debug(f"App Launch Failure: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100
            
            # Base percentage - now also uses metrics_average when available
            base_metrics = base_affected_metrics_current.get(error_code, {'count': 0, 'percentage': None})
            if base_metrics['percentage'] is not None:
                base_current_percentage = base_metrics['percentage']
                self.logger.debug(f"App Launch Failure: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100
            
            # Calculate R.Freq.Diff using relative percentage change
            # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
            # When base=0, we can't calculate percentage change, use 0.0 which leads to Go decision
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                # When base=0, difference is 0, which won't trigger the >100 condition → Go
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
                "calculation_mode": "legacy",
                "vtc_entry": vtc_entry  # Include VTC entry for decision mode selection
            })
        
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
            'calculation_mode': 'strategy_aligned',
            'vtc_entry': vtc_entry,
            'metadata': {
                'penetration_filters': {
                    'base': base_filters,
                    'compare': compare_filters,
                    'context': penetration_context,
                },
                'slice_diagnostics': self._slice_diagnostics,
                'base_version_date': base_date_str,
                'compare_version_date': compare_date_str,
            },
        }

    def _ensure_dataframe(self, data: Optional[Union[pd.DataFrame, List[Dict[str, Any]], Dict[str, Any]]]) -> pd.DataFrame:
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data)
        if isinstance(data, dict):
            return pd.DataFrame([data])
        if data is None:
            return pd.DataFrame()
        self.logger.warning("App Launch Failure: Unexpected data type %s", type(data))
        return pd.DataFrame()

    def _normalize_partner(self, partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_str = str(partner).strip().lower()
        return partner_str or None

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, int]:
        """
        Calculate affected counts using LEGACY-EXACT pattern from backup/ata_logic.py
        
        Legacy pattern (lines 51-52, 73-74):
        version_data = data[(data['all_fields'] == version) & (data['code'] == code)]
        # Group by date first to handle potential duplicates from grouped bulk fetch
        if not version_data.empty and 'metrics_date' in version_data.columns:
            daily_counts = version_data.groupby('metrics_date')['count'].first()
            affected_count = daily_counts.sum()
        else:
            # Still handle potential duplicates even without metrics_date
            # This shouldn't happen in practice but let's be safe
            affected_count = version_data['count'].iloc[0] if len(version_data) == 1 else version_data['count'].sum()
        
        Args:
            data: DataFrame with columns ['all_fields', 'code', 'count'] (legacy format)
            version: Exact version string to match (must match daily_metrics imageName exactly)
            
        Returns:
            Dict mapping error_code -> affected_count (exactly like legacy)
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"App Launch Failure: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"App Launch Failure: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"App Launch Failure: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"App Launch Failure: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"App Launch Failure: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"App Launch Failure: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"App Launch Failure: Available versions (first 5): {list(unique_versions)[:5]}")
            return {}
        
        # LEGACY PATTERN: Extract affected counts exactly like backup/ata_logic.py
        affected_counts = {}
        unique_codes = version_data['code'].unique()
        
        for code in unique_codes:
            # Replicate exact legacy logic: data[(data['all_fields'] == version) & (data['code'] == code)]
            code_data = version_data[version_data['code'] == code]
            # Group by date first to handle potential duplicates from grouped bulk fetch
            if not code_data.empty and 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')['count'].first()
                affected_count = daily_counts.sum()
            else:
                # Still handle potential duplicates even without metrics_date
                affected_count = code_data['count'].iloc[0] if len(code_data) == 1 else code_data['count'].sum()
            affected_counts[code] = int(affected_count)
        
        # Log final results (essential for debugging)
        return affected_counts

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        if not vtc_entry:
            return {
                'base_filters': [],
                'compare_filters': [],
                'effective_base': None,
                'effective_compare': None,
            }

        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

        context = build_penetration_filter_sets(vtc_entry, strategy_metadata)
        base_filters = context.get('base_filters', []) or []
        compare_filters = context.get('compare_filters', base_filters) or base_filters

        context.update({
            'base_filters': base_filters,
            'compare_filters': compare_filters,
            'effective_base': context.get('effective_base_penetration'),
            'effective_compare': context.get('effective_compare_penetration'),
        })

        self.logger.info(
            "App Launch Failure: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": context['effective_base'],
                "effective_compare": context['effective_compare'],
                "comparison_type": vtc_entry.get('comparison_type'),
            },
        )

        return context

    def _prepare_filtered_slice(
        self,
        data: pd.DataFrame,
        dataset_name: str,
        target_date: Optional[pd.Timestamp],
        partner_normalized: Optional[str],
        filters: List[str],
        penetration_value: Optional[str],
        *,
        window_days: Optional[int],
        include_anchor: bool,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            'dataset': dataset_name,
            'target_date': target_date.strftime('%Y-%m-%d') if isinstance(target_date, pd.Timestamp) else None,
            'penetration_filters': filters,
            'penetration_value': penetration_value,
        }

        if data is None or data.empty or target_date is None:
            diagnostics['status'] = 'empty_input'
            diagnostics['rows_after'] = 0
            return pd.DataFrame(), diagnostics

        df = data.copy()
        if 'metrics_date' not in df.columns:
            diagnostics['status'] = 'missing_metrics_date'
            diagnostics['rows_after'] = 0
            return df.iloc[0:0], diagnostics

        df, coerce_ctx = self._coerce_metrics_date_column(df)
        diagnostics.update(coerce_ctx)

        target_norm = target_date.normalize()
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
        diagnostics['status'] = 'ok' if not df.empty else penetration_ctx.get('reason', 'empty_after_penetration')

        return df, diagnostics

    def _apply_partner_filter(
        self,
        df: pd.DataFrame,
        partner_normalized: Optional[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {
            'rows_before': int(len(df)),
            'applied': False,
        }

        if df.empty:
            context['rows_after'] = 0
            context['reason'] = 'empty_df'
            return df, context

        if not partner_normalized:
            context['rows_after'] = int(len(df))
            context['reason'] = 'no_partner'
            return df, context

        mask = pd.Series(False, index=df.index)
        checked_columns: List[str] = []

        for column in df.columns:
            if column.lower() == 'partner':
                checked_columns.append(column)
                mask |= df[column].astype(str).str.lower() == partner_normalized

        if 'attributes' in df.columns:
            checked_columns.append('attributes')
            mask |= df['attributes'].apply(
                lambda attr: str(attr.get('partner', '')).lower() == partner_normalized if isinstance(attr, dict) else False
            )

        context['columns_checked'] = checked_columns

        if not mask.any():
            context['rows_after'] = 0
            context['applied'] = True
            context['reason'] = 'no_match'
            self.logger.warning(
                "App Launch Failure: Partner filter removed all rows",
                extra={'partner': partner_normalized, 'dataset': checked_columns},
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
            'rows_before_penetration': int(len(df)),
            'penetration_filters_applied': filters,
        }

        if df.empty:
            context['rows_after_penetration'] = 0
            context['reason'] = 'empty_df'
            return df, context

        if not filters:
            context['rows_after_penetration'] = int(len(df))
            context['reason'] = 'no_filters'
            return df, context

        series = None
        if 'xconf_group' in df.columns:
            series = df['xconf_group']
        elif 'attributes' in df.columns:
            series = df['attributes'].apply(
                lambda attr: attr.get('xconf_group') if isinstance(attr, dict) else None
            )

        if series is None:
            context['rows_after_penetration'] = int(len(df))
            context['reason'] = 'missing_column'
            self.logger.warning(
                "App Launch Failure: No xconf_group column found for penetration filtering",
                extra={'dataset': dataset_name},
            )
            return df, context

        normalized_filters = [str(value).lower() for value in filters if value]
        values = series.astype(str).str.lower()
        mask = values.isin(normalized_filters)
        filtered = df[mask]
        context['rows_after_penetration'] = int(len(filtered))
        context['available_groups'] = sorted(set(values.dropna()))

        if filtered.empty:
            context['reason'] = 'empty_after_penetration'
            self.logger.warning(
                "App Launch Failure: Penetration filter removed all rows",
                extra={'dataset': dataset_name, 'filters': normalized_filters, 'available_groups': context['available_groups']},
            )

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
        before = len(df)
        df = df[df['metrics_date'].notna()]
        if not df.empty:
            df['metrics_date'] = df['metrics_date'].dt.normalize()

        context['rows_after_date_coercion'] = int(len(df))
        context['rows_dropped_due_to_nat'] = int(before - len(df))
        return df, context

    def _build_no_data_result(
        self,
        *,
        message: str,
        base_date: Optional[str],
        compare_date: Optional[str],
        penetration_filters: Dict[str, Any],
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        affected_window = getattr(self, 'affected_window_days', 60 if (vtc_entry and vtc_entry.get('release_type') == 'pre') else 1)
        temporal_config = pipeline_parameters.get('comparison_temporal_config') if pipeline_parameters else None
        comparison_type = pipeline_parameters.get('comparison_type') if pipeline_parameters else None

        return {
            'status': 'no_data',
            'raw_details': [],
            'markers': [],
            'analysis_settings': {
                'statistical_window_days': getattr(self, 'statistical_window_days', 15),
                'affected_window_days': affected_window,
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

    def _build_window_summary(self, historical_data: pd.DataFrame) -> Optional[Dict[str, Any]]:
        if historical_data is None or historical_data.empty or 'metrics_date' not in historical_data.columns:
            return None

        total_unique_days = historical_data['metrics_date'].nunique()
        total_records = len(historical_data)
        date_range = f"{historical_data['metrics_date'].min()} to {historical_data['metrics_date'].max()}"

        summary = {
            'unique_days': int(total_unique_days),
            'total_records': int(total_records),
            'date_range': date_range,
        }

        if 'code' in historical_data.columns:
            daily_stats = historical_data.groupby('metrics_date').agg({
                'code': 'nunique',
                'metrics_date': 'count',
            }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})

            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                daily_breakdown[date_str] = {
                    'records': int(stats['total_records']),
                    'error_codes': int(stats['error_codes']),
                }
            summary['daily_breakdown'] = daily_breakdown

        if 'all_fields' in historical_data.columns:
            version_counts = historical_data.groupby('all_fields').size().sort_values(ascending=False)
            summary['top_versions'] = {
                str(version): int(count)
                for version, count in version_counts.head(5).items()
            }

        if 'partner' in historical_data.columns:
            summary['partners'] = [
                str(partner)
                for partner in historical_data['partner'].dropna().unique().tolist()
            ]

        return summary

    def _calculate_affected_counts_and_percentages(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, Any]]:
        """
        Calculate affected counts and percentages using LEGACY-EXACT pattern with metrics_average priority.
        
        Prioritizes metrics_average field when available, falls back to count calculation.
        
        Args:
            data: DataFrame with columns ['all_fields', 'code', 'count'] and optionally 'metrics_average'
            version: Exact version string to match (must match daily_metrics imageName exactly)
            
        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float or None}
        """
        # Validate required data structure (same as original method)
        if data.empty:
            self.logger.warning(f"App Launch Failure: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"App Launch Failure: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"App Launch Failure: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"App Launch Failure: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info(f"App Launch Failure: Using metrics_average from daily_metrics for {version} percentage values", extra={})
        else:
            self.logger.info(f"App Launch Failure: metrics_average not available for {version}, will calculate percentages from counts")
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"App Launch Failure: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            return {}
        
        # LEGACY PATTERN: Extract affected counts and percentages exactly like backup/ata_logic.py
        affected_metrics = {}
        unique_codes = version_data['code'].unique()
        
        for code in unique_codes:
            # Replicate exact legacy logic: data[(data['all_fields'] == version) & (data['code'] == code)]
            code_data = version_data[version_data['code'] == code]
            # Handle duplicates from grouped bulk fetch
            if not code_data.empty and 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')['count'].first()
                affected_count = daily_counts.sum()
            else:
                affected_count = code_data['count'].iloc[0] if len(code_data) == 1 else code_data['count'].sum()
            
            # Get percentage from metrics_average if available
            percentage = None
            if has_metrics_average and not code_data.empty:
                # Handle duplicates from grouped bulk fetch for metrics_average
                if 'metrics_date' in code_data.columns:
                    # Group by date first to handle duplicates
                    daily_percentages = code_data.groupby('metrics_date')['metrics_average'].first()
                    percentage = float(daily_percentages.mean())
                else:
                    # Use metrics_average directly (already in 0-100 scale)
                    percentage = float(code_data['metrics_average'].mean()) if len(code_data) > 1 else float(code_data['metrics_average'].iloc[0])
                self.logger.debug(f"App Launch Failure: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
            
            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage
            }
        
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

        # ENHANCED LOGGING: Track what we're calculating statistics for
        self.logger.info(f"App Launch Failure STATS_CALCULATION_START: target_version='{version}', input_records={len(data)}")
        
        # Filter for specific version if provided
        if version and 'all_fields' in data.columns:
            # Log what we're looking for and what's available
            self.logger.info(f"App Launch Failure SEARCHING_FOR_VERSION: '{version}'", extra={})
            
            # Log available versions for comparison
            unique_versions = data['all_fields'].unique()
            self.logger.info(f"App Launch Failure AVAILABLE_VERSIONS: count={len(unique_versions)}, sample={list(unique_versions)[:3] if len(unique_versions) > 0 else 'none'}")
            
            # Check for partial matches to detect format issues
            if len(unique_versions) > 0:
                partial_matches = [v for v in unique_versions if (len(version) > 20 and version[:20] in v) or (len(v) > 20 and v[:20] in version)]
                if partial_matches and version not in unique_versions:
                    self.logger.warning(f"App Launch Failure PARTIAL_VERSION_MATCHES_FOUND: {partial_matches[:3]} - possible format mismatch?", extra={})
            
            version_data = data[data['all_fields'] == version]
            self.logger.info(f"App Launch Failure VERSION_FILTER_RESULT: exact_matches={len(version_data)} records")
            
            if version_data.empty:
                self.logger.warning(f"App Launch Failure NO_HISTORICAL_DATA: version='{version}' not found in {len(unique_versions)} available versions")
                # Log the first few versions to help debug
                if len(unique_versions) > 0:
                    self.logger.warning(f"App Launch Failure SAMPLE_VERSIONS_FOR_DEBUG: {list(unique_versions)[:10]}")
                return {}
        else:
            version_data = data
            self.logger.info(f"App Launch Failure NO_VERSION_FILTER: Processing all {len(data)} records")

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
                # Use .first() to handle duplicates from grouped bulk fetch
                daily = code_data.groupby('metrics_date').agg({
                    'count': 'first',
                    total_column: 'first'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily['count'] / daily[total_column]) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily[total_column] > 0]
                daily_percentages = daily['daily_percentage'].values
            else:
                # CRITICAL: No total column found - cannot calculate percentages
                # This is a data quality issue that must be fixed
                self.logger.error(f"App Launch Failure CRITICAL: No total_count or total_devices column found for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"App Launch Failure Available columns: {list(code_data.columns)}")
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
                self.logger.info(f"App Launch Failure STATS_CALCULATED: code='{error_code}', data_points={len(daily_percentages)}, moving_avg={moving_average:.4f}, std_dev={standard_deviation:.4f}, daily_values={[f'{v:.2f}' for v in daily_percentages[:5]]}")
                legacy_stats[error_code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(daily_percentages)
                }
            else:
                self.logger.warning(f"App Launch Failure NO_DATA_POINTS: code='{error_code}', cannot calculate statistics - returning 0.0 for moving_average and std_dev")
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
        
        # SUMMARY LOG: Report final statistics calculation results
        if legacy_stats:
            codes_with_stats = [code for code, stats in legacy_stats.items() if stats.get('moving_average', 0) > 0]
            codes_with_zero = [code for code, stats in legacy_stats.items() if stats.get('moving_average', 0) == 0]
            self.logger.info(f"App Launch Failure STATS_SUMMARY: total_codes={len(legacy_stats)}, with_stats={len(codes_with_stats)}, zero_stats={len(codes_with_zero)}")
            if codes_with_zero:
                self.logger.warning(f"App Launch Failure CODES_WITH_ZERO_STATS: {codes_with_zero[:10]}", extra={})
        else:
            self.logger.warning(f"App Launch Failure STATS_SUMMARY: No statistics calculated - empty result", extra={})
        
        return legacy_stats
    
    def _calculate_base_affected_with_pre_release_logic_enhanced(
        self,
        all_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        compare_date: str,
        base_date_ts: Optional[pd.Timestamp],
        base_filters: List[str],
        partner_normalized: Optional[str],
    ) -> Dict[str, Dict[str, Any]]:
        """
        Calculate base affected counts and percentages with pre-release averaging logic.
        Now also extracts metrics_average for percentage calculations.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        
        Args:
            all_data: Complete DataFrame with all days of data
            compare_day_data: DataFrame filtered to just the compare date
            base_version: Base version identifier
            vtc_entry: VTC entry that may contain release_type
            compare_date: Comparison date
            
        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float or None}
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        if release_type == 'pre':
            # For pre-releases: use AVERAGE across affected window days
            affected_window_days = getattr(self, 'affected_window_days', 60)
            self.logger.info(f"PRE-RELEASE detected: Calculating App Launch Failure base affected counts and percentages using averaging over {affected_window_days} days", extra={})
            
            # Filter data to the affected time window
            base_window_slice, base_window_diag = self._prepare_filtered_slice(
                all_data,
                dataset_name='pre_release_base_window',
                target_date=base_date_ts if base_date_ts is not None else pd.to_datetime(compare_date),
                partner_normalized=partner_normalized,
                filters=base_filters,
                penetration_value=vtc_entry.get('base_penetration') if vtc_entry else None,
                window_days=affected_window_days,
                include_anchor=True,
            )

            self._slice_diagnostics.append(base_window_diag)

            if base_window_slice.empty:
                self.logger.warning(
                    "No data found for base version '%s' during pre-release averaging", base_version,
                    extra={'diagnostics': base_window_diag},
                )
                return {}

            base_data = base_window_slice[base_window_slice['all_fields'] == base_version] if 'all_fields' in base_window_slice.columns else base_window_slice
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in App Launch Failure pre-release averaging", extra={})
                return {}
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in base_data.columns
            if has_metrics_average:
                self.logger.info(f"App Launch Failure: Using metrics_average from daily_metrics for base {base_version} pre-release percentage values", extra={})
            else:
                self.logger.info(f"App Launch Failure: metrics_average not available for base {base_version} pre-release, will calculate percentages from counts")
            
            # Calculate daily counts and percentages for each error code
            affected_metrics = {}
            unique_codes = base_data['code'].unique()
            
            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]
                
                # Calculate average count
                if 'metrics_date' in code_data.columns:
                    # Use .first() to handle duplicates from grouped bulk fetch
                    daily_counts = code_data.groupby('metrics_date')['count'].first()
                    avg_count = daily_counts.mean()
                    self.logger.info(f"PRE-RELEASE App Launch Failure: Code '{code}' - Average affected count = {avg_count:.2f} (from {len(daily_counts)} days)")
                else:
                    # Fallback if metrics_date not available
                    # Handle potential duplicates even without metrics_date
                    if len(code_data) == 1:
                        total_count = code_data['count'].iloc[0]
                    else:
                        # Multiple rows without date grouping - best effort
                        total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    self.logger.info(f"PRE-RELEASE App Launch Failure: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                
                # PRE: percentage calculated later from count / total_device_count * 100 (all_issues pattern)
                affected_metrics[code] = {
                    'count': int(round(avg_count)),
                    'percentage': None  # Calculated later from count / total_device_count * 100
                }
            
            return affected_metrics
        else:
            # Standard logic: use only compare day with metrics_average support
            self.logger.debug(f"Standard App Launch Failure release type '{release_type}': Using single-day affected counts and percentages", extra={})
            return self._calculate_affected_counts_and_percentages(base_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"App Launch Failure: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"App Launch Failure {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"App Launch Failure {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})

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
        release_type: str = 'post',
        affected_window_days: int = None,
        statistical_window_days: int = None,
        **kwargs
    ) -> Dict[str, Any]:
        """
        Calculate metrics using SEPARATED base and compare data (coordinator pattern).

        This method ensures complete data isolation between versions by accepting
        pre-separated DataFrames from the coordinator. The coordinator is responsible
        for date filtering before calling this method.

        Args:
            base_raw_data: PRE-FILTERED base DataFrame for affected counts
            compare_raw_data: PRE-FILTERED compare DataFrame for affected counts
            base_statistical_data: PRE-FILTERED base DataFrame for statistical calculations
            base_version: Base version identifier
            compare_version: Compare version identifier
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date (fallback for version dates)
            partner: Partner filter
            vtc_entry: VTC entry containing device counts
            pipeline_parameters: Configuration parameters from pipeline
            release_type: 'pre' or 'post' release type
            affected_window_days: Window for affected count calculations
            statistical_window_days: Window for statistical calculations

        Returns:
            Dict with metrics for each error code in format expected by decision engine
        """
        self._slice_diagnostics = []

        # Ensure pipeline_parameters has default value
        if pipeline_parameters is None:
            pipeline_parameters = {}

        # Set window parameters
        self.affected_window_days = affected_window_days or (60 if release_type == 'pre' else 1)
        self.statistical_window_days = statistical_window_days or 15
        self.window_days = self.statistical_window_days  # For backward compatibility

        self.logger.info(
            f"App Launch Failure calculate_metrics_separated: release_type='{release_type}', "
            f"affected_window={self.affected_window_days}, statistical_window={self.statistical_window_days}",
            extra={"feature": "app_launch_failure"}
        )

        # Validate single-source data using _data_source column
        if base_raw_data is not None and not base_raw_data.empty:
            if '_data_source' in base_raw_data.columns:
                sources = set(base_raw_data['_data_source'].unique())
                if sources != {'base'}:
                    self.logger.error(f"Base data contamination detected: {sources}", extra={"feature": "app_launch_failure"})

        if compare_raw_data is not None and not compare_raw_data.empty:
            if '_data_source' in compare_raw_data.columns:
                sources = set(compare_raw_data['_data_source'].unique())
                if sources != {'compare'}:
                    self.logger.error(f"Compare data contamination detected: {sources}", extra={"feature": "app_launch_failure"})

        # Convert DataFrames if needed
        base_df = self._ensure_dataframe(base_raw_data)
        compare_df = self._ensure_dataframe(compare_raw_data)
        statistical_df = self._ensure_dataframe(base_statistical_data)

        # Parse dates
        base_date_ts = self._coerce_timestamp(base_version_date)
        compare_date_ts = self._coerce_timestamp(compare_version_date) or self._coerce_timestamp(compare_date)

        if base_date_ts is None or compare_date_ts is None:
            message = "App Launch Failure: Missing version-specific dates for separated metrics calculation"
            self.logger.error(message, extra={"feature": "app_launch_failure"})
            return self._build_no_data_result(
                message=message,
                base_date=str(base_version_date) if base_version_date else None,
                compare_date=str(compare_date) if compare_date else None,
                penetration_filters={'base': [], 'compare': []},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        base_date_str = base_date_ts.strftime('%Y-%m-%d')
        compare_date_str = compare_date_ts.strftime('%Y-%m-%d')

        # Check for empty data
        if base_df.empty and compare_df.empty:
            message = "No data available for app launch failure analysis (both base and compare empty)"
            self.logger.warning(message, extra={"feature": "app_launch_failure"})
            return self._build_no_data_result(
                message=message,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': [], 'compare': []},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        # Extract device counts from VTC entry
        if vtc_entry:
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
        else:
            self.logger.error("App Launch Failure: No VTC entry provided for device counts", extra={"feature": "app_launch_failure"})
            return {}

        if base_total_device_count == 0 or compare_total_device_count == 0:
            message = f"App Launch Failure: Zero device counts - base={base_total_device_count}, compare={compare_total_device_count}"
            self.logger.warning(message, extra={"feature": "app_launch_failure"})
            return self._build_no_data_result(
                message=message,
                base_date=base_date_str,
                compare_date=compare_date_str,
                penetration_filters={'base': [], 'compare': []},
                vtc_entry=vtc_entry,
                pipeline_parameters=pipeline_parameters,
            )

        # Calculate affected counts for base version
        if release_type == 'pre':
            # For pre-release: use AVERAGE across all days in base data
            base_affected_metrics = self._calculate_pre_release_average_metrics(base_df, base_version)
        else:
            # For post-release: use single-day counts
            base_affected_metrics = self._calculate_affected_counts_and_percentages(base_df, base_version)

        # Calculate affected counts for compare version (always single day or averaged based on window)
        compare_affected_metrics = self._calculate_affected_counts_and_percentages(compare_df, compare_version)

        # Calculate legacy 15-day statistics from base statistical data
        base_historical_stats = self._calculate_legacy_rolling_statistics(statistical_df, base_version)

        # Process all unique error codes
        all_error_codes = set(base_affected_metrics.keys()).union(
            set(compare_affected_metrics.keys())).union(
            set(base_historical_stats.keys()))

        # Build window summary from statistical data
        self._window_summary = self._build_window_summary(statistical_df)

        raw_details = []

        for error_code in all_error_codes:
            # Get affected counts
            base_metrics_data = base_affected_metrics.get(error_code, {'count': 0, 'percentage': None})
            compare_metrics_data = compare_affected_metrics.get(error_code, {'count': 0, 'percentage': None})

            base_affected_count = base_metrics_data.get('count', 0)
            compare_affected_count = compare_metrics_data.get('count', 0)

            # Get statistical metrics for base version
            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)

            # Calculate percentages - use metrics_average if available, otherwise calculate
            if compare_metrics_data.get('percentage') is not None:
                compare_percentage = compare_metrics_data['percentage']
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0

            if base_metrics_data.get('percentage') is not None:
                base_current_percentage = base_metrics_data['percentage']
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0

            # Calculate R.Freq.Diff using relative percentage change
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0

            # Build metrics object for decision engine
            raw_details.append({
                "marker": error_code,
                "base_affected_count": base_affected_count,
                "compare_affected_count": compare_affected_count,
                "base_metrics": base_current_percentage,
                "compare_metrics": compare_percentage,
                "difference": r_freq_diff,
                "moving_average": base_moving_average_percentage,
                "std_dev": base_standard_deviation_percentage,
                "base_moving_average": base_moving_average_percentage,
                "base_standard_deviation": base_standard_deviation_percentage,
                "base_total_device_count": base_total_device_count,
                "compare_total_devices": compare_total_device_count,
                "calculation_mode": "separated",
                "vtc_entry": vtc_entry
            })

        # Log window summary
        self._log_window_summary()

        self.logger.info(
            f"App Launch Failure calculate_metrics_separated complete: {len(raw_details)} markers processed",
            extra={
                "feature": "app_launch_failure",
                "marker_count": len(raw_details),
                "base_total_device_count": base_total_device_count,
                "compare_total_device_count": compare_total_device_count,
            }
        )

        return {
            'raw_details': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_version': base_version,
            'compare_version': compare_version,
            'calculation_mode': 'separated',
            'vtc_entry': vtc_entry,
            'metadata': {
                'base_version_date': base_date_str,
                'compare_version_date': compare_date_str,
                'affected_window_days': self.affected_window_days,
                'statistical_window_days': self.statistical_window_days,
            },
        }

    def _calculate_pre_release_average_metrics(
        self,
        data: pd.DataFrame,
        version: str
    ) -> Dict[str, Dict[str, Any]]:
        """
        Calculate pre-release average metrics across all days in the data.

        For pre-release comparisons, we average the affected counts across
        all available days rather than using a single day.

        Args:
            data: DataFrame with pre-release data (multiple days)
            version: Version to calculate metrics for

        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float or None}
        """
        if data.empty:
            self.logger.warning(f"Empty data for pre-release average calculation, version '{version}'", extra={"feature": "app_launch_failure"})
            return {}

        # Filter for specific version if all_fields column exists
        if 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                self.logger.warning(f"No data found for version '{version}' in pre-release averaging", extra={"feature": "app_launch_failure"})
                return {}
        else:
            version_data = data

        if 'code' not in version_data.columns or 'count' not in version_data.columns:
            self.logger.error(f"Missing required columns for pre-release calculation", extra={"feature": "app_launch_failure"})
            return {}

        # Check for metrics_average availability
        has_metrics_average = 'metrics_average' in version_data.columns

        affected_metrics = {}
        unique_codes = version_data['code'].unique()

        # Count unique days for logging
        unique_days = version_data['metrics_date'].nunique() if 'metrics_date' in version_data.columns else 1

        for code in unique_codes:
            code_data = version_data[version_data['code'] == code]

            # Calculate average count across days
            if 'metrics_date' in code_data.columns:
                daily_counts = code_data.groupby('metrics_date')['count'].first()
                avg_count = daily_counts.mean()
                days_found = len(daily_counts)
            else:
                avg_count = code_data['count'].mean()
                days_found = len(code_data)

            # For PRE release, log with daily breakdown
            if 'metrics_date' in code_data.columns:
                daily_counts_dict = {
                    str(date.date()) if hasattr(date, 'date') else str(date): int(count)
                    for date, count in daily_counts.items()
                }

                self.logger.info(
                    f"[PRE-RELEASE] App Launch Failure: marker='{code}' days_found={days_found} "
                    f"total_affected={int(daily_counts.sum())} avg_affected={int(round(avg_count))}",
                    extra={
                        "feature": "app_launch_failure",
                        "range_label": "base_affected",
                        "marker": code,
                        "daily_counts": daily_counts_dict,
                        "days_found": days_found,
                        "avg_affected": int(round(avg_count)),
                    }
                )

            affected_metrics[code] = {
                'count': int(round(avg_count)),
                'percentage': None  # Calculated later from count / total_device_count * 100
            }

        self.logger.info(
            f"[PRE-RELEASE] App Launch Failure average calculation complete: {len(affected_metrics)} markers, {unique_days} days",
            extra={"feature": "app_launch_failure", "marker_count": len(affected_metrics), "days": unique_days}
        )

        return affected_metrics