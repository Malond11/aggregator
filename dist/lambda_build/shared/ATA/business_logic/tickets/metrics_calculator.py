"""
Tickets Metrics Calculator

This module calculates tickets-specific metrics for analyzing customer support
ticket distribution as an indicator of service quality and customer satisfaction.

Uses distribution-based percentage calculation similar to speed_test feature:
- Each marker's percentage represents its proportion of total tickets
- All percentages sum to 100%, showing the complete ticket distribution
- Helps identify which issues are most prevalent in the ticket population
"""

from typing import Dict, List, Any, Optional, Tuple
import pandas as pd
from datetime import datetime

from src.utils.logger import logger as powertools_logger, log_operation
from ..base import BaseMetricsCalculator
from ..legacy import DataProcessor, MetricsCalculator as LegacyMetricsCalculator
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets


class TicketsMetricsCalculator(BaseMetricsCalculator):
    """Tickets metrics calculation using DocumentDB with absolute difference calculation."""

    def __init__(self, logger = None, data_fetcher: Optional[DataFetcher] = None):
        """
        Initialize TicketsMetricsCalculator.

        Args:
            logger: Logger instance for tickets metrics calculation logging
            data_fetcher: DataFetcher instance for DocumentDB access
        """
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger
        self.data_fetcher = data_fetcher
        
        # Initialize legacy modules for data processing
        self.data_processor = DataProcessor(logger)
        self.legacy_metrics_calculator = LegacyMetricsCalculator(logger)
        
        # Initialize centralized schema transformer
        self.schema_transformer = SchemaTransformer()
        self._slice_diagnostics: List[Dict[str, Any]] = []
    
    
    def calculate_tickets_metrics(self, 
                             raw_data: pd.DataFrame, 
                             pipeline_parameters: Dict[str, Any],
                             base_version: str = None,
                             compare_version: str = None,
                             compare_date: str = None,
                             base_version_date: Any = None,
                             compare_version_date: Any = None,
                             partner: str = None,
                             vtc_entry: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate tickets metrics and return standardized analysis payload.
        
        Args:
            raw_data: Daily metrics DataFrame (same format as legacy)
            pipeline_parameters: Tickets-specific parameters from config
            base_version: Base version string
            compare_version: Compare version string
            compare_date: Target comparison date (YYYY-MM-DD)
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            partner: Partner filter
            vtc_entry: VTC entry containing device counts
            
        Returns:
            Dict containing metrics data, status, and analysis metadata
        """
        
        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for tickets metrics calculation")

        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )
        analysis_settings = {
            "statistical_window_days": pipeline_parameters.get('statistical_analysis_window'),
            "affected_window_days": pipeline_parameters.get('affected_device_count_window'),
            "temporal_config": temporal_config
        }

        penetration_filters_context = {
            "base": [],
            "compare": [],
            "effective_base": None,
            "effective_compare": None,
        }
        version_date_context = {"base": None, "compare": None}
        slice_status_context: Dict[str, Any] = {}
        device_count_context: Dict[str, Any] = {}

        def _build_result(status: str, data: List[Dict[str, Any]], message: Optional[str] = None) -> Dict[str, Any]:
            result = {
                "status": status,
                "data": data,
                "analysis_settings": analysis_settings,
                "calculation_mode": "strategy_aligned",
                "comparison_type": comparison_type
            }
            if vtc_entry is not None:
                result["vtc_entry"] = vtc_entry
            if message:
                result["message"] = message
            result.setdefault("metadata", {})
            result["metadata"].update({
                "penetration_filters": penetration_filters_context,
                "slice_diagnostics": self._slice_diagnostics,
                "base_version_date": version_date_context["base"],
                "compare_version_date": version_date_context["compare"],
                "slice_status": slice_status_context.copy(),
                "device_count_context": device_count_context.copy(),
            })
            return result

        # Extract tickets parameters
        tickets_threshold = pipeline_parameters.get("TICKETS_THRESHOLD", 1)

        self._slice_diagnostics = []
        
        self.logger.info(
            f"Starting tickets metrics calculation using legacy data processing: "
            f"threshold={tickets_threshold}, base={base_version}, compare={compare_version}, "
            f"date={compare_date}, partner={partner}"
        )
        
        # Validate required parameters
        if not all([base_version, compare_version, compare_date, partner]):
            message = (
                f"Missing required parameters for tickets analysis: base_version={base_version}, "
                f"compare_version={compare_version}, compare_date={compare_date}, partner={partner}"
            )
            self.logger.error(message, extra={})
            return _build_result("error", [], message)
        
        # Use legacy data processing pipeline (same as truckroll analysis)
        try:
            # Step 1: Detect schema type and transform if needed
            schema_type = self.schema_transformer._detect_schema_type(raw_data)
            self.logger.info(f"Detected schema type: {schema_type}", extra={})
            
            if schema_type == "modern":
                # Transform modern schema to legacy format
                transformed_data = self.schema_transformer._transform_modern_to_legacy_schema(raw_data)
                if transformed_data.empty:
                    return _build_result(
                        "error",
                        [],
                        "Failed to transform modern schema to legacy format"
                    )
                working_data = transformed_data
            elif schema_type == "legacy":
                # Use data as-is
                working_data = raw_data
            else:
                return _build_result(
                    "error",
                    [],
                    f"Unsupported schema type: {schema_type}. Expected 'modern' or 'legacy'"
                )
            
            # Apply penetration filtering before legacy cleaning
            penetration_context = self._resolve_penetration_filters(vtc_entry, pipeline_parameters)
            base_filters = penetration_context.get("base_filters", [])
            compare_filters = penetration_context.get("compare_filters", [])
            effective_base = penetration_context.get("effective_base")
            effective_compare = penetration_context.get("effective_compare")
            penetration_filters_context["base"] = base_filters
            penetration_filters_context["compare"] = compare_filters
            penetration_filters_context["effective_base"] = effective_base
            penetration_filters_context["effective_compare"] = effective_compare

            # Step 2: Clean data using legacy data processor
            cleaned_data = self.data_processor.clean_all_fields(working_data)
            
            if cleaned_data.empty:
                self.logger.warning("No data available after cleaning", extra={})
                return _build_result("no_data", [], "No data available after cleaning")
            
            self.logger.info(f"Data processing completed: {len(cleaned_data)} rows, schema={schema_type}")
            
            partner_normalized = partner.lower().strip() if isinstance(partner, str) else None

            base_date_ts = self._coerce_timestamp(base_version_date) or self._coerce_timestamp(compare_date)
            compare_date_ts = self._coerce_timestamp(compare_version_date) or self._coerce_timestamp(compare_date)
            version_date_context["base"] = base_date_ts.strftime('%Y-%m-%d') if base_date_ts is not None else None
            version_date_context["compare"] = compare_date_ts.strftime('%Y-%m-%d') if compare_date_ts is not None else None

            if base_date_ts is None or compare_date_ts is None:
                message = "Missing version-specific dates for Gate Wise ticket analysis"
                self.logger.error(message, extra={
                    "base_version_date": base_version_date,
                    "compare_version_date": compare_version_date,
                    "compare_date": compare_date,
                })
                return _build_result("error", [], message)

            base_slice, base_diag = self._prepare_filtered_slice(
                cleaned_data,
                dataset_name="base",
                target_date=base_date_ts,
                partner_normalized=partner_normalized,
                filters=base_filters,
                penetration_value=effective_base,
                partner_raw=partner,
            )
            compare_slice, compare_diag = self._prepare_filtered_slice(
                cleaned_data,
                dataset_name="compare",
                target_date=compare_date_ts,
                partner_normalized=partner_normalized,
                filters=compare_filters,
                penetration_value=effective_compare,
                partner_raw=partner,
            )

            self._slice_diagnostics.extend([base_diag, compare_diag])

            slice_status_context.update({
                "base_day_missing": base_slice.empty,
                "compare_day_missing": compare_slice.empty,
            })

            if slice_status_context["base_day_missing"] and slice_status_context["compare_day_missing"]:
                message = (
                    "No base or compare data available after filtering (tickets analysis aborted)"
                )
                self.logger.warning(
                    message,
                    extra={
                        "base_diagnostics": base_diag,
                        "compare_diagnostics": compare_diag,
                    },
                )
                return _build_result("no_data", [], message)

            if slice_status_context["base_day_missing"]:
                self.logger.warning(
                    "Tickets: No base slice data after filtering – continuing with zeroed base metrics",
                    extra={"diagnostics": base_diag},
                )

            if slice_status_context["compare_day_missing"]:
                self.logger.warning(
                    "Tickets: No compare slice data after filtering – continuing with zeroed compare metrics",
                    extra={"diagnostics": compare_diag},
                )
            
            # Step 5: Extract affected counts and percentages using custom method with metrics_average priority
            base_affected_metrics = self._extract_affected_counts_and_percentages(base_slice, base_version)
            compare_affected_metrics = self._extract_affected_counts_and_percentages(compare_slice, compare_version)
            
            # Legacy compatibility - extract just counts for logging and distribution calculation
            base_affected_counts = {code: data['count'] for code, data in base_affected_metrics.items()}
            compare_affected_counts = {code: data['count'] for code, data in compare_affected_metrics.items()}
            
            self.logger.info(
                f"Tickets affected counts extracted: base={len(base_affected_counts)} codes, "
                f"compare={len(compare_affected_counts)} codes, "
                f"base_total={sum(base_affected_counts.values())}, compare_total={sum(compare_affected_counts.values())}"
            )
            
            # Step 6: Determine device counts with data-first fallback to VTC entry
            base_total_count = self._calculate_total_device_count(base_slice)
            compare_total_count = self._calculate_total_device_count(compare_slice)

            base_count_source = 'data' if base_total_count > 0 else 'missing'
            compare_count_source = 'data' if compare_total_count > 0 else 'missing'

            if base_total_count == 0 and vtc_entry:
                vtc_base_count = vtc_entry.get('base_total_device_count', 0)
                if vtc_base_count:
                    base_total_count = vtc_base_count
                    base_count_source = 'vtc_fallback'
                    self.logger.warning(
                        "Tickets: Base device count falling back to VTC total",
                        extra={'vtc_base_total_device_count': vtc_base_count},
                    )
            if compare_total_count == 0 and vtc_entry:
                vtc_compare_count = vtc_entry.get('compare_total_device_count', 0)
                if vtc_compare_count:
                    compare_total_count = vtc_compare_count
                    compare_count_source = 'vtc_fallback'
                    self.logger.warning(
                        "Tickets: Compare device count falling back to VTC total",
                        extra={'vtc_compare_total_device_count': vtc_compare_count},
                    )

            if base_total_count == 0:
                base_count_source = 'missing'
            if compare_total_count == 0:
                compare_count_source = 'missing'

            device_count_context.update({
                'base_total_device_count': base_total_count,
                'compare_total_device_count': compare_total_count,
                'base_count_source': base_count_source,
                'compare_count_source': compare_count_source,
            })

            if base_total_count == 0 and compare_total_count == 0:
                message = "Zero device counts detected for both base and compare after slice resolution"
                self.logger.warning(message, extra={})
                return _build_result("no_data", [], message)
            
            # Check if any metrics_average data is available
            has_base_metrics_avg = any(data.get('percentage') is not None for data in base_affected_metrics.values())
            has_compare_metrics_avg = any(data.get('percentage') is not None for data in compare_affected_metrics.values())
            
            # Step 7: Calculate tickets metrics for each error code with metrics_average priority
            processed_data = []
            all_error_codes = set(base_affected_metrics.keys()).union(set(compare_affected_metrics.keys()))

            # Initialize totals (needed for validation later)
            base_markers_total = sum(base_affected_counts.values())
            compare_markers_total = sum(compare_affected_counts.values())

            # Determine calculation approach based on metrics_average availability
            if has_base_metrics_avg or has_compare_metrics_avg:
                # Use metrics_average directly when available
                self.logger.info("Tickets: Using metrics_average percentages directly (not distribution-based)", extra={})
            else:
                # Fall back to original distribution-based calculation
                self.logger.info("Tickets: Using distribution-based percentage calculation (marker totals)", extra={})
                
                self.logger.info(
                    f"Tickets marker totals - Base: {base_markers_total} total tickets, "
                    f"Compare: {compare_markers_total} total tickets"
                )
                
            # Process each error code
            for error_code in all_error_codes:
                base_metrics = base_affected_metrics.get(error_code, {'count': 0, 'percentage': None})
                compare_metrics = compare_affected_metrics.get(error_code, {'count': 0, 'percentage': None})
                
                base_affected_count = base_metrics['count']
                compare_affected_count = compare_metrics['count']
                
                # Calculate percentages based on approach
                if has_base_metrics_avg or has_compare_metrics_avg:
                    # Use metrics_average if available, otherwise fallback to device-based calculation
                    if base_metrics['percentage'] is not None:
                        base_percentage = base_metrics['percentage']
                        self.logger.debug(f"Tickets: Using metrics_average for base percentage of '{error_code}': {base_percentage:.4f}%", extra={})
                    else:
                        # Fallback: calculate from device count (not distribution)
                        base_percentage = (base_affected_count / base_total_count * 100) if base_total_count > 0 else 0
                    
                    if compare_metrics['percentage'] is not None:
                        compare_percentage = compare_metrics['percentage']
                        self.logger.debug(f"Tickets: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
                    else:
                        # Fallback: calculate from device count (not distribution)
                        compare_percentage = (compare_affected_count / compare_total_count * 100) if compare_total_count > 0 else 0
                        
                else:
                    # Distribution-based calculation using marker totals
                    base_percentage = (base_affected_count / base_markers_total * 100) if base_markers_total > 0 else 0
                    compare_percentage = (compare_affected_count / compare_markers_total * 100) if compare_markers_total > 0 else 0
                    
                    # Debug log for first few markers to show calculation
                    if len(processed_data) < 3:
                        self.logger.debug(
                            f"Tickets calc for '{error_code}': "
                            f"base={base_affected_count}/{base_markers_total}={base_percentage:.2f}%, "
                            f"compare={compare_affected_count}/{compare_markers_total}={compare_percentage:.2f}%"
                        )
                
                # Calculate difference using simple subtraction (absolute percentage point difference)
                # Formula: compare_percentage - base_percentage
                difference = compare_percentage - base_percentage
                
                processed_entry = {
                    "compare_date": compare_date,
                    "parameter": error_code,
                    "marker": error_code,
                    "platform": cleaned_data['platform'].iloc[0] if not cleaned_data.empty and 'platform' in cleaned_data.columns else "unknown",
                    "partner": partner,
                    "run_id": f"tickets_{compare_date}",
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "comparison_type": "Date Wise Comparison",
                    "current_penetration": "unknown",
                    "base_affected_count": base_affected_count,
                    "compare_affected_count": compare_affected_count,
                    "base_total_device_count": base_total_count,
                    "compare_total_device_count": compare_total_count,
                    "base_metrics": base_percentage,
                    "compare_metrics": compare_percentage,
                    "difference": difference
                }
                processed_data.append(processed_entry)
            
            # Validation: Verify that percentages sum to 100% (like speed_test feature)
            if processed_data:
                base_percentage_sum = sum(entry['base_metrics'] for entry in processed_data)
                compare_percentage_sum = sum(entry['compare_metrics'] for entry in processed_data)
                
                self.logger.info(
                    f"Tickets percentage validation - Base sum: {base_percentage_sum:.2f}%, "
                    f"Compare sum: {compare_percentage_sum:.2f}% "
                    f"(Should be ~100% for each)"
                )
                
                # Log warning if percentages don't sum close to 100%
                if base_markers_total > 0 and abs(base_percentage_sum - 100.0) > 0.1:
                    self.logger.warning(f"Base percentages sum to {base_percentage_sum:.2f}%, expected ~100%")
                if compare_markers_total > 0 and abs(compare_percentage_sum - 100.0) > 0.1:
                    self.logger.warning(f"Compare percentages sum to {compare_percentage_sum:.2f}%, expected ~100%")
            
            self.logger.info(f"Tickets analysis completed: {len(processed_data)} error codes processed")

            log_operation(
                "tickets_slice_availability",
                details={
                    **slice_status_context,
                    **device_count_context,
                    'run_id': vtc_entry.get('run_id') if isinstance(vtc_entry, dict) else None,
                },
                status="info",
            )

            return _build_result("success", processed_data)
            
        except Exception as e:
            self.logger.error(f"Error in tickets legacy data processing: {str(e)}")
            return _build_result("error", [], str(e))
    
    def _extract_affected_counts_and_percentages(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, Any]]:
        """
        Extract affected counts and percentages for a specific version from legacy schema data.
        Prioritizes metrics_average field when available, falls back to count calculation.
        
        Args:
            data: DataFrame with legacy schema (code/count columns)
            version: Version to filter by
            
        Returns:
            Dict mapping error codes to {'count': int, 'percentage': float or None}
        """
        if data.empty:
            return {}
            
        # Filter data for the specific version
        version_data = data[data['version'] == version]
        
        if version_data.empty:
            return {}
        
        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in version_data.columns
        if has_metrics_average:
            self.logger.info(f"Tickets: Using metrics_average from daily_metrics for {version} percentage values", extra={})
        else:
            self.logger.info(f"Tickets: metrics_average not available for {version}, will calculate percentages from counts")
        
        # Create dictionary of error code -> {count, percentage}
        affected_metrics = {}
        for _, row in version_data.iterrows():
            error_code = row.get('code', '')
            count = row.get('count', 0)
            
            if error_code and count > 0:
                # Get percentage from metrics_average if available, as priority one
                percentage = None
                if has_metrics_average:
                    percentage = float(row.get('metrics_average', 0))
                    self.logger.debug(f"Tickets: Code '{error_code}' using metrics_average percentage: {percentage:.4f}%", extra={})
                
                affected_metrics[error_code] = {
                    'count': int(count),
                    'percentage': percentage
                }
        
        return affected_metrics
        
    def _extract_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, int]:
        """
        Legacy compatibility method - extracts only counts.
        Delegates to _extract_affected_counts_and_percentages and returns only counts.
        
        Args:
            data: DataFrame with legacy schema (code/count columns)
            version: Version to filter by
            
        Returns:
            Dict mapping error codes to affected counts
        """
        metrics_data = self._extract_affected_counts_and_percentages(data, version)
        return {code: data['count'] for code, data in metrics_data.items()}
    
    def calculate_metrics(self, base_version_date=None, compare_version_date=None, compare_date=None, **kwargs) -> Dict[str, Any]:
        """
        Base interface implementation - delegates to tickets-specific calculation.

        Args:
            **kwargs: Keyword arguments including raw_data, pipeline_parameters, etc.

            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date (fallback)
        Returns:
            Dict containing tickets metrics (calls calculate_tickets_metrics)
        """
        # Extract parameters in same format as legacy pipeline
        raw_data = kwargs.get("raw_data")
        pipeline_parameters = kwargs.get("pipeline_parameters", {})
        base_version = kwargs.get("base_version")
        compare_version = kwargs.get("compare_version")

        # Use compare_date from kwargs if not provided as parameter
        if compare_date is None:
            compare_date = kwargs.get("compare_date")

        partner = kwargs.get("partner")
        vtc_entry = kwargs.get("vtc_entry", {})

        # Resolve version-specific dates with fallback to compare_date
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
        
        # Validate that we have a DataFrame (not a dict)
        if not isinstance(raw_data, pd.DataFrame):
            self.logger.error(f"Tickets requires DataFrame input, got {type(raw_data)}")
            temporal_config = pipeline_parameters.get('comparison_temporal_config')
            comparison_type = pipeline_parameters.get(
                'comparison_type',
                vtc_entry.get('comparison_type', 'Date Wise Comparison') if isinstance(vtc_entry, dict) else 'Date Wise Comparison'
            )
            return {
                "status": "error",
                "data": [],
                "analysis_settings": {
                    "statistical_window_days": pipeline_parameters.get('statistical_analysis_window'),
                    "affected_window_days": pipeline_parameters.get('affected_device_count_window'),
                    "temporal_config": temporal_config
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": comparison_type,
                "vtc_entry": vtc_entry
            }
        
        return self.calculate_tickets_metrics(
            raw_data=raw_data,
            pipeline_parameters=pipeline_parameters,
            base_version=base_version,
            compare_version=compare_version,
            compare_date=compare_date,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            partner=partner,
            vtc_entry=vtc_entry
        )

    def _calculate_total_device_count(self, df: pd.DataFrame) -> int:
        if df is None or df.empty:
            return 0
        column = None
        if 'device_reported' in df.columns:
            column = df['device_reported']
        elif 'count' in df.columns:
            column = df['count']
        if column is None:
            return 0
        return int(float(column.fillna(0).sum()))

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        context: Dict[str, Any] = {
            "base_filters": [],
            "compare_filters": [],
            "effective_base": None,
            "effective_compare": None,
        }

        if not vtc_entry:
            return context

        strategy_metadata = None
        if isinstance(pipeline_parameters, dict):
            strategy_metadata = pipeline_parameters.get("comparison_strategy_metadata")

        resolved = build_penetration_filter_sets(vtc_entry, strategy_metadata)
        base_filters = resolved.get("base_filters", []) or []
        compare_filters = resolved.get("compare_filters", base_filters) or base_filters

        context.update({
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base": resolved.get("effective_base_penetration"),
            "effective_compare": resolved.get("effective_compare_penetration"),
        })

        self.logger.info(
            "Tickets: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": context["effective_base"],
                "effective_compare": context["effective_compare"],
                "comparison_type": vtc_entry.get("comparison_type"),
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
        diagnostics: Dict[str, Any] = {
            "dataset": dataset_name,
            "rows_before": int(len(data)) if isinstance(data, pd.DataFrame) else 0,
            "target_date": target_date.strftime('%Y-%m-%d') if isinstance(target_date, pd.Timestamp) else None,
            "penetration_filters": filters,
            "penetration_value": penetration_value,
            "partner": partner_raw,
        }

        if data is None or not isinstance(data, pd.DataFrame) or data.empty:
            diagnostics["status"] = "empty_input"
            return pd.DataFrame(), diagnostics

        if target_date is None:
            diagnostics["status"] = "missing_target_date"
            return pd.DataFrame(), diagnostics

        df = data.copy()
        df, date_context = self._coerce_metrics_date_column(df)
        diagnostics.update(date_context)

        target_norm = target_date.normalize()
        df = df[df['metrics_date'] == target_norm]
        diagnostics["rows_after_date"] = int(len(df))

        if df.empty:
            diagnostics["status"] = "empty_after_date"
            return df, diagnostics

        df, partner_context = self._apply_partner_filter(df, partner_normalized)
        diagnostics["partner_filter"] = partner_context

        if df.empty:
            diagnostics["status"] = "empty_after_partner"
            return df, diagnostics

        df, penetration_context = self._apply_penetration_filter(df, filters, dataset_name, penetration_value)
        diagnostics.update(penetration_context)

        diagnostics["rows_after"] = int(len(df))
        diagnostics["status"] = "ok" if not df.empty else "empty_after_penetration"

        return df, diagnostics

    def _coerce_timestamp(self, value: Any) -> Optional[pd.Timestamp]:
        if value in (None, ""):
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
        context: Dict[str, Any] = {"metrics_date_present": 'metrics_date' in df.columns}

        if 'metrics_date' not in df.columns:
            context["missing_metrics_date"] = True
            context["rows_after_date_coercion"] = int(len(df))
            return df, context

        coerced = pd.to_datetime(df['metrics_date'], errors='coerce')
        try:
            coerced = coerced.dt.tz_localize(None)
        except (TypeError, AttributeError):
            pass
        df = df.copy()
        df['metrics_date'] = coerced
        before_drop = len(df)
        df = df[df['metrics_date'].notna()]
        if not df.empty:
            df['metrics_date'] = df['metrics_date'].dt.normalize()

        context["rows_after_date_coercion"] = int(len(df))
        context["rows_dropped_due_to_nat"] = int(before_drop - len(df))
        return df, context

    def _apply_partner_filter(self, df: pd.DataFrame, partner_normalized: Optional[str]) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {
            "applied": False,
            "rows_before": int(len(df)),
        }

        if not partner_normalized or df.empty:
            context["reason"] = "no_partner" if not partner_normalized else "empty_df"
            context["rows_after"] = int(len(df))
            return df, context

        partner_columns = [col for col in df.columns if col.lower() == 'partner']
        if not partner_columns:
            context["reason"] = "column_missing"
            context["rows_after"] = int(len(df))
            return df, context

        column = partner_columns[0]
        mask = df[column].astype(str).str.lower() == partner_normalized
        filtered = df[mask]

        context.update({
            "applied": True,
            "column": column,
            "rows_after": int(len(filtered)),
        })

        if filtered.empty:
            self.logger.warning(
                "Tickets: Partner filter removed all rows",
                extra={
                    "dataset": column,
                    "partner": partner_normalized,
                }
            )

        return filtered, context

    def _apply_penetration_filter(
        self,
        df: pd.DataFrame,
        filters: List[str],
        dataset_name: str,
        penetration_value: Optional[str],
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        context: Dict[str, Any] = {
            "penetration_filters_applied": filters,
        }

        if df.empty:
            context["rows_after_penetration"] = 0
            context["reason"] = "empty_df"
            return df, context

        if not filters:
            context["rows_after_penetration"] = int(len(df))
            context["reason"] = "no_filters"
            return df, context

        if 'xconf_group' not in df.columns:
            context["rows_after_penetration"] = int(len(df))
            context["reason"] = "missing_column"
            self.logger.warning(
                "Tickets: xconf_group column missing; cannot apply penetration filters",
                extra={
                    "dataset": dataset_name,
                    "penetration": penetration_value,
                    "filters": filters,
                }
            )
            return df, context

        filtered = df[df['xconf_group'].isin(filters)]
        context["rows_after_penetration"] = int(len(filtered))
        context["available_penetrations"] = df['xconf_group'].dropna().unique().tolist()

        if filtered.empty:
            self.logger.warning(
                "Tickets: No data after penetration filtering",
                extra={
                    "dataset": dataset_name,
                    "penetration": penetration_value,
                    "filters": filters,
                    "available": context["available_penetrations"],
                }
            )

        return filtered, context

    def calculate_metrics_separated(
        self,
        base_raw_data: pd.DataFrame,
        compare_raw_data: pd.DataFrame,
        base_statistical_data: pd.DataFrame,
        base_version: str,
        compare_version: str,
        base_version_date: Any,
        compare_version_date: Any,
        compare_date: str,
        partner: str,
        vtc_entry: Dict[str, Any],
        pipeline_parameters: Dict[str, Any],
        release_type: str = 'post',
        affected_window_days: int = 1,
        statistical_window_days: int = 1
    ) -> Dict[str, Any]:
        """
        Calculate tickets metrics using pre-separated base and compare DataFrames.

        This method supports the coordinator pattern where data is fetched separately
        to ensure no contamination between base and compare versions.

        Args:
            base_raw_data: Pre-separated base version data (affected window)
            compare_raw_data: Pre-separated compare version data (affected window)
            base_statistical_data: Base version data for statistical calculations (PRE release averaging)
            base_version: Base version string
            compare_version: Compare version string
            base_version_date: Base version specific date
            compare_version_date: Compare version specific date
            compare_date: Analysis date (for result document)
            partner: Partner name
            vtc_entry: VTC entry containing device counts
            pipeline_parameters: Tickets-specific parameters from config
            release_type: 'pre' or 'post' release type
            affected_window_days: Days for affected count calculation
            statistical_window_days: Days for statistical analysis (PRE averaging)

        Returns:
            Dict containing metrics data, status, and analysis metadata
        """
        temporal_config = pipeline_parameters.get('comparison_temporal_config')
        comparison_type = pipeline_parameters.get(
            'comparison_type',
            vtc_entry.get('comparison_type', 'Date Wise Comparison') if vtc_entry else 'Date Wise Comparison'
        )
        analysis_settings = {
            "statistical_window_days": statistical_window_days,
            "affected_window_days": affected_window_days,
            "temporal_config": temporal_config
        }

        # Extract tickets parameters
        tickets_threshold = pipeline_parameters.get("TICKETS_THRESHOLD", 1)

        def _build_result(status: str, data: List[Dict[str, Any]], message: Optional[str] = None) -> Dict[str, Any]:
            result = {
                "status": status,
                "data": data,
                "raw_details": data,  # Alias for pipeline compatibility
                "analysis_settings": analysis_settings,
                "calculation_mode": "separated_data",
                "comparison_type": comparison_type
            }
            if vtc_entry is not None:
                result["vtc_entry"] = vtc_entry
            if message:
                result["message"] = message
            return result

        self.logger.info(
            f"Tickets calculate_metrics_separated: threshold={tickets_threshold}, "
            f"release_type={release_type}, base={base_version}, compare={compare_version}",
            extra={
                "feature": "tickets",
                "release_type": release_type,
                "affected_window_days": affected_window_days,
                "statistical_window_days": statistical_window_days,
                "base_rows": len(base_raw_data) if isinstance(base_raw_data, pd.DataFrame) else 0,
                "compare_rows": len(compare_raw_data) if isinstance(compare_raw_data, pd.DataFrame) else 0,
            }
        )

        # Validate required parameters
        if not all([base_version, compare_version, partner]):
            message = (
                f"Missing required parameters for tickets analysis: base_version={base_version}, "
                f"compare_version={compare_version}, partner={partner}"
            )
            self.logger.error(message, extra={})
            return _build_result("error", [], message)

        try:
            # Handle empty DataFrames
            if base_raw_data is None or (isinstance(base_raw_data, pd.DataFrame) and base_raw_data.empty):
                base_raw_data = pd.DataFrame()
            if compare_raw_data is None or (isinstance(compare_raw_data, pd.DataFrame) and compare_raw_data.empty):
                compare_raw_data = pd.DataFrame()

            # For PRE release, calculate average metrics across statistical window
            if release_type == 'pre' and statistical_window_days > 1 and not base_statistical_data.empty:
                self.logger.info(
                    f"Tickets PRE release: Computing {statistical_window_days}-day average for base metrics",
                    extra={"base_statistical_rows": len(base_statistical_data)}
                )
                base_affected_metrics = self._calculate_pre_release_average_metrics(
                    base_statistical_data, base_version, statistical_window_days
                )
            else:
                # Standard single-day extraction
                base_affected_metrics = self._extract_affected_counts_and_percentages(base_raw_data, base_version)

            compare_affected_metrics = self._extract_affected_counts_and_percentages(compare_raw_data, compare_version)

            # Extract counts for logging and distribution calculation
            base_affected_counts = {code: data['count'] for code, data in base_affected_metrics.items()}
            compare_affected_counts = {code: data['count'] for code, data in compare_affected_metrics.items()}

            self.logger.info(
                f"Tickets affected counts: base={len(base_affected_counts)} codes, "
                f"compare={len(compare_affected_counts)} codes",
                extra={
                    "base_total_tickets": sum(base_affected_counts.values()),
                    "compare_total_tickets": sum(compare_affected_counts.values()),
                }
            )

            # Determine device counts with data-first approach, fallback to VTC entry
            base_total_count = self._calculate_total_device_count(base_raw_data)
            compare_total_count = self._calculate_total_device_count(compare_raw_data)

            if base_total_count == 0 and vtc_entry:
                vtc_base_count = vtc_entry.get('base_total_device_count', 0)
                if vtc_base_count:
                    base_total_count = vtc_base_count
                    self.logger.warning(
                        "Tickets: Base device count falling back to VTC total",
                        extra={'vtc_base_total_device_count': vtc_base_count},
                    )
            if compare_total_count == 0 and vtc_entry:
                vtc_compare_count = vtc_entry.get('compare_total_device_count', 0)
                if vtc_compare_count:
                    compare_total_count = vtc_compare_count
                    self.logger.warning(
                        "Tickets: Compare device count falling back to VTC total",
                        extra={'vtc_compare_total_device_count': vtc_compare_count},
                    )

            if base_total_count == 0 and compare_total_count == 0:
                message = "Zero device counts detected for both base and compare"
                self.logger.warning(message, extra={})
                return _build_result("no_data", [], message)

            # Check if any metrics_average data is available
            has_base_metrics_avg = any(data.get('percentage') is not None for data in base_affected_metrics.values())
            has_compare_metrics_avg = any(data.get('percentage') is not None for data in compare_affected_metrics.values())

            # Process each error code
            processed_data = []
            all_error_codes = set(base_affected_metrics.keys()).union(set(compare_affected_metrics.keys()))

            # Initialize totals for distribution-based fallback
            base_markers_total = sum(base_affected_counts.values())
            compare_markers_total = sum(compare_affected_counts.values())

            # Determine calculation approach based on metrics_average availability
            if has_base_metrics_avg or has_compare_metrics_avg:
                self.logger.info("Tickets: Using metrics_average percentages directly", extra={})
            else:
                self.logger.info("Tickets: Using distribution-based percentage calculation", extra={})

            platform = "unknown"
            if not base_raw_data.empty and 'platform' in base_raw_data.columns:
                platform = base_raw_data['platform'].iloc[0]
            elif not compare_raw_data.empty and 'platform' in compare_raw_data.columns:
                platform = compare_raw_data['platform'].iloc[0]

            for error_code in all_error_codes:
                base_metrics = base_affected_metrics.get(error_code, {'count': 0, 'percentage': None})
                compare_metrics = compare_affected_metrics.get(error_code, {'count': 0, 'percentage': None})

                base_affected_count = base_metrics['count']
                compare_affected_count = compare_metrics['count']

                # Calculate percentages based on approach
                if has_base_metrics_avg or has_compare_metrics_avg:
                    # Use metrics_average if available, otherwise fallback to device-based
                    if base_metrics['percentage'] is not None:
                        base_percentage = base_metrics['percentage']
                    else:
                        base_percentage = (base_affected_count / base_total_count * 100) if base_total_count > 0 else 0

                    if compare_metrics['percentage'] is not None:
                        compare_percentage = compare_metrics['percentage']
                    else:
                        compare_percentage = (compare_affected_count / compare_total_count * 100) if compare_total_count > 0 else 0
                else:
                    # Distribution-based calculation using marker totals
                    base_percentage = (base_affected_count / base_markers_total * 100) if base_markers_total > 0 else 0
                    compare_percentage = (compare_affected_count / compare_markers_total * 100) if compare_markers_total > 0 else 0

                # Calculate difference using simple subtraction (absolute percentage point difference)
                difference = compare_percentage - base_percentage

                processed_entry = {
                    "compare_date": compare_date,
                    "parameter": error_code,
                    "marker": error_code,
                    "platform": platform,
                    "partner": partner,
                    "run_id": f"tickets_{compare_date}",
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "comparison_type": comparison_type,
                    "current_penetration": "unknown",
                    "base_affected_count": base_affected_count,
                    "compare_affected_count": compare_affected_count,
                    "base_total_device_count": base_total_count,
                    "compare_total_device_count": compare_total_count,
                    "base_metrics": base_percentage,
                    "compare_metrics": compare_percentage,
                    "difference": difference
                }
                processed_data.append(processed_entry)

            # Validation: Verify that percentages sum to 100% (like speed_test feature)
            if processed_data and not (has_base_metrics_avg or has_compare_metrics_avg):
                base_percentage_sum = sum(entry['base_metrics'] for entry in processed_data)
                compare_percentage_sum = sum(entry['compare_metrics'] for entry in processed_data)

                self.logger.info(
                    f"Tickets percentage validation - Base sum: {base_percentage_sum:.2f}%, "
                    f"Compare sum: {compare_percentage_sum:.2f}%",
                    extra={}
                )

            self.logger.info(
                f"Tickets analysis completed: {len(processed_data)} error codes processed",
                extra={
                    "total_markers": len(processed_data),
                    "release_type": release_type,
                    "calculation_mode": "separated_data"
                }
            )

            return _build_result("success", processed_data)

        except Exception as e:
            self.logger.error(f"Error in tickets calculate_metrics_separated: {str(e)}", exc_info=True)
            return _build_result("error", [], str(e))

    def _calculate_pre_release_average_metrics(
        self,
        statistical_data: pd.DataFrame,
        version: str,
        window_days: int
    ) -> Dict[str, Dict[str, Any]]:
        """
        Calculate average metrics across multiple days for PRE release analysis.

        For PRE release tickets analysis, we average the metrics across the statistical
        window to get a stable baseline for comparison.

        Args:
            statistical_data: DataFrame containing multiple days of data
            version: Version to filter by
            window_days: Number of days in the window

        Returns:
            Dict mapping error codes to {'count': int, 'percentage': float or None}
        """
        if statistical_data.empty:
            return {}

        # Filter for specific version
        version_data = statistical_data[statistical_data['version'] == version]

        if version_data.empty:
            return {}

        # Get unique dates for logging
        if 'metrics_date' in version_data.columns:
            unique_dates = version_data['metrics_date'].nunique()
        else:
            unique_dates = 1

        self.logger.info(
            f"Tickets PRE release: Averaging across {unique_dates} days (window={window_days})",
            extra={"version": version, "rows": len(version_data)}
        )

        # Check if metrics_average is available
        has_metrics_average = 'metrics_average' in version_data.columns

        # Aggregate counts per error code across all days
        averaged_metrics = {}

        for error_code in version_data.get('code', pd.Series()).unique():
            if not error_code:
                continue

            code_data = version_data[version_data['code'] == error_code]

            # Sum total count across all days
            total_count = int(code_data.get('count', pd.Series([0])).sum())

            # Average the percentage if metrics_average is available
            percentage = None
            if has_metrics_average:
                avg_values = code_data['metrics_average'].dropna()
                if len(avg_values) > 0:
                    percentage = float(avg_values.mean())

            averaged_metrics[error_code] = {
                'count': total_count // max(unique_dates, 1),  # Average count per day
                'percentage': percentage
            }

        self.logger.debug(
            f"Tickets PRE release averaging complete: {len(averaged_metrics)} error codes",
            extra={"window_days": window_days, "actual_days": unique_dates}
        )

        return averaged_metrics
