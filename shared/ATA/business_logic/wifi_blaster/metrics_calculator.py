"""
Handles all metric calculations for WiFi Blaster analysis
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
from typing import Dict, Any, Optional, Tuple, List
from ...observability.performance_profiler import profile_operation

from src.utils.logger import logger as powertools_logger, log_operation
from ..legacy import DataProcessor
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets

class WifiBlasterMetricsCalculator:
    """Handles all metric calculations for WiFi Blaster analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize WifiBlasterMetricsCalculator with injected dependencies.

        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage
        self.data_processor = DataProcessor(logger)  # Initialize data processor for cleaning

    @profile_operation("metrics_calculation", metadata={"component": "wifi_blaster_calculator"})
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
        
        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata')

        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )

        # Normalize version-specific dates
        def _coerce_timestamp(value: Any) -> Optional[pd.Timestamp]:
            if value in (None, ''):
                return None
            if isinstance(value, pd.Timestamp):
                return value.tz_localize(None) if value.tzinfo else value
            if isinstance(value, datetime):
                return pd.Timestamp(value)
            try:
                coerced = pd.to_datetime(value, errors='coerce')
            except Exception:
                return None
            if pd.isna(coerced):
                return None
            return coerced.tz_localize(None) if getattr(coerced, 'tzinfo', None) else coerced

        compare_date = _coerce_timestamp(compare_date)
        base_version_date = _coerce_timestamp(base_version_date) or compare_date
        compare_version_date = _coerce_timestamp(compare_version_date) or compare_date
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for wifi blaster analysis window", extra={})
            return {}
        
        # Ensure metrics_date column exists
        if 'metrics_date' in raw_data.columns:
            raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
        else:
            self.logger.warning(f"No 'metrics_date' column found in data", extra={})
            return {}
        
        # Clean data using legacy data processor (similar to tickets feature)
        # This ensures consistent data handling across features
        cleaned_data = self.data_processor.clean_all_fields(raw_data)

        if cleaned_data.empty:
            self.logger.warning("WiFi Blaster: No data available after cleaning", extra={})
            return {}

        self.logger.info(f"WiFi Blaster: Data cleaning completed: {len(cleaned_data)} rows")

        # Apply penetration filtering after data is cleaned
        penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)
        base_penetration_filters = penetration_context.get('base_filters', [])
        compare_penetration_filters = penetration_context.get('compare_filters', base_penetration_filters)

        self.logger.info(
            "WiFi Blaster: Penetration filter sets resolved",
            extra={
                "base_filters": base_penetration_filters,
                "compare_filters": compare_penetration_filters,
                "effective_base": penetration_context.get('effective_base_penetration'),
                "effective_compare": penetration_context.get('effective_compare_penetration'),
                "comparison_type": comparison_type,
            },
        )

        base_scope_data, base_scope_fallback = self._apply_penetration_filter(
            cleaned_data,
            base_penetration_filters,
            description="base_scope",
            allow_fallback=True,
        )
        compare_scope_data, compare_scope_fallback = self._apply_penetration_filter(
            cleaned_data,
            compare_penetration_filters,
            description="compare_scope",
            allow_fallback=False,
        )

        rows_before = len(cleaned_data)

        # Only abort if BOTH penetrations have no data (Issue #10 fix)
        if (base_penetration_filters and base_scope_data.empty and 
            compare_penetration_filters and compare_scope_data.empty):
            self.logger.warning(
                "WiFi Blaster: No data after penetration filtering for BOTH base and compare",
                extra={
                    "base_filters": base_penetration_filters,
                    "compare_filters": compare_penetration_filters,
                    "rows_before": rows_before,
                },
            )
            return {}

        # Log individual warnings but continue processing with zeros
        if base_penetration_filters and base_scope_data.empty:
            self.logger.warning(
                "WiFi Blaster: No data after base penetration filtering - will use zeros for base metrics",
                extra={
                    "base_filters": base_penetration_filters,
                    "rows_before": rows_before,
                    "fallback_used": base_scope_fallback,
                },
            )

        if compare_penetration_filters and compare_scope_data.empty:
            self.logger.warning(
                "WiFi Blaster: No data after compare penetration filtering - will use zeros for compare metrics",
                extra={
                    "compare_filters": compare_penetration_filters,
                    "rows_before": rows_before,
                    "fallback_used": compare_scope_fallback,
                },
            )

        self.logger.info(
            "WiFi Blaster: Base penetration filter applied",
            extra={
                "filters": base_penetration_filters,
                "rows_before": rows_before,
                "rows_after": len(base_scope_data),
                "fallback_used": base_scope_fallback,
            },
        )

        self.logger.info(
            "WiFi Blaster: Compare penetration filter applied",
            extra={
                "filters": compare_penetration_filters,
                "rows_before": rows_before,
                "rows_after": len(compare_scope_data),
                "fallback_used": compare_scope_fallback,
            },
        )

        # Schema detection and field mapping for dynamic column support
        if 'code' in cleaned_data.columns and 'count' in cleaned_data.columns:
            self.code_col = 'code'
            self.count_col = 'count'
            # Dynamic version column detection - critical for SchemaTransformer compatibility
            if 'version' in cleaned_data.columns:
                self.version_col = 'version'  # SchemaTransformer output
                self.logger.info("WiFi Blaster: Using 'version' column (SchemaTransformer output)", extra={})
            elif 'all_fields' in cleaned_data.columns:
                self.version_col = 'all_fields'  # Raw format
                self.logger.info("WiFi Blaster: Using 'all_fields' column (raw format)", extra={})
            else:
                self.logger.warning("WiFi Blaster: No version column found, will process all data without version filtering", extra={})
                self.version_col = None
        else:
            self.logger.error(f"WiFi Blaster: Unknown schema type. Available columns: {list(cleaned_data.columns)}")
            self.logger.error(f"Expected columns: (code, count) and optionally (version or all_fields)")
            return {}
            
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"WiFi Blaster Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"WiFi Blaster legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("WiFi Blaster: No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"WiFi Blaster: Zero device counts detected - excluding from analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # Prepare base/compare day slices aligned with version-specific dates
        base_day_data = self._filter_day_data(
            base_scope_data,
            base_version_date,
            partner,
            base_penetration_filters,
            description="base_day",
            allow_fallback=True,
        )

        compare_day_data = self._filter_day_data(
            compare_scope_data,
            compare_version_date,
            partner,
            compare_penetration_filters,
            description="compare_day",
            allow_fallback=False,
        )

        base_historical_data = self._filter_historical_data(
            base_scope_data,
            base_version_date,
            partner,
            self.statistical_window_days,
            base_penetration_filters,
            include_anchor=False,
            description="base_statistical_window",
            allow_fallback=True,
        )

        base_affected_window = self._filter_historical_data(
            base_scope_data,
            base_version_date,
            partner,
            self.affected_window_days,
            base_penetration_filters,
            include_anchor=True,
            description="base_affected_window",
            allow_fallback=True,
        )

        # Debug logging for compare version data availability
        if not compare_day_data.empty:
            if 'version' in compare_day_data.columns:
                compare_versions_in_data = compare_day_data['version'].unique()
                self.logger.info(f"WiFi Blaster DEBUG: Compare day has {len(compare_versions_in_data)} versions")
                if compare_version in compare_versions_in_data:
                    self.logger.info(f"WiFi Blaster DEBUG: Compare version '{compare_version}' FOUND in compare day data", extra={})
                    compare_version_data = compare_day_data[compare_day_data['version'] == compare_version]
                    if 'code' in compare_version_data.columns:
                        markers = compare_version_data['code'].unique()
                        self.logger.info(f"WiFi Blaster DEBUG: Compare version has {len(markers)} markers: {list(markers)}")
                else:
                    self.logger.warning(f"WiFi Blaster DEBUG: Compare version '{compare_version}' NOT found in compare day data", extra={})
                    self.logger.warning(f"WiFi Blaster DEBUG: Available versions: {list(compare_versions_in_data)[:5]}")
            elif 'all_fields' in compare_day_data.columns:
                compare_versions_in_data = compare_day_data['all_fields'].unique()
                self.logger.info(f"WiFi Blaster DEBUG: Compare day has {len(compare_versions_in_data)} versions (all_fields column)")
                if compare_version in compare_versions_in_data:
                    self.logger.info(f"WiFi Blaster DEBUG: Compare version '{compare_version}' FOUND in compare day data (all_fields)")
                else:
                    self.logger.warning(f"WiFi Blaster DEBUG: Compare version '{compare_version}' NOT found in compare day data (all_fields)")
                    self.logger.warning(f"WiFi Blaster DEBUG: Available versions: {list(compare_versions_in_data)[:5]}")
        
        # Calculate total data days available
        total_data_days = 0
        if not base_scope_data.empty and 'metrics_date' in base_scope_data.columns:
            total_data_days = len(base_scope_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"WiFi Blaster: No valid data days found in {self.window_days}-day window for analysis", extra={})
            return {}


        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            release_type,
            base_version,
            base_day_data,
            base_affected_window,
            base_version_date,
        )

        # For POST release type, compare version should only use compare_day_data (1-day window)
        release_type = vtc_entry.get('release_type', 'post')
        self.logger.info(f"WiFi Blaster: Calculating compare counts for release_type='{release_type}'", extra={})

        if release_type == 'post':
            self.logger.info(
                f"WiFi Blaster POST release: Using compare_day_data for compare version '{compare_version}'",
                extra={"rows": 0 if compare_day_data is None else len(compare_day_data)},
            )
            compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        else:
            self.logger.info(f"WiFi Blaster PRE release: Using base window for compare version '{compare_version}'", extra={})
            compare_pre_window = self._filter_historical_data(
                compare_scope_data,
                compare_version_date,
                partner,
                self.affected_window_days,
                compare_penetration_filters,
                include_anchor=True,
                description="compare_pre_window",
                allow_fallback=False,
            )
            compare_affected_counts_current = self._calculate_affected_counts(
                compare_pre_window if compare_pre_window is not None else compare_scope_data,
                compare_version,
            )
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(
            base_historical_data if base_historical_data is not None else pd.DataFrame(),
            base_version,
        )
        
        # Process all unique error codes from both current day and historical data
        all_error_codes = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))
        
        raw_details = []
        
        for error_code in all_error_codes:
            # Extract counts (backward compatibility)
            if isinstance(base_affected_counts_current.get(error_code), dict):
                base_affected_count = base_affected_counts_current.get(error_code, {}).get('count', 0)
                base_percentage_from_avg = base_affected_counts_current.get(error_code, {}).get('percentage', None)
            else:
                # Old format compatibility
                base_affected_count = base_affected_counts_current.get(error_code, 0)
                base_percentage_from_avg = None
                
            if isinstance(compare_affected_counts_current.get(error_code), dict):
                compare_affected_count = compare_affected_counts_current.get(error_code, {}).get('count', 0)
                compare_percentage_from_avg = compare_affected_counts_current.get(error_code, {}).get('percentage', None)
            else:
                # Old format compatibility
                compare_affected_count = compare_affected_counts_current.get(error_code, 0)
                compare_percentage_from_avg = None
            
            # Legacy 15-day statistics for base version
            base_stats = base_historical_stats.get(error_code, {})
            
            # Check if statistics are already percentages or raw counts
            if base_stats.get("is_percentage", False):
                # Statistics are ALREADY percentages (when total_count/total_devices column exists)
                base_moving_average_percentage = base_stats.get("moving_average", 0.0)
                base_standard_deviation_percentage = base_stats.get("standard_deviation", 0.0)
                # For backward compatibility, also set raw count variables (though they're actually percentages)
                base_moving_average_count = base_moving_average_percentage
                base_standard_deviation = base_standard_deviation_percentage
                self.logger.debug(f"WiFi Blaster: Using percentage-based statistics for {error_code}", extra={})
            else:
                # Statistics are raw counts (legacy behavior or when total column missing)
                base_moving_average_count = base_stats.get("moving_average", 0.0)
                base_standard_deviation = base_stats.get("standard_deviation", 0.0)
                # Convert to percentages
                base_moving_average_percentage = (base_moving_average_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
                base_standard_deviation_percentage = (base_standard_deviation / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
                self.logger.debug(f"WiFi Blaster: Converting raw counts to percentages for {error_code}", extra={})
            
            # Calculate current day percentages
            # Use metrics_average if available, otherwise calculate from counts
            if compare_percentage_from_avg is not None:
                compare_percentage = compare_percentage_from_avg
                self.logger.debug(f"WiFi Blaster: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
            else:
                compare_percentage = (compare_affected_count / compare_total_device_count) * 100 if compare_total_device_count > 0 else 0.0
                
            if base_percentage_from_avg is not None:
                base_current_percentage = base_percentage_from_avg
                self.logger.debug(f"WiFi Blaster: Using metrics_average for base percentage of '{error_code}': {base_current_percentage:.4f}%", extra={})
            else:
                base_current_percentage = (base_affected_count / base_total_device_count) * 100 if base_total_device_count > 0 else 0.0
            
            # Calculate R.Freq.Diff using relative percentage change
            # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
            # Use sentinel -9999.0 when base is zero but compare has data (Issue #10 fix)
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = -9999.0 if compare_percentage > 0 else 0.0
            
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
                "calculation_mode": "legacy"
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
            'calculation_mode': 'legacy',
            'vtc_entry': vtc_entry or {}
        }

    def _filter_day_data(
        self,
        data: pd.DataFrame,
        target_date: Optional[pd.Timestamp],
        partner: Optional[str],
        penetration_filters: List[str],
        *,
        description: str,
        allow_fallback: bool = True,
    ) -> pd.DataFrame:
        if data is None or data.empty or target_date is None or pd.isna(target_date):
            self.logger.warning(
                "WiFi Blaster: Skipping %s filter due to missing data/date",
                description,
            )
            return pd.DataFrame()

        if 'metrics_date' not in data.columns:
            self.logger.warning(
                "WiFi Blaster: metrics_date column missing while filtering %s",
                description,
            )
            return pd.DataFrame()

        df = data.copy()
        df['metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')
        df = df[df['metrics_date'].notna()]

        target_norm = pd.Timestamp(target_date).normalize()
        df = df[df['metrics_date'].dt.normalize() == target_norm]

        df = self._apply_partner_filter(df, partner)

        filtered, fallback_used = self._apply_penetration_filter(
            df,
            penetration_filters,
            description=description,
            allow_fallback=allow_fallback,
        )

        if filtered is None or filtered.empty:
            self.logger.warning(
                "WiFi Blaster: No rows after filtering %s slice",
                description,
            )
            return pd.DataFrame()

        if fallback_used:
            self.logger.warning(
                "[PENETRATION FALLBACK] WiFi Blaster using general_population rows for %s",
                description,
            )

        self.logger.debug(
            "WiFi Blaster: %s slice rows=%s",
            description,
            len(filtered),
        )
        return filtered

    def _filter_historical_data(
        self,
        data: pd.DataFrame,
        anchor_date: Optional[pd.Timestamp],
        partner: Optional[str],
        window_days: Optional[int],
        penetration_filters: List[str],
        *,
        include_anchor: bool,
        description: str,
        allow_fallback: bool = True,
    ) -> pd.DataFrame:
        if (
            data is None
            or data.empty
            or anchor_date is None
            or pd.isna(anchor_date)
            or window_days is None
            or window_days <= 0
        ):
            return pd.DataFrame()

        if 'metrics_date' not in data.columns:
            self.logger.warning(
                "WiFi Blaster: metrics_date column missing while filtering %s window",
                description,
            )
            return pd.DataFrame()

        df = data.copy()
        df['metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')
        df = df[df['metrics_date'].notna()]

        anchor_norm = pd.Timestamp(anchor_date).normalize()
        start_date = anchor_norm - timedelta(days=window_days)

        metrics_norm = df['metrics_date'].dt.normalize()
        if include_anchor:
            mask = (metrics_norm >= start_date) & (metrics_norm <= anchor_norm)
        else:
            mask = (metrics_norm >= start_date) & (metrics_norm < anchor_norm)
        df = df[mask]

        df = self._apply_partner_filter(df, partner)

        filtered, fallback_used = self._apply_penetration_filter(
            df,
            penetration_filters,
            description=description,
            allow_fallback=allow_fallback,
        )

        if filtered is None or filtered.empty:
            self.logger.warning(
                "WiFi Blaster: No rows found for %s window",
                description,
            )
            if description == "base_statistical_window":
                self._window_summary = None
            return pd.DataFrame()

        if fallback_used:
            self.logger.warning(
                "[PENETRATION FALLBACK] WiFi Blaster using general_population rows for %s window",
                description,
            )

        if description == "base_statistical_window":
            unique_days = filtered['metrics_date'].dt.normalize().nunique()
            total_records = len(filtered)
            date_range = f"{filtered['metrics_date'].min()} to {filtered['metrics_date'].max()}"

            daily_stats = filtered.groupby(filtered['metrics_date'].dt.normalize()).agg(
                {
                    'code': 'nunique',
                    'metrics_date': 'count',
                }
            ).rename(columns={'code': 'error_codes', 'metrics_date': 'total_records'})

            daily_breakdown = {
                date.strftime('%Y-%m-%d'): {
                    "records": int(row['total_records']),
                    "error_codes": int(row['error_codes']),
                }
                for date, row in daily_stats.iterrows()
            }

            self._window_summary = {
                "unique_days": unique_days,
                "total_records": total_records,
                "date_range": date_range,
                "daily_breakdown": daily_breakdown,
            }

            self.logger.info(
                "WiFi Blaster %sDAY_WINDOW_VALIDATED: unique_days=%s, total_records=%s, date_range=%s",
                window_days,
                unique_days,
                total_records,
                date_range,
            )

        return filtered

    def _apply_partner_filter(self, df: pd.DataFrame, partner: Optional[str]) -> pd.DataFrame:
        if df is None or df.empty or not partner:
            return df

        partner_lower = partner.lower()
        mask = pd.Series(False, index=df.index)

        if 'partner' in df.columns:
            mask |= df['partner'].astype(str).str.lower() == partner_lower
        if 'attributes.partner' in df.columns:
            mask |= df['attributes.partner'].astype(str).str.lower() == partner_lower
        if 'attributes' in df.columns:
            mask |= df['attributes'].apply(
                lambda attr: isinstance(attr, dict) and str(attr.get('partner', '')).lower() == partner_lower
            )

        if mask.any():
            return df[mask]

        self.logger.warning(
            "WiFi Blaster: Partner filter removed all rows",
            extra={"partner": partner},
        )
        return df.iloc[0:0]

    def _apply_penetration_filter(
        self,
        df: pd.DataFrame,
        penetration_filters: List[str],
        *,
        description: str,
        allow_fallback: bool = True,
    ) -> Tuple[pd.DataFrame, bool]:
        if df is None:
            return pd.DataFrame(), False

        if df.empty or not penetration_filters:
            return df.copy(), False

        if 'xconf_group' in df.columns:
            xconf_values = df['xconf_group']
        elif 'attributes.xconf_group' in df.columns:
            xconf_values = df['attributes.xconf_group']
        elif 'attributes' in df.columns:
            xconf_values = df['attributes'].apply(
                lambda attr: attr.get('xconf_group') if isinstance(attr, dict) else None
            )
        else:
            self.logger.debug(
                "WiFi Blaster: No xconf_group column while filtering %s",
                description,
            )
            return df.copy(), False

        filtered = df[xconf_values.isin(penetration_filters)]
        fallback_used = False

        if filtered.empty and allow_fallback:
            available_groups = [value for value in xconf_values.dropna().unique()]
            if (
                available_groups
                and set(available_groups) == {'general_population'}
                and 'general_population' not in penetration_filters
            ):
                fallback_used = True
                filtered = df[xconf_values == 'general_population']

        return filtered.copy(), fallback_used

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
            self.logger.warning(f"WiFi Blaster: Empty data passed for version '{version}'", extra={})
            return {}
        
        # Use dynamic column names set during schema detection
        if not hasattr(self, 'version_col') or not hasattr(self, 'code_col') or not hasattr(self, 'count_col'):
            # Fallback to defaults if schema detection hasn't run
            self.code_col = 'code'
            self.count_col = 'count'
            self.version_col = 'version' if 'version' in data.columns else 'all_fields'
            self.logger.debug(f"WiFi Blaster: Using fallback column detection - version_col='{self.version_col}'", extra={})
        
        # Validate required columns exist
        if self.version_col and self.version_col not in data.columns:
            self.logger.error(f"WiFi Blaster: Missing '{self.version_col}' column. Available: {list(data.columns)}")
            return {}
            
        if self.code_col not in data.columns:
            self.logger.error(f"WiFi Blaster: Missing '{self.code_col}' column. Available: {list(data.columns)}")
            return {}
        
        if self.count_col not in data.columns:
            self.logger.error(f"WiFi Blaster: Missing '{self.count_col}' column. Available: {list(data.columns)}")
            return {}
        
        # Filter by version using dynamic column name
        if self.version_col:
            # Enhanced debug logging for version filtering
            self.logger.info(f"WiFi Blaster DEBUG _calculate_affected_counts: Filtering for version '{version}' using column '{self.version_col}'", extra={})
            self.logger.info(f"WiFi Blaster DEBUG _calculate_affected_counts: Input data shape: {data.shape}", extra={})

            version_data = data[data[self.version_col] == version]

            if version_data.empty:
                # Log version mismatch for troubleshooting
                unique_versions = data[self.version_col].unique()
                self.logger.warning(f"WiFi Blaster: No exact match found for version '{version}' using column '{self.version_col}'. Available versions: {len(unique_versions)} total")
                # Only log first few versions to avoid log spam
                if len(unique_versions) <= 5:
                    self.logger.warning(f"WiFi Blaster: Available versions: {list(unique_versions)}")
                else:
                    self.logger.warning(f"WiFi Blaster: Available versions (first 5): {list(unique_versions)[:5]}")

                # Additional debug: Check if version might be in different format
                for v in unique_versions[:5]:
                    if version.lower() in str(v).lower() or str(v).lower() in version.lower():
                        self.logger.warning(f"WiFi Blaster DEBUG: Potential partial match found: '{v}' vs '{version}'", extra={})

                return {}
            else:
                self.logger.info(f"WiFi Blaster DEBUG _calculate_affected_counts: Found {len(version_data)} rows for version '{version}'")
        else:
            # No version column available, use all data
            version_data = data
            self.logger.debug(f"WiFi Blaster: No version column available, using all data")
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in data.columns
        if has_metrics_average:
            self.logger.info("WiFi Blaster: Using metrics_average from daily_metrics for percentage values", extra={})
        else:
            self.logger.info("WiFi Blaster: metrics_average not available, will calculate percentages from counts", extra={})
        
        # Extract affected counts and percentages
        affected_metrics = {}
        unique_codes = version_data[self.code_col].unique()
        
        for code in unique_codes:
            # Replicate exact legacy logic using dynamic column names
            code_data = version_data[version_data[self.code_col] == code]
            
            # FIX: Handle exact duplicates from grouped bulk fetch
            # Grouped bulk fetch creates EXACT duplicate rows (same date, code, count)
            # We need to deduplicate these, but preserve legitimate multiple data points
            if 'metrics_date' in code_data.columns:
                # Drop exact duplicates based on date and count value
                # This handles grouped bulk fetch duplicates while preserving legitimate variations
                deduplicated = code_data.drop_duplicates(subset=['metrics_date', self.count_col])
                affected_count = deduplicated[self.count_col].sum()
                if len(code_data) != len(deduplicated):
                    self.logger.debug(f"WiFi Blaster: Code '{code}' - Removed {len(code_data) - len(deduplicated)} duplicate rows, {len(deduplicated)} unique rows remaining")
            else:
                # Fallback: If no metrics_date column, just sum (original behavior)
                affected_count = code_data[self.count_col].sum()
            
            # Get percentage from metrics_average if available
            if has_metrics_average and not code_data.empty:
                # Use deduplicated data for metrics_average calculation
                if 'metrics_date' in code_data.columns:
                    # Use the deduplicated data from above
                    deduplicated_for_avg = code_data.drop_duplicates(subset=['metrics_date', self.count_col])
                    percentage = deduplicated_for_avg['metrics_average'].mean() if len(deduplicated_for_avg) > 1 else deduplicated_for_avg['metrics_average'].iloc[0]
                    self.logger.debug(f"WiFi Blaster: Code '{code}' using metrics_average percentage: {percentage:.4f}% (from {len(deduplicated_for_avg)} rows after deduplication)")
                else:
                    # Fallback: Use mean if no metrics_date column
                    percentage = code_data['metrics_average'].mean() if len(code_data) > 1 else code_data['metrics_average'].iloc[0]
                    self.logger.debug(f"WiFi Blaster: Code '{code}' using metrics_average percentage: {percentage:.4f}%", extra={})
            else:
                # Will be calculated later when we have total device count
                percentage = None
                
            affected_metrics[code] = {
                'count': int(affected_count),
                'percentage': percentage
            }
        
        # Log final results (essential for debugging)
        if len(affected_metrics) == 0:
            self.logger.warning(f"WiFi Blaster: No affected counts found for version: {version}", extra={})
        else:
            self.logger.info(f"WiFi Blaster DEBUG: Found affected counts for {len(affected_metrics)} error codes for version: {version}")
            # Log actual counts for debugging
            for code, metrics in affected_metrics.items():
                self.logger.info(f"WiFi Blaster DEBUG: Version '{version}' - Code '{code}': count={metrics['count']}, percentage={metrics.get('percentage', 'N/A')}")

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
        # Use dynamic column names set during schema detection
        if not hasattr(self, 'version_col') or not hasattr(self, 'code_col') or not hasattr(self, 'count_col'):
            # Fallback to defaults if schema detection hasn't run
            self.code_col = 'code'
            self.count_col = 'count'
            self.version_col = 'version' if 'version' in data.columns else 'all_fields'
            self.logger.debug(f"WiFi Blaster Stats: Using fallback column detection - version_col='{self.version_col}'", extra={})
        
        if data.empty or self.code_col not in data.columns or self.count_col not in data.columns or 'metrics_date' not in data.columns:
            self.logger.warning(f"WiFi Blaster: Empty data or missing required columns for statistical calculation", extra={})
            return {}
        
        # Log the version column being used for filtering
        self.logger.debug(f"WiFi Blaster: Using version column '{self.version_col}' for statistical filtering", extra={})

        # Filter for specific version if provided
        if version and self.version_col and self.version_col in data.columns:
            # Log the unique versions in the data for debugging
            unique_versions = data[self.version_col].unique()
            self.logger.debug(f"WiFi Blaster: Unique versions in historical data: {list(unique_versions)[:5]}... (showing first 5)")
            self.logger.debug(f"WiFi Blaster: Looking for version: '{version}'", extra={})
            
            version_data = data[data[self.version_col] == version]
            if version_data.empty:
                self.logger.warning(f"WiFi Blaster: No historical data found for version '{version}' using column '{self.version_col}'", extra={})
                self.logger.warning(f"WiFi Blaster: Available versions: {list(unique_versions)[:10]}")
                return {}
            else:
                self.logger.info(f"WiFi Blaster: Found {len(version_data)} rows of historical data for version '{version}'")
        else:
            version_data = data
            self.logger.info(f"WiFi Blaster: Using all {len(version_data)} rows of historical data (no version filter)")

        # Group by error code and day, then calculate daily affected percentage
        legacy_stats = {}
        for error_code in version_data[self.code_col].unique():
            code_data = version_data[version_data[self.code_col] == error_code]
            if code_data.empty:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
                continue

            # Group by day: sum marker_count and total_count for each day
            # Handle both 'total_count' and 'total_devices' column names (critical for percentage calculation)
            total_column = None
            if 'total_count' in code_data.columns:
                total_column = 'total_count'
            elif 'total_devices' in code_data.columns:
                total_column = 'total_devices'
                
            if total_column:
                # If total count/devices is present, calculate PERCENTAGES
                daily = code_data.groupby('metrics_date').agg({
                    self.count_col: 'sum',
                    total_column: 'sum'
                })
                # Calculate daily percentage for each day
                daily['daily_percentage'] = (daily[self.count_col] / daily[total_column]) * 100
                # Remove days with zero total_count to avoid NaN/inf
                daily = daily[daily[total_column] > 0]
                daily_percentages = daily['daily_percentage'].values
                is_percentage = True  # Flag that these are percentages
            else:
                # CRITICAL: No total column found - cannot calculate percentages
                self.logger.error(f"WiFi Blaster CRITICAL: No total_count or total_devices column for {error_code} - cannot calculate percentages!", extra={})
                self.logger.error(f"WiFi Blaster: Available columns: {list(code_data.columns)}")
                # Return zeros instead of raw counts to avoid mixing units
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                    "is_percentage": False
                }
                continue  # Skip to next error code

            if len(daily_percentages) > 0:
                moving_average = float(np.mean(daily_percentages))
                standard_deviation = float(np.std(daily_percentages))
                
                # Enhanced debug logging to verify fix
                if standard_deviation == 0.0 or moving_average == 0.0:
                    self.logger.debug(f"WiFi Blaster STATS_DEBUG {error_code}: data_points={len(daily_percentages)}, "
                                     f"moving_avg={moving_average:.4f}, std_dev={standard_deviation:.4f}, "
                                     f"daily_values={[f'{v:.4f}' for v in daily_percentages[:5]]}")
                
                legacy_stats[error_code] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(daily_percentages),
                    "is_percentage": is_percentage  # Flag to indicate values are percentages
                }
            else:
                legacy_stats[error_code] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0,
                    "is_percentage": False
                }
                self.logger.debug(f"WiFi Blaster: Code '{error_code}' - No daily percentages, defaulting to 0.0")
        
        # Log summary of statistical calculation
        if legacy_stats:
            codes_with_nonzero_std = [code for code, stats in legacy_stats.items() if stats.get('standard_deviation', 0) > 0]
            codes_with_nonzero_avg = [code for code, stats in legacy_stats.items() if stats.get('moving_average', 0) > 0]
            self.logger.info(f"WiFi Blaster STATS_SUMMARY: total_codes={len(legacy_stats)}, "
                           f"with_nonzero_std={len(codes_with_nonzero_std)}, "
                           f"with_nonzero_avg={len(codes_with_nonzero_avg)}")
            if codes_with_nonzero_std[:3]:
                self.logger.debug(f"WiFi Blaster: Sample codes with non-zero std_dev: {codes_with_nonzero_std[:3]}", extra={})
        
        return legacy_stats
    
    def _calculate_base_affected_with_pre_release_logic(
        self,
        release_type: str,
        base_version: str,
        base_day_data: Optional[pd.DataFrame],
        base_window_data: Optional[pd.DataFrame],
        base_version_date: Optional[pd.Timestamp],
    ) -> Dict[str, Any]:
        if release_type == 'pre':
            window_df = base_window_data if base_window_data is not None else pd.DataFrame()
            if window_df.empty or base_version_date is None:
                self.logger.warning(
                    "PRE-RELEASE WiFi Blaster: Missing window data for base version",
                    extra={"base_version": base_version},
                )
                return {}

            if 'metrics_date' not in window_df.columns:
                self.logger.warning(
                    "PRE-RELEASE WiFi Blaster: Window data missing metrics_date column",
                    extra={"base_version": base_version},
                )
                return {}

            if not hasattr(self, 'version_col') or self.version_col not in window_df.columns:
                version_col = 'version' if 'version' in window_df.columns else 'all_fields'
            else:
                version_col = self.version_col

            base_data = window_df[window_df[version_col] == base_version]
            if base_data.empty:
                self.logger.warning(
                    "PRE-RELEASE WiFi Blaster: No rows for base version in window",
                    extra={"base_version": base_version},
                )
                return {}

            has_metrics_average = 'metrics_average' in base_data.columns
            affected_metrics: Dict[str, Dict[str, Optional[float]]] = {}

            for code in base_data[self.code_col].unique():
                code_data = base_data[base_data[self.code_col] == code]

                # PRE: Average COUNTS across days (all_issues pattern)
                # Percentage calculated later as avg_count / total_device_count * 100
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby(code_data['metrics_date'].dt.normalize())[self.count_col].sum()
                    avg_count = daily_counts.mean()

                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None,  # Calculated later from count / total_device_count * 100
                    }
                else:
                    total_count = code_data[self.count_col].sum()
                    avg_count = total_count / max(len(code_data), 1)
                    affected_metrics[code] = {
                        'count': int(round(avg_count)),
                        'percentage': None,  # Calculated later from count / total_device_count * 100
                    }

            return affected_metrics

        affected_window = getattr(self, 'affected_window_days', 1)
        if affected_window == 1:
            data_for_counts = base_day_data
        else:
            data_for_counts = base_window_data

        if data_for_counts is None or data_for_counts.empty:
            self.logger.warning(
                "WiFi Blaster: No base data available for affected count calculation",
                extra={"base_version": base_version, "window_days": affected_window},
            )
            return {}

        return self._calculate_affected_counts(data_for_counts, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"WiFi Blaster: Error in percentage calculation: {e}", extra={})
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
            # self.logger.debug(f"WiFi Blaster {self.window_days}DAY_WINDOW_SUMMARY: {summary_json}", extra={})
            pass
        else:
            # This is an important state to be aware of even at INFO level.
            self.logger.info(f"WiFi Blaster {self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})