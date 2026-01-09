"""
Data Load Average Metrics Calculator

This module calculates system load average metrics for the ATA system.
It categorizes load averages into ranges and computes percentage differences
between base and compare versions.
"""

from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime, timedelta
import re
import pandas as pd
import numpy as np

from shared.ATA.business_logic.base import BaseMetricsCalculator
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_utils import (
    build_penetration_filter_sets,
    normalize_penetration_values,
    filter_by_penetration,
    normalize_xconf_value,
)

from src.utils.logger import logger as powertools_logger, log_operation


class DataLoadAverageMetricsCalculator(BaseMetricsCalculator):
    """
    Calculates metrics for system load average analysis.
    
    This calculator:
    1. Categorizes load averages into predefined ranges
    2. Calculates device distribution across ranges
    3. Computes percentage differences between versions
    4. Provides historical statistics for trend analysis
    """
    
    def __init__(self, logger=None, connection_manager=None, data_fetcher=None):
        """
        Initialize the Data Load Average metrics calculator.

        Args:
            logger: Optional logger instance. If provided, overrides the Powertools logger from base class.
            connection_manager: Database connection manager
            data_fetcher: Database interface for fetching telemetry data
        """
        super().__init__()
        # Use provided logger or parent's Powertools logger from super().__init__()
        self.logger = logger or powertools_logger
        self.connection_manager = connection_manager
        self.data_fetcher = data_fetcher
        self.schema_transformer = SchemaTransformer()
        self.window_days = 15  # Default window, can be overridden

    # ------------------------------------------------------------------
    # calculate_metrics_separated - follows all_issues pattern exactly
    # ------------------------------------------------------------------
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
        release_type: str = None,
        affected_window_days: int = None,
        statistical_window_days: int = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        Calculate metrics using SEPARATED base and compare data.
        Data is already filtered by date and version in coordinator.
        
        This follows the all_issues_error_compare pattern exactly:
        - base_raw_data contains ONLY base version data (pre-filtered)
        - compare_raw_data contains ONLY compare version data (pre-filtered)
        - base_statistical_data contains base version data for 15-day statistics
        - NO version filtering needed - each DataFrame has only one version
        - NO date filtering needed - already done in coordinator
        """
        self.logger.info("Calculating metrics with SEPARATED base and compare data (all_issues pattern)", extra={})

        if pipeline_parameters is None:
            pipeline_parameters = {}

        # Set time windows
        if affected_window_days:
            self.affected_window_days = affected_window_days
        else:
            release_type = release_type or (vtc_entry.get("release_type", "post") if vtc_entry else "post")
            self.affected_window_days = 60 if release_type == "pre" else 1

        if statistical_window_days:
            self.statistical_window_days = statistical_window_days
        else:
            self.statistical_window_days = 15

        self.window_days = self.statistical_window_days

        self.logger.info(
            f"Time windows - Affected: {self.affected_window_days} days, "
            f"Statistical: {self.statistical_window_days} days"
        )

        # Validate required data
        if base_raw_data is None or compare_raw_data is None:
            self.logger.error("Missing required separated data: base_raw_data or compare_raw_data", extra={})
            return {"status": "no_data", "data": [], "message": "Missing separated data"}

        if base_raw_data.empty and compare_raw_data.empty:
            self.logger.warning("Both base and compare data are empty", extra={})
            return {"status": "no_data", "data": [], "message": "No data available"}

        # Convert dates
        base_version_date_ts = self._coerce_to_timestamp(base_version_date)
        compare_version_date_ts = self._coerce_to_timestamp(compare_version_date)
        compare_date_ts = self._coerce_to_timestamp(compare_date)

        self.logger.info(
            f"VERSION-SPECIFIC DATES: Base={base_version_date_ts}, Compare={compare_version_date_ts}"
        )

        # Extract device counts from VTC
        vtc_entry = vtc_entry or {}
        base_total_device_count = vtc_entry.get("base_total_device_count", 0)
        compare_total_device_count = vtc_entry.get("compare_total_device_count", 0)

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Zero device counts - base={base_total_device_count}, compare={compare_total_device_count}"
            )

        # Get load ranges from configuration
        load_ranges = self._get_load_ranges(pipeline_parameters)

        # Process base data - filter for Load_Average markers and categorize
        base_load_data = self._filter_load_average_data(base_raw_data) if not base_raw_data.empty else pd.DataFrame()
        base_categorized = self._categorize_load_averages(base_load_data, load_ranges) if not base_load_data.empty else pd.DataFrame()

        # Process compare data - filter for Load_Average markers and categorize
        compare_load_data = self._filter_load_average_data(compare_raw_data) if not compare_raw_data.empty else pd.DataFrame()
        compare_categorized = self._categorize_load_averages(compare_load_data, load_ranges) if not compare_load_data.empty else pd.DataFrame()

        # Process statistical data for historical stats
        statistical_load_data = pd.DataFrame()
        statistical_categorized = pd.DataFrame()
        if base_statistical_data is not None and not base_statistical_data.empty:
            statistical_load_data = self._filter_load_average_data(base_statistical_data)
            statistical_categorized = self._categorize_load_averages(statistical_load_data, load_ranges) if not statistical_load_data.empty else pd.DataFrame()

        self.logger.debug(
            f"Categorized data: base={len(base_categorized)}, compare={len(compare_categorized)}, statistical={len(statistical_categorized)}"
        )

        if base_categorized.empty and compare_categorized.empty:
            self.logger.warning("No categorized data available after load range mapping", extra={})
            return {"status": "no_data", "data": [], "message": "No load average data found"}

        # FIRST PASS: Calculate device counts for ALL ranges to get total affected
        # This allows percentages to sum to 100% across all load ranges
        base_range_counts = {}
        compare_range_counts = {}
        
        for load_range in load_ranges:
            range_label = load_range["label"]
            
            # Get base data for this range (use load_category column from _categorize_load_averages)
            base_range_data = base_categorized[base_categorized["load_category"] == range_label] if not base_categorized.empty else pd.DataFrame()
            compare_range_data = compare_categorized[compare_categorized["load_category"] == range_label] if not compare_categorized.empty else pd.DataFrame()
            
            # Calculate base device count
            if release_type == "pre" and not base_range_data.empty:
                base_count = self._calculate_pre_release_average(base_range_data, range_label)
            else:
                base_count = self._get_device_count(base_range_data)
            
            # Calculate compare device count (always single day)
            compare_count = self._get_device_count(compare_range_data)
            
            base_range_counts[range_label] = base_count
            compare_range_counts[range_label] = compare_count

        # Calculate total affected counts (sum of all ranges)
        base_total_affected = sum(base_range_counts.values())
        compare_total_affected = sum(compare_range_counts.values())
        
        self.logger.info(
            f"Total affected counts calculated: base_total_affected={base_total_affected}, "
            f"compare_total_affected={compare_total_affected}",
            extra={
                "base_range_counts": base_range_counts,
                "compare_range_counts": compare_range_counts,
            },
        )

        # SECOND PASS: Calculate full metrics using total_affected for percentages
        metrics_results = []
        for load_range in load_ranges:
            range_label = load_range["label"]
            metrics = self._calculate_range_metrics_separated(
                base_categorized=base_categorized,
                compare_categorized=compare_categorized,
                statistical_categorized=statistical_categorized,
                range_label=range_label,
                base_version=base_version,
                compare_version=compare_version,
                base_total_affected=base_total_affected,
                compare_total_affected=compare_total_affected,
                base_range_counts=base_range_counts,
                compare_range_counts=compare_range_counts,
                compare_date=compare_date_ts,
                partner=partner,
                vtc_entry=vtc_entry,
                release_type=release_type,
            )
            if metrics:
                metrics_results.append(metrics)

        if not metrics_results:
            self.logger.warning("No metrics calculated for any load range", extra={})
            return {"status": "no_data", "data": [], "message": "No metrics calculated"}

        return {
            "status": "success",
            "data": metrics_results,
            "analysis_settings": {
                "statistical_window_days": self.statistical_window_days,
                "affected_window_days": self.affected_window_days,
            },
            "calculation_mode": "separated",
            "data_separation": True,
        }

    def _calculate_range_metrics_separated(
        self,
        base_categorized: pd.DataFrame,
        compare_categorized: pd.DataFrame,
        statistical_categorized: pd.DataFrame,
        range_label: str,
        base_version: str,
        compare_version: str,
        base_total_affected: int,
        compare_total_affected: int,
        base_range_counts: Dict[str, int],
        compare_range_counts: Dict[str, int],
        compare_date: Optional[pd.Timestamp],
        partner: str,
        vtc_entry: Dict[str, Any],
        release_type: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Calculate metrics for a specific load range using SEPARATED data.
        
        Unlike _calculate_range_metrics, this method:
        - Does NOT filter by version (data is already separated)
        - Uses pre-filtered DataFrames from coordinator
        - Percentages are calculated as: marker_count / total_affected * 100
          (so all load ranges sum to 100%)
        """
        # Filter to this range category - NO version filtering needed
        base_range_data = base_categorized[base_categorized["load_category"] == range_label] if not base_categorized.empty else pd.DataFrame()
        compare_range_data = compare_categorized[compare_categorized["load_category"] == range_label] if not compare_categorized.empty else pd.DataFrame()
        statistical_range_data = statistical_categorized[statistical_categorized["load_category"] == range_label] if not statistical_categorized.empty else pd.DataFrame()

        self.logger.info(
            f"SEPARATED_METRICS: range='{range_label}' base_rows={len(base_range_data)} "
            f"compare_rows={len(compare_range_data)} statistical_rows={len(statistical_range_data)}"
        )

        if base_range_data.empty and compare_range_data.empty:
            self.logger.debug(f"No base or compare data for range '{range_label}'", extra={})
            return None

        # Use pre-calculated counts from first pass (avoids duplicate PRE averaging logs)
        base_device_count = base_range_counts.get(range_label, 0)
        compare_device_count = compare_range_counts.get(range_label, 0)

        # Calculate percentages using TOTAL AFFECTED (not VTC total_device_count)
        # This ensures all load ranges sum to 100%
        base_percentage = (base_device_count / base_total_affected * 100) if base_total_affected > 0 else 0.0
        compare_percentage = (compare_device_count / compare_total_affected * 100) if compare_total_affected > 0 else 0.0

        self.logger.debug(
            f"Percentage calculation for '{range_label}': "
            f"base={base_device_count}/{base_total_affected}={base_percentage:.2f}%, "
            f"compare={compare_device_count}/{compare_total_affected}={compare_percentage:.2f}%"
        )

        # Calculate percentage difference
        if base_percentage > 0:
            percentage_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
        else:
            percentage_diff = 100.0 if compare_percentage > 0 else 0.0

        # Calculate historical statistics from statistical data
        # Pass base_total_affected for consistent percentage calculation
        historical_stats = self._calculate_historical_statistics_separated(
            statistical_range_data, range_label, base_total_affected, compare_date, partner
        )

        analysis_date = self._timestamp_to_datetime(compare_date)

        return {
            "marker": range_label,
            "base_version": base_version,
            "compare_version": compare_version,
            "base_device_count": int(base_device_count),
            "compare_device_count": int(compare_device_count),
            "base_percentage": round(base_percentage, 4),
            "compare_percentage": round(compare_percentage, 4),
            "percentage_diff": round(percentage_diff, 4),
            "difference": round(percentage_diff, 4),
            "moving_average": round(historical_stats["moving_average"], 4),
            "standard_deviation": round(historical_stats["standard_deviation"], 4),
            "analysis_date": analysis_date,
            "partner": partner,
        }

    def _calculate_pre_release_average(self, data: pd.DataFrame, range_label: str) -> int:
        """
        Calculate average device count for pre-release across all days in data.
        
        Follows all_issues_error_compare pattern:
        1. Average COUNTS across days
        2. Percentage is calculated later from: avg_count / total_device_count * 100
        
        Returns:
            int: Averaged device count
        """
        if data.empty:
            return 0

        if "metrics_date" not in data.columns:
            return self._get_device_count(data)

        # Group by date and calculate daily device counts, then average
        daily_counts = data.groupby("metrics_date").apply(self._get_device_count)

        if daily_counts.empty:
            return 0

        avg_count = daily_counts.mean()
        total_count = daily_counts.sum()
        
        # Get date range for logging
        sorted_dates = sorted(daily_counts.index)
        start_date = sorted_dates[0].strftime("%Y-%m-%d") if hasattr(sorted_dates[0], "strftime") else str(sorted_dates[0])
        end_date = sorted_dates[-1].strftime("%Y-%m-%d") if hasattr(sorted_dates[-1], "strftime") else str(sorted_dates[-1])
        
        # Build daily counts breakdown for logging
        daily_breakdown = {
            (d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)): int(c)
            for d, c in daily_counts.items()
        }
        
        self.logger.info(
            f"[PRE-RELEASE] range='{range_label}' "
            f"date_range={start_date}_to_{end_date} "
            f"days_found={len(daily_counts)} "
            f"total_affected={int(total_count)} "
            f"avg_affected={avg_count:.2f}",
            extra={
                "range_label": range_label,
                "start_date": start_date,
                "end_date": end_date,
                "days_with_data": len(daily_counts),
                "total_affected_count": int(total_count),
                "avg_affected_count": round(avg_count, 2),
                "daily_counts": daily_breakdown,
            },
        )
        return int(round(avg_count))

    def _calculate_historical_statistics_separated(
        self,
        statistical_data: pd.DataFrame,
        range_label: str,
        base_total_device_count: int,
        compare_date: Optional[pd.Timestamp],
        partner: str,
    ) -> Dict[str, float]:
        """Calculate historical statistics from pre-separated statistical data."""
        if statistical_data.empty:
            return {"moving_average": 0.0, "standard_deviation": 0.0}

        try:
            # Calculate daily percentages
            daily_percentages = []

            if "metrics_date" in statistical_data.columns:
                for date in statistical_data["metrics_date"].unique():
                    day_data = statistical_data[statistical_data["metrics_date"] == date]
                    if not day_data.empty:
                        device_count = self._get_device_count(day_data)
                        percentage = (device_count / base_total_device_count * 100) if base_total_device_count > 0 else 0.0
                        if percentage > 0:
                            daily_percentages.append(percentage)
            else:
                # No date column - use single calculation
                device_count = self._get_device_count(statistical_data)
                percentage = (device_count / base_total_device_count * 100) if base_total_device_count > 0 else 0.0
                if percentage > 0:
                    daily_percentages.append(percentage)

            if daily_percentages:
                return {
                    "moving_average": np.mean(daily_percentages),
                    "standard_deviation": np.std(daily_percentages),
                }
            return {"moving_average": 0.0, "standard_deviation": 0.0}

        except Exception as e:
            self.logger.error(f"Error calculating historical statistics: {e}", extra={})
            return {"moving_average": 0.0, "standard_deviation": 0.0}

    def calculate_metrics(self, **kwargs) -> Dict[str, Any]:
        """
        Calculate load average metrics for base and compare versions.

        Args:
            **kwargs: Keyword arguments including:
                - raw_data: Daily metrics data (DataFrame or list)
                - base_version: Base firmware version
                - compare_version: Compare firmware version
                - base_version_date: Base version specific date for analysis
                - compare_version_date: Compare version specific date for analysis
                - compare_date: Analysis date
                - partner: Partner name
                - vtc_entry: VTC entry metadata
                - pipeline_parameters: Pipeline configuration parameters

        Returns:
            Dict with status and calculated metrics
        """
        try:
            # Extract parameters from kwargs
            raw_data = kwargs.get('raw_data')
            base_version = kwargs.get('base_version')
            compare_version = kwargs.get('compare_version')
            compare_date = self._coerce_to_timestamp(kwargs.get('compare_date'))
            base_version_date = self._coerce_to_timestamp(kwargs.get('base_version_date'))
            compare_version_date = self._coerce_to_timestamp(kwargs.get('compare_version_date'))
            partner = kwargs.get('partner')
            vtc_entry = kwargs.get('vtc_entry', {})
            pipeline_parameters = kwargs.get('pipeline_parameters') or {}
            if not isinstance(pipeline_parameters, dict):
                pipeline_parameters = {}

            strategy_metadata = pipeline_parameters.get('comparison_strategy_metadata') if pipeline_parameters else None

            penetration_state = self._resolve_penetration_filters(
                vtc_entry or {},
                pipeline_parameters,
                strategy_metadata,
            )
            base_penetration_filters = penetration_state['base_filters']
            compare_penetration_filters = penetration_state['compare_filters']
            effective_base_penetration = penetration_state['effective_base']
            effective_compare_penetration = penetration_state['effective_compare']
            penetration_prefiltered = penetration_state['prefiltered']

            base_marker_filters = self._build_marker_penetration_filters(
                base_penetration_filters,
                effective_base_penetration,
            )
            compare_marker_filters = self._build_marker_penetration_filters(
                compare_penetration_filters,
                effective_compare_penetration,
            )

            application_base_filters = base_marker_filters or base_penetration_filters
            application_compare_filters = compare_marker_filters or compare_penetration_filters

            self.logger.info(
                "Data Load Average: Penetration filter sets resolved",
                extra={
                    "base_filters": base_penetration_filters,
                    "compare_filters": compare_penetration_filters,
                    "effective_base": effective_base_penetration,
                    "effective_compare": effective_compare_penetration,
                },
            )

            if not pipeline_parameters:
                raise ValueError("pipeline_parameters are required for data_load_average metrics calculation")

            self.logger.info(f"Calculating data load average metrics for base: {base_version}, "
                           f"compare: {compare_version}, date: {compare_date}")

            if raw_data is not None:
                if isinstance(raw_data, pd.DataFrame):
                    version_counts = {}
                    if 'all_fields' in raw_data.columns:
                        version_counts = raw_data['all_fields'].value_counts().to_dict()
                    elif 'version' in raw_data.columns:
                        version_counts = raw_data['version'].value_counts().to_dict()

                    self.logger.warning(
                        "LoadAverage raw_data snapshot type=dataframe shape=%s version_counts=%s columns=%s",
                        raw_data.shape,
                        version_counts,
                        list(raw_data.columns),
                    )
                elif isinstance(raw_data, list):
                    sample_keys = list(raw_data[0].keys()) if raw_data else []
                    self.logger.warning(
                        "LoadAverage raw_data snapshot type=list len=%s sample_keys=%s",
                        len(raw_data),
                        sample_keys,
                    )

            # Resolve version-specific dates with fallback to compare_date
            # datetime already imported at top of file - no need to re-import
            if base_version_date is None and vtc_entry:
                base_version_date = self._coerce_to_timestamp(vtc_entry.get('base_version_date'))

            if compare_version_date is None and vtc_entry:
                compare_version_date = self._coerce_to_timestamp(vtc_entry.get('compare_version_date'))

            if base_version_date is None:
                base_version_date = compare_date

            if compare_version_date is None:
                compare_version_date = compare_date

            # Extract time windows from pipeline parameters if provided
            release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
            temporal_config = pipeline_parameters.get('comparison_temporal_config')
            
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
            
            # Handle empty or missing data
            if raw_data is None or (isinstance(raw_data, pd.DataFrame) and raw_data.empty) or \
               (isinstance(raw_data, list) and not raw_data):
                self.logger.warning("No raw data provided for metrics calculation", extra={})
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "No data available for analysis"
                }
            
            # Convert to DataFrame if needed
            raw_docs: List[Dict[str, Any]] = []

            if isinstance(raw_data, list):
                raw_docs = raw_data
                df = pd.DataFrame(raw_data)
            elif isinstance(raw_data, pd.DataFrame):
                raw_docs = raw_data.to_dict('records')
                df = raw_data
                if self.logger:
                    sample = raw_data[['all_fields', 'code', 'metrics_date']].head(5).to_dict('records') if {'all_fields', 'code', 'metrics_date'}.issubset(raw_data.columns) else raw_data.head(5).to_dict('records')
                    self.logger.debug("LoadAverage raw_data rows sample=%s", sample)
            elif raw_data is not None:
                raw_docs = list(raw_data)
                df = pd.DataFrame(raw_data)
            else:
                df = raw_data
                
            # Detect and transform schema
            schema_type = self.schema_transformer._detect_schema_type(df)
            self.logger.debug(f"Detected schema type: {schema_type}", extra={})
            
            if schema_type == "modern":
                df = self.schema_transformer._transform_modern_to_legacy_schema(df)
            elif schema_type == "hierarchical":
                # For hierarchical data, we need to handle it differently
                daily_metrics_docs = df.to_dict('records')
                df = self.schema_transformer.flatten_hierarchical_data(daily_metrics_docs)

            marker_rows_df = self._extract_marker_rows(raw_docs)

            partner_normalized = partner.lower() if isinstance(partner, str) else None

            extra_rows_appended = False
            if self.data_fetcher:
                version_requests = []
                if base_version:
                    version_requests.append((base_version, base_marker_filters))
                if compare_version:
                    version_requests.append((compare_version, compare_marker_filters))

                extra_marker_rows = self._fetch_marker_rows_from_source(
                    version_requests=version_requests,
                    target_dates=[base_version_date, compare_version_date, compare_date],
                    partner=partner,
                )

                if not extra_marker_rows.empty:
                    extra_marker_rows = self._apply_version_penetration_filters(
                        extra_marker_rows,
                        base_version,
                        compare_version,
                        application_base_filters,
                        application_compare_filters,
                        partner_normalized,
                    )
                    marker_rows_df = (
                        pd.concat([marker_rows_df, extra_marker_rows], ignore_index=True, sort=False)
                        if not marker_rows_df.empty
                        else extra_marker_rows
                    )
                    extra_rows_appended = True
            if not marker_rows_df.empty:
                if self.logger:
                    self.logger.debug(
                        "LoadAverage marker rows fetched=%s", len(marker_rows_df)
                    )
                df = pd.concat([df, marker_rows_df], ignore_index=True, sort=False)
                if 'metric_path' not in df.columns:
                    df['metric_path'] = df.get('code')
                else:
                    df['metric_path'] = df['metric_path'].fillna(df.get('code'))
                dedupe_cols = [col for col in ['all_fields', 'version'] if col in df.columns]
                dedupe_cols.extend(['metrics_date', 'metric_path'])
                if self.logger:
                    self.logger.debug(
                        "LoadAverage dedupe before=%s columns=%s",
                        len(df),
                        dedupe_cols,
                    )
                df = df.drop_duplicates(subset=dedupe_cols, keep='first')
                if self.logger:
                    self.logger.debug(
                        "LoadAverage dedupe after=%s", len(df)
                    )

            if 'metrics_date' in df.columns:
                df['metrics_date'] = pd.to_datetime(df['metrics_date'], errors='coerce')
                df = df[df['metrics_date'].notna()]

            df = self._apply_version_penetration_filters(
                df,
                base_version,
                compare_version,
                application_base_filters,
                application_compare_filters,
                partner_normalized,
            )

            if penetration_prefiltered:
                self.logger.debug(
                    "Data Load Average: Coordinator pre-filter detected; calculator enforcement completed",
                    extra={
                        "vtc_id": vtc_entry.get('_id'),
                        "base_filters": base_penetration_filters,
                        "compare_filters": compare_penetration_filters,
                    },
                )

            if df.empty:
                self.logger.warning(
                    "Data Load Average: No rows available after applying penetration filters",
                    extra={
                        "base_filters": base_penetration_filters,
                        "compare_filters": compare_penetration_filters,
                    },
                )
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "No penetration-matched data available for analysis",
                }

            if self.logger and compare_version and 'all_fields' in df.columns:
                compare_count = (df['all_fields'] == compare_version).sum()
                self.logger.debug("LoadAverage post-prepare compare row count=%s", compare_count)
                
            # Extract load ranges from configuration
            load_ranges = self._get_load_ranges(pipeline_parameters)
            
            # Filter for Load_Average marker data
            load_data = self._filter_load_average_data(df)
            
            if load_data.empty:
                self.logger.warning("No Load_Average marker data found", extra={})
                return {
                    "status": "no_data", 
                    "data": [],
                    "message": "No Load_Average data found for analysis"
                }

            if self.logger:
                sample = load_data[['all_fields', 'code', 'metrics_date', 'count', 'total_devices']].to_dict('records') if {'all_fields', 'code', 'metrics_date'}.issubset(load_data.columns) else load_data.head().to_dict('records')
                self.logger.debug("LoadAverage load_data sample=%s", sample)
            
            # Categorize load averages into ranges
            categorized_data = self._categorize_load_averages(load_data, load_ranges)

            if categorized_data.empty:
                self.logger.warning("No categorized data available after load range mapping", extra={})
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "No categorized load data available for analysis"
                }

            if self.logger:
                sample_categorized = categorized_data[['all_fields', 'code', 'load_category', 'metrics_date']].head(5).to_dict('records') if {'all_fields', 'code', 'load_category', 'metrics_date'}.issubset(categorized_data.columns) else categorized_data.head(5).to_dict('records')
                self.logger.debug("LoadAverage categorized sample=%s", sample_categorized)

            version_col = None
            if 'all_fields' in categorized_data.columns:
                version_col = 'all_fields'
            elif 'version' in categorized_data.columns:
                version_col = 'version'

            if not version_col:
                self.logger.error(
                    "No version column found in categorized dataset", extra={"columns": list(categorized_data.columns)[:10]}
                )
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "Version columns unavailable for analysis"
                }

            target_versions = [v for v in [base_version, compare_version] if v]
            if target_versions:
                self.logger.info(
                    "LoadAverage version filter input versions=%s unique_values=%s",
                    target_versions,
                    categorized_data[version_col].dropna().unique().tolist(),
                )
                before_version_filter = len(categorized_data)
                categorized_data = categorized_data[categorized_data[version_col].isin(target_versions)]
                self.logger.debug(
                    "Filtered categorized data to base/compare versions",
                    extra={
                        "versions": target_versions,
                        "before": before_version_filter,
                        "after": len(categorized_data)
                    }
                )

            if self.logger and not categorized_data.empty:
                summary = (
                    categorized_data.groupby([version_col, 'load_category'])['device_reported']
                    .sum()
                    .to_dict()
                    if 'device_reported' in categorized_data.columns and 'load_category' in categorized_data.columns
                    else categorized_data.groupby([version_col, 'load_category']).size().to_dict()
                )
                self.logger.debug("LoadAverage categorized summary %s", summary)

            if categorized_data.empty:
                self.logger.warning("No data found for requested base/compare versions after filtering", extra={})
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "No version-matched data available for analysis"
                }

            # Calculate metrics for each load range
            metrics_results = []
            for load_range in load_ranges:
                range_label = load_range['label']
                metrics = self._calculate_range_metrics(
                    categorized_data, range_label, base_version, 
                    compare_version, compare_date, partner, vtc_entry,
                    base_version_date, compare_version_date
                )
                if metrics:
                    metrics_results.append(metrics)
                    
            return {
                "status": "success",
                "data": metrics_results,
                "analysis_settings": {
                    "statistical_window_days": getattr(self, 'statistical_window_days', self.window_days),
                    "affected_window_days": getattr(self, 'affected_window_days', None),
                    "temporal_config": temporal_config
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": pipeline_parameters.get('comparison_type', 'Date Wise Comparison')
            }
            
        except Exception as e:
            self.logger.error(f"Error calculating data load average metrics: {str(e)}")
            return {
                "status": "error",
                "data": [],
                "message": f"Error calculating metrics: {str(e)}"
            }
    
    def _get_load_ranges(self, pipeline_parameters: Dict) -> List[Dict]:
        """Extract load ranges from pipeline configuration."""
        if pipeline_parameters and 'parameters' in pipeline_parameters:
            config_params = pipeline_parameters['parameters']
            if 'load_ranges' in config_params:
                return config_params['load_ranges']
                
        # Default load ranges if not configured
        return [
            {"min": 0, "max": 1, "label": "System Load Average 0-1"},
            {"min": 1, "max": 2, "label": "System Load Average 1-2"},
            {"min": 2, "max": 3, "label": "System Load Average 2-3"},
            {"min": 3, "max": 4, "label": "System Load Average 3-4"},
            {"min": 4, "max": None, "label": "System Load Average 4+"}
        ]
    
    def _filter_load_average_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Filter dataframe for Load_Average marker data."""
        mask = pd.Series(False, index=df.index)

        if 'metric_path' in df.columns:
            normalized_metric_path = df['metric_path'].astype(str).str.replace('_', ' ', regex=False)
            mask = mask | normalized_metric_path.str.contains('system load average', case=False, na=False)

        if 'code' in df.columns:
            normalized_code = df['code'].astype(str).str.replace('_', ' ', regex=False)
            mask = mask | normalized_code.str.contains('system load average', case=False, na=False)

        if not mask.any():
            self.logger.warning("Neither metric_path nor code columns contained System Load Average entries", extra={})
            return pd.DataFrame()

        return df[mask]
    
    def _categorize_load_averages(self, df: pd.DataFrame, load_ranges: List[Dict]) -> pd.DataFrame:
        """
        Categorize load average values into defined ranges.
        
        This mimics the SQL CASE statement logic that assigns each device's
        load average to a specific range category.
        """
        if df.empty:
            return df

        df = df.copy()

        label_map = {
            self._normalize_label(range_def.get('label')): range_def.get('label')
            for range_def in load_ranges
            if range_def.get('label')
        }

        if not label_map:
            self.logger.error("No load range labels configured for data_load_average", extra={})
            return pd.DataFrame()

        candidate_columns = [col for col in ['metric_path', 'code', 'parameter', 'marker'] if col in df.columns]
        if not candidate_columns:
            self.logger.warning("No columns with load range identifiers found in dataset", extra={})
            return pd.DataFrame()

        df['__raw_label__'] = df[candidate_columns].apply(self._first_non_empty_value, axis=1)
        df['load_category'] = df['__raw_label__'].apply(
            lambda value: label_map.get(self._normalize_label(value)) if isinstance(value, str) else None
        )

        categorized = df[df['load_category'].notna()].copy()
        dropped_rows = len(df) - len(categorized)
        if dropped_rows:
            self.logger.debug(f"Dropped {dropped_rows} rows with unmatched load range labels", extra={})

        return categorized.drop(columns=['__raw_label__'], errors='ignore')
    
    def _calculate_range_metrics(
        self,
        df: pd.DataFrame,
        range_label: str,
        base_version: str,
        compare_version: str,
        compare_date: Optional[pd.Timestamp],
        partner: str,
        vtc_entry: Optional[Dict] = None,
        base_version_date: Optional[pd.Timestamp] = None,
        compare_version_date: Optional[pd.Timestamp] = None,
    ) -> Optional[Dict]:
        """Calculate metrics for a specific load range category."""

        range_data = df[df['load_category'] == range_label].copy()
        if range_data.empty:
            self.logger.debug(f"No data for range {range_label}", extra={})
            return None

        version_col = 'all_fields' if 'all_fields' in range_data.columns else 'version'
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        base_slice = range_data[range_data[version_col] == base_version].copy()
        compare_slice = range_data[range_data[version_col] == compare_version].copy()
        
        # Log what versions are in range_data vs what we're looking for
        range_versions = range_data[version_col].unique().tolist() if version_col in range_data.columns else []
        self.logger.info(
            f"VERSION_MATCH: range='{range_label}' looking_for_base='{base_version}' looking_for_compare='{compare_version}' "
            f"available_versions={range_versions} base_slice_rows={len(base_slice)} compare_slice_rows={len(compare_slice)}"
        )

        if self.logger:
            base_dates = []
            compare_dates = []
            if 'metrics_date' in base_slice.columns:
                base_dates = [str(value) for value in sorted(base_slice['metrics_date'].dropna().unique())]
            if 'metrics_date' in compare_slice.columns:
                compare_dates = [str(value) for value in sorted(compare_slice['metrics_date'].dropna().unique())]

            self.logger.warning(
                "LoadAverage pre-date filter range=%s base_rows=%s compare_rows=%s base_dates=%s compare_dates=%s",
                range_label,
                len(base_slice),
                len(compare_slice),
                base_dates,
                compare_dates,
            )

        if base_slice.empty and compare_slice.empty:
            self.logger.debug(
                "No base or compare data available for range", extra={"range_label": range_label}
            )
            return None

        # Log diagnostic info about what data is available
        self.logger.info(
            f"DIAGNOSTIC: range='{range_label}' base_slice_rows={len(base_slice)} compare_slice_rows={len(compare_slice)} "
            f"base_version_date={base_version_date} compare_version_date={compare_version_date} compare_date={compare_date}"
        )
        if not base_slice.empty and 'metrics_date' in base_slice.columns:
            self.logger.info(
                f"DIAGNOSTIC: base_slice dates={sorted([str(d) for d in base_slice['metrics_date'].unique()])}"
            )
        
        # For post release: DON'T filter base_slice by date here
        # The device count calculation happens in _get_base_device_count_with_pre_release_logic
        # which receives range_data (not base_slice) and does its own filtering

        target_compare_date = compare_version_date or compare_date
        if self.logger:
            self.logger.warning(
                "LoadAverage target dates range=%s base=%s compare=%s base_type=%s compare_type=%s",
                range_label,
                target_base_date,
                target_compare_date,
                type(target_base_date).__name__ if target_base_date is not None else None,
                type(target_compare_date).__name__ if target_compare_date is not None else None,
            )
        if 'metrics_date' in compare_slice.columns and target_compare_date is not None:
            compare_slice = compare_slice[compare_slice['metrics_date'] == target_compare_date]

        if base_slice.empty and release_type != 'pre':
            self.logger.warning(
                "Base slice empty after date filtering",
                extra={
                    "range_label": range_label,
                    "base_version": base_version,
                    "target_base_date": target_base_date.isoformat() if target_base_date is not None else None,
                },
            )

        base_device_count = self._get_base_device_count_with_pre_release_logic(
            df,
            range_data,
            base_version,
            range_label,
            base_version_date,
            compare_date,
            vtc_entry,
        )
        base_total_devices = int((vtc_entry or {}).get('base_total_device_count') or 0)
        if base_total_devices == 0:
            self.logger.warning(
                "Data Load Average: Base total devices unavailable in VTC",
                extra={
                    "range_label": range_label,
                    "base_version": base_version,
                },
            )
        base_percentage = (base_device_count / base_total_devices * 100) if base_total_devices > 0 else 0

        if compare_slice.empty:
            self.logger.warning(
                "Compare slice empty after date filtering",
                extra={
                    "range_label": range_label,
                    "compare_version": compare_version,
                    "target_compare_date": target_compare_date.isoformat() if target_compare_date is not None else None,
                },
            )

        compare_device_count = self._get_device_count(compare_slice)
        if self.logger:
            self.logger.debug(
                "LoadAverage compare slice stats range=%s counts=%s totals=%s",
                range_label,
                compare_slice['count'].sum() if 'count' in compare_slice.columns else None,
                compare_slice['total_devices'].max() if 'total_devices' in compare_slice.columns else None,
            )
        compare_total_devices = int((vtc_entry or {}).get('compare_total_device_count') or 0)
        if compare_total_devices == 0:
            self.logger.warning(
                "Data Load Average: Compare total devices unavailable in VTC",
                extra={
                    "range_label": range_label,
                    "compare_version": compare_version,
                },
            )
        compare_percentage = self._get_percentage_with_priority(
            compare_slice, compare_device_count, compare_total_devices, compare_version, range_label
        )

        if base_percentage > 0:
            percentage_diff = ((compare_percentage - base_percentage) / base_percentage) * 100
        else:
            percentage_diff = 100.0 if compare_percentage > 0 else 0.0

        history_anchor = compare_date or target_compare_date or target_base_date
        historical_stats = self._calculate_historical_statistics(
            df, range_label, base_version, history_anchor, partner, vtc_entry
        )

        analysis_date = self._timestamp_to_datetime(compare_date or target_compare_date)

        return {
            "marker": range_label,
            "base_version": base_version,
            "compare_version": compare_version,
            "base_device_count": int(base_device_count),
            "compare_device_count": int(compare_device_count),
            "base_percentage": round(base_percentage, 4),
            "compare_percentage": round(compare_percentage, 4),
            "percentage_diff": round(percentage_diff, 4),
            "difference": round(percentage_diff, 4),
            "moving_average": round(historical_stats['moving_average'], 4),
            "standard_deviation": round(historical_stats['standard_deviation'], 4),
            "analysis_date": analysis_date,
            "partner": partner,
        }
    
    def _get_base_device_count_with_pre_release_logic(
        self,
        all_data: pd.DataFrame,
        range_data: pd.DataFrame,
        base_version: str,
        range_label: str,
        base_version_date: Optional[pd.Timestamp],
        compare_date: Optional[pd.Timestamp],
        vtc_entry: Dict = None,
    ) -> int:
        """
        Get base device count with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        
        Args:
            all_data: Complete DataFrame with all days of data
            range_data: DataFrame filtered to just the range data
            base_version: Base version identifier
            range_label: Load range label
            compare_date: Comparison date
            vtc_entry: VTC entry that may contain release_type
            
        Returns:
            int: Average device count for pre-releases, or single-day count for others
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

        version_col = 'all_fields' if 'all_fields' in all_data.columns else 'version'
        compare_date_ts = self._coerce_to_timestamp(compare_date)
        base_version_date_ts = self._coerce_to_timestamp(base_version_date)

        if release_type == 'pre':
            # For pre-releases: use AVERAGE across affected window days
            affected_window_days = getattr(self, 'affected_window_days', 60)
            self.logger.info(f"PRE-RELEASE detected: Calculating Data Load Average base device count using averaging for range '{range_label}' over {affected_window_days} days", extra={})

            # Filter data to the affected time window
            if 'metrics_date' in all_data.columns:
                # datetime and timedelta already imported at top of file - no need to re-import
                anchor_date = compare_date_ts or base_version_date_ts
                if anchor_date is None:
                    filtered_data = all_data
                else:
                    window_start = anchor_date - timedelta(days=affected_window_days)
                    filtered_data = all_data[
                        (all_data['metrics_date'] >= window_start) &
                        (all_data['metrics_date'] <= anchor_date)
                    ]
            else:
                filtered_data = all_data

            # Get base version data for this load category within the time window
            base_data = filtered_data[(filtered_data[version_col] == base_version) & (filtered_data['load_category'] == range_label)]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' and range '{range_label}' in Data Load Average pre-release averaging", extra={})
                return 0
            
            # Group by date and sum device counts, then take average
            if 'metrics_date' in base_data.columns:
                daily_counts = base_data.groupby('metrics_date').apply(self._get_device_count)
                avg_count = daily_counts.mean()
                self.logger.info(f"PRE-RELEASE Data Load Average: Range '{range_label}' - Average device count = {avg_count:.2f} (from {len(daily_counts)} days)")
                return int(round(avg_count))
            else:
                # Fallback if metrics_date not available
                total_count = self._get_device_count(base_data)
                num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                avg_count = total_count / max(num_days, 1)
                self.logger.info(f"PRE-RELEASE Data Load Average: Range '{range_label}' - Average device count = {avg_count:.2f} (estimated from {num_days} days)")
                return int(round(avg_count))
        else:
            # Standard logic: use only single-day device count for range
            base_data = range_data[range_data[version_col] == base_version]
            target_base_date = base_version_date_ts or compare_date_ts
            
            self.logger.info(
                f"POST release base count: range='{range_label}' base_rows={len(base_data)} "
                f"target_date={target_base_date} base_dates={sorted(base_data['metrics_date'].unique().tolist()) if 'metrics_date' in base_data.columns and not base_data.empty else []}"
            )
            
            if target_base_date is not None and 'metrics_date' in base_data.columns and not base_data.empty:
                # Log date comparison details for debugging
                sample_date = base_data['metrics_date'].iloc[0] if len(base_data) > 0 else None
                self.logger.info(
                    f"DATE_COMPARE: target_base_date={target_base_date} type={type(target_base_date).__name__} "
                    f"sample_metrics_date={sample_date} type={type(sample_date).__name__ if sample_date is not None else None}"
                )
                base_data = base_data[base_data['metrics_date'] == target_base_date]
                self.logger.info(
                    f"POST release base count after date filter: range='{range_label}' rows={len(base_data)}"
                )
            return self._get_device_count(base_data)
    
    def _get_device_count(self, df: pd.DataFrame) -> int:
        """Get device count from dataframe."""
        if df.empty:
            return 0

        if 'device_reported' in df.columns and df['device_reported'].notna().any():
            return int(pd.to_numeric(df['device_reported'], errors='coerce').fillna(0).sum())
        if 'count' in df.columns and df['count'].notna().any():
            return int(pd.to_numeric(df['count'], errors='coerce').fillna(0).sum())
        if 'mac_count' in df.columns and df['mac_count'].notna().any():
            return int(pd.to_numeric(df['mac_count'], errors='coerce').fillna(0).sum())
        return 0
            
    def _get_percentage_with_priority(self, df: pd.DataFrame, device_count: int, total_devices: int, version: str, range_label: str) -> float:
        """
        Get percentage with metrics_average priority.
        
        Prioritizes metrics_average field when available, falls back to count calculation.
        
        Args:
            df: DataFrame with version data
            device_count: Device count for fallback calculation
            total_devices: Total device count for fallback calculation
            version: Version identifier for logging
            range_label: Range label for logging
            
        Returns:
            Percentage value (0-100 scale)
        """
        if df.empty:
            return 0.0
        
        # Check if metrics_average is available
        if 'metrics_average' in df.columns and not df['metrics_average'].isnull().all():
            # Use metrics_average directly (already in 0-100 scale)
            percentage = float(df['metrics_average'].mean())
            self.logger.debug(f"Data Load Average: Using metrics_average for {version} range '{range_label}': {percentage:.4f}%", extra={})
            return percentage
        else:
            # Fallback: calculate from counts
            percentage = (device_count / total_devices * 100) if total_devices > 0 else 0.0
            self.logger.debug(f"Data Load Average: Calculated from counts for {version} range '{range_label}': {percentage:.4f}%", extra={})
            return percentage
    
    def _calculate_historical_statistics(
        self,
        df: pd.DataFrame,
        range_label: str,
        base_version: str,
        compare_date: Optional[Any],
        partner: str,
        vtc_entry: Optional[Dict[str, Any]],
    ) -> Dict[str, float]:
        """
        Calculate 15-day moving average and standard deviation for historical analysis.
        """
        try:
            end_date_ts = self._coerce_to_timestamp(compare_date)
            if end_date_ts is None:
                return {"moving_average": 0.0, "standard_deviation": 0.0}

            start_date = end_date_ts - timedelta(days=self.window_days)

            # Adaptive column mapping (following CIR pattern)
            version_col = 'all_fields' if 'all_fields' in df.columns else 'version'
            partner_col = 'partner' if 'partner' in df.columns else 'attributes.partner'

            # Filter historical data
            if partner_col == 'partner':
                historical_data = df[
                    (df[version_col] == base_version) &
                    (df['partner'].str.lower() == partner.lower()) &
                    (df['load_category'] == range_label) &
                    (df['metrics_date'] >= start_date) &
                    (df['metrics_date'] <= end_date_ts)
                ]
            else:
                # For modern schema, partner might be nested
                historical_data = df[
                    (df[version_col] == base_version) &
                    (df['load_category'] == range_label) &
                    (df['metrics_date'] >= start_date) &
                    (df['metrics_date'] <= end_date_ts)
                ]
            
            if historical_data.empty:
                return {"moving_average": 0.0, "standard_deviation": 0.0}
                
            vtc_total_devices = int((vtc_entry or {}).get('base_total_device_count') or 0)

            # Calculate daily percentages
            daily_percentages = []
            for date in pd.date_range(start_date, end_date_ts):
                day_data = historical_data[historical_data['metrics_date'] == date]
                if not day_data.empty:
                    device_count = self._get_device_count(day_data)
                    total_devices = vtc_total_devices
                    # Use metrics_average if available, otherwise calculate from counts
                    percentage = self._get_percentage_with_priority(
                        day_data, device_count, total_devices, base_version, f"{range_label}_historical"
                    )
                    if percentage > 0:
                        daily_percentages.append(percentage)
                        
            if daily_percentages:
                return {
                    "moving_average": np.mean(daily_percentages),
                    "standard_deviation": np.std(daily_percentages)
                }
            else:
                return {"moving_average": 0.0, "standard_deviation": 0.0}
                
        except Exception as e:
            self.logger.error(f"Error calculating historical statistics: {str(e)}")
            return {"moving_average": 0.0, "standard_deviation": 0.0}

    def _extract_marker_rows(self, raw_docs: List[Dict[str, Any]]) -> pd.DataFrame:
        if not raw_docs:
            return pd.DataFrame()

        marker_rows: List[Dict[str, Any]] = []

        for doc in raw_docs:
            try:
                parameters = doc.get('parameters', {})
                if not isinstance(parameters, dict) or not parameters:
                    continue

                attributes = doc.get('attributes', {}) if isinstance(doc.get('attributes'), dict) else {}
                version = (
                    attributes.get('imageName')
                    or attributes.get('version')
                    or doc.get('version')
                    or doc.get('all_fields')
                )
                if not version:
                    continue

                metrics_date = doc.get('metrics_date') or doc.get('insert_day')
                xconf_group = doc.get('xconf_group')
                partner = attributes.get('partner') or doc.get('partner')
                feature = doc.get('feature')

                for payload in parameters.values():
                    if not isinstance(payload, dict):
                        continue

                    markers = payload.get('marker')
                    if not markers:
                        continue

                    aggregate_metrics = payload.get('metrics', {}) if isinstance(payload.get('metrics'), dict) else {}
                    aggregate_total = (
                        aggregate_metrics.get('total_reported')
                        or aggregate_metrics.get('total_device_count')
                        or aggregate_metrics.get('total_devices')
                    )

                    for marker in markers:
                        if not isinstance(marker, dict):
                            continue

                        marker_label = marker.get('parameter')
                        if not marker_label:
                            continue

                        metrics = marker.get('metrics', {}) if isinstance(marker.get('metrics'), dict) else {}

                        marker_rows.append(
                            {
                                'all_fields': version,
                                'version': version,
                                'metrics_date': metrics_date,
                                'partner': partner.lower() if isinstance(partner, str) else partner,
                                'feature': feature,
                                'xconf_group': xconf_group,
                                'metric_path': marker_label,
                                'metric_level': 'marker',
                                'metric_name': marker_label,
                                'code': marker_label,
                                'device_reported': metrics.get('device_reported', 0),
                                'total_reported': metrics.get('total_reported', aggregate_total or 0),
                                'total_device_count': metrics.get('total_reported', aggregate_total or 0),
                                'metrics_average': metrics.get('metrics_average'),
                                'metrics_percentage': metrics.get('metrics_percentage'),
                            }
                        )
            except Exception as exc:
                self.logger.debug(f"Failed to extract marker rows from document: {exc}", extra={})
                continue

        if not marker_rows:
            return pd.DataFrame()

        return pd.DataFrame(marker_rows)

    def _resolve_penetration_filters(
        self,
        vtc_entry: Dict[str, Any],
        pipeline_parameters: Optional[Dict[str, Any]],
        strategy_metadata: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Resolve penetration filters and whether data was pre-filtered upstream."""

        vtc_entry = vtc_entry or {}
        pipeline_parameters = pipeline_parameters or {}

        if vtc_entry.get('_dla_penetration_prefiltered'):
            base_filters = list(
                vtc_entry.get('_resolved_base_penetrations')
                or vtc_entry.get('_dla_base_filters')
                or []
            )
            compare_filters = list(
                vtc_entry.get('_resolved_compare_penetrations')
                or vtc_entry.get('_dla_compare_filters')
                or base_filters
            )
            return {
                'base_filters': base_filters,
                'compare_filters': compare_filters or base_filters,
                'effective_base': base_filters[0] if base_filters else None,
                'effective_compare': compare_filters[0] if compare_filters else None,
                'prefiltered': True,
            }

        penetration_context = build_penetration_filter_sets(vtc_entry, strategy_metadata)
        base_filters = list(penetration_context.get('base_filters', []) or [])
        compare_filters = list(penetration_context.get('compare_filters', base_filters) or base_filters)

        return {
            'base_filters': base_filters,
            'compare_filters': compare_filters,
            'effective_base': penetration_context.get('effective_base_penetration'),
            'effective_compare': penetration_context.get('effective_compare_penetration'),
            'prefiltered': False,
        }

    def _fetch_marker_rows_from_source(
        self,
        version_requests: List[Tuple[Optional[str], Optional[List[str]]]],
        target_dates: List[Optional[pd.Timestamp]],
        partner: Optional[str],
    ) -> pd.DataFrame:
        if not self.data_fetcher:
            return pd.DataFrame()

        clean_requests = [
            (version, filters)
            for version, filters in version_requests
            if isinstance(version, str) and version
        ]
        if not clean_requests:
            return pd.DataFrame()

        date_candidates = [self._coerce_to_timestamp(value) for value in target_dates if value is not None]
        date_candidates = [ts for ts in date_candidates if ts is not None]
        if not date_candidates:
            return pd.DataFrame()

        start_date = min(date_candidates)
        end_date = max(date_candidates)

        marker_frames: List[pd.DataFrame] = []

        for version, penetration_components in clean_requests:
            self.logger.debug(
                "Fetching raw marker rows",
                extra={
                    "version": version,
                    "dates": [str(value) for value in target_dates],
                    "start_date": str(start_date),
                    "end_date": str(end_date),
                    "penetration": penetration_components,
                },
            )

            try:
                raw_documents = self.data_fetcher.fetch_daily_metrics_bulk_raw(
                    versions=[version],
                    start_date=start_date.to_pydatetime(),
                    end_date=end_date.to_pydatetime(),
                    feature='data_load_average',
                    partner=partner,
                    penetration=penetration_components if penetration_components else None,
                )
            except Exception as exc:
                self.logger.warning(
                    "Failed to fetch raw marker rows for data_load_average",
                    extra={
                        "error": str(exc),
                        "version": version,
                        "start_date": str(start_date),
                        "end_date": str(end_date),
                    },
                )
                continue

            marker_df = self._extract_marker_rows(raw_documents or [])
            if marker_df.empty:
                continue

            if 'all_fields' not in marker_df.columns:
                marker_df['all_fields'] = version
            marker_frames.append(marker_df)

        if not marker_frames:
            return pd.DataFrame()

        marker_df = pd.concat(marker_frames, ignore_index=True, sort=False)

        if 'metrics_date' in marker_df.columns:
            marker_df = marker_df.copy()
            marker_df['metrics_date'] = pd.to_datetime(marker_df['metrics_date'], errors='coerce')
            valid_dates = {ts.normalize() for ts in date_candidates}
            marker_df = marker_df[marker_df['metrics_date'].notna()]
            marker_df = marker_df[marker_df['metrics_date'].dt.normalize().isin(valid_dates)]

        return marker_df

    @staticmethod
    def _build_marker_penetration_filters(
        resolved_filters: Optional[List[str]],
        effective_penetration: Optional[str],
    ) -> List[str]:
        tokens: List[str] = []

        def _append(value: Optional[str]) -> None:
            if not value:
                return
            candidate = str(value).strip()
            if not candidate:
                return
            if candidate not in tokens:
                tokens.append(candidate)

        for candidate in resolved_filters or []:
            _append(candidate)

        if not tokens and effective_penetration:
            _append(effective_penetration)

        if len(tokens) > 1:
            filtered_tokens = [
                token
                for token in tokens
                if str(token).strip().lower() != 'general_population'
            ]
            if filtered_tokens:
                tokens = filtered_tokens
            elif effective_penetration:
                tokens = [effective_penetration]

        return tokens

    def _apply_version_penetration_filters(
        self,
        dataframe: Optional[pd.DataFrame],
        base_version: Optional[str],
        compare_version: Optional[str],
        base_filters: Optional[List[str]],
        compare_filters: Optional[List[str]],
        partner_normalized: Optional[str],
    ) -> pd.DataFrame:
        """Ensure base/compare slices honor penetration filters regardless of upstream pre-filtering."""

        if dataframe is None:
            return pd.DataFrame()

        filtered = dataframe.copy()
        if filtered.empty:
            return filtered

        if 'xconf_group' not in filtered.columns:
            return filtered

        version_column = None
        if 'all_fields' in filtered.columns:
            version_column = 'all_fields'
        elif 'version' in filtered.columns:
            version_column = 'version'

        if version_column is None:
            return filtered

        rows_before = len(filtered)
        version_series = filtered[version_column]

        base_mask = (version_series == base_version) if base_version else pd.Series(False, index=filtered.index)
        compare_mask = (version_series == compare_version) if compare_version else pd.Series(False, index=filtered.index)

        base_subset = filtered[base_mask]
        compare_subset = filtered[compare_mask]
        others_subset = filtered[~(base_mask | compare_mask)]

        def _enforce(slice_df: pd.DataFrame, filters: Optional[List[str]], label: str) -> pd.DataFrame:
            if slice_df.empty:
                return slice_df

            enforced = filter_by_penetration(
                slice_df,
                filters,
                partner_normalized=partner_normalized,
            ) if filters else slice_df.copy()

            if filters and not enforced.empty:
                wants_general = any(
                    isinstance(token, str) and token.strip().lower() == 'general_population'
                    for token in filters
                )
                if not wants_general:
                    xconf_column = None
                    if 'xconf_group' in enforced.columns:
                        xconf_column = 'xconf_group'
                    elif 'xconf_group_normalized' in enforced.columns:
                        xconf_column = 'xconf_group_normalized'

                    if xconf_column is not None:
                        normalized_groups = enforced[xconf_column].apply(normalize_xconf_value)
                        enforced = enforced[normalized_groups != 'general_population']

            self.logger.debug(
                "Data Load Average: Penetration enforcement applied",
                extra={
                    "slice": label,
                    "rows_before": len(slice_df),
                    "rows_after": len(enforced),
                    "filters": filters,
                },
            )
            return enforced

        filtered_frames: List[pd.DataFrame] = []

        if not base_subset.empty:
            filtered_frames.append(_enforce(base_subset, base_filters, 'base'))

        if not compare_subset.empty:
            effective_compare_filters = compare_filters or base_filters
            filtered_frames.append(_enforce(compare_subset, effective_compare_filters, 'compare'))

        if not others_subset.empty:
            filtered_frames.append(others_subset.copy())

        if not filtered_frames:
            return filtered

        result = pd.concat(filtered_frames, ignore_index=True)
        self.logger.info(
            "Data Load Average: Penetration filters enforced",
            extra={
                "rows_before": rows_before,
                "rows_after": len(result),
                "base_filters": base_filters,
                "compare_filters": compare_filters,
            },
        )
        return result

    @staticmethod
    def _coerce_to_timestamp(value: Any) -> Optional[pd.Timestamp]:
        if value in (None, ''):
            return None

        if isinstance(value, pd.Timestamp):
            return value.tz_localize(None) if value.tzinfo else value

        if isinstance(value, datetime):
            return pd.Timestamp(value)

        try:
            parsed = pd.to_datetime(value, errors='coerce')
        except (TypeError, ValueError):
            return None

        if pd.isna(parsed):
            return None

        if isinstance(parsed, pd.Series):
            return None

        return parsed.tz_localize(None) if getattr(parsed, 'tzinfo', None) else parsed

    @staticmethod
    def _first_non_empty_value(row: pd.Series) -> Optional[str]:
        for value in row:
            if isinstance(value, str):
                stripped = value.strip()
                if stripped:
                    return stripped
        return None

    def _normalize_label(self, label: Optional[str]) -> str:
        if not label:
            return ''
        return re.sub(r'[^a-z0-9]+', '', label.lower())

    @staticmethod
    def _timestamp_to_datetime(value: Optional[pd.Timestamp]) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime()
        if isinstance(value, datetime):
            return value
        return None