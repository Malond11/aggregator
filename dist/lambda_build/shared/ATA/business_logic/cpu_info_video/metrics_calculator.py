"""
Handles all metric calculations for CPU Info Video analysis
Implements the legacy statistical calculations from backup/ata_logic.py

This is the proven 3-sigma statistical approach from the original implementation.
Replaces previous calculations with the exact legacy methodology.

Key responsibilities:
- Legacy 15-day moving average and standard deviation for base version
- Current day counts for both base and compare versions
- Percentage calculations matching original implementation
- Raw count statistics for legacy decision engine
"""

import json
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, List
from ...observability.performance_profiler import profile_operation

from src.utils.logger import logger as powertools_logger, log_operation
from ...orchestration.penetration_utils import (
    normalize_penetration,
    normalize_penetration_components,
    is_combined_penetration,
    split_penetration,
)

class CpuInfoVideoMetricsCalculator:
    """Handles all metric calculations for CPU Info Video analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize CpuInfoVideoMetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @profile_operation("metrics_calculation", metadata={"component": "cpu_info_video_calculator"})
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

        release_type = (vtc_entry or {}).get('release_type', pipeline_parameters.get('release_type', 'post'))
        temporal_config = pipeline_parameters.get('comparison_temporal_config') or {}

        statistical_window_days = pipeline_parameters.get('statistical_analysis_window')
        affected_window_days = pipeline_parameters.get('affected_device_count_window')

        if statistical_window_days is None:
            statistical_window_days = pipeline_parameters.get('time_window', self.window_days)

        if statistical_window_days:
            self.window_days = statistical_window_days
        else:
            statistical_window_days = self.window_days

        if affected_window_days is None:
            default_affected = 1 if release_type == 'post' else self.window_days
            affected_window_days = pipeline_parameters.get('time_window', default_affected)

        self.affected_window_days = affected_window_days

        # Convert input dates to pandas timestamps
        compare_date_ts = pd.to_datetime(compare_date) if compare_date is not None else None
        base_version_ts = pd.to_datetime(base_version_date) if base_version_date is not None else None
        compare_version_ts = pd.to_datetime(compare_version_date) if compare_version_date is not None else None

        if base_version_ts is None:
            base_version_ts = compare_date_ts or compare_version_ts
        if compare_version_ts is None:
            compare_version_ts = compare_date_ts or base_version_ts
        if compare_date_ts is None:
            compare_date_ts = compare_version_ts or base_version_ts
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for CPU Info Video analysis window", extra={})
            return {}
        
        # Ensure metrics_date column exists
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning(f"No 'metrics_date' column found in data", extra={})
            return {}

        # Support datasets that expose version via attributes.imageName
        if 'all_fields' not in raw_data.columns and 'attributes.imageName' in raw_data.columns:
            raw_data = raw_data.copy()
            raw_data.loc[:, 'all_fields'] = raw_data['attributes.imageName']
            
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"CPU Info Video Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"CPU Info Video legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("CPU Info Video: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"CPU Info Video: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # Validate availability of key dates
        if base_version_ts is None or compare_version_ts is None or compare_date_ts is None:
            self.logger.warning(
                "CPU Info Video: Missing version dates for analysis - base=%s compare=%s compare_date=%s",
                base_version_ts,
                compare_version_ts,
                compare_date_ts
            )
            return {}

        # Filter data for legacy analysis using strategy-aligned windows
        base_day_data = self._filter_day_data(raw_data, base_version_ts, partner)
        compare_day_data = self._filter_day_data(raw_data, compare_version_ts, partner)
        historical_data = self._filter_historical_data(raw_data, base_version_ts, partner, statistical_window_days)
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"CPU Info Video: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return {}
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        compare_penetration = vtc_entry.get('current_penetration') if vtc_entry else None

        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data,
            base_day_data,
            base_version,
            vtc_entry,
            base_version_ts,
            affected_window_days
        )
        compare_affected_counts_current = self._calculate_affected_counts(
            compare_day_data,
            compare_version,
            penetration=compare_penetration
        )
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version, base_total_device_count)
        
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
            base_moving_average_count = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)
            
            # _calculate_legacy_rolling_statistics now returns percentages directly (after fix)
            # No conversion needed - these are already in percentage terms (0-100 scale)
            base_moving_average_percentage = base_moving_average_count
            
            # Use metrics_average if available, otherwise calculate from counts
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
                self.logger.debug(f"CPU Info Video: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                
            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(f"CPU Info Video: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
            
            # _calculate_legacy_rolling_statistics now returns percentages directly (after fix)
            # No conversion needed - already in percentage terms (0-100 scale)
            base_standard_deviation_percentage = base_standard_deviation
            
            # Calculate R.Freq.Diff using relative percentage change
            # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0
            
            # Build legacy metrics object with proper percentages for decision engine
            detail = {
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
                "calculation_mode": "legacy"
            }

            # Map percentile fields if present in metrics dicts
            percentile_mapping = {
                'metrics_25_percentile': '25',
                'metrics_50_percentile': '50',
                'metrics_75_percentile': '75',
                'metrics_90_percentile': '90',
                'metrics_95_percentile': '95',
                'metrics_99_percentile': '99',
            }
            base_percentiles = base_metrics.get('percentiles', {}) if isinstance(base_metrics, dict) else {}
            compare_percentiles = compare_metrics.get('percentiles', {}) if isinstance(compare_metrics, dict) else {}
            for src, suf in percentile_mapping.items():
                bv = base_percentiles.get(src)
                cv = compare_percentiles.get(src)
                detail[f"base_{suf}_percentile"] = round(float(bv), 4) if bv is not None else 0.0
                detail[f"compare_{suf}_percentile"] = round(float(cv), 4) if cv is not None else 0.0

            raw_details.append(detail)
        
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
            'analysis_settings': {
                'statistical_window_days': statistical_window_days,
                'affected_window_days': affected_window_days,
                'temporal_config': temporal_config
            }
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
        """Accept separated coordinator slices and delegate to legacy calculator."""

        frames: List[pd.DataFrame] = []
        for label, frame in (
            ("base", base_raw_data),
            ("base_statistical", base_statistical_data),
            ("compare", compare_raw_data),
        ):
            df = self._ensure_dataframe(frame)
            if df.empty:
                continue
            prepared = df.copy()
            if "_data_source" not in prepared.columns:
                prepared["_data_source"] = "base" if label.startswith("base") else "compare"
            frames.append(prepared)

        combined = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if combined.empty:
            self.logger.warning("CPU Info Video: calculate_metrics_separated received no data frames", extra={})
            return {"status": "error", "message": "No coordinator slices provided"}

        combined = self._drop_duplicates_safe(combined)

        merged_parameters = dict(pipeline_parameters or {})

        result = self.calculate_metrics(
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

        if isinstance(result, dict) and "status" not in result:
            result = dict(result)
            result["status"] = "success" if result.get("raw_details") else "no_data"

        return result

    def _drop_duplicates_safe(self, df: pd.DataFrame) -> pd.DataFrame:
        try:
            return df.drop_duplicates()
        except TypeError:
            serialized = df.apply(self._serialize_row_for_dedupe, axis=1)
            mask = ~serialized.duplicated()
            return df.loc[mask].copy()

    def _serialize_row_for_dedupe(self, row: pd.Series) -> str:
        def default(value: Any) -> Any:
            if isinstance(value, (list, tuple, set)):
                return list(value)
            if isinstance(value, dict):
                return {k: default(v) for k, v in value.items()}
            if isinstance(value, pd.Timestamp):
                return value.isoformat()
            if isinstance(value, datetime):
                return value.isoformat()
            return value

        try:
            return json.dumps(row.to_dict(), default=default, sort_keys=True)
        except TypeError:
            fallback = {k: str(v) for k, v in row.to_dict().items()}
            return json.dumps(fallback, sort_keys=True)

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

    def _filter_day_data(self, raw_data: pd.DataFrame, target_date: datetime, partner: str) -> pd.DataFrame:
        if target_date is None:
            return pd.DataFrame()

        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"CPU Info Video: Empty data or missing metrics_date column in day data filtering", extra={})
            return pd.DataFrame()

        filtered_data = raw_data[raw_data["metrics_date"] == target_date]
        if partner and partner.strip():
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]
        
        # Log only if no data found (for troubleshooting)
        if filtered_data.empty:
            self.logger.warning(f"CPU Info Video: No day data found for date: {target_date}, partner: {partner}")
        
        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, end_date: datetime, partner: str, window_days: int) -> pd.DataFrame:
        if end_date is None:
            return pd.DataFrame()

        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"CPU Info Video: Empty data or missing metrics_date column in historical_data filtering", extra={})
            return pd.DataFrame()

        window_days = window_days or self.window_days
        start_date = end_date - timedelta(days=window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < end_date) & (raw_data["metrics_date"] >= start_date)]
        if partner and partner.strip():
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]
        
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
            
            self.logger.info(f"CPU Info Video {self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(
                "CPU Info Video: No historical data found for date range: %s to %s, partner: %s",
                start_date,
                end_date,
                partner,
            )
            self._window_summary = None
        
        return filtered_data

    def _calculate_affected_counts(
        self,
        data: pd.DataFrame,
        version: str,
        penetration: Optional[Any] = None
    ) -> Dict[str, Any]:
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
            self.logger.warning(f"CPU Info Video: Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'all_fields' not in data.columns:
            self.logger.error(f"CPU Info Video: Missing 'all_fields' column. Available: {list(data.columns)}")
            return {}
            
        if 'code' not in data.columns:
            self.logger.error(f"CPU Info Video: Missing 'code' column. Available: {list(data.columns)}")
            return {}
        
        if 'count' not in data.columns:
            self.logger.error(f"CPU Info Video: Missing 'count' column. Available: {list(data.columns)}")
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("CPU Info Video: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("CPU Info Video: metrics_average not available, will calculate percentages from counts", extra={})
        
        # LEGACY-EXACT FILTERING: Use exact pandas filtering like backup/ata_logic.py
        # This replaces all flexible matching - legacy only uses exact string matching
        version_data = data[data['all_fields'] == version]

        normalized_penetrations = self._normalize_penetration_values(penetration)
        if normalized_penetrations and 'xconf_group' in version_data.columns:
            filtered_version_data = version_data[version_data['xconf_group'].isin(normalized_penetrations)]
            if filtered_version_data.empty:
                available_groups = version_data['xconf_group'].dropna().unique().tolist()
                self.logger.warning(
                    f"CPU Info Video: No data found for penetration '{penetration}' on version '{version}'. Available groups: {available_groups}"
                , extra={})
            else:
                version_data = filtered_version_data
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['all_fields'].unique()
            self.logger.warning(f"CPU Info Video: No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"CPU Info Video: Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"CPU Info Video: Available versions (first 5): {list(unique_versions)[:5]}")
            return {}
        
        # Extract affected counts, percentages, and percentiles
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
                self.logger.debug(f"CPU Info Video: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
            else:
                # Will be calculated later when we have total device count
                percentage = None
            # Percentiles
            percentile_fields = [
                'metrics_25_percentile','metrics_50_percentile','metrics_75_percentile',
                'metrics_90_percentile','metrics_95_percentile','metrics_99_percentile',
            ]
            percentiles: Dict[str, float] = {}
            for f in percentile_fields:
                if f in code_data.columns:
                    vals = code_data[f].dropna()
                    if not vals.empty:
                        percentiles[f] = float(vals.mean())

            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage,
                'percentiles': percentiles
            }
        
        # Log final results (essential for debugging)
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

        # Validate total_device_count for percentage-based statistics
        if total_device_count is None or total_device_count <= 0:
            self.logger.warning(
                f"CPU Info Video: total_device_count not provided or invalid ({total_device_count}). "
                f"Statistics will use fallback method which may produce large values."
            )

        # Filter for specific version if provided
        if version and 'all_fields' in data.columns:
            version_data = data[data['all_fields'] == version]
            if version_data.empty:
                self.logger.warning(f"CPU Info Video: No historical data found for version {version} in legacy rolling statistics", extra={})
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
                # If total_count is present, use it (per-day device counts)
                daily = code_data.groupby('metrics_date').agg({
                    'count': 'sum',
                    'total_count': 'sum'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily['count'] / daily['total_count']) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily['total_count'] > 0]
                daily_percentages = daily['daily_percentage'].values
            elif total_device_count and total_device_count > 0:
                # Use total_device_count for percentage calculation (matches subprocess pattern)
                daily = code_data.groupby('metrics_date').agg({'count': 'sum'})
                daily_percentages = (daily['count'] / total_device_count) * 100
                daily_percentages = daily_percentages.values
            else:
                # Last resort fallback with warning - should rarely happen
                self.logger.warning(
                    f"CPU Info Video: No total_count column and no total_device_count provided for '{error_code}'. "
                    f"Using raw counts - this may produce inflated statistics."
                , extra={})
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
    
    def _normalize_penetration_values(self, penetration: Optional[Any]) -> List[str]:
        """Normalize penetration strings (including combined) to match daily_metrics xconf_group values."""
        if not penetration:
            return []

        raw_values: List[str]
        if isinstance(penetration, list):
            raw_values = penetration
        else:
            raw_values = [penetration]

        normalized: List[str] = []
        for value in raw_values:
            if not value:
                continue
            value_str = value if isinstance(value, str) else str(value)
            if is_combined_penetration(value_str):
                components = split_penetration(value_str)
                normalized.extend(normalize_penetration_components(components))
            else:
                normalized.append(normalize_penetration(value_str))

        # Deduplicate while preserving order
        seen = set()
        unique_normalized: List[str] = []
        for val in normalized:
            if val in seen:
                continue
            seen.add(val)
            unique_normalized.append(val)
        return unique_normalized

    def _calculate_base_affected_with_pre_release_logic(
        self,
        all_data: pd.DataFrame,
        base_day_data: pd.DataFrame,
        base_version: str,
        vtc_entry: Dict[str, Any],
        base_version_date: datetime,
        affected_window_days: int,
    ) -> Dict[str, Any]:
        """
        Calculate base affected counts and percentages with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        
        Returns:
            Dict mapping error_code -> {'count': int, 'percentage': float, 'percentiles': dict}
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        base_penetration = vtc_entry.get('base_penetration') if vtc_entry else None
        normalized_penetrations = self._normalize_penetration_values(base_penetration)
        
        if release_type == 'pre':
            # For pre-releases: use AVERAGE across affected window days
            affected_window_days = affected_window_days or getattr(self, 'affected_window_days', 60)
            self.logger.info(f"PRE-RELEASE detected: Calculating CPU Info Video base affected counts using averaging over {affected_window_days} days", extra={})
            
            # Check if metrics_average is available
            has_metrics_average = 'metrics_average' in all_data.columns
            if has_metrics_average:
                self.logger.info("CPU Info Video PRE-RELEASE: Using metrics_average for percentage averaging", extra={})
            
            # Filter data to the affected time window
            if 'metrics_date' in all_data.columns:
                if base_version_date is None:
                    self.logger.warning("CPU Info Video PRE-RELEASE: Missing base_version_date for averaging", extra={})
                    return {}
                window_start = base_version_date - timedelta(days=affected_window_days)
                filtered_data = all_data[
                    (all_data['metrics_date'] <= base_version_date)
                    & (all_data['metrics_date'] >= window_start)
                ]
            else:
                filtered_data = all_data
                
            if 'all_fields' in filtered_data.columns:
                base_data = filtered_data[filtered_data['all_fields'] == base_version]
            else:
                base_data = filtered_data

            if normalized_penetrations and 'xconf_group' in base_data.columns:
                base_data = base_data[base_data['xconf_group'].isin(normalized_penetrations)]
            
            if base_data.empty:
                return {}
            
            affected_metrics = {}
            for code in base_data['code'].unique():
                code_data = base_data[base_data['code'] == code]
                
                # PRE: Average COUNTS across days (all_issues pattern)
                # Percentage calculated later as avg_count / total_device_count * 100
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['count'].sum()
                    avg_count = daily_counts.mean()
                    
                    self.logger.info(f"PRE-RELEASE CPU Info Video: Code '{code}' - Average count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    
                    # Percentiles
                    percentile_fields = [
                        'metrics_25_percentile','metrics_50_percentile','metrics_75_percentile',
                        'metrics_90_percentile','metrics_95_percentile','metrics_99_percentile',
                    ]
                    perc: Dict[str, float] = {}
                    for f in percentile_fields:
                        if f in code_data.columns:
                            vals = code_data.groupby('metrics_date')[f].mean().dropna()
                            if not vals.empty:
                                perc[f] = float(vals.mean())

                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None,  # Calculated later from count / total_device_count * 100
                        'percentiles': perc
                    }
                else:
                    total_count = code_data['count'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)

                    self.logger.info(f"PRE-RELEASE CPU Info Video: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    # Percentiles
                    percentile_fields = [
                        'metrics_25_percentile','metrics_50_percentile','metrics_75_percentile',
                        'metrics_90_percentile','metrics_95_percentile','metrics_99_percentile',
                    ]
                    perc: Dict[str, float] = {}
                    for f in percentile_fields:
                        if f in code_data.columns:
                            vals = code_data[f].dropna()
                            if not vals.empty:
                                perc[f] = float(vals.mean())

                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None,  # Calculated later from count / total_device_count * 100
                        'percentiles': perc
                    }

            return affected_metrics
        else:
            return self._calculate_affected_counts(
                base_day_data,
                base_version,
                penetration=base_penetration
            )

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"CPU Info Video: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"CPU Info Video {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"CPU Info Video {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})
