"""
Truckroll Metrics Calculator

This module calculates truckroll-specific metrics for analyzing technician dispatch
rates as an indicator of service quality and operational costs.
Implements logic similar to truckroll.sql with relative percentage change calculation.
"""

from typing import Dict, List, Any, Optional, Tuple
import pandas as pd
from datetime import datetime

from src.utils.logger import logger, log_operation
from ..base import BaseMetricsCalculator
from ..legacy import DataProcessor, MetricsCalculator as LegacyMetricsCalculator
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets


class TruckrollMetricsCalculator(BaseMetricsCalculator):
    """Truckroll metrics calculation using DocumentDB with relative percentage change calculation."""
    
    def __init__(self, logger = None, data_fetcher: Optional[DataFetcher] = None):
        """
        Initialize TruckrollMetricsCalculator.
        
        Args:
            logger: Logger instance for truckroll metrics calculation logging
            data_fetcher: DataFetcher instance for DocumentDB access
        """
        super().__init__()
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger or powertools_logger
        self.data_fetcher = data_fetcher
        
        # Initialize legacy modules for data processing
        self.data_processor = DataProcessor(logger)
        self.legacy_metrics_calculator = LegacyMetricsCalculator(logger)
        
        # Initialize centralized schema transformer
        self.schema_transformer = SchemaTransformer()
        self._slice_diagnostics: List[Dict[str, Any]] = []
    
    
    def calculate_truckroll_metrics(self,
                             raw_data: pd.DataFrame,
                             pipeline_parameters: Dict[str, Any],
                             base_version: str = None,
                             compare_version: str = None,
                             compare_date: str = None,
                             base_version_date = None,
                             compare_version_date = None,
                             partner: str = None,
                             vtc_entry: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Calculate truckroll metrics and return standardized analysis payload.

        Args:
            raw_data: Daily metrics DataFrame (same format as legacy)
            pipeline_parameters: Truckroll-specific parameters from config
            base_version: Base version string
            compare_version: Compare version string
            compare_date: Target comparison date (YYYY-MM-DD)
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            partner: Partner filter
            vtc_entry: VTC entry containing device counts

        Returns:
            Dict containing truckroll metrics, status, and analysis metadata
        """

        if pipeline_parameters is None:
            raise ValueError("pipeline_parameters are required for truckroll metrics calculation")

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

        penetration_filters_context = {"base": [], "compare": []}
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

        # VERSION-SPECIFIC DATE FALLBACK: Use version-specific dates if available
        # Convert string dates to datetime objects for consistent handling
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date) if compare_date else None
        if isinstance(base_version_date, str):
            base_version_date = pd.to_datetime(base_version_date) if base_version_date else None
        if isinstance(compare_version_date, str):
            compare_version_date = pd.to_datetime(compare_version_date) if compare_version_date else None

        # Resolve actual dates using version-specific dates as priority (following CIR pattern)
        actual_compare_date = compare_version_date if compare_version_date else compare_date

        self._slice_diagnostics = []

        if actual_compare_date is None:
            message = "No valid compare_date available - both compare_date and compare_version_date are None"
            self.logger.error(message, extra={})
            return _build_result("error", [], message)

        compare_date_ts = actual_compare_date if isinstance(actual_compare_date, pd.Timestamp) else pd.to_datetime(actual_compare_date)
        if isinstance(compare_date_ts, pd.Timestamp):
            compare_date_ts = compare_date_ts.tz_localize(None) if compare_date_ts.tzinfo else compare_date_ts
            compare_date_ts = compare_date_ts.normalize()

        base_date_ts = base_version_date if isinstance(base_version_date, pd.Timestamp) else (
            pd.to_datetime(base_version_date) if base_version_date is not None else None
        )
        if isinstance(base_date_ts, pd.Timestamp):
            base_date_ts = base_date_ts.tz_localize(None) if base_date_ts.tzinfo else base_date_ts
            base_date_ts = base_date_ts.normalize()

        version_date_context["base"] = base_date_ts.strftime('%Y-%m-%d') if base_date_ts is not None else None
        version_date_context["compare"] = compare_date_ts.strftime('%Y-%m-%d') if compare_date_ts is not None else None

        # Convert back to string format for consistency with downstream processing
        compare_date_str = compare_date_ts.strftime('%Y-%m-%d') if isinstance(compare_date_ts, pd.Timestamp) else str(compare_date_ts)

        self.logger.info(f"Resolved compare_date: {compare_date_str} (from version-specific: {compare_version_date is not None})")

        # Extract truckroll parameters
        truckroll_threshold = pipeline_parameters.get("TRUCKROLL_THRESHOLD", 5)

        self.logger.info(
            f"Starting truckroll metrics calculation using legacy data processing: "
            f"threshold={truckroll_threshold}, base={base_version}, compare={compare_version}, "
            f"date={compare_date_str}, partner={partner}"
        )

        # Validate required parameters (now using resolved compare_date)
        if not all([base_version, compare_version, actual_compare_date, partner]):
            message = (
                f"Missing required parameters for truckroll analysis: base_version={base_version}, "
                f"compare_version={compare_version}, compare_date={compare_date_str}, partner={partner}"
            )
            self.logger.error(message, extra={})
            return _build_result("error", [], message)
        
        # Use legacy data processing pipeline (same as tickets analysis)
        try:
            # Step 1: Detect schema type and transform if needed
            schema_type = self.schema_transformer._detect_schema_type(raw_data)
            self.logger.info(f"Detected schema type: {schema_type}", extra={})
            
            if schema_type == "modern":
                # Transform modern schema to legacy format
                transformed_data = self.schema_transformer._transform_modern_to_legacy_schema(raw_data)
                if transformed_data.empty:
                    return _build_result("error", [], "Failed to transform modern schema to legacy format")
                working_data = transformed_data
            elif schema_type == "legacy":
                # Use data as-is
                working_data = raw_data
            else:
                return _build_result("error", [], f"Unsupported schema type: {schema_type}. Expected 'modern' or 'legacy'")
            
            # Apply penetration filtering before legacy cleaning
            penetration_context = self._resolve_penetration_filters(vtc_entry, pipeline_parameters)
            base_filters = penetration_context.get("base_filters", [])
            compare_filters = penetration_context.get("compare_filters", [])
            effective_base = penetration_context.get("effective_base")
            effective_compare = penetration_context.get("effective_compare")
            penetration_filters_context["base"] = base_filters
            penetration_filters_context["compare"] = compare_filters

            # Step 2: Clean data using legacy data processor
            cleaned_data = self.data_processor.clean_all_fields(working_data)
            
            if cleaned_data.empty:
                self.logger.warning("No data available after cleaning", extra={})
                return _build_result("no_data", [], "No data available after cleaning")
            
            self.logger.info(f"Data processing completed: {len(cleaned_data)} rows, schema={schema_type}")
            
            partner_normalized = partner.lower().strip() if isinstance(partner, str) else None

            base_date_resolved = base_date_ts if base_date_ts is not None else compare_date_ts
            compare_date_resolved = compare_date_ts

            version_date_context["base"] = base_date_resolved.strftime('%Y-%m-%d') if isinstance(base_date_resolved, pd.Timestamp) else version_date_context["base"]

            if base_date_resolved is None or compare_date_resolved is None:
                message = "Missing version-specific dates for truckroll Gate Wise analysis"
                self.logger.error(message, extra={
                    "base_version_date": base_version_date,
                    "compare_version_date": compare_version_date,
                    "compare_date": compare_date,
                })
                return _build_result("error", [], message)

            base_slice, base_diag = self._prepare_filtered_slice(
                cleaned_data,
                dataset_name="base",
                target_date=base_date_resolved,
                partner_normalized=partner_normalized,
                filters=base_filters,
                penetration_value=effective_base,
                partner_raw=partner,
            )

            compare_slice, compare_diag = self._prepare_filtered_slice(
                cleaned_data,
                dataset_name="compare",
                target_date=compare_date_resolved,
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
                    "No base or compare data available after filtering (truckroll analysis aborted)"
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
                    "Truckroll: No base slice data after filtering – continuing with zeroed base metrics",
                    extra={"diagnostics": base_diag},
                )

            if slice_status_context["compare_day_missing"]:
                self.logger.warning(
                    "Truckroll: No compare slice data after filtering – continuing with zeroed compare metrics",
                    extra={"diagnostics": compare_diag},
                )

            # Step 5: Extract affected counts and percentages using custom method with metrics_average priority
            base_affected_metrics = self._extract_affected_counts_and_percentages(base_slice, base_version)
            compare_affected_metrics = self._extract_affected_counts_and_percentages(compare_slice, compare_version)
            
            # Legacy compatibility - extract just counts for logging
            base_affected_counts = {code: data['count'] for code, data in base_affected_metrics.items()}
            compare_affected_counts = {code: data['count'] for code, data in compare_affected_metrics.items()}
            
            self.logger.info(
                f"Truckroll affected counts extracted: base={len(base_affected_counts)} codes, "
                f"compare={len(compare_affected_counts)} codes, "
                f"base_total={sum(base_affected_counts.values())}, compare_total={sum(compare_affected_counts.values())}"
            )
            
            # Step 6: Determine device counts with data-first fallback to VTC entry
            base_total_count = self._calculate_total_device_count(base_slice)
            compare_total_count = self._calculate_total_device_count(compare_slice)

            base_count_source = 'data' if base_total_count > 0 else 'missing'
            compare_count_source = 'data' if compare_total_count > 0 else 'missing'

            if base_total_count == 0 and vtc_entry:
                vtc_base_total = vtc_entry.get('base_total_device_count', 0)
                if vtc_base_total:
                    base_total_count = vtc_base_total
                    base_count_source = 'vtc_fallback'
                    self.logger.warning(
                        "Truckroll: Base device count falling back to VTC total",
                        extra={'vtc_base_total_device_count': vtc_base_total},
                    )

            if compare_total_count == 0 and vtc_entry:
                vtc_compare_total = vtc_entry.get('compare_total_device_count', 0)
                if vtc_compare_total:
                    compare_total_count = vtc_compare_total
                    compare_count_source = 'vtc_fallback'
                    self.logger.warning(
                        "Truckroll: Compare device count falling back to VTC total",
                        extra={'vtc_compare_total_device_count': vtc_compare_total},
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
            
            # Step 7: Calculate truckroll metrics for each error code with metrics_average priority
            processed_data = []
            all_error_codes = set(base_affected_metrics.keys()).union(set(compare_affected_metrics.keys()))
            
            for error_code in all_error_codes:
                base_metrics = base_affected_metrics.get(error_code, {'count': 0, 'percentage': None})
                compare_metrics = compare_affected_metrics.get(error_code, {'count': 0, 'percentage': None})
                
                base_affected_count = base_metrics['count']
                compare_affected_count = compare_metrics['count']
                
                # Calculate truckroll percentages with metrics_average priority
                # Base percentage
                if base_metrics['percentage'] is not None:
                    base_percentage = base_metrics['percentage']
                    self.logger.debug(f"Truckroll: Using metrics_average for base percentage of '{error_code}': {base_percentage:.4f}%", extra={})
                else:
                    base_percentage = (base_affected_count / base_total_count * 100) if base_total_count > 0 else 0
                
                # Compare percentage  
                if compare_metrics['percentage'] is not None:
                    compare_percentage = compare_metrics['percentage']
                    self.logger.debug(f"Truckroll: Using metrics_average for compare percentage of '{error_code}': {compare_percentage:.4f}%", extra={})
                else:
                    compare_percentage = (compare_affected_count / compare_total_count * 100) if compare_total_count > 0 else 0
                
                # Calculate difference using relative percentage change (same as tickets formula)
                # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
                if base_percentage > 0:
                    difference = ((compare_percentage - base_percentage) / base_percentage) * 100
                else:
                    difference = -9999.0 if compare_percentage > 0 else 0.0
                
                processed_entry = {
                    "compare_date": compare_date_str,
                    "parameter": error_code,
                    "marker": error_code,
                    "platform": cleaned_data['platform'].iloc[0] if not cleaned_data.empty and 'platform' in cleaned_data.columns else "unknown",
                    "partner": partner,
                    "run_id": f"truckroll_{compare_date_str}",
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
            
            self.logger.info(f"Truckroll analysis completed: {len(processed_data)} error codes processed")

            log_operation(
                "truckroll_slice_availability",
                details={
                    **slice_status_context,
                    **device_count_context,
                    'run_id': vtc_entry.get('run_id') if isinstance(vtc_entry, dict) else None,
                },
                status="info",
            )

            return _build_result("success", processed_data)
            
        except Exception as e:
            self.logger.error(f"Error in truckroll legacy data processing: {str(e)}")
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
            self.logger.info(f"Truckroll: Using metrics_average from daily_metrics for {version} percentage values", extra={})
        else:
            self.logger.info(f"Truckroll: metrics_average not available for {version}, will calculate percentages from counts")
        
        # Create dictionary of error code -> {count, percentage}
        affected_metrics = {}
        for _, row in version_data.iterrows():
            error_code = row.get('code', '')
            count = row.get('count', 0)
            
            if error_code and count > 0:
                # Get percentage from metrics_average if available
                percentage = None
                if has_metrics_average:
                    percentage = float(row.get('metrics_average', 0))
                    self.logger.debug(f"Truckroll: Code '{error_code}' using metrics_average percentage: {percentage:.4f}%", extra={})
                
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
        Base interface implementation - delegates to truckroll-specific calculation.

        Args:
            **kwargs: Keyword arguments including raw_data, pipeline_parameters, etc.

            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Target comparison date (fallback)
        Returns:
            Dict containing truckroll metrics (calls calculate_truckroll_metrics)
        """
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

        # Extract parameters in same format as legacy pipeline
        raw_data = kwargs.get("raw_data")
        pipeline_parameters = kwargs.get("pipeline_parameters", {})
        base_version = kwargs.get("base_version")
        compare_version = kwargs.get("compare_version")
        compare_date = kwargs.get("compare_date")
        partner = kwargs.get("partner")
        vtc_entry = kwargs.get("vtc_entry", {})
        
        # Validate that we have a DataFrame (not a dict)
        if not isinstance(raw_data, pd.DataFrame):
            self.logger.error(f"Truckroll requires DataFrame input, got {type(raw_data)}")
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
        
        return self.calculate_truckroll_metrics(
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
        if not vtc_entry:
            return {
                "base_filters": [],
                "compare_filters": [],
                "effective_base": None,
                "effective_compare": None,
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
        })

        self.logger.info(
            "Truckroll: Penetration filter sets resolved",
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
                "Truckroll: Partner filter removed all rows",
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
                "Truckroll: xconf_group column missing; cannot apply penetration filters",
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
                "Truckroll: No data after penetration filtering",
                extra={
                    "dataset": dataset_name,
                    "penetration": penetration_value,
                    "filters": filters,
                    "available": context["available_penetrations"],
                }
            )

        return filtered, context