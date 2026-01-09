"""
Bootup Time Metrics Calculator

Calculates bootup performance metrics across 13 different device initialization stages,
including percentile analysis and statistical comparisons.

Follows the proven pattern from all_issues_error_compare for data handling.
"""

from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from shared.ATA.business_logic.base import BaseMetricsCalculator
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_utils import (
    build_penetration_filter_sets,
)

from src.utils.logger import logger as powertools_logger, log_operation


class BootupTimeMetricsCalculator(BaseMetricsCalculator):
    """
    Calculates metrics for bootup time analysis across multiple boot stages.
    
    This calculator processes device bootup telemetry data to compute:
    - Average boot times for each stage
    - Percentile distributions (P25, P50, P75, P90, P99)
    - Device counts and affected percentages
    - Moving averages and standard deviations for statistical analysis
    """
    
    def __init__(self, logger=None, connection_manager=None, data_fetcher=None):
        """
        Initialize the Bootup Time Metrics Calculator.
        
        Args:
            logger: Logger instance for structured logging
            connection_manager: Database connection manager (optional)
            data_fetcher: Data fetching service (optional)
        """
        super().__init__()
        self.logger = logger or powertools_logger
        self.connection_manager = connection_manager
        self.data_fetcher = data_fetcher
        self.window_days = 15  # Default time window
        
        # Initialize schema transformer for modern → legacy format conversion
        self.schema_transformer = SchemaTransformer()
        
    def calculate_metrics(self, **kwargs) -> Dict[str, Any]:
        """
        Calculate bootup time metrics for all markers.

        Follows the exact pattern from all_issues_error_compare for data handling.

        Args:
            **kwargs: Keyword arguments including:
                - raw_data: Raw daily metrics data (in legacy format)
                - base_version: Base firmware version
                - compare_version: Compare firmware version
                - base_version_date: Base version specific date for analysis
                - compare_version_date: Compare version specific date for analysis
                - compare_date: Analysis date
                - partner: Partner name
                - vtc_entry: VTC entry with device counts
                - pipeline_parameters: Pipeline configuration parameters

        Returns:
            Dict containing:
                - status: "success", "error", or "no_data"
                - data: List of metrics for each bootup marker
                - message: Error or informational message
        """
        try:
            self.logger.info("Starting bootup time metrics calculation", extra={})
            
            # Extract parameters (same as all_issues_error_compare)
            raw_data = kwargs.get('raw_data')
            base_version = kwargs.get('base_version')
            compare_version = kwargs.get('compare_version')
            compare_date = kwargs.get('compare_date')
            base_version_date = kwargs.get('base_version_date')
            compare_version_date = kwargs.get('compare_version_date')
            partner = kwargs.get('partner', '')
            vtc_entry = kwargs.get('vtc_entry', {})
            pipeline_parameters = kwargs.get('pipeline_parameters')

            if pipeline_parameters is None:
                raise ValueError("pipeline_parameters are required for bootup_time metrics calculation")

            temporal_config = pipeline_parameters.get('comparison_temporal_config')
            comparison_type = pipeline_parameters.get(
                'comparison_type',
                vtc_entry.get('comparison_type', 'Date Wise Comparison') if isinstance(vtc_entry, dict) else 'Date Wise Comparison'
            )

            # Resolve version-specific dates with fallback to compare_date
            from datetime import datetime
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

            self.affected_window_days = None
            self.statistical_window_days = None
            self.window_days = None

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

            penetration_context = build_penetration_filter_sets(vtc_entry or {}, strategy_metadata)
            base_penetration_filters = penetration_context.get('base_filters', [])
            compare_penetration_filters = penetration_context.get('compare_filters', base_penetration_filters)

            self.logger.info(
                "Bootup Time: Penetration filter sets resolved",
                extra={
                    "base_filters": base_penetration_filters,
                    "compare_filters": compare_penetration_filters,
                    "effective_base": penetration_context.get('effective_base_penetration'),
                    "effective_compare": penetration_context.get('effective_compare_penetration'),
                    "comparison_type": comparison_type,
                },
            )

            def _build_result(status: str, data: List[Dict[str, Any]], message: str) -> Dict[str, Any]:
                return {
                    "status": status,
                    "data": data,
                    "raw_details": data,
                    "message": message,
                    "analysis_settings": {
                        "statistical_window_days": self.statistical_window_days,
                        "affected_window_days": self.affected_window_days,
                        "temporal_config": temporal_config
                    },
                    "calculation_mode": "strategy_aligned",
                    "comparison_type": comparison_type,
                    "vtc_entry": vtc_entry or {}
                }
            
            # Convert raw_data to DataFrame if needed
            if raw_data is None:
                self.logger.warning("No raw data provided for metrics calculation", extra={})
                return _build_result("no_data", [], "No raw data available for analysis")
            
            if not isinstance(raw_data, pd.DataFrame):
                raw_data = pd.DataFrame(raw_data)
            
            # Store original data before transformation (for boot time extraction)
            original_modern_data = None
            
            # Detect and transform schema if needed
            schema_type = self.schema_transformer._detect_schema_type(raw_data)
            self.logger.info(f"Detected schema type: {schema_type}", extra={})
            
            if schema_type == "modern":
                # Keep a copy of the modern data for boot time extraction
                original_modern_data = raw_data.copy()
                
                # Transform modern schema to legacy format
                raw_data = self.schema_transformer._transform_modern_to_legacy_schema(raw_data)
                if raw_data.empty:
                    self.logger.error("Failed to transform modern schema to legacy format", extra={})
                    return _build_result("error", [], "Schema transformation failed")
                self.logger.info(f"Transformed {len(raw_data)} rows from modern to legacy schema")
            elif schema_type != "legacy":
                self.logger.error(f"Unsupported schema type: {schema_type}", extra={})
                return _build_result("error", [], f"Unsupported schema type: {schema_type}")
            
            # Handle empty DataFrame
            if raw_data.empty:
                self.logger.warning("Empty DataFrame provided for metrics calculation", extra={})
                return _build_result("no_data", [], "No data available for analysis")
            
            # Validate required parameters
            # Need versions and at least one date (compare_date or version-specific dates)
            if not all([base_version, compare_version]):
                self.logger.error(f"Missing required version parameters - base_version: {base_version}, compare_version: {compare_version}")
                return _build_result("error", [], "Missing required version parameters")

            if not (compare_date or (base_version_date and compare_version_date)):
                self.logger.error(f"Missing required date parameters - compare_date: {compare_date}, base_version_date: {base_version_date}, compare_version_date: {compare_version_date}")
                return _build_result("error", [], "Missing required date parameters")
            
            # Convert string date to datetime if needed
            if isinstance(compare_date, str):
                compare_date = pd.to_datetime(compare_date)
            
            # Ensure metrics_date column exists and is datetime
            if 'metrics_date' in raw_data.columns:
                raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
            else:
                self.logger.error("No 'metrics_date' column found in data", extra={})
                return _build_result("error", [], "Missing required column: 'metrics_date'")
            
            # Extract device counts from VTC entry (Phase 1 approach)
            base_total_devices = vtc_entry.get('base_total_device_count', 0)
            compare_total_devices = vtc_entry.get('compare_total_device_count', 0)
            
            self.logger.info(f"VTC device counts - Base: {base_total_devices}, Compare: {compare_total_devices}")
            
            # Device count validation
            if base_total_devices == 0 or compare_total_devices == 0:
                self.logger.warning(
                    f"Zero device counts detected - base={base_total_devices}, compare={compare_total_devices}"
                )
                return _build_result("no_data", [], "Zero device counts in VTC entry")

            # Filter data for bootup time feature only
            if 'feature' in raw_data.columns:
                raw_data = raw_data[raw_data['feature'] == 'bootup_time'].copy()
                if raw_data.empty:
                    self.logger.warning("No bootup_time data found after feature filtering", extra={})
                    return _build_result("no_data", [], "No bootup_time feature data found")
            
            # Get bootup markers from configuration
            bootup_markers = self._get_bootup_markers(pipeline_parameters)
            
            # Filter data slices using version-specific dates and penetration filters
            base_day_data = self._filter_day_data(
                raw_data,
                base_version_date,
                partner,
                base_penetration_filters,
                description="base_day",
            )
            compare_day_data = self._filter_day_data(
                raw_data,
                compare_version_date,
                partner,
                compare_penetration_filters,
                description="compare_day",
                allow_fallback=False,
            )

            base_counts_window = self._filter_historical_data(
                raw_data,
                base_version_date,
                partner,
                self.affected_window_days,
                base_penetration_filters,
                include_anchor=True,
                description="base_affected_window",
            )

            base_historical_data = self._filter_historical_data(
                raw_data,
                base_version_date,
                partner,
                self.statistical_window_days,
                base_penetration_filters,
                include_anchor=False,
                description="base_statistical_window",
            )

            # If we have modern data, also filter it for boot time extraction
            base_day_modern = None
            compare_day_modern = None
            base_historical_modern = None
            if original_modern_data is not None:
                self.logger.info("Processing original modern data for boot time extraction", extra={})
                base_day_modern = self._filter_day_data(
                    original_modern_data,
                    base_version_date,
                    partner,
                    base_penetration_filters,
                    description="base_day_modern",
                )
                compare_day_modern = self._filter_day_data(
                    original_modern_data,
                    compare_version_date,
                    partner,
                    compare_penetration_filters,
                    description="compare_day_modern",
                    allow_fallback=False,
                )
                base_historical_modern = self._filter_historical_data(
                    original_modern_data,
                    base_version_date,
                    partner,
                    self.statistical_window_days,
                    base_penetration_filters,
                    include_anchor=False,
                    description="base_statistical_window_modern",
                )
                self.logger.info(
                    "Modern data filtered",
                    extra={
                        "base_day_rows": 0 if base_day_modern is None else len(base_day_modern),
                        "compare_day_rows": 0 if compare_day_modern is None else len(compare_day_modern),
                    },
                )
            
            # Calculate metrics for each marker
            metrics_results = []
            
            for marker in bootup_markers:
                self.logger.debug(f"Calculating metrics for marker: {marker}", extra={})
                
                base_counts_modern = None
                compare_counts_modern = None

                if base_day_modern is not None and not base_day_modern.empty:
                    base_counts_modern = self._get_marker_count_from_modern(base_day_modern, base_version, marker)
                if compare_day_modern is not None and not compare_day_modern.empty:
                    compare_counts_modern = self._get_marker_count_from_modern(compare_day_modern, compare_version, marker)

                base_affected_count = self._get_base_marker_count_with_pre_release_logic(
                    release_type,
                    base_version,
                    marker,
                    base_day_data,
                    base_counts_window,
                    base_version_date,
                )

                if release_type != 'pre' and base_counts_modern is not None:
                    base_affected_count = base_counts_modern.get('device_count', base_affected_count)

                if compare_counts_modern is not None:
                    compare_affected_count = compare_counts_modern.get('device_count', 0)
                else:
                    compare_affected_count = self._get_marker_count(compare_day_data, compare_version, marker)

                self.logger.info(
                    "Resolved affected counts",
                    extra={
                        "marker": marker,
                        "base_count": base_affected_count,
                        "compare_count": compare_affected_count,
                    },
                )

                # Resolve boot time metrics using modern data when available
                base_source = base_day_modern if base_day_modern is not None and not base_day_modern.empty else base_day_data
                compare_source = compare_day_modern if compare_day_modern is not None and not compare_day_modern.empty else compare_day_data

                base_boot_metrics = self._get_marker_boot_time(
                    base_source if base_source is not None else pd.DataFrame(),
                    base_version,
                    marker,
                )
                compare_boot_metrics = self._get_marker_boot_time(
                    compare_source if compare_source is not None else pd.DataFrame(),
                    compare_version,
                    marker,
                )
                
                self.logger.info(f"Base boot metrics for {marker}: {base_boot_metrics}", extra={})
                self.logger.info(f"Compare boot metrics for {marker}: {compare_boot_metrics}", extra={})
                
                # Use mean boot time (from metrics_average) as the primary metric for 1:1 mapping
                base_boot_time = base_boot_metrics['mean_boot_time']
                compare_boot_time = compare_boot_metrics['mean_boot_time']
                
                self.logger.info(f"Boot times for {marker} - Base: {base_boot_time}s, Compare: {compare_boot_time}s")
                
                # Calculate boot time difference (positive means compare is slower)
                boot_time_diff = compare_boot_time - base_boot_time
                
                # Calculate percentage difference for boot times
                percentage_diff = 0.0
                if base_boot_time > 0:
                    percentage_diff = ((compare_boot_time - base_boot_time) / base_boot_time) * 100
                
                # Calculate historical statistics for base version (boot times)
                historical_source = base_historical_modern
                if historical_source is None or historical_source.empty:
                    historical_source = base_historical_data

                historical_stats = self._calculate_historical_boot_statistics(
                    historical_source if historical_source is not None else pd.DataFrame(),
                    base_version,
                    marker,
                )
                
                # Get comparison type from VTC
                comparison_type = vtc_entry.get('comparison_type', 'Version Wise Comparison')
                
                # Build result dictionary with boot time metrics
                result = {
                    'marker': marker,
                    'base_affected_count': base_affected_count,
                    'compare_affected_count': compare_affected_count,
                    'base_metrics': float(base_boot_time),  # Boot time in seconds (as float)
                    'compare_metrics': float(compare_boot_time),  # Boot time in seconds (as float)
                    'percentage_diff': float(percentage_diff),
                    'difference': float(percentage_diff),  # Add for schema compatibility
                    'boot_time_diff': float(boot_time_diff),  # Absolute difference in seconds
                    'base_total_devices': base_total_devices,
                    'compare_total_devices': compare_total_devices,
                    'moving_average': float(historical_stats['moving_average']),
                    'std_dev': float(historical_stats['std_dev']),
                    'comparison_type': comparison_type,
                    # Real percentile data from boot times
                    'base_perc_25': float(base_boot_metrics['perc_25']),
                    'base_perc_50': float(base_boot_metrics['perc_50']),
                    'base_perc_75': float(base_boot_metrics['perc_75']),
                    'base_perc_90': float(base_boot_metrics['perc_90']),
                    'base_perc_99': float(base_boot_metrics['perc_99']),
                    'compare_perc_25': float(compare_boot_metrics['perc_25']),
                    'compare_perc_50': float(compare_boot_metrics['perc_50']),
                    'compare_perc_75': float(compare_boot_metrics['perc_75']),
                    'compare_perc_90': float(compare_boot_metrics['perc_90']),
                    'compare_perc_99': float(compare_boot_metrics['perc_99'])
                }
                
                metrics_results.append(result)
            
            self.logger.info(f"Calculated metrics for {len(metrics_results)} bootup markers")

            return _build_result("success", metrics_results, f"Calculated {len(metrics_results)} bootup metrics")

        except Exception as e:
            self.logger.error(f"Error calculating bootup time metrics: {str(e)}", exc_info=True)
            return _build_result("error", [], f"Error: {str(e)}")
    
    def _get_bootup_markers(self, pipeline_parameters: Dict) -> List[str]:
        """
        Get list of bootup markers from configuration.
        
        Args:
            pipeline_parameters: Pipeline configuration parameters
            
        Returns:
            List of bootup marker names
        """
        # Default bootup markers based on SQL analysis
        default_markers = [
            'btime_cpenter', 'btime_cpexit', 'btime_eth', 'btime_laninit',
            'btime_mesh', 'btime_moca', 'btime_oprtnl', 'btime_wanup',
            'btime_wcpenter', 'btime_wcpexit', 'btime_webpa',
            'btime_wifibcast', 'btime_xhome'
        ]
        
        # Check if custom markers are configured
        params = pipeline_parameters.get('parameters', {})
        configured_markers = params.get('bootup_markers', default_markers)
        
        return configured_markers

    def _filter_day_data(
        self,
        raw_data: pd.DataFrame,
        target_date: Optional[pd.Timestamp],
        partner: Optional[str],
        penetration_filters: List[str],
        *,
        description: str = "day",
        allow_fallback: bool = True,
    ) -> pd.DataFrame:
        if raw_data is None or raw_data.empty or target_date is None or pd.isna(target_date):
            self.logger.warning(
                "Bootup Time: Skipping %s filter due to missing data/date",
                description,
            )
            return pd.DataFrame()

        if 'metrics_date' not in raw_data.columns:
            self.logger.warning(
                "Bootup Time: metrics_date column missing while filtering %s",
                description,
            )
            return pd.DataFrame()

        df = raw_data.copy()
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

        if fallback_used:
            self.logger.warning(
                "[PENETRATION FALLBACK] Bootup Time using general_population rows for %s",
                description,
            )

        if filtered is None or filtered.empty:
            self.logger.warning(
                "Bootup Time: No rows after filtering %s slice",
                description,
            )
            return pd.DataFrame()

        self.logger.info(
            "Bootup Time: Penetration filter applied",
            extra={
                "description": description,
                "rows_before": len(df),
                "rows_after": len(filtered),
                "allowed_filters": penetration_filters,
                "fallback_used": fallback_used,
            },
        )

        self.logger.debug(
            "Bootup Time: %s slice rows=%s",
            description,
            len(filtered),
        )
        return filtered

    def _filter_historical_data(
        self,
        raw_data: pd.DataFrame,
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
            raw_data is None
            or raw_data.empty
            or anchor_date is None
            or pd.isna(anchor_date)
            or window_days is None
            or window_days <= 0
        ):
            return pd.DataFrame()

        if 'metrics_date' not in raw_data.columns:
            self.logger.warning(
                "Bootup Time: metrics_date column missing for %s window",
                description,
            )
            return pd.DataFrame()

        df = raw_data.copy()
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
                "Bootup Time: No rows found for %s window",
                description,
            )
            return pd.DataFrame()

        if fallback_used:
            self.logger.warning(
                "[PENETRATION FALLBACK] Bootup Time using general_population rows for %s window",
                description,
            )

        unique_days = filtered['metrics_date'].dt.normalize().nunique()
        self.logger.info(
            "Bootup Time: %s window summary",
            extra={
                "window_days": window_days,
                "rows": len(filtered),
                "unique_days": unique_days,
                "description": description,
                "allowed_filters": penetration_filters,
                "fallback_used": fallback_used,
            },
        )

        return filtered

    def _apply_partner_filter(self, df: pd.DataFrame, partner: Optional[str]) -> pd.DataFrame:
        if df is None or df.empty or not partner:
            return df

        partner_lower = partner.lower()
        mask = pd.Series(False, index=df.index)

        if 'partner' in df.columns:
            mask |= df['partner'].fillna('').str.lower() == partner_lower
        if 'attributes.partner' in df.columns:
            mask |= df['attributes.partner'].fillna('').str.lower() == partner_lower
        if 'attributes' in df.columns:
            mask |= df['attributes'].apply(
                lambda attr: isinstance(attr, dict) and str(attr.get('partner', '')).lower() == partner_lower
            )

        if mask.any():
            return df[mask]

        self.logger.warning(
            "Bootup Time: Partner filter removed all rows",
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
        if df is None or df.empty or not penetration_filters:
            return df, False

        fallback_used = False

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
                "Bootup Time: No xconf_group column while filtering %s",
                description,
            )
            return df, False

        filtered = df[xconf_values.isin(penetration_filters)]

        if filtered.empty and allow_fallback:
            available_groups = sorted(set(xconf_values.dropna()))
            if (
                available_groups
                and set(available_groups) == {'general_population'}
                and 'general_population' not in penetration_filters
            ):
                fallback_used = True
                filtered = df[xconf_values == 'general_population']

        return filtered, fallback_used

    def _get_marker_count(self, data: pd.DataFrame, version: str, marker: str) -> int:
        """
        Get affected count for a specific version and marker.
        
        Uses exact matching pattern from all_issues_error_compare.
        
        Args:
            data: DataFrame with columns ['version', 'code', 'count']
            version: Exact version string to match
            marker: Bootup marker name
            
        Returns:
            Total affected count
        """
        if data.empty:
            return 0
        
        # Validate required columns (legacy schema)
        # Note: SchemaTransformer outputs 'version' column, not 'all_fields'
        required_columns = ['version', 'code', 'count']
        for col in required_columns:
            if col not in data.columns:
                self.logger.error(f"Missing required column: {col}", extra={})
                return 0
        
        # Exact filtering like all_issues_error_compare
        filtered = data[
            (data['version'] == version) & 
            (data['code'] == marker)
        ]
        
        if filtered.empty:
            return 0
        
        # Sum the count column
        return int(filtered['count'].sum())
    
    def _get_base_marker_count_with_pre_release_logic(
        self,
        release_type: str,
        base_version: str,
        marker: str,
        base_day_data: Optional[pd.DataFrame],
        window_data: Optional[pd.DataFrame],
        base_version_date: Optional[datetime],
    ) -> int:
        """Determine base affected count with pre-release averaging when required."""

        if release_type == 'pre':
            if window_data is None or window_data.empty or base_version_date is None:
                self.logger.warning(
                    "PRE-RELEASE Bootup Time: Missing data for averaging",
                    extra={"marker": marker, "base_version": base_version},
                )
                return 0

            if 'version' not in window_data.columns or 'code' not in window_data.columns:
                self.logger.warning(
                    "PRE-RELEASE Bootup Time: Window data missing required columns",
                    extra={"marker": marker},
                )
                return 0

            base_data = window_data[
                (window_data['version'] == base_version)
                & (window_data['code'] == marker)
            ]

            if base_data.empty:
                self.logger.warning(
                    "PRE-RELEASE Bootup Time: No window rows for marker",
                    extra={"marker": marker, "base_version": base_version},
                )
                return 0

            if 'metrics_date' in base_data.columns:
                daily_counts = base_data.groupby(base_data['metrics_date'].dt.normalize())['count'].sum()
                avg_count = daily_counts.mean()
                self.logger.info(
                    "PRE-RELEASE Bootup Time: Averaged affected count",
                    extra={"marker": marker, "average": round(avg_count, 2), "days": len(daily_counts)},
                )
                return int(round(avg_count))

            total_count = base_data['count'].sum() if 'count' in base_data.columns else 0
            self.logger.warning(
                "PRE-RELEASE Bootup Time: metrics_date missing, using aggregate fallback",
                extra={"marker": marker, "total": total_count},
            )
            return int(total_count)

        if base_day_data is None or base_day_data.empty:
            return 0

        self.logger.debug(
            "Standard Bootup Time release type: using single-day count",
            extra={"marker": marker, "base_version": base_version},
        )
        return self._get_marker_count(base_day_data, base_version, marker)
    
    def _get_marker_boot_time(self, data: pd.DataFrame, version: str, marker: str) -> Dict[str, float]:
        """
        Get boot time metrics for a specific version and marker.
        
        Extracts the actual boot time values from metrics_average and percentile fields.
        
        Args:
            data: DataFrame with modern schema including metrics_average and percentile fields
            version: Exact version string to match
            marker: Bootup marker name
            
        Returns:
            Dict with boot time metrics (mean, median, percentiles)
        """
        if data.empty:
            self.logger.warning(f"Empty data provided to _get_marker_boot_time for {version}/{marker}", extra={})
            return {
                'mean_boot_time': 0.0,  # From metrics_average
                'median_boot_time': 0.0,  # From metrics_50_percentile
                'perc_25': 0.0,
                'perc_50': 0.0,
                'perc_75': 0.0,
                'perc_90': 0.0,
                'perc_99': 0.0
            }
        
        
        # For modern schema, data should have the percentile values directly
        # Check if we have the modern schema with nested structure
        if 'parameters' in data.columns:
            # Need to match by version in attributes
            filtered = data[data['attributes'].apply(lambda x: x.get('version') == version if isinstance(x, dict) else False)]
            
            if filtered.empty:
                self.logger.warning(f"No modern data found for version {version}", extra={})
                return {
                    'mean_boot_time': 0.0,  # From metrics_average
                    'median_boot_time': 0.0,  # From metrics_50_percentile
                    'perc_25': 0.0,
                    'perc_50': 0.0,
                    'perc_75': 0.0,
                    'perc_90': 0.0,
                    'perc_99': 0.0
                }
            
            # Extract from the first matching row's parameters
            for idx, row in filtered.iterrows():
                params = row.get('parameters', {})
                
                if isinstance(params, dict) and marker in params:
                    marker_data = params[marker]
                    if isinstance(marker_data, dict) and 'metrics' in marker_data:
                        metrics = marker_data['metrics']
                        
                        result = {
                            'mean_boot_time': float(metrics.get('metrics_average', 0.0)),  # Use metrics_average for mean
                            'median_boot_time': float(metrics.get('metrics_50_percentile', 0.0)),
                            'perc_25': float(metrics.get('metrics_25_percentile', 0.0)),
                            'perc_50': float(metrics.get('metrics_50_percentile', 0.0)),
                            'perc_75': float(metrics.get('metrics_75_percentile', 0.0)),
                            'perc_90': float(metrics.get('metrics_90_percentile', 0.0)),
                            'perc_99': float(metrics.get('metrics_99_percentile', 0.0))
                        }
                        self.logger.info(f"Extracted boot times from modern schema for {version}/{marker}: {result}", extra={})
                        return result
        
        # For legacy/flat schema, check if we have percentile columns and metrics_average
        percentile_columns = ['metrics_50_percentile', 'metrics_25_percentile', 
                            'metrics_75_percentile', 'metrics_90_percentile', 
                            'metrics_99_percentile']
        
        has_percentile_columns = all(col in data.columns for col in percentile_columns)
        has_metrics_average = 'metrics_average' in data.columns
        
        if has_percentile_columns or has_metrics_average:
            # Filter by version and marker
            # Handle schema variations - SchemaTransformer outputs 'version'
            version_filter = (data['version'] == version)
            marker_filter = (data['code'] == marker) if 'code' in data.columns else False
            
            if marker_filter is not False:
                filtered = data[version_filter & marker_filter]
            else:
                filtered = data[version_filter]
            
            
            if not filtered.empty:
                # Take the first row (should only be one per version/marker/date)
                row = filtered.iloc[0]
                
                result = {
                    'mean_boot_time': float(row.get('metrics_average', 0.0)),  # Use metrics_average for mean
                    'median_boot_time': float(row.get('metrics_50_percentile', 0.0)),
                    'perc_25': float(row.get('metrics_25_percentile', 0.0)),
                    'perc_50': float(row.get('metrics_50_percentile', 0.0)),
                    'perc_75': float(row.get('metrics_75_percentile', 0.0)),
                    'perc_90': float(row.get('metrics_90_percentile', 0.0)),
                    'perc_99': float(row.get('metrics_99_percentile', 0.0))
                }
                self.logger.info(f"Extracted boot times for {version}/{marker}: {result}", extra={})
                return result
            else:
                self.logger.warning(f"No data found after filtering for {version}/{marker}", extra={})
        else:
            self.logger.warning(f"Percentile columns not found in data. This indicates the data was not properly preserved during bulk fetch.", extra={})
        
        return {
            'mean_boot_time': 0.0,  # From metrics_average
            'median_boot_time': 0.0,  # From metrics_50_percentile
            'perc_25': 0.0,
            'perc_50': 0.0,
            'perc_75': 0.0,
            'perc_90': 0.0,
            'perc_99': 0.0
        }
    
    def _get_marker_count_from_modern(self, data: pd.DataFrame, version: str, marker: str) -> Dict[str, int]:
        """
        Get device count from modern schema data.
        
        Args:
            data: Modern schema DataFrame
            version: Version string to match
            marker: Bootup marker name
            
        Returns:
            Dict with device_count and total_reported
        """
        if data.empty:
            return {'device_count': 0, 'total_reported': 0}
        
        # Filter by version
        filtered = data[data['attributes'].apply(lambda x: x.get('version') == version if isinstance(x, dict) else False)]
        
        if filtered.empty:
            return {'device_count': 0, 'total_reported': 0}
        
        # Extract from parameters
        for _, row in filtered.iterrows():
            params = row.get('parameters', {})
            if isinstance(params, dict) and marker in params:
                marker_data = params[marker]
                if isinstance(marker_data, dict) and 'metrics' in marker_data:
                    metrics = marker_data['metrics']
                    return {
                        'device_count': int(metrics.get('device_reported', 0)),
                        'total_reported': int(metrics.get('total_reported', 0))
                    }
        
        return {'device_count': 0, 'total_reported': 0}
    
    def _calculate_historical_statistics(self, data: pd.DataFrame, version: str, 
                                       marker: str, total_devices: int) -> Dict[str, float]:
        """
        Calculate historical statistics for a specific version and marker.
        
        Args:
            data: Historical data DataFrame
            version: Version to calculate statistics for
            marker: Bootup marker
            total_devices: Total device count for percentage calculation
            
        Returns:
            Dictionary with moving average and standard deviation
        """
        if data.empty or total_devices == 0:
            return {'moving_average': 0.0, 'std_dev': 0.0}
        
        # Filter for specific version and marker
        filtered = data[
            (data['version'] == version) & 
            (data['code'] == marker)
        ]
        
        if filtered.empty:
            return {'moving_average': 0.0, 'std_dev': 0.0}
        
        # Group by day and calculate daily percentages
        daily_counts = filtered.groupby('metrics_date')['count'].sum()
        
        # Calculate percentage for each day
        daily_percentages = [(count / total_devices * 100) for count in daily_counts.values]
        
        if not daily_percentages:
            return {'moving_average': 0.0, 'std_dev': 0.0}
        
        # Calculate statistics
        moving_average = float(np.mean(daily_percentages))
        std_dev = float(np.std(daily_percentages)) if len(daily_percentages) > 1 else 0.0
        
        return {
            'moving_average': round(moving_average, 4),
            'std_dev': round(std_dev, 4)
        }
    
    def _calculate_historical_boot_statistics(self, data: pd.DataFrame, version: str, 
                                            marker: str) -> Dict[str, float]:
        """
        Calculate historical boot time statistics for a specific version and marker.
        
        Args:
            data: Historical data DataFrame
            version: Version to calculate statistics for
            marker: Bootup marker
            
        Returns:
            Dictionary with moving average and standard deviation of boot times
        """
        if data.empty:
            return {'moving_average': 0.0, 'std_dev': 0.0}
        
        # Collect boot times across all days
        daily_boot_times = []
        
        # Group by date to get daily mean boot times (from metrics_average)
        for date in data['metrics_date'].unique():
            daily_data = data[data['metrics_date'] == date]
            boot_metrics = self._get_marker_boot_time(daily_data, version, marker)
            
            # Use mean_boot_time (from metrics_average) for 1:1 mapping
            if boot_metrics['mean_boot_time'] > 0:
                daily_boot_times.append(boot_metrics['mean_boot_time'])
        
        if not daily_boot_times:
            return {'moving_average': 0.0, 'std_dev': 0.0}
        
        # Calculate statistics on boot times (in seconds)
        moving_average = float(np.mean(daily_boot_times))
        std_dev = float(np.std(daily_boot_times)) if len(daily_boot_times) > 1 else 0.0
        
        return {
            'moving_average': round(moving_average, 2),  # Boot time in seconds
            'std_dev': round(std_dev, 2)  # Standard deviation in seconds
        }