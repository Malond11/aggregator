"""
Handles all metric calculations for Data Receiver CPU and Mem analysis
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

from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets

class DataReceiverCpuAndMemCalculator:
    """Handles all metric calculations for Data Receiver CPU and Mem analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize DataReceiverCpuAndMemCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @profile_operation("metrics_calculation", metadata={"component": "data_receiver_cpu_and_mem_calculator"})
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
        
        source_data = raw_data if raw_data is not None else buffered_data
        raw_data = self._ensure_dataframe(source_data)

        pipeline_parameters = pipeline_parameters or {}
        
        # Extract time_window from pipeline parameters if provided
        if 'time_window' in pipeline_parameters:
            self.window_days = pipeline_parameters.get('time_window', 15)
            self.logger.info(f"Using configurable time_window from pipeline: {self.window_days} days", extra={})
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)

        if raw_data.empty:
            self.logger.warning("No data available for data receiver cpu and mem analysis window", extra={})
            return {
                "status": "no_data",
                "message": "No raw data provided",
                "calculation_mode": "legacy",
            }

        if 'metrics_date' not in raw_data.columns:
            self.logger.warning("No 'metrics_date' column found in data", extra={})
            return {
                "status": "no_data",
                "message": "metrics_date column missing",
                "calculation_mode": "legacy",
            }

        raw_data = raw_data.copy()
        raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        raw_data = raw_data[raw_data["metrics_date"].notna()]
        
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"Data Receiver CPU and Mem Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"Data Receiver CPU and Mem legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("Data Receiver CPU and Mem: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Data Receiver CPU and Mem: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # Resolve penetration filters and prepare filtered slices
        penetration_context = self._resolve_penetration_filters(vtc_entry, pipeline_parameters)
        base_filters = penetration_context.get("base_filters", [])
        compare_filters = penetration_context.get("compare_filters", [])
        effective_base = penetration_context.get("effective_base")
        effective_compare = penetration_context.get("effective_compare")

        if isinstance(compare_date, pd.Timestamp):
            compare_date_dt = compare_date
        else:
            compare_date_dt = pd.to_datetime(compare_date) if compare_date is not None else None

        base_date_dt = pd.to_datetime(base_version_date) if base_version_date is not None else compare_date_dt
        compare_date_dt = pd.to_datetime(compare_version_date) if compare_version_date is not None else compare_date_dt

        partner_normalized = partner.lower().strip() if partner else None

        base_slice, base_slice_diag = self._prepare_filtered_slice(
            raw_data,
            dataset_name="base_current",
            target_date=base_date_dt,
            partner_normalized=partner_normalized,
            filters=base_filters,
            penetration_value=effective_base,
            partner_raw=partner,
        )

        compare_slice, compare_slice_diag = self._prepare_filtered_slice(
            raw_data,
            dataset_name="compare_current",
            target_date=compare_date_dt,
            partner_normalized=partner_normalized,
            filters=compare_filters,
            penetration_value=effective_compare,
            partner_raw=partner,
        )

        historical_slice, historical_diag = self._prepare_historical_slice(
            raw_data,
            end_date=compare_date_dt,
            partner_normalized=partner_normalized,
            filters=base_filters,
            penetration_value=effective_base,
            partner_raw=partner,
        )

        slice_diagnostics = [base_slice_diag, compare_slice_diag, historical_diag]

        if base_slice.empty or compare_slice.empty:
            self.logger.warning(
                "Data Receiver CPU and Mem: Penetration-filtered slices empty",
                extra={
                    "base_empty": base_slice.empty,
                    "compare_empty": compare_slice.empty,
                    "penetration_context": penetration_context,
                },
            )
            return {
                "status": "no_data",
                "message": "No data available after Gate Wise penetration filtering",
                "penetration_filters": penetration_context,
                "slice_diagnostics": slice_diagnostics,
                "calculation_mode": "legacy",
            }
        
        # Calculate total data days available
        total_data_days = 0
        if not historical_slice.empty and 'metrics_date' in historical_slice.columns:
            total_data_days = len(historical_slice['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"Data Receiver CPU and Mem: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return {
                "status": "no_data",
                "message": "No historical data after penetration filtering",
                "penetration_filters": penetration_context,
                "slice_diagnostics": slice_diagnostics,
                "calculation_mode": "legacy",
            }
        
        
        # Legacy calculations: focus on base version historical analysis
        base_metrics_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data,
            base_slice,
            base_version,
            vtc_entry,
            base_date_dt,
            base_filters,
            vtc_entry.get('base_penetration') if vtc_entry else None,
        )

        compare_metrics_current = self._calculate_affected_counts_and_percentages(
            compare_slice,
            compare_version,
        )

        if not base_metrics_current:
            self.logger.warning("Data Receiver CPU and Mem: No base metrics after enforcing metrics_average contract", extra={})
            return {
                "status": "no_data",
                "message": "Missing metrics_average for base markers",
                "penetration_filters": penetration_context,
                "slice_diagnostics": slice_diagnostics,
                "calculation_mode": "legacy",
            }

        if not compare_metrics_current:
            self.logger.warning("Data Receiver CPU and Mem: No compare metrics after enforcing metrics_average contract", extra={})
            return {
                "status": "no_data",
                "message": "Missing metrics_average for compare markers",
                "penetration_filters": penetration_context,
                "slice_diagnostics": slice_diagnostics,
                "calculation_mode": "legacy",
            }

        base_affected_counts_current = {code: data['count'] for code, data in base_metrics_current.items()}
        compare_affected_counts_current = {code: data['count'] for code, data in compare_metrics_current.items()}

        base_historical_stats = self._calculate_legacy_rolling_statistics(
            historical_slice,
            base_version,
            base_total_device_count,
        )

        all_error_codes = set(base_metrics_current.keys()).union(
            set(compare_metrics_current.keys())
        ).union(set(base_historical_stats.keys()))

        raw_details: List[Dict[str, Any]] = []

        for error_code in all_error_codes:
            base_entry = base_metrics_current.get(error_code)
            compare_entry = compare_metrics_current.get(error_code)

            if not base_entry or base_entry.get('percentage') is None:
                self.logger.warning(
                    "Data Receiver CPU and Mem: Skipping marker '%s' due to missing base metrics_average",
                    error_code,
                )
                continue

            if not compare_entry or compare_entry.get('percentage') is None:
                self.logger.warning(
                    "Data Receiver CPU and Mem: Skipping marker '%s' due to missing compare metrics_average",
                    error_code,
                )
                continue

            base_affected_count = base_entry['count']
            compare_affected_count = compare_entry['count']
            base_current_percentage = float(base_entry['percentage'])
            compare_percentage = float(compare_entry['percentage'])

            base_stats = base_historical_stats.get(error_code, {})
            base_moving_average_percentage = base_stats.get("moving_average", 0.0)
            base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)

            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0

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
                "calculation_mode": "legacy",
                "vtc_entry": vtc_entry,
            })
        
        if not raw_details:
            self.logger.warning("Data Receiver CPU and Mem: No raw details produced after metrics_average enforcement", extra={})
            return {
                "status": "no_data",
                "message": "No metrics remained after filtering",
                "penetration_filters": penetration_context,
                "slice_diagnostics": slice_diagnostics,
                "calculation_mode": "legacy",
            }

        # Raw details processing completed
        
        # Log 15-day window summary at end of calculation
        self._log_window_summary()
        
        return {
            'status': 'success',
            'raw_details': raw_details,
            'base_total_device_count': base_total_device_count,
            'compare_total_device_count': compare_total_device_count,
            'base_version': base_version,
            'compare_version': compare_version,
            'analysis_days_available': total_data_days,
            'calculation_mode': 'legacy',
            'vtc_entry': vtc_entry,  # Include VTC entry for decision mode selection
            'penetration_filters': penetration_context,
            'slice_diagnostics': slice_diagnostics,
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
            ("base_raw", base_raw_data),
            ("base_statistical", base_statistical_data),
            ("compare_raw", compare_raw_data),
        ):
            df = self._ensure_dataframe(frame)
            if df.empty:
                continue
            prepared = df.copy()
            prepared['_data_source'] = label
            frames.append(prepared)

        combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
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

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        if not vtc_entry:
            return {
                "base_filters": [],
                "compare_filters": [],
                "effective_base": None,
                "effective_compare": None,
                "comparison_type": None,
            }

        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get("comparison_strategy_metadata")

        context = build_penetration_filter_sets(vtc_entry, strategy_metadata)
        base_filters = context.get("base_filters", []) or []
        compare_filters = context.get("compare_filters", base_filters) or base_filters

        context.update({
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base": context.get("effective_base_penetration"),
            "effective_compare": context.get("effective_compare_penetration"),
            "comparison_type": vtc_entry.get("comparison_type"),
        })

        self.logger.info(
            "Data Receiver CPU&Mem: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": context["effective_base"],
                "effective_compare": context["effective_compare"],
                "comparison_type": context["comparison_type"],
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
        partner_raw: Optional[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics = {
            "dataset": dataset_name,
            "target_date": target_date.strftime('%Y-%m-%d') if isinstance(target_date, pd.Timestamp) else None,
            "rows_before": int(len(data)) if data is not None else 0,
            "penetration_value": penetration_value,
            "penetration_filters": filters,
            "partner": partner_raw,
        }

        if data is None or data.empty or 'metrics_date' not in data.columns:
            diagnostics.update({"status": "empty_input", "rows_after": 0})
            return pd.DataFrame(), diagnostics

        df = data.copy()
        df.loc[:, 'metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')
        df = df[df['metrics_date'].notna()]
        diagnostics["rows_after_date_coerce"] = int(len(df))

        if target_date is not None:
            target_date_normalized = target_date.normalize()
            df = df[df['metrics_date'].dt.normalize() == target_date_normalized]
            diagnostics["rows_after_date_filter"] = int(len(df))
            if df.empty:
                diagnostics["status"] = "empty_after_date"
                return df, diagnostics

        if partner_normalized:
            df = df[df['partner'].astype(str).str.lower() == partner_normalized]
            diagnostics["rows_after_partner_filter"] = int(len(df))
            if df.empty:
                diagnostics["status"] = "empty_after_partner"
                return df, diagnostics

        if filters and 'xconf_group' in df.columns:
            df = df[df['xconf_group'].isin(filters)]
            diagnostics["rows_after_penetration_filter"] = int(len(df))
            diagnostics["available_groups"] = df['xconf_group'].unique().tolist()
            if df.empty:
                diagnostics["status"] = "empty_after_penetration"
                return df, diagnostics
        elif filters:
            diagnostics["status"] = "missing_xconf_group"
            diagnostics["rows_after"] = int(len(df))
            return df, diagnostics

        diagnostics["rows_after"] = int(len(df))
        diagnostics["status"] = "ok"
        return df, diagnostics

    def _prepare_historical_slice(
        self,
        data: pd.DataFrame,
        end_date: Optional[pd.Timestamp],
        partner_normalized: Optional[str],
        filters: List[str],
        penetration_value: Optional[str],
        partner_raw: Optional[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        diagnostics = {
            "dataset": "historical",
            "window_days": self.window_days,
            "end_date": end_date.strftime('%Y-%m-%d') if isinstance(end_date, pd.Timestamp) else None,
            "penetration_filters": filters,
            "penetration_value": penetration_value,
            "partner": partner_raw,
        }

        if data is None or data.empty or 'metrics_date' not in data.columns or end_date is None:
            diagnostics["status"] = "empty_input"
            diagnostics["rows_after"] = 0
            self._window_summary = None
            return pd.DataFrame(), diagnostics

        df = data.copy()
        df.loc[:, 'metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')
        df = df[df['metrics_date'].notna()]

        start_date = end_date - timedelta(days=self.window_days)
        df = df[(df['metrics_date'] < end_date) & (df['metrics_date'] >= start_date)]
        diagnostics["rows_after_window"] = int(len(df))

        if partner_normalized:
            df = df[df['partner'].astype(str).str.lower() == partner_normalized]
            diagnostics["rows_after_partner_filter"] = int(len(df))

        if filters and 'xconf_group' in df.columns:
            df = df[df['xconf_group'].isin(filters)]
            diagnostics["rows_after_penetration_filter"] = int(len(df))
            diagnostics["available_groups"] = df['xconf_group'].unique().tolist()
        elif filters:
            diagnostics["status"] = "missing_xconf_group"
            diagnostics["rows_after"] = int(len(df))
            self._window_summary = None
            return df, diagnostics

        diagnostics["rows_after"] = int(len(df))

        if not df.empty:
            total_unique_days = df['metrics_date'].nunique()
            total_records = len(df)
            date_range = f"{df['metrics_date'].min()} to {df['metrics_date'].max()}"

            daily_stats = df.groupby('metrics_date').agg({
                'code': 'nunique',
                'metrics_date': 'count'
            }).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})

            daily_breakdown = {}
            for date, stats in daily_stats.iterrows():
                date_str = date.strftime('%Y-%m-%d')
                daily_breakdown[date_str] = {
                    "records": int(stats['total_records']),
                    "error_codes": int(stats['error_codes'])
                }

            self._window_summary = {
                "unique_days": total_unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown
            }

            self.logger.info(
                "Data Receiver CPU and Mem %sDAY_WINDOW_VALIDATED: unique_days=%s, total_records=%s, date_range=%s",
                self.window_days,
                total_unique_days,
                total_records,
                date_range,
            )
            diagnostics["status"] = "ok"
        else:
            self.logger.warning(
                "Data Receiver CPU and Mem: No historical data found for window ending %s",
                end_date,
            )
            self._window_summary = None
            diagnostics["status"] = "empty_after_filters"

        return df, diagnostics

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
            affected_count = version_data['count'].sum()
        
        Args:
            data: DataFrame with columns ['all_fields', 'code', 'count'] (legacy format)
            version: Exact version string to match (must match daily_metrics imageName exactly)
            
        Returns:
            Dict mapping error_code -> affected_count (exactly like legacy)
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"Data Receiver CPU and Mem: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"Data Receiver CPU and Mem: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"Data Receiver CPU and Mem: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"Data Receiver CPU and Mem: Available versions (first 5): {list(unique_versions)[:5]}")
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
                affected_count = code_data['count'].sum()  # Legacy: version_data['count'].sum()
            affected_counts[code] = int(affected_count)
        
        # Log final results (essential for debugging)
        return affected_counts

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
            self.logger.warning(f"Data Receiver CPU and Mem: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        if 'metrics_average' not in data.columns:
            self.logger.error(f"Data Receiver CPU and Mem: metrics_average column missing for version '{version}'", extra={})
            return {}
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        version_data = data[data['all_fields'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"Data Receiver CPU and Mem: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            return {}
        
        # LEGACY PATTERN: Extract affected counts and percentages exactly like backup/ata_logic.py
        affected_metrics = {}
        unique_codes = version_data['code'].unique()
        
        for code in unique_codes:
            # Replicate exact legacy logic: data[(data['all_fields'] == version) & (data['code'] == code)]
            code_data = version_data[version_data['code'] == code]
            metrics_values = pd.to_numeric(code_data['metrics_average'], errors='coerce').dropna()
            if metrics_values.empty:
                self.logger.warning(
                    "Data Receiver CPU and Mem: Skipping marker '%s' for version '%s' due to missing metrics_average",
                    code,
                    version,
                )
                continue

            affected_count = code_data['count'].sum()
            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': float(metrics_values.mean()),
            }
        
        return affected_metrics

    def _calculate_rolling_statistics(self, data: pd.DataFrame) -> Dict[str, Dict[str, float]]:
        """Legacy rolling statistics calculation (delegates to _calculate_legacy_rolling_statistics)"""
        # For backward compatibility, delegate to legacy implementation
        return self._calculate_legacy_rolling_statistics(data, None)

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame, version: str, total_device_count: int = None) -> Dict[str, Dict[str, float]]:
        """
        Calculate 15-day rolling statistics to match SQL logic:
        - For each error code, for each day, calculate daily affected percentage for the version.
        - Then, compute mean and stddev of these daily percentages (one per day, not per event).
        Args:
            data: Historical data DataFrame (last 15 days before compare_date)
            version: Version to calculate statistics for (None for all versions)
            total_device_count: Total device count for percentage calculation (required for accuracy)
        Returns:
            Dict mapping error_code -> {moving_average, standard_deviation, data_points}
        """
        if data.empty or 'code' not in data.columns or 'count' not in data.columns or 'metrics_date' not in data.columns:
            return {}

        if 'metrics_average' not in data.columns:
            self.logger.error("Data Receiver CPU and Mem: metrics_average column missing for historical statistics", extra={})
            return {}

        # Filter for specific version if provided
        if version and 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                self.logger.warning(f"Data Receiver CPU and Mem: No historical data found for version {version} in legacy rolling statistics", extra={})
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

            grouped = code_data.groupby('metrics_date')['metrics_average'].mean().dropna()

            if grouped.empty:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                }
                continue

            legacy_stats[error_code] = {
                "moving_average": float(np.mean(grouped.values)),
                "standard_deviation": float(np.std(grouped.values)),
                "data_points": len(grouped),
            }
        return legacy_stats

    def _calculate_base_affected_with_pre_release_logic(
        self,
        all_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        base_version_date: Optional[pd.Timestamp],
        penetration_filters: Optional[List[str]] = None,
        fallback_penetration: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Calculate base affected counts with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        filters = penetration_filters or []
        if not filters and fallback_penetration:
            filters = [fallback_penetration]

        if release_type == 'pre':
            if 'metrics_average' not in all_data.columns:
                self.logger.error("Data Receiver CPU and Mem PRE: metrics_average column missing", extra={})
                return {}

            affected_window_days = getattr(self, 'affected_window_days', 60)
            window_denominator = max(int(affected_window_days or 60), 1)
            anchor_ts = base_version_date or (all_data['metrics_date'].max() if 'metrics_date' in all_data.columns else None)
            if anchor_ts is None:
                self.logger.warning("Data Receiver CPU and Mem PRE: Missing base_version_date; using entire dataset", extra={})
            if 'metrics_date' in all_data.columns:
                window_start = (anchor_ts - timedelta(days=window_denominator)) if anchor_ts is not None else None
                filtered = all_data.copy()
                if window_start is not None:
                    filtered = filtered[
                        (filtered['metrics_date'] <= anchor_ts)
                        & (filtered['metrics_date'] >= window_start)
                    ]
            else:
                filtered = all_data.copy()

            base_data = filtered[filtered['all_fields'] == base_version]
            if filters and 'xconf_group' in base_data.columns:
                base_data = base_data[base_data['xconf_group'].isin(filters)]

            if base_data.empty:
                self.logger.warning(
                    "Data Receiver CPU and Mem PRE: No data found for base version '%s'", base_version
                )
                return {}

            affected_metrics: Dict[str, Dict[str, Any]] = {}
            debug_entries: List[Dict[str, Any]] = []

            for code in base_data['code'].unique():
                code_data = base_data[base_data['code'] == code]
                if 'metrics_date' not in code_data.columns:
                    self.logger.warning(
                        "Data Receiver CPU and Mem PRE: Skipping marker '%s' due to missing metrics_date",
                        code,
                    )
                    continue

                grouped = code_data.groupby('metrics_date').agg(
                    count=('count', 'sum'),
                    metrics_average=('metrics_average', 'mean'),
                )
                grouped = grouped.dropna(subset=['metrics_average'])
                if grouped.empty:
                    self.logger.warning(
                        "Data Receiver CPU and Mem PRE: Skipping marker '%s' due to missing metrics_average",
                        code,
                    )
                    continue

                avg_count = grouped['count'].mean()
                avg_percentage = float(grouped['metrics_average'].mean())

                affected_metrics[code] = {
                    'count': int(round(avg_count)),
                    'percentage': avg_percentage,
                }

                debug_entries.append(
                    {
                        'code': code,
                        'rows': int(len(code_data)),
                        'unique_days': int(len(grouped)),
                        'avg_count': float(avg_count),
                        'avg_percentage': avg_percentage,
                        'window_days': window_denominator,
                    }
                )

            log_operation(
                "data_receiver_cpu_mem_pre_window",
                details={
                    'version': base_version,
                    'window_days': window_denominator,
                    'code_count': len(debug_entries),
                    'filters': filters,
                    'entries': debug_entries[:5],
                },
                status="info",
            )

            return affected_metrics

        return self._calculate_affected_counts_and_percentages(
            base_day_data,
            base_version,
        )

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Data Receiver CPU and Mem: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"Data Receiver CPU and Mem {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"Data Receiver CPU and Mem {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})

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