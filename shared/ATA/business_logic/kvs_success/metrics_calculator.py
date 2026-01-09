"""
Handles all metric calculations for KVS Success analysis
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

class KvsSuccessCalculator:
    """Handles all metric calculations for KVS Success analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize KvsSuccessCalculator with injected dependencies.
        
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

    @profile_operation("metrics_calculation", metadata={"component": "kvs_success_calculator"})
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
        self.logger.info("KVS SUCCESS METRICS CALCULATOR - DATA INSPECTION", extra={})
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
        
        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for kvs_success metrics calculation")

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
            "KVS Success: Penetration filter sets resolved",
            extra={
                "base_filters": base_penetration_filters,
                "compare_filters": compare_penetration_filters,
                "effective_base": penetration_context.get('effective_base_penetration'),
                "effective_compare": penetration_context.get('effective_compare_penetration'),
                "comparison_type": comparison_type,
            },
        )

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

        def build_result(status: str, raw_details: Optional[List[Dict[str, Any]]] = None, message: Optional[str] = None, **extra_fields: Any) -> Dict[str, Any]:
            response: Dict[str, Any] = {
                "status": status,
                "raw_details": raw_details or [],
                "data": raw_details or [],
                "message": message,
                "analysis_settings": {
                    "statistical_window_days": self.statistical_window_days,
                    "affected_window_days": getattr(self, 'affected_window_days', None),
                    "temporal_config": temporal_config,
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": comparison_type,
                "vtc_entry": vtc_entry or {},
                "penetration_filters": penetration_filters,
            }
            if extra_fields:
                response.update({k: v for k, v in extra_fields.items() if v is not None})
            return response
        
        compare_timestamp = self._coerce_to_timestamp(compare_date)
        compare_date = compare_timestamp

        if raw_data.empty:
            self.logger.warning("No data available for KVS success analysis window", extra={})
            return build_result("no_data", message="No data available for kvs success analysis window")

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
            self.logger.warning("KVS Success: No data after applying Gate Wise filters", extra={})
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
                "KVS Success: Missing base or compare slice after Gate Wise filtering (base_rows=%s, compare_rows=%s)",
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
                "KVS Success: Zero device counts after Gate Wise filtering (base=%s, compare=%s)",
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
                "KVS Success: Device totals after Gate Wise filtering base=%s (vtc=%s) compare=%s (vtc=%s)",
                base_total_device_count,
                vtc_base_total,
                compare_total_device_count,
                vtc_compare_total,
            )
        
        # CRITICAL: Check if this is a single-metric feature (like kvs_success)
        # For kvs_success, we might have a single "kvs_success" parameter, not multiple error codes
        is_single_metric = self._is_single_metric_feature(raw_data)
        
        if is_single_metric:
            self.logger.info("KVS Success: Detected single-metric feature mode", extra={})
            # CRITICAL DEBUG: Log the DataFrame structure and actual values
            self.logger.info(f"KVS Success DataFrame columns: {list(raw_data.columns)}")
            if not raw_data.empty:
                # Log first few rows to understand data structure
                self.logger.info(f"KVS Success DataFrame shape: {raw_data.shape}", extra={})
                self.logger.info(f"KVS Success sample data (first row): {raw_data.iloc[0].to_dict()}")
                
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
            self.logger.warning(f"KVS Success: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return build_result(
                "no_data",
                message=f"No valid data days found in {self.window_days}-day window",
                base_total_device_count=base_total_device_count,
                compare_total_device_count=compare_total_device_count,
                base_version=base_version,
                compare_version=compare_version,
                analysis_days_available=0
            )
        
        raw_details = []
        
        if is_single_metric:
            # SINGLE-METRIC MODE: Direct extraction for kvs_success parameter
            combined_day_data = pd.concat([base_day_data, compare_day_data], ignore_index=True)
            raw_details = self._process_single_metric_kvs_success(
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
                base_moving_average_count = base_stats.get("moving_average", 0.0)
                base_standard_deviation = base_stats.get("standard_deviation", 0.0)
                
                # Calculate percentages - prefer metrics_average if available
                base_moving_average_percentage = (base_moving_average_count / base_total_device_count) * 100
                
                # Use metrics_average if available, otherwise calculate from counts
                if compare_percentage_from_avg is not None:
                    compare_percentage = compare_percentage_from_avg
                    self.logger.debug(f"KVS Success: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
                else:
                    compare_percentage = (compare_affected_count / compare_total_device_count) * 100
                    
                if base_percentage_from_avg is not None:
                    base_current_percentage = base_percentage_from_avg
                    self.logger.debug(f"KVS Success: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
                else:
                    base_current_percentage = (base_affected_count / base_total_device_count) * 100
                
                # Convert standard deviation to percentage terms
                base_standard_deviation_percentage = (base_standard_deviation / base_total_device_count) * 100
                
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
                    "moving_average": base_moving_average_count,  # Raw count for compatibility
                    "std_dev": base_standard_deviation,  # Raw std dev for compatibility
                    "base_moving_average": base_moving_average_percentage,  # Percentage for decision
                    "base_standard_deviation": base_standard_deviation_percentage,  # Percentage for decision
                    "base_total_device_count": base_total_device_count,  # Added for decision engine
                    "compare_total_devices": compare_total_device_count,
                    "calculation_mode": "legacy",
                    "vtc_entry": vtc_entry  # Include VTC entry for decision mode selection
                })
        
        # Raw details processing completed
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()
        
        return build_result(
            "success",
            raw_details=raw_details,
            message=f"Calculated {len(raw_details)} kvs_success metrics",
            base_total_device_count=base_total_device_count,
            compare_total_device_count=compare_total_device_count,
            base_version=base_version,
            compare_version=compare_version,
            analysis_days_available=total_data_days,
            legacy_calculation_mode='legacy'
        )

    def _filter_compare_day_data(self, scoped_data: pd.DataFrame, target_date: Optional[pd.Timestamp]) -> pd.DataFrame:
        if scoped_data.empty or 'metrics_date' not in scoped_data.columns or target_date is None:
            self.logger.warning(
                "KVS Success: Unable to filter compare-day data (empty frame or missing target date)"
            )
            return pd.DataFrame()

        filtered_data = scoped_data[scoped_data["metrics_date"] == target_date]

        if filtered_data.empty:
            self.logger.warning(
                "KVS Success: No compare day data found for date: %s after Gate Wise filtering",
                target_date,
            )

        return filtered_data

    def _filter_historical_data(self, scoped_data: pd.DataFrame, anchor_date: Optional[pd.Timestamp]) -> pd.DataFrame:
        if scoped_data.empty or 'metrics_date' not in scoped_data.columns or anchor_date is None:
            self.logger.warning(
                "KVS Success: Unable to filter historical data (empty frame or missing anchor date)"
            )
            return pd.DataFrame()

        start_date = anchor_date - timedelta(days=self.window_days)
        filtered_data = scoped_data[(scoped_data["metrics_date"] < anchor_date) & (scoped_data["metrics_date"] >= start_date)]
        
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
            
            self.logger.info(f"KVS Success {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(
                "KVS Success: No historical data found for date range: %s to %s",
                start_date,
                anchor_date,
            )
            self._window_summary = None
        
        return filtered_data

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, Any]:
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
            Dict mapping error_code -> {'count': affected_count, 'percentage': metrics_average}
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"KVS Success: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"KVS Success: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"KVS Success: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"KVS Success: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"KVS Success: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"KVS Success: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"KVS Success: Available versions (first 5): {list(unique_versions)[:5]}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("KVS Success: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("KVS Success: metrics_average not available, will return counts only", extra={})
        
        # LEGACY PATTERN: Extract affected counts and percentages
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
                self.logger.debug(f"KVS Success: Code '{code}' using DIRECT metrics_average (NO averaging): {percentage}")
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
                self.logger.warning(f"KVS Success: No historical data found for version {version} in legacy rolling statistics", extra={})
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
            if 'total_count' in code_data.columns:
                # If total_count is present, use it
                daily = code_data.groupby('metrics_date').agg({
                    'count': 'sum',
                    'total_count': 'sum'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily['count'] / daily['total_count']) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily['total_count'] > 0]
                daily_percentages = daily['daily_percentage'].values
            else:
                # Fallback: just use count as daily value (legacy behavior)
                daily = code_data.groupby('metrics_date').agg({'count': 'sum'})
                daily_percentages = daily['count'].values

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
        Calculate base affected counts with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        if release_type == 'pre':
            self.logger.info(f"PRE-RELEASE detected: Calculating KVS Success base affected counts", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in all_data.columns
            if has_metrics_average:
                self.logger.info("KVS Success PRE-RELEASE: Using metrics_average for direct value extraction", extra={})
            
            base_data = all_data[all_data['all_fields'] == base_version]
            
            if base_data.empty:
                return {}
            
            affected_metrics = {}
            for code in base_data['code'].unique():
                code_data = base_data[base_data['code'] == code]
                
                # Average the counts (for backward compatibility)
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()
                else:
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                
                # CRITICAL FIX: Don't average metrics_average - use most recent value
                percentage = None
                if has_metrics_average and not code_data.empty:
                    # Sort by date and take the most recent metrics_average value
                    if 'metrics_date' in code_data.columns:
                        most_recent = code_data.sort_values('metrics_date', ascending=False).iloc[0]
                        percentage = most_recent['metrics_average']  # Direct 1:1 mapping, NO averaging
                        self.logger.info(f"PRE-RELEASE KVS Success: Code '{code}' - Average count = {avg_count:.2f}, Direct metrics_average = {percentage} (NO averaging)")
                    else:
                        # No date column, just take first value
                        percentage = code_data['metrics_average'].iloc[0]
                        self.logger.info(f"PRE-RELEASE KVS Success: Code '{code}' - Using direct metrics_average = {percentage}", extra={})
                
                affected_metrics[code] = {
                    'count': int(round(avg_count)),
                    'percentage': percentage
                }
            
            return affected_metrics
        else:
            return self._calculate_affected_counts(base_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"KVS Success: Error in percentage calculation: {e}", extra={})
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
            self.logger.info(f"KVS Success {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})
    
    def _is_single_metric_feature(self, data: pd.DataFrame) -> bool:
        """
        Detect if this is a single-metric feature like kvs_success.
        
        Single-metric features have:
        - No 'code' column OR
        - A 'code' column with only one unique value (e.g., 'kvs_success')
        - Usually have 'parameter' or similar field indicating the metric name
        
        Returns:
            True if single-metric feature, False if multi-code feature
        """
        if data.empty:
            return True  # Default to single-metric for empty data
            
        # Check if 'code' column exists
        if 'code' not in data.columns:
            self.logger.info("KVS Success: No 'code' column found - treating as single-metric feature", extra={})
            return True
            
        # Check if 'parameter' column exists (typical for kvs_success)
        if 'parameter' in data.columns:
            unique_params = data['parameter'].dropna().unique()
            if len(unique_params) == 1 and unique_params[0] == 'kvs_success':
                self.logger.info("KVS Success: Found single 'kvs_success' parameter - treating as single-metric feature", extra={})
                return True
                
        # Check unique codes
        unique_codes = data['code'].dropna().unique()
        if len(unique_codes) <= 1:
            if len(unique_codes) == 1:
                self.logger.info(f"KVS Success: Found single code '{unique_codes[0]}' - treating as single-metric feature", extra={})
                # Also log what values we have for this code
                if 'metrics_average' in data.columns:
                    code_data = data[data['code'] == unique_codes[0]]
                    if not code_data.empty:
                        self.logger.info(f"  Sample metrics_average values for '{unique_codes[0]}': {code_data['metrics_average'].dropna().unique()[:5]}")
            return True
            
        return False
    
    def _process_single_metric_kvs_success(self, all_data: pd.DataFrame, compare_day_data: pd.DataFrame,
                                          historical_data: pd.DataFrame,
                                          base_version: str, compare_version: str,
                                          base_total_device_count: int, compare_total_device_count: int,
                                          vtc_entry: Dict[str, Any], compare_date: datetime) -> List[Dict[str, Any]]:
        """
        Process kvs_success as a single aggregate metric.
        
        This method directly extracts the metrics_average value from the daily_metrics
        data structure for the single kvs_success parameter.
        
        Returns:
            List with single raw_detail entry for kvs_success
        """
        self.logger.info("Processing kvs_success as single-metric feature", extra={})
        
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
        
        # Handle None values and convert to float
        if base_percentage is None:
            self.logger.warning(f"No percentage value extracted for base version {base_version} - using 0.0", extra={})
            base_percentage = 0.0
        elif base_percentage > 0:
            self.logger.info(f"KVS Success: Using percentage for base: {base_percentage:.4f}% (from daily_metrics)")

        if compare_percentage is None:
            self.logger.warning(f"No percentage value extracted for compare version {compare_version} - using 0.0", extra={})
            compare_percentage = 0.0
        elif compare_percentage > 0:
            self.logger.info(f"KVS Success: Using percentage for compare: {compare_percentage:.4f}% (from daily_metrics)")
        
        # Calculate R.Freq.Diff
        if base_percentage > 0:
            r_freq_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
        else:
            r_freq_diff = 0.0
            
        # Build single raw_detail entry for kvs_success
        raw_detail = {
            "marker": "kvs_success",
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
        
        self.logger.info(f"KVS Success Single-Metric Result: base={base_percentage:.4f}%, compare={compare_percentage:.4f}%, diff={r_freq_diff:.2f}%")
        
        return [raw_detail]
    
    def _extract_single_metric_data(self, data: pd.DataFrame, version: str,
                                   vtc_entry: Dict[str, Any], compare_date: datetime,
                                   all_data: pd.DataFrame, is_base: bool = False) -> Dict[str, Any]:
        """
        Extract metrics for a single-metric feature like kvs_success.

        Looks for metrics_average directly in the data structure.

        Returns:
            Dict with 'count' and 'percentage' keys
        """
        if data.empty:
            return {'count': 0, 'percentage': 0.0}

        # Check what columns we have
        self.logger.debug(f"Extracting single metric for {version}, columns: {list(data.columns)}")

        # ADAPTIVE COLUMN MAPPING for version column
        version_col = 'all_fields' if 'all_fields' in data.columns else 'version' if 'version' in data.columns else None

        if version_col:
            version_data = data[data[version_col] == version]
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

        # ADAPTIVE COLUMN MAPPING for count column
        count_col = 'count' if 'count' in version_data.columns else 'device_reported' if 'device_reported' in version_data.columns else None

        if count_col:
            count = version_data[count_col].sum()
        else:
            count = 0
            self.logger.warning(f"No count column found for {version}", extra={})

        # Extract percentage (metrics_average) - CRITICAL: Must be direct mapping, no calculations!
        percentage = None  # Changed to None to detect when we don't have the value

        # Log what columns we have for this version's data
        self.logger.info(f"Version {version} data shape: {version_data.shape}, columns: {list(version_data.columns)}")

        # ADAPTIVE COLUMN MAPPING for percentage/average columns
        # Check multiple possible column names for the metric percentage
        metric_cols_to_check = [
            'metrics_average',       # Expected column
            'metrics_percentage',     # Alternative name
            'metric_average',        # Without 's'
            'metric_percentage',     # Without 's'
            'percentage',           # Simple name
            'average',             # Simple name
            'affected_percentage',  # Another possible name
            'success_rate',        # For kvs_success specifically
            'kvs_success_rate'     # Very specific name
        ]

        percentage_col = None
        for col in metric_cols_to_check:
            if col in version_data.columns:
                percentage_col = col
                self.logger.info(f"Found percentage column: '{col}'", extra={})
                break

        if percentage_col:
            # Direct extraction of the percentage value
            avg_values = version_data[percentage_col].dropna()
            if not avg_values.empty:
                # CRITICAL: Take the exact value, no averaging if multiple rows
                if len(avg_values) > 1:
                    self.logger.warning(f"Multiple {percentage_col} values found for {version}: {avg_values.values}", extra={})
                    # For kvs_success, we should have only one value per version per date
                    percentage = avg_values.iloc[0]  # Take first value
                else:
                    percentage = avg_values.iloc[0]
                self.logger.info(f"EXTRACTED {percentage_col} for {version}: {percentage:.4f}% (raw value from daily_metrics)")

                # Validation: kvs_success should typically be in the 90-100% range
                if percentage < 80:
                    self.logger.warning(f"WARNING: Unexpected low {percentage_col} for {version}: {percentage:.4f}% (expected ~90-100%)")
            else:
                self.logger.error(f"ERROR: {percentage_col} column exists but no values for {version}", extra={})
        else:
            # If no percentage column found, try to calculate from device counts if available
            self.logger.warning(f"No percentage column found for {version}. Available columns: {list(version_data.columns)}")

            # Try to calculate percentage if we have total device count
            if count > 0 and vtc_entry:
                total_devices = vtc_entry.get('base_total_device_count' if is_base else 'compare_total_device_count', 0)
                if total_devices > 0:
                    # For KVS Success, the count represents successful operations
                    # So percentage = (count / total_devices) * 100
                    percentage = (count / total_devices) * 100
                    self.logger.info(f"CALCULATED percentage for {version}: {percentage:.4f}% (from count={count}, total={total_devices})")
                else:
                    self.logger.error(f"Cannot calculate percentage - no total device count in VTC", extra={})
            else:
                self.logger.error(f"Cannot calculate percentage - no count or VTC data", extra={})
        
        # Log what we're returning
        self.logger.info(f"Returning for {version}: count={int(count)}, percentage={percentage}")        
        return {'count': int(count), 'percentage': percentage}
    
    def _extract_single_metric_pre_release(self, all_data: pd.DataFrame, version: str,
                                          compare_date: datetime) -> Dict[str, Any]:
        """
        Extract metrics for pre-release single-metric feature.

        CRITICAL: For kvs_success, we should NOT average metrics_average.
        We should take the most recent value or the value for the compare_date.
        """
        # Filter data to the affected time window
        affected_window_days = getattr(self, 'affected_window_days', 60)
        self.logger.info(f"PRE-RELEASE: Looking for kvs_success data in {affected_window_days} day window for {version}", extra={})

        # ADAPTIVE COLUMN MAPPING for version column
        version_col = 'all_fields' if 'all_fields' in all_data.columns else 'version' if 'version' in all_data.columns else None

        # CRITICAL FIX: For kvs_success, don't average metrics_average
        # Instead, try to find the most recent value
        if 'metrics_date' in all_data.columns:
            # First try to find data for the compare_date
            exact_date_data = all_data[all_data['metrics_date'] == compare_date]
            if version_col:
                version_data = exact_date_data[exact_date_data[version_col] == version]
            else:
                version_data = pd.DataFrame()

            # If no data for exact date, get most recent data within window
            if version_data.empty:
                window_start = compare_date - timedelta(days=affected_window_days)
                filtered_data = all_data[(all_data['metrics_date'] >= window_start) & (all_data['metrics_date'] <= compare_date)]

                if version_col:
                    version_data = filtered_data[filtered_data[version_col] == version]
                else:
                    version_data = pd.DataFrame()

                # Sort by date and take most recent
                if not version_data.empty and 'metrics_date' in version_data.columns:
                    version_data = version_data.sort_values('metrics_date', ascending=False).head(1)
                    self.logger.info(f"PRE-RELEASE: Using most recent data from {version_data['metrics_date'].iloc[0]} for {version}", extra={})
        else:
            # No date column, just filter by version
            if version_col:
                version_data = all_data[all_data[version_col] == version]
            else:
                version_data = pd.DataFrame()

        if version_data.empty:
            return {'count': 0, 'percentage': 0.0}

        # ADAPTIVE COLUMN MAPPING for count column
        count_col = 'count' if 'count' in version_data.columns else 'device_reported' if 'device_reported' in version_data.columns else None

        if count_col:
            count = version_data[count_col].sum() if len(version_data) > 1 else version_data[count_col].iloc[0]
        else:
            count = 0

        # ADAPTIVE COLUMN MAPPING for percentage/average columns
        metric_cols_to_check = [
            'metrics_average',
            'metrics_percentage',
            'metric_average',
            'metric_percentage',
            'percentage',
            'average',
            'affected_percentage',
            'success_rate',
            'kvs_success_rate'
        ]

        percentage_col = None
        for col in metric_cols_to_check:
            if col in version_data.columns:
                percentage_col = col
                break

        percentage = 0.0
        if percentage_col:
            # Take the first (most recent) value directly
            percentage = version_data[percentage_col].iloc[0]
            self.logger.info(f"PRE-RELEASE: Using DIRECT {percentage_col} for {version}: {percentage:.4f}% (NO averaging)")
        else:
            self.logger.error(f"PRE-RELEASE: No percentage column found for {version}. Columns: {list(version_data.columns)}")
            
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
                self.logger.info(f"KVS Success Historical Stats for {version}: avg={moving_average:.4f}%, std={standard_deviation:.4f}% (using FIRST value per date)")
                return {'moving_average': moving_average, 'standard_deviation': standard_deviation}
        
        return {'moving_average': 0.0, 'standard_deviation': 0.0}