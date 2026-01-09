"""
Handles all metric calculations for KVS Error analysis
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

from shared.ATA.orchestration.penetration_utils import (
    build_penetration_filter_sets,
    expand_penetration_filters,
    filter_by_penetration,
)

from src.utils.logger import logger as powertools_logger, log_operation

class KvsErrorCalculator:
    """Handles all metric calculations for KVS Error analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize KvsErrorCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @staticmethod
    def _normalize_partner(partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_clean = str(partner).strip()
        return partner_clean.lower() if partner_clean else None

    @staticmethod
    def _coerce_to_timestamp(value: Any) -> Optional[pd.Timestamp]:
        if value is None or value == "":
            return None
        if isinstance(value, pd.Timestamp):
            return value
        try:
            return pd.to_datetime(value)
        except Exception:
            return None

    @staticmethod
    def _compute_total_devices(data: pd.DataFrame, version: Optional[str]) -> float:
        if data is None or data.empty:
            return 0.0

        version_data = data
        if version and "all_fields" in version_data.columns:
            version_data = version_data[version_data["all_fields"] == version]
        if version_data.empty:
            return 0.0

        for column in ("total_reported", "total_devices", "total_count"):
            if column in version_data.columns:
                values = pd.to_numeric(version_data[column], errors="coerce").dropna()
                if not values.empty:
                    return float(values.max() if len(values) > 1 else values.iloc[0])

        for column in ("device_reported", "reported_count", "device_count"):
            if column in version_data.columns:
                values = pd.to_numeric(version_data[column], errors="coerce").dropna()
                if not values.empty:
                    return float(values.sum())

        if "count" in version_data.columns:
            values = pd.to_numeric(version_data["count"], errors="coerce").dropna()
            if not values.empty:
                return float(values.sum())

        return 0.0

    @profile_operation("metrics_calculation", metadata={"component": "kvs_error_calculator"})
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
        
        # CRITICAL DEBUG: Log incoming data structure
        self.logger.info("=" * 80, extra={})
        self.logger.info("KVS ERROR METRICS CALCULATOR - DATA INSPECTION", extra={})
        self.logger.info(f"Base version: {base_version}, Compare version: {compare_version}")
        self.logger.info(f"Compare date: {compare_date}", extra={})
        
        # Handle parameter compatibility between legacy direct calls and pipeline calls
        if buffered_data is not None and raw_data is None:
            # Legacy direct call using buffered_data parameter
            raw_data = buffered_data
        elif raw_data is None:
            raise ValueError("Either raw_data or buffered_data must be provided")
        
        # Log DataFrame structure
        if raw_data is not None and not raw_data.empty:
            self.logger.info(f"DataFrame shape: {raw_data.shape}", extra={})
            self.logger.info(f"DataFrame columns: {list(raw_data.columns)}")
            # Check for metrics_average specifically
            if 'metrics_average' in raw_data.columns:
                self.logger.info("✓ metrics_average column EXISTS", extra={})
                # Sample some values
                sample = raw_data[['all_fields', 'metrics_average']].head(3) if 'all_fields' in raw_data.columns else raw_data[['metrics_average']].head(3)
                self.logger.info(f"Sample metrics_average values:\n{sample}", extra={})
            else:
                self.logger.error("✗ metrics_average column MISSING - THIS IS THE PROBLEM!", extra={})
        self.logger.info("=" * 80, extra={})
        
        # Ensure pipeline_parameters has default value
        if pipeline_parameters is None:
            pipeline_parameters = {}

        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        partner_normalized = self._normalize_partner(
            partner or (vtc_entry.get('partner') if vtc_entry else None)
        )

        strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata') if isinstance(pipeline_parameters, dict) else None
        penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)
        base_penetration_filters = penetration_context.get('base_filters', []) or []
        compare_penetration_filters = penetration_context.get('compare_filters', base_penetration_filters) or base_penetration_filters

        penetration_filters = {
            'base': base_penetration_filters,
            'compare': compare_penetration_filters,
            'effective_base': penetration_context.get('effective_base_penetration'),
            'effective_compare': penetration_context.get('effective_compare_penetration'),
        }

        self.logger.info(
            "KVS Error: Penetration filter sets resolved",
            extra={
                "base_filters": base_penetration_filters,
                "compare_filters": compare_penetration_filters,
                "effective_base": penetration_context.get('effective_base_penetration'),
                "effective_compare": penetration_context.get('effective_compare_penetration'),
                "comparison_type": comparison_type,
            },
        )

        def build_result(status: str,
                         raw_details: Optional[List[Dict[str, Any]]] = None,
                         message: Optional[str] = None,
                         **extra_fields: Any) -> Dict[str, Any]:
            response: Dict[str, Any] = {
                'status': status,
                'raw_details': raw_details or [],
                'data': raw_details or [],
                'message': message,
                'analysis_settings': {
                    'statistical_window_days': getattr(self, 'statistical_window_days', None),
                    'affected_window_days': getattr(self, 'affected_window_days', None),
                    'temporal_config': temporal_config,
                },
                'calculation_mode': 'strategy_aligned',
                'comparison_type': comparison_type,
                'vtc_entry': vtc_entry or {},
                'penetration_filters': penetration_filters,
            }

            if extra_fields:
                response.update({k: v for k, v in extra_fields.items() if v is not None})
            return response

        # Extract time windows from pipeline parameters if provided
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        # New format: separate windows for different purposes
        if 'affected_device_count_window' in pipeline_parameters:
            self.affected_window_days = pipeline_parameters.get('affected_device_count_window', 60 if release_type == 'pre' else 1)
            self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)
            self.window_days = self.statistical_window_days  # For backward compatibility
            self.logger.info(f"Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')")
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
            self.logger.debug(f"No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        compare_timestamp = self._coerce_to_timestamp(compare_date)
        compare_date = compare_timestamp

        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning("No data available for KVS error analysis window", extra={})
            return build_result("no_data", message="No data available for kvs_error analysis window")

        # Transform kvs_error data structure if needed
        raw_data = self._transform_kvs_error_data(raw_data, base_version, compare_version)

        # Ensure metrics_date column exists
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning("No 'metrics_date' column found in data", extra={})
            return build_result("error", message="Missing required column: metrics_date")

        combined_filters = expand_penetration_filters(
            (penetration_filters.get('base') or []) + (penetration_filters.get('compare') or [])
        )
        filtered_raw_data = filter_by_penetration(raw_data, combined_filters, partner_normalized)

        if filtered_raw_data.empty:
            self.logger.warning("KVS Error: No data after applying Gate Wise filters", extra={})
            return build_result(
                "no_data",
                message="No data after Gate Wise filtering",
                base_total_device_count=0,
                compare_total_device_count=0,
                base_version=base_version,
                compare_version=compare_version,
            )

        raw_data = filtered_raw_data

        base_scoped_data = filter_by_penetration(raw_data, penetration_filters.get('base'), partner_normalized)
        compare_scoped_data = filter_by_penetration(raw_data, penetration_filters.get('compare'), partner_normalized)

        base_target_date = self._coerce_to_timestamp(base_version_date) or compare_timestamp
        compare_target_date = self._coerce_to_timestamp(compare_version_date) or compare_timestamp

        compare_day_data = self._filter_compare_day_data(compare_scoped_data, compare_target_date)
        base_day_data = self._filter_compare_day_data(base_scoped_data, base_target_date)

        historical_anchor = compare_target_date or compare_timestamp
        historical_data = self._filter_historical_data(base_scoped_data, historical_anchor)

        if compare_day_data.empty or base_day_data.empty:
            self.logger.warning(
                "KVS Error: Missing base or compare slice after Gate Wise filtering (base_rows=%s, compare_rows=%s)",
                len(base_day_data),
                len(compare_day_data),
            )
            return build_result(
                "no_data",
                message="No data after Gate Wise filtering",
                base_total_device_count=self._compute_total_devices(base_day_data, base_version),
                compare_total_device_count=self._compute_total_devices(compare_day_data, compare_version),
                base_version=base_version,
                compare_version=compare_version,
            )

        base_total_device_count = self._compute_total_devices(base_day_data, base_version)
        compare_total_device_count = self._compute_total_devices(compare_day_data, compare_version)

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                "KVS Error: Zero device counts after Gate Wise filtering (base=%s, compare=%s)",
                base_total_device_count,
                compare_total_device_count,
            )
            return build_result(
                "no_data",
                message="Zero device counts detected after Gate Wise filtering",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                base_version=base_version,
                compare_version=compare_version,
            )

        vtc_base_total = vtc_entry.get('base_total_device_count', 0) if vtc_entry else 0
        vtc_compare_total = vtc_entry.get('compare_total_device_count', 0) if vtc_entry else 0
        if vtc_entry:
            self.logger.info(
                "KVS Error: Device totals after Gate Wise filtering base=%s (vtc=%s) compare=%s (vtc=%s)",
                base_total_device_count,
                vtc_base_total,
                compare_total_device_count,
                vtc_compare_total,
            )

        # CRITICAL: Check if this is a single-metric feature (like kvs_error)
        # For kvs_error, we might have a single "kvs_error" parameter, not multiple error codes
        is_single_metric = self._is_single_metric_feature(raw_data)
        
        if is_single_metric:
            self.logger.info("KVS Error: Detected single-metric feature mode", extra={})
            # CRITICAL DEBUG: Log the DataFrame structure and actual values
            self.logger.info(f"KVS Error DataFrame columns: {list(raw_data.columns)}")
            if not raw_data.empty:
                # Log first few rows to understand data structure
                self.logger.info(f"KVS Error DataFrame shape: {raw_data.shape}", extra={})
                self.logger.info(f"KVS Error sample data (first row): {raw_data.iloc[0].to_dict()}")
                
                # Check if metrics_average column exists and log its values
                if 'metrics_average' in raw_data.columns:
                    self.logger.info("CRITICAL: metrics_average column FOUND in DataFrame", extra={})
                    # Log all unique metrics_average values
                    unique_avg = raw_data['metrics_average'].dropna().unique()
                    self.logger.info(f"Unique metrics_average values: {unique_avg[:10] if len(unique_avg) > 10 else unique_avg}")
                    # Log metrics_average for our specific versions
                    if 'all_fields' in raw_data.columns:
                        base_data_debug = raw_data[raw_data['all_fields'] == base_version]
                        if not base_data_debug.empty and 'metrics_average' in base_data_debug.columns:
                            self.logger.info(f"Base version {base_version} metrics_average values: {base_data_debug['metrics_average'].values}", extra={})
                        compare_data_debug = raw_data[raw_data['all_fields'] == compare_version]
                        if not compare_data_debug.empty and 'metrics_average' in compare_data_debug.columns:
                            self.logger.info(f"Compare version {compare_version} metrics_average values: {compare_data_debug['metrics_average'].values}", extra={})
                else:
                    self.logger.warning("CRITICAL: metrics_average column NOT FOUND in DataFrame!", extra={})
                    self.logger.warning(f"Available columns: {list(raw_data.columns)}")
                    # Check for alternative column names
                    potential_cols = [col for col in raw_data.columns if 'metric' in col.lower() or 'average' in col.lower() or 'percentage' in col.lower()]
                    if potential_cols:
                        self.logger.info(f"Potential metric columns found: {potential_cols}", extra={})
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"KVS Error: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return build_result(
                "no_data",
                message=f"No valid data days found in {self.window_days}-day window",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                base_version=base_version,
                compare_version=compare_version,
                analysis_days_available=0,
            )
        
        raw_details = []
        
        if is_single_metric:
            # SINGLE-METRIC MODE: Direct extraction for kvs_error parameter
            combined_day_data = pd.concat([base_day_data, compare_day_data], ignore_index=True)
            raw_details = self._process_single_metric_kvs_error(
                base_scoped_data, combined_day_data, historical_data,
                base_version, compare_version,
                base_total_device_count, compare_total_device_count,
                vtc_entry, compare_date
            )
        else:
            # MULTI-CODE MODE: Original logic for features with multiple error codes
            # Legacy calculations: focus on base version historical analysis
            # Use pre-release logic for base version if applicable
            base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
                base_scoped_data,
                base_day_data,
                compare_day_data,
                base_version,
                vtc_entry,
                compare_target_date or compare_timestamp,
            )
            compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
            
            # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
            base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
            
            # Process all unique error codes from both current day and historical data
            all_error_codes = set(base_affected_counts_current.keys()).union(
                set(compare_affected_counts_current.keys())).union(
                set(base_historical_stats.keys()))
            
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
                    self.logger.debug(f"KVS Error: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
                else:
                    compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                    
                if base_percentage_from_avg is not None:
                    base_current_percentage = base_percentage_from_avg
                    self.logger.debug(f"KVS Error: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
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
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "calculation_mode": "legacy"
                })
        
        # Raw details processing completed
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()
        
        return build_result(
            'success',
            raw_details=raw_details,
            message=f'Calculated {len(raw_details)} kvs_error metrics',
            base_total_device_count=base_total_device_count,
            compare_total_device_count=compare_total_device_count,
            base_version=base_version,
            compare_version=compare_version,
            analysis_days_available=total_data_days,
            vtc_entry=vtc_entry or {},
        )

    def _filter_compare_day_data(self, scoped_data: pd.DataFrame, target_date: Optional[pd.Timestamp]) -> pd.DataFrame:
        if scoped_data.empty or 'metrics_date' not in scoped_data.columns or target_date is None:
            self.logger.warning(
                "KVS Error: Unable to filter compare-day data (empty frame or missing target date)"
            )
            return pd.DataFrame()

        filtered_data = scoped_data[scoped_data["metrics_date"] == target_date]

        if filtered_data.empty:
            self.logger.warning(
                "KVS Error: No compare day data found for date: %s after Gate Wise filtering",
                target_date,
            )

        return filtered_data

    def _filter_historical_data(self, scoped_data: pd.DataFrame, anchor_date: Optional[pd.Timestamp]) -> pd.DataFrame:
        if scoped_data.empty or 'metrics_date' not in scoped_data.columns or anchor_date is None:
            self.logger.warning(
                "KVS Error: Unable to filter historical data (empty frame or missing anchor date)"
            )
            return pd.DataFrame()

        start_date = anchor_date - timedelta(days=self.window_days)
        filtered_data = scoped_data[
            (scoped_data["metrics_date"] < anchor_date) & (scoped_data["metrics_date"] >= start_date)
        ]
        
        # Enhanced logging: Compact daily breakdown summary
        if not filtered_data.empty:
            # Overall summary
            total_unique_days = filtered_data['metrics_date'].nunique()
            total_records = len(filtered_data)
            date_range = f"{filtered_data['metrics_date'].min()} to {filtered_data['metrics_date'].max()}"
            
            # Create compact daily breakdown for JSON summary
            daily_stats = filtered_data.groupby('metrics_date').agg({
                'code': 'nunique',  # unique error codes per day
                'metrics_date': 'count'  # total records per day
            }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})
            
            # Convert to compact dictionary format
            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                daily_breakdown[date_str] = {
                    "records": int(stats['total_records']),
                    "error_codes": int(stats['error_codes'])
                }
            
            # Store summary for later logging (at end of ATA processing)
            self._window_summary = {
                "unique_days": total_unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown
            }
            
            self.logger.info(f"KVS Error {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(
                "KVS Error: No historical data found for date range: %s to %s",
                start_date,
                anchor_date,
            )
            self._window_summary = None
        
        return filtered_data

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
            self.logger.warning(f"KVS Error: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"KVS Error: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"KVS Error: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"KVS Error: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("KVS Error: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("KVS Error: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            self.logger.debug(f"KVS Error: No data found for version '{version}'", extra={})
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
                # CRITICAL: Use metrics_average directly - NO AVERAGING, 1:1 mapping
                # Always take the first value (most recent after sorting) for direct mapping
                percentage = code_data['metrics_average'].iloc[0] if not code_data.empty else 0.0
                self.logger.debug(f"KVS Error: Code '{code}' using DIRECT metrics_average (NO averaging): {percentage}")
            else:
                # Will be calculated later when we have total device count
                percentage = None
                
            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage
            }
        
        # Log final results (essential for debugging)
        return affected_metrics

    def _calculate_legacy_rolling_statistics(self, historical_data: pd.DataFrame, base_version: str) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics to match SQL logic:
        - For each error code, for each day, calculate daily affected percentage for the version.
        - Then, compute mean and stddev of these daily percentages (one per day, not per event).
        Args:
            historical_data: Historical data DataFrame (last 15 days before compare_date)
            base_version: Version to calculate statistics for
        Returns:
            Dict mapping error_code -> {moving_average, standard_deviation, data_points}
        """
        # Legacy exact match filtering
        base_data = historical_data[historical_data['all_fields'] == base_version]
        
        if base_data.empty:
            self.logger.debug(f"KVS Error: No historical data found for base version '{base_version}'", extra={})
            return {}
        
        # Get unique error codes
        error_codes = base_data['code'].unique()
        
        stats = {}
        for code in error_codes:
            # Legacy filtering pattern (exact match)
            code_data = base_data[base_data['code'] == code]
            
            if code_data.empty:
                stats[code] = {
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
                self.logger.error(f"KVS Error CRITICAL: No total_count or total_devices column found for {code} - cannot calculate percentages!", extra={})
                self.logger.error(f"KVS Error Available columns: {list(code_data.columns)}")
                # Return zeros instead of raw counts to avoid mixing units
                stats[code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

            if len(daily_percentages) > 0:
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))
                
                stats[code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(daily_percentages)
                }
            else:
                stats[code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
        
        return stats

    def _calculate_base_affected_with_pre_release_logic(
        self,
        all_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        compare_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        compare_date: datetime,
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
            self.logger.info(f"PRE-RELEASE detected: Calculating KVS Error base affected counts using averaging over {affected_window_days} days", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in all_data.columns
            if has_metrics_average:
                self.logger.info("KVS Error PRE-RELEASE: Using metrics_average for percentage averaging", extra={})
            
            # Filter data to the affected time window
            if 'metrics_date' in all_data.columns:
                from datetime import datetime, timedelta
                compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d') if isinstance(compare_date, str) else compare_date
                window_start = compare_date_obj - timedelta(days=affected_window_days)
                filtered_data = all_data[all_data['metrics_date'] >= window_start]
            else:
                filtered_data = all_data
            
            # Get base version data within the time window
            base_data = filtered_data[filtered_data['all_fields'] == base_version]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in KVS Error pre-release averaging", extra={})
                return {}
            
            # Calculate daily counts and percentages for each error code
            affected_metrics = {}
            unique_codes = base_data['code'].unique()
            
            for code in unique_codes:
                code_data = base_data[base_data['code'] == code]
                
                # Group by date and sum, then take average
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()
                    
                    # CRITICAL FIX: Don't average metrics_average - use most recent value
                    if has_metrics_average and not code_data.empty:
                        # Sort by date and take the most recent metrics_average value
                        most_recent = code_data.sort_values('metrics_date', ascending=False).iloc[0]
                        avg_percentage = most_recent['metrics_average']  # Direct 1:1 mapping, NO averaging
                        self.logger.info(f"PRE-RELEASE KVS Error: Code '{code}' - Average count = {avg_count:.2f}, Direct metrics_average = {avg_percentage} (NO averaging, from most recent of {len(daily_counts)} days)")
                    else:
                        avg_percentage = None
                        self.logger.info(f"PRE-RELEASE KVS Error: Code '{code}' - Average affected count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }
                else:
                    # Fallback if metrics_date not available
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    
                    # CRITICAL FIX: Don't average metrics_average - use most recent value
                    if has_metrics_average and not code_data.empty:
                        # Take the most recent metrics_average value directly
                        avg_percentage = code_data.sort_values('metrics_date', ascending=False).iloc[0]['metrics_average'] if 'metrics_date' in code_data.columns else code_data['metrics_average'].iloc[0]  # Direct 1:1 mapping, NO averaging
                    else:
                        avg_percentage = None
                    
                    self.logger.info(f"PRE-RELEASE KVS Error: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': avg_percentage
                    }
            
            return affected_metrics
        else:
            # Standard logic: use only compare day
            self.logger.debug(f"Standard KVS Error release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(base_day_data, base_version)

    def _transform_kvs_error_data(self, raw_data: pd.DataFrame, base_version: str, compare_version: str) -> pd.DataFrame:
        """
        Transform kvs_error's unique data structure to match expected format.
        
        kvs_error has a nested structure:
        - parameters.kvs_error.metrics.metrics_average
        - parameters.kvs_error.metrics.device_reported
        
        We need to transform this to flat columns expected by the rest of the code.
        """
        if raw_data.empty:
            return raw_data
            
        # Check if this is kvs_error's unique structure
        if 'parameters' in raw_data.columns:
            self.logger.info("KVS Error: Detected nested parameters structure, transforming data", extra={})
            
            transformed_rows = []
            for _, row in raw_data.iterrows():
                try:
                    # Extract nested kvs_error metrics
                    if isinstance(row.get('parameters'), dict) and 'kvs_error' in row['parameters']:
                        kvs_metrics = row['parameters']['kvs_error'].get('metrics', {})
                        
                        # Create a flattened row
                        new_row = {
                            'metrics_date': row.get('metrics_date'),
                            'all_fields': row.get('attributes', {}).get('imageName', ''),  # Version from imageName
                            'code': 'kvs_error',  # Single code for kvs_error
                            'partner': row.get('attributes', {}).get('partner', ''),
                            'count': kvs_metrics.get('device_reported', 0),
                            'total_count': kvs_metrics.get('total_reported', 0),
                            'metrics_average': kvs_metrics.get('metrics_average', None),  # This is the key field!
                            'metrics_percentage': kvs_metrics.get('metrics_percentage', None),
                            # Keep original fields for reference
                            'xconf_group': row.get('xconf_group'),
                            'rdk_type': row.get('rdk_type'),
                            'tenant_id': row.get('tenant_id')
                        }
                        transformed_rows.append(new_row)
                        
                        self.logger.debug(f"KVS Error: Transformed row - version={new_row['all_fields']}, "
                                        f"metrics_average={new_row.get('metrics_average')}, "
                                        f"count={new_row['count']}")
                except Exception as e:
                    self.logger.warning(f"KVS Error: Failed to transform row: {e}", extra={})
                    # Fall back to original row structure
                    transformed_rows.append(row.to_dict())
            
            if transformed_rows:
                # Create new DataFrame from transformed data
                transformed_df = pd.DataFrame(transformed_rows)
                self.logger.info(f"KVS Error: Transformed {len(transformed_rows)} rows with metrics_average")
                
                # Log sample to verify transformation
                if 'metrics_average' in transformed_df.columns:
                    sample = transformed_df[['all_fields', 'metrics_average', 'count']].head(2)
                    self.logger.info(f"KVS Error: Sample transformed data:\n{sample}", extra={})
                
                return transformed_df
        
        # If not nested structure, check if it already has the expected columns
        if 'all_fields' not in raw_data.columns and 'image_name' in raw_data.columns:
            # Map image_name to all_fields for compatibility
            raw_data['all_fields'] = raw_data['image_name']
            
        if 'code' not in raw_data.columns:
            # kvs_error is a single metric, not multiple error codes
            raw_data['code'] = 'kvs_error'
            
        return raw_data
    
    def _log_window_summary(self):
        """Log the 15-day window summary at the end of ATA calculation cycle"""
        if self._window_summary:
            self.logger.info(
                f"KVS Error {self.window_days}DAY_WINDOW_SUMMARY",
                extra={
                    "feature": "kvs_error",
                    "window_days": self.window_days,
                    "unique_days": self._window_summary["unique_days"],
                    "total_records": self._window_summary["total_records"],
                    "date_range": self._window_summary["date_range"],
                    "daily_breakdown": self._window_summary["daily_breakdown"]
                }
            )
    
    def _is_single_metric_feature(self, data: pd.DataFrame) -> bool:
        """
        Detect if this is a single-metric feature like kvs_error.
        
        Single-metric features have:
        - No 'code' column OR
        - A 'code' column with only one unique value (e.g., 'kvs_error')
        - Usually have 'parameter' or similar field indicating the metric name
        
        Returns:
            True if single-metric feature, False if multi-code feature
        """
        if data.empty:
            return True  # Default to single-metric for empty data
            
        # Check if 'code' column exists
        if 'code' not in data.columns:
            self.logger.info("KVS Error: No 'code' column found - treating as single-metric feature", extra={})
            return True
            
        # Check if 'parameter' column exists (typical for kvs_error)
        if 'parameter' in data.columns:
            unique_params = data['parameter'].dropna().unique()
            if len(unique_params) == 1 and unique_params[0] == 'kvs_error':
                self.logger.info("KVS Error: Found single 'kvs_error' parameter - treating as single-metric feature", extra={})
                return True
                
        # Check unique codes
        unique_codes = data['code'].dropna().unique()
        if len(unique_codes) <= 1:
            if len(unique_codes) == 1:
                self.logger.info(f"KVS Error: Found single code '{unique_codes[0]}' - treating as single-metric feature", extra={})
                # Also log what values we have for this code
                if 'metrics_average' in data.columns:
                    code_data = data[data['code'] == unique_codes[0]]
                    if not code_data.empty:
                        self.logger.info(f"  Sample metrics_average values for '{unique_codes[0]}': {code_data['metrics_average'].dropna().unique()[:5]}")
            return True
            
        return False
    
    def _process_single_metric_kvs_error(self, all_data: pd.DataFrame, compare_day_data: pd.DataFrame,
                                          historical_data: pd.DataFrame,
                                          base_version: str, compare_version: str,
                                          base_total_device_count: int, compare_total_device_count: int,
                                          vtc_entry: Dict[str, Any], compare_date: datetime) -> List[Dict[str, Any]]:
        """
        Process kvs_error as a single aggregate metric.
        
        This method directly extracts the metrics_average value from the daily_metrics
        data structure for the single kvs_error parameter.
        
        Returns:
            List with single raw_detail entry for kvs_error
        """
        self.logger.info("Processing kvs_error as single-metric feature", extra={})
        
        # DEBUG: Log what data we're working with
        self.logger.info(f"  compare_day_data shape: {compare_day_data.shape}", extra={})
        self.logger.info(f"  all_data shape: {all_data.shape}", extra={})
        self.logger.info(f"  VTC release_type: {vtc_entry.get('release_type', 'unknown') if vtc_entry else 'no vtc'}")
        
        # Extract metrics for base version
        base_metrics = self._extract_single_metric_data(compare_day_data, base_version, vtc_entry, compare_date, all_data, is_base=True)
        compare_metrics = self._extract_single_metric_data(compare_day_data, compare_version, vtc_entry, compare_date, all_data, is_base=False)
        
        # Calculate historical statistics for base version
        historical_stats = self._calculate_single_metric_historical_stats(historical_data, base_version)
        
        # Extract the values - percentage should come directly from metrics_average
        base_affected_count = base_metrics.get('count', 0)
        base_percentage = base_metrics.get('percentage', None)  # Use None to detect missing values
        compare_affected_count = compare_metrics.get('count', 0)
        compare_percentage = compare_metrics.get('percentage', None)  # Use None to detect missing values
        
        # Log what we extracted
        self.logger.info(f"Extracted base_metrics: count={base_affected_count}, percentage={base_percentage}")
        self.logger.info(f"Extracted compare_metrics: count={compare_affected_count}, percentage={compare_percentage}")
        
        # CRITICAL: Use metrics_average directly - NO CALCULATIONS!
        if base_percentage is not None and base_percentage > 0:
            self.logger.info(f"KVS Error: Using metrics_average for base: {base_percentage:.4f}% (DIRECT from daily_metrics)")
        else:
            # This should NEVER happen for kvs_error - metrics_average should always be available
            self.logger.error(f"CRITICAL ERROR: No metrics_average found for base version {base_version}!", extra={})
            self.logger.error(f"This indicates data pipeline issue - metrics_average not reaching metrics calculator", extra={})
            # DO NOT calculate - return error state
            base_percentage = 0.0
            
        if compare_percentage is not None and compare_percentage > 0:
            self.logger.info(f"KVS Error: Using metrics_average for compare: {compare_percentage:.4f}% (DIRECT from daily_metrics)")
        else:
            # This should NEVER happen for kvs_error
            self.logger.error(f"CRITICAL ERROR: No metrics_average found for compare version {compare_version}!", extra={})
            self.logger.error(f"This indicates data pipeline issue - metrics_average not reaching metrics calculator", extra={})
            # DO NOT calculate - return error state
            compare_percentage = 0.0
        
        # Calculate R.Freq.Diff
        if base_percentage > 0:
            r_freq_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
        else:
            r_freq_diff = 0.0
            
        # Build single raw_detail entry for kvs_error
        raw_detail = {
            "marker": "kvs_error",
            "base_affected_count": base_affected_count,
            "compare_affected_count": compare_affected_count,
            "base_metrics": base_percentage,
            "compare_metrics": compare_percentage,
            "difference": r_freq_diff,
            "moving_average": historical_stats.get('moving_average', 0.0),
            "std_dev": historical_stats.get('standard_deviation', 0.0),
            "base_moving_average": historical_stats.get('moving_average', 0.0),
            "base_standard_deviation": historical_stats.get('standard_deviation', 0.0),
            "base_total_device_count": base_total_device_count,
            "compare_total_devices": compare_total_device_count,
            "base_version": base_version,
            "compare_version": compare_version,
            "calculation_mode": "single_metric"
        }
        
        self.logger.info(f"KVS Error Single-Metric Result: base={base_percentage:.4f}%, compare={compare_percentage:.4f}%, diff={r_freq_diff:.2f}%")
        
        return [raw_detail]
    
    def _extract_single_metric_data(self, data: pd.DataFrame, version: str, 
                                   vtc_entry: Dict[str, Any], compare_date: datetime,
                                   all_data: pd.DataFrame, is_base: bool = False) -> Dict[str, Any]:
        """
        Extract metrics for a single-metric feature like kvs_error.
        
        Looks for metrics_average directly in the data structure.
        
        Returns:
            Dict with 'count' and 'percentage' keys
        """
        if data.empty:
            return {'count': 0, 'percentage': 0.0}
            
        # Check what columns we have
        self.logger.debug(f"Extracting single metric for {version}, columns: {list(data.columns)}")
        
        # Filter for this version
        if 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
        elif 'version' in data.columns:
            version_data = data[data['version'] == version]
        else:
            self.logger.warning(f"No version column found in data for {version}", extra={})
            return {'count': 0, 'percentage': 0.0}
            
        if version_data.empty:
            # For base version with pre-release, try extracting from all_data
            if is_base and vtc_entry and vtc_entry.get('release_type') == 'pre':
                self.logger.info(f"PRE-RELEASE MODE ACTIVATED for {version} - will get direct value, NO averaging")
                return self._extract_single_metric_pre_release(all_data, version, compare_date)
            self.logger.info(f"No data found for {version} and not pre-release mode", extra={})
            return {'count': 0, 'percentage': 0.0}
            
        # Extract count
        if 'count' in version_data.columns:
            count = version_data['count'].sum()
        elif 'device_reported' in version_data.columns:
            count = version_data['device_reported'].sum()
        else:
            count = 0
            
        # Extract percentage (metrics_average) - CRITICAL: Must be direct mapping, no calculations!
        percentage = None  # Changed to None to detect when we don't have the value
        
        # Log what columns we have for this version's data
        self.logger.info(f"Version {version} data shape: {version_data.shape}, columns: {list(version_data.columns)}")
        
        if 'metrics_average' in version_data.columns:
            # Direct extraction of metrics_average
            avg_values = version_data['metrics_average'].dropna()
            if not avg_values.empty:
                # CRITICAL: Take the exact value, no averaging if multiple rows
                if len(avg_values) > 1:
                    self.logger.warning(f"Multiple metrics_average values found for {version}: {avg_values.values}", extra={})
                    # For kvs_error, we should have only one value per version per date
                    percentage = avg_values.iloc[0]  # Take first value
                else:
                    percentage = avg_values.iloc[0]
                self.logger.info(f"EXTRACTED metrics_average for {version}: {percentage:.4f}% (raw value from daily_metrics)")
            else:
                self.logger.error(f"ERROR: metrics_average column exists but no values for {version}", extra={})
        elif 'metrics_percentage' in version_data.columns:
            # Alternative field name
            pct_values = version_data['metrics_percentage'].dropna()
            if not pct_values.empty:
                percentage = pct_values.iloc[0]
                self.logger.info(f"Extracted metrics_percentage for {version}: {percentage:.4f}%", extra={})
        else:
            self.logger.error(f"CRITICAL ERROR: No metrics_average or metrics_percentage column for {version}!", extra={})
            self.logger.error(f"Cannot proceed without metrics_average from daily_metrics", extra={})
        
        # Log what we're returning
        self.logger.info(f"Returning for {version}: count={int(count)}, percentage={percentage}")        
        return {'count': int(count), 'percentage': percentage}
    
    def _extract_single_metric_pre_release(self, all_data: pd.DataFrame, version: str, 
                                          compare_date: datetime) -> Dict[str, Any]:
        """
        Extract metrics for pre-release single-metric feature.
        
        CRITICAL: For kvs_error, we should NOT average metrics_average.
        We should take the most recent value or the value for the compare_date.
        """
        # Filter data to the affected time window
        affected_window_days = getattr(self, 'affected_window_days', 60)
        self.logger.info(f"PRE-RELEASE: Looking for kvs_error data in {affected_window_days} day window for {version}", extra={})
        
        # CRITICAL FIX: For kvs_error, don't average metrics_average
        # Instead, try to find the most recent value
        if 'metrics_date' in all_data.columns:
            # First try to find data for the compare_date
            exact_date_data = all_data[all_data['metrics_date'] == compare_date]
            if 'all_fields' in exact_date_data.columns:
                version_data = exact_date_data[exact_date_data['all_fields'] == version]
            elif 'version' in exact_date_data.columns:
                version_data = exact_date_data[exact_date_data['version'] == version]
            else:
                version_data = pd.DataFrame()
            
            # If no data for exact date, get most recent data within window
            if version_data.empty:
                window_start = compare_date - timedelta(days=affected_window_days)
                filtered_data = all_data[(all_data['metrics_date'] >= window_start) & (all_data['metrics_date'] <= compare_date)]
                
                if 'all_fields' in filtered_data.columns:
                    version_data = filtered_data[filtered_data['all_fields'] == version]
                elif 'version' in filtered_data.columns:
                    version_data = filtered_data[filtered_data['version'] == version]
                else:
                    version_data = pd.DataFrame()
                
                # Sort by date and take most recent
                if not version_data.empty and 'metrics_date' in version_data.columns:
                    version_data = version_data.sort_values('metrics_date', ascending=False).head(1)
                    self.logger.info(f"PRE-RELEASE: Using most recent data from {version_data['metrics_date'].iloc[0]} for {version}", extra={})
        else:
            # No date column, just filter by version
            if 'all_fields' in all_data.columns:
                version_data = all_data[all_data['all_fields'] == version]
            elif 'version' in all_data.columns:
                version_data = all_data[all_data['version'] == version]
            else:
                version_data = pd.DataFrame()
            
        if version_data.empty:
            return {'count': 0, 'percentage': 0.0}
            
        # Extract count
        if 'count' in version_data.columns:
            count = version_data['count'].sum() if len(version_data) > 1 else version_data['count'].iloc[0]
        else:
            count = 0
            
        # CRITICAL: Extract metrics_average directly - NO AVERAGING!
        percentage = 0.0
        if 'metrics_average' in version_data.columns:
            # Take the first (most recent) value directly
            percentage = version_data['metrics_average'].iloc[0]
            self.logger.info(f"PRE-RELEASE: Using DIRECT metrics_average for {version}: {percentage:.4f}% (NO averaging)")
        else:
            self.logger.error(f"PRE-RELEASE: No metrics_average found for {version}", extra={})
            
        return {'count': int(count), 'percentage': percentage}
    
    def _calculate_single_metric_historical_stats(self, data: pd.DataFrame, version: str) -> Dict[str, float]:
        """
        Calculate historical statistics for single-metric feature.
        """
        if data.empty:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}
            
        # Filter for version
        if 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
        elif 'version' in data.columns:
            version_data = data[data['version'] == version]
        else:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}
            
        if version_data.empty:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}
            
        # Calculate daily percentages
        if 'metrics_average' in version_data.columns and 'metrics_date' in version_data.columns:
            # CRITICAL: Take first value per date, don't average multiple values for same date
            daily_avgs = version_data.groupby('metrics_date')['metrics_average'].first()
            if not daily_avgs.empty:
                moving_average = float(daily_avgs.mean())
                standard_deviation = float(daily_avgs.std()) if len(daily_avgs) > 1 else 0.0
                self.logger.info(f"KVS Error Historical Stats for {version}: avg={moving_average:.4f}%, std={standard_deviation:.4f}% (using FIRST value per date)")
                return {'moving_average': moving_average, 'standard_deviation': standard_deviation}
        
        return {'moving_average': 0.0, 'standard_deviation': 0.0}