"""
Crashes Metrics Calculator

Calculates crash metrics including affected device counts, percentages,
moving averages, and standard deviations for deployment decision support.
Based on web_config pattern for consistency.
"""

from typing import Dict, List, Any, Optional, Union, Tuple, Set
import warnings
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import os
import uuid
from collections import defaultdict

# Opt into future pandas behavior to avoid silent downcasting warnings
pd.set_option('future.no_silent_downcasting', True)

from shared.ATA.business_logic.base import BaseMetricsCalculator
from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_results
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration_values,
    normalize_xconf_value,
    is_combined_penetration,
)
from ...observability.performance_profiler import profile_operation


class CrashesMetricsCalculator(BaseMetricsCalculator):
    """
    Calculates crash metrics with statistical analysis.
    
    This calculator processes crash signature data from device telemetry
    to calculate penetration percentages, moving averages, and standard
    deviations for deployment decision support.
    """
    
    def __init__(self, data_fetcher, connection_manager, logger=None):
        """
        Initialize the Crashes metrics calculator.

        Args:
            data_fetcher: Database interface for fetching telemetry data
            connection_manager: Database connection manager
            logger: Optional logger instance for metrics calculation logging
        """
        super().__init__()
        self.data_fetcher = data_fetcher
        self.connection_manager = connection_manager
        self.logger = logger or powertools_logger  # Use provided logger or PowerTools logger
        self.schema_transformer = SchemaTransformer()
        # Time windows loaded from pipeline config in calculate_metrics()
        # No hardcoded defaults - crashes.json is the single source of truth

    @staticmethod
    def dataframe_to_records_fast(df: pd.DataFrame) -> List[Dict[str, Any]]:
        """
        Optimized DataFrame to List[Dict] conversion - 7.5x faster than to_dict('records').
        
        This method uses zip() with df.values instead of pandas' internal to_dict(),
        which has significant overhead from handling pandas internal structures.
        
        Args:
            df: DataFrame to convert
            
        Returns:
            List of dictionaries, one per row
        """
        if df is None or (isinstance(df, pd.DataFrame) and df.empty):
            return []
        columns = df.columns.tolist()
        return [dict(zip(columns, row)) for row in df.values]
        
    @profile_operation("crashes_metrics_calculation", metadata={"component": "crashes_metrics_calculator"})
    def calculate_metrics(self, raw_data=None, base_version=None, compare_version=None,
                         base_version_date=None, compare_version_date=None,
                         compare_date=None, partner=None, vtc_entry=None,
                         pipeline_parameters=None, **kwargs):
        """
        Calculate crashes metrics for the given parameters.

        Args:
            raw_data: Raw crashes data from daily_metrics
            base_version: Base version for comparison
            compare_version: Compare version
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Analysis date (fallback for version dates)
            partner: Partner name
            vtc_entry: VTC entry data
            pipeline_parameters: Pipeline configuration parameters
            **kwargs: Additional parameters

        Returns:
            Dict containing metrics status, data, and message
        """
        # Extract vtc_id for logging context
        vtc_id = str(vtc_entry.get('_id', 'unknown')) if vtc_entry else None
        
        # [CRASHES_FIX] Early diagnostic logging - log EVERY call
        base_raw_data = kwargs.get('base_raw_data')
        compare_raw_data = kwargs.get('compare_raw_data')
        # Log metrics calculation start with structured data
        # Helper to safely get length for both DataFrames and lists
        def safe_len(data):
            if data is None:
                return 0
            if isinstance(data, pd.DataFrame):
                return len(data) if not data.empty else 0
            return len(data) if data else 0

        self.logger.debug(
            "calculate_metrics_start",
            event="calculate_metrics_start",
            vtc_id=vtc_id,
            data_counts={
                "raw": safe_len(raw_data),
                "base": safe_len(base_raw_data),
                "compare": safe_len(compare_raw_data)
            },
            versions={
                "base": base_version,
                "compare": compare_version
            }
        )
        
        self._slice_diagnostics = []
        self._slice_fallbacks = []

        try:
            self.logger.info("Starting crashes metrics calculation", vtc_id=vtc_id)

            # Resolve version-specific dates with fallback to compare_date
            # Use version-specific dates if available, fallback to compare_date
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

            # Validate required individual parameters (now passed directly)
            if not all([compare_date or (base_version_date and compare_version_date), partner, vtc_entry]):
                return {
                    "status": "error",
                    "data": [],
                    "message": f"Missing required parameters: compare_date={compare_date}, partner={partner}, vtc_entry={bool(vtc_entry)}"
                }
            
            # Extract separated data from kwargs (passed by coordinator)
            base_raw_data_from_coordinator = kwargs.get('base_raw_data')
            compare_raw_data_from_coordinator = kwargs.get('compare_raw_data')
            
            # Extract time windows from pipeline parameters if provided
            release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
            
            # Time windows MUST come from pipeline configuration (crashes.json)
            if not pipeline_parameters:
                raise ValueError("pipeline_parameters is required but not provided. Ensure pipeline configuration is loaded.")

            # New format: separate windows for different purposes (REQUIRED)
            temporal_config = pipeline_parameters.get('comparison_temporal_config')

            if 'affected_device_count_window' in pipeline_parameters:
                self.affected_window_days = pipeline_parameters['affected_device_count_window']
                self.statistical_window_days = pipeline_parameters['statistical_analysis_window']
                self.window_days = self.statistical_window_days  # For backward compatibility
                self.logger.info(f"Using split time windows from config: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')", vtc_id=vtc_id)
            # Fall back to legacy single time_window (REQUIRED)
            elif 'time_window' in pipeline_parameters:
                time_window_days = pipeline_parameters['time_window']
                # Convert based on release type
                if release_type == 'pre':
                    self.affected_window_days = time_window_days
                    # For legacy format, statistical_window must also be in config
                    if 'statistical_analysis_window' not in pipeline_parameters:
                        raise ValueError("Legacy time_window format requires statistical_analysis_window in pipeline config")
                    self.statistical_window_days = pipeline_parameters['statistical_analysis_window']
                else:
                    self.affected_window_days = 1  # POST mode always uses 1 day for affected counts
                    self.statistical_window_days = time_window_days
                self.window_days = self.statistical_window_days  # For backward compatibility
                self.logger.warning(f"Using legacy time_window format from config: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}", vtc_id=vtc_id)
            else:
                # No time window config - FAIL FAST
                raise ValueError(
                    "Missing required time window configuration in pipeline_parameters. "
                    "Expected 'affected_device_count_window' and 'statistical_analysis_window' or 'time_window' in crashes.json"
                )
            
            # Get versions from parameters (preferred) or fallback to VTC entry
            if not base_version:
                base_version = vtc_entry.get('base_version') or vtc_entry.get('lkg_version')
            if not compare_version:
                compare_version = vtc_entry.get('compare_version') or vtc_entry.get('version_to_compare')
            
            if not all([base_version, compare_version]):
                return {
                    "status": "error",
                    "data": [],
                    "message": "Missing version information in VTC entry"
                }
            
            pipeline_filters = pipeline_parameters.get("penetration_filters") or {}
            metadata_filters = pipeline_parameters.get("penetration_filters_metadata") or {}
            payload_filters = pipeline_parameters.get("penetration_filters_payload") or {}
            raw_context_filters = pipeline_parameters.get("penetration_filters_raw_context") or {}

            context_filters = (
                pipeline_filters.get("context")
                or metadata_filters.get("context")
                or payload_filters.get("context")
                or raw_context_filters.get("context")
                or {}
            )
            if not isinstance(context_filters, dict):
                context_filters = {}

            base_tokens_initial = self._collect_penetration_tokens(
                "base",
                pipeline_filters,
                context_filters,
                vtc_entry,
                extra_filters=payload_filters,
            )
            compare_tokens_initial = self._collect_penetration_tokens(
                "compare",
                pipeline_filters,
                context_filters,
                vtc_entry,
                extra_filters=payload_filters,
            )

            def _merge_tokens(*sources: Any) -> List[str]:
                merged: List[str] = []
                seen: Set[str] = set()
                for source in sources:
                    for token in normalize_penetration_values(source):
                        token_str = str(token).strip()
                        if not token_str or token_str in seen:
                            continue
                        seen.add(token_str)
                        merged.append(token_str)
                return merged

            pipeline_base_filters = _merge_tokens(
                base_tokens_initial,
                pipeline_filters.get("base"),
                context_filters.get("base_filters"),
                metadata_filters.get("base"),
                metadata_filters.get("base_filters"),
                payload_filters.get("base"),
                payload_filters.get("base_filters"),
                raw_context_filters.get("base_filters"),
                pipeline_parameters.get("penetration_filters_base_tokens"),
            )

            pipeline_compare_filters = _merge_tokens(
                compare_tokens_initial,
                pipeline_filters.get("compare"),
                context_filters.get("compare_filters"),
                metadata_filters.get("compare"),
                metadata_filters.get("compare_filters"),
                payload_filters.get("compare"),
                payload_filters.get("compare_filters"),
                raw_context_filters.get("compare_filters"),
                pipeline_parameters.get("penetration_filters_compare_tokens"),
            )

            if not pipeline_base_filters:
                pipeline_base_filters = self._dedupe_filter_values(vtc_entry.get('base_penetration'))
            if not pipeline_compare_filters:
                pipeline_compare_filters = self._dedupe_filter_values(vtc_entry.get('current_penetration'))

            penetration_filters_payload = {
                "base": pipeline_base_filters,
                "compare": pipeline_compare_filters,
                "context": context_filters,
                "pipeline": pipeline_filters,
                "metadata": metadata_filters,
                "raw_context": raw_context_filters,
                "pipeline_payload": payload_filters,
            }

            sub_type_name = (
                pipeline_filters.get("sub_type_name")
                or metadata_filters.get("sub_type_name")
                or raw_context_filters.get("sub_type_name")
                or payload_filters.get("sub_type_name")
            )
            if sub_type_name:
                penetration_filters_payload["sub_type_name"] = sub_type_name

            sub_type_token_count = (
                pipeline_filters.get("sub_type_token_count")
                or metadata_filters.get("sub_type_token_count")
                or raw_context_filters.get("sub_type_token_count")
                or payload_filters.get("sub_type_token_count")
            )
            if sub_type_token_count is not None:
                penetration_filters_payload["sub_type_token_count"] = sub_type_token_count

            penetration_filters_payload["sub_type_tokens_truncated"] = (
                pipeline_filters.get("sub_type_tokens_truncated")
                or metadata_filters.get("sub_type_tokens_truncated")
                or raw_context_filters.get("sub_type_tokens_truncated")
                or payload_filters.get("sub_type_tokens_truncated")
                or False
            )

            penetration_filters_payload["sub_type_tokens"] = (
                pipeline_filters.get("sub_type_tokens")
                or metadata_filters.get("sub_type_tokens")
                or raw_context_filters.get("sub_type_tokens")
                or payload_filters.get("sub_type_tokens")
                or []
            )

            force_base_direct = self._should_force_direct_percentages(pipeline_base_filters)
            force_compare_direct = self._should_force_direct_percentages(pipeline_compare_filters)

            penetration_filters_payload["force_base_direct"] = force_base_direct
            penetration_filters_payload["force_compare_direct"] = force_compare_direct

            self.logger.debug(
                "Resolved penetration filters",
                extra={
                    "vtc_id": vtc_id,
                    "base_filters": pipeline_base_filters,
                    "compare_filters": pipeline_compare_filters,
                    "sub_type": penetration_filters_payload.get("sub_type_name"),
                },
            )

            self._latest_penetration_filters = penetration_filters_payload

            base_filters = pipeline_base_filters
            compare_filters = pipeline_compare_filters
            
            # Check for pre-fetched separated data from coordinator
            if raw_data is None and (base_raw_data_from_coordinator is not None or compare_raw_data_from_coordinator is not None):
                # Helper to check if data is empty (handles DataFrame and list)
                def _is_data_empty(data):
                    if data is None:
                        return True
                    if isinstance(data, pd.DataFrame):
                        return data.empty
                    return len(data) == 0
                
                # Helper to get first row value (handles DataFrame and list)
                def _get_first_row_value(data, key, default=None):
                    if _is_data_empty(data):
                        return default
                    if isinstance(data, pd.DataFrame):
                        if key in data.columns:
                            return data.iloc[0][key]
                        return default
                    return data[0].get(key, default) if isinstance(data[0], dict) else default
                
                # Use provided separated data directly from coordinator
                base_raw_data = base_raw_data_from_coordinator
                compare_raw_data = compare_raw_data_from_coordinator
                
                base_len = 0 if _is_data_empty(base_raw_data) else len(base_raw_data)
                compare_len = 0 if _is_data_empty(compare_raw_data) else len(compare_raw_data)

                self.logger.debug(f"[CRASHES_FIX] Using pre-fetched data: {base_len} base, {compare_len} compare records", vtc_id=vtc_id)

                if _is_data_empty(base_raw_data) and _is_data_empty(compare_raw_data):
                    return {
                        "status": "no_data",
                        "data": [],
                        "message": "No crashes data provided from coordinator",
                        "metadata": {
                            "penetration_filters": penetration_filters_payload,
                            "base_version_date": self._format_date_value(base_version_date),
                            "compare_version_date": self._format_date_value(compare_version_date),
                            "slice_diagnostics": getattr(self, '_slice_diagnostics', []),
                            "slice_fallbacks": getattr(self, '_slice_fallbacks', []),
                        },
                    }
                
                # Skip filtering if data is already aggregated
                if not _is_data_empty(base_raw_data) and _get_first_row_value(base_raw_data, '_is_aggregated'):
                    self.logger.info("Using pre-aggregated base data - skipping filtering", vtc_id=vtc_id)
                    base_diag = {"stage": "base_input", "status": "skipped_aggregation"}
                else:
                    base_raw_data, base_diag = self._filter_input_documents(
                        base_raw_data,
                        partner,
                        penetration_filters_payload['base'],
                        dataset_name='base_input',
                        vtc_id=vtc_id,
                    )
                
                if not _is_data_empty(compare_raw_data) and _get_first_row_value(compare_raw_data, '_is_aggregated'):
                    self.logger.info("Using pre-aggregated compare data - skipping filtering", vtc_id=vtc_id)
                    compare_diag = {"stage": "compare_input", "status": "skipped_aggregation"}
                else:
                    compare_raw_data, compare_diag = self._filter_input_documents(
                        compare_raw_data,
                        partner,
                        penetration_filters_payload['compare'],
                        dataset_name='compare_input',
                        vtc_id=vtc_id,
                    )
                self._slice_diagnostics.extend([base_diag, compare_diag])

                metrics_data = self._process_crashes_data_separated(
                    base_raw_data,
                    compare_raw_data,
                    base_version,
                    compare_version,
                    base_version_date,
                    compare_version_date,
                    partner,
                    vtc_entry,
                    penetration_filters=penetration_filters_payload,
                )
            elif raw_data is None:
                # Original fetch logic when no data provided
                # Fetch base version data with its penetration using base_version_date
                base_raw_data = self._fetch_crashes_data(
                    base_version_date,
                    partner,
                    base_version,
                    base_filters,
                )

                # Fetch compare version data with its penetration using compare_version_date
                compare_raw_data = self._fetch_crashes_data(
                    compare_version_date,
                    partner,
                    compare_version,
                    compare_filters,
                )
                
                self.logger.info(f"Fetched {len(base_raw_data)} base records and {len(compare_raw_data)} compare records", vtc_id=vtc_id)
                
                # Check if both are empty
                if not base_raw_data and not compare_raw_data:
                    return {
                        "status": "no_data",
                        "data": [],
                        "message": "No crashes data found for the specified date, partner, and penetrations",
                        "metadata": {
                            "penetration_filters": penetration_filters_payload,
                            "base_version_date": self._format_date_value(base_version_date),
                            "compare_version_date": self._format_date_value(compare_version_date),
                            "slice_diagnostics": getattr(self, '_slice_diagnostics', []),
                            "slice_fallbacks": getattr(self, '_slice_fallbacks', []),
                        },
                    }
                
                # Process base and compare data SEPARATELY
                # Skip filtering if data is already aggregated
                if base_raw_data and base_raw_data[0].get('_is_aggregated'):
                    self.logger.info("Using pre-aggregated base data - skipping filtering", vtc_id=vtc_id)
                    base_diag = {"stage": "base_input", "status": "skipped_aggregation"}
                else:
                    base_raw_data, base_diag = self._filter_input_documents(
                        base_raw_data,
                        partner,
                        penetration_filters_payload['base'],
                        dataset_name='base_input',
                        vtc_id=vtc_id,
                    )
                
                if compare_raw_data and compare_raw_data[0].get('_is_aggregated'):
                    self.logger.info("Using pre-aggregated compare data - skipping filtering", vtc_id=vtc_id)
                    compare_diag = {"stage": "compare_input", "status": "skipped_aggregation"}
                else:
                    compare_raw_data, compare_diag = self._filter_input_documents(
                        compare_raw_data,
                        partner,
                        penetration_filters_payload['compare'],
                        dataset_name='compare_input',
                        vtc_id=vtc_id,
                    )
                self._slice_diagnostics.extend([base_diag, compare_diag])

                metrics_data = self._process_crashes_data_separated(
                    base_raw_data,
                    compare_raw_data,
                    base_version,
                    compare_version,
                    base_version_date,
                    compare_version_date,
                    partner,
                    vtc_entry,
                    penetration_filters=penetration_filters_payload,
                )
            
            # Handle both DataFrame and List return types
            is_empty = (isinstance(metrics_data, pd.DataFrame) and metrics_data.empty) or \
                       (isinstance(metrics_data, list) and len(metrics_data) == 0) or \
                       (metrics_data is None)
            if is_empty:
                self.logger.warning("No metrics calculated from crashes data", vtc_id=vtc_id)
                return {
                    "status": "no_data",
                    "data": pd.DataFrame(),
                    "message": "No metrics calculated from crashes data",
                    "metadata": {
                        "penetration_filters": penetration_filters_payload,
                        "base_version_date": self._format_date_value(base_version_date),
                        "compare_version_date": self._format_date_value(compare_version_date),
                        "slice_diagnostics": getattr(self, '_slice_diagnostics', []),
                        "slice_fallbacks": getattr(self, '_slice_fallbacks', []),
                    },
                }
            
            metrics_count = len(metrics_data) if isinstance(metrics_data, (list, pd.DataFrame)) else 0
            self.logger.info(f"Calculated {metrics_count} initial metrics", vtc_id=vtc_id)
            
            # Calculate moving averages and standard deviations
            # CRITICAL: Pass base_version_date for correct historical window calculation
            enhanced_metrics = self._calculate_statistical_metrics(
                metrics_data, base_version, compare_date, partner, base_version_date
            )
            
            enhanced_count = len(enhanced_metrics) if isinstance(enhanced_metrics, (list, pd.DataFrame)) else 0
            self.logger.info(f"Successfully calculated {enhanced_count} crashes metrics with statistical enhancements", vtc_id=vtc_id)
            
            # Validate counts are reasonable (not inflated)
            is_enhanced_empty = (isinstance(enhanced_metrics, pd.DataFrame) and enhanced_metrics.empty) or \
                                (isinstance(enhanced_metrics, list) and len(enhanced_metrics) == 0)
            if not is_enhanced_empty:
                # Get sample - handle both DataFrame and List
                if isinstance(enhanced_metrics, pd.DataFrame):
                    sample = enhanced_metrics.iloc[0].to_dict() if not enhanced_metrics.empty else {}
                else:
                    sample = enhanced_metrics[0] if enhanced_metrics else {}
                
                if isinstance(sample, dict):
                    base_count = sample.get('base_affected_count', 0)
                    compare_count = sample.get('compare_affected_count', 0)
                    
                    # Log counts for verification
                    self.logger.debug(f"[CRASHES_FIX] Sample counts - base: {base_count}, compare: {compare_count}")
                    
                    # Warn if suspiciously high counts (potential contamination)
                    if base_count > 1000000 or compare_count > 1000000:
                        self.logger.warning(f"[CRASHES_FIX] SUSPICIOUSLY HIGH COUNTS DETECTED: base={base_count}, compare={compare_count} - possible data contamination")
            
            return {
                "status": "success",
                "data": enhanced_metrics,
                "message": f"Calculated {enhanced_count} crashes metrics",
                "analysis_settings": {
                    "statistical_window_days": self.statistical_window_days,
                    "affected_window_days": self.affected_window_days,
                    "temporal_config": temporal_config
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": pipeline_parameters.get('comparison_type', 'Date Wise Comparison'),
                "metadata": {
                    "penetration_filters": penetration_filters_payload,
                    "base_version_date": self._format_date_value(base_version_date),
                    "compare_version_date": self._format_date_value(compare_version_date),
                    "slice_diagnostics": getattr(self, '_slice_diagnostics', []),
                    "slice_fallbacks": getattr(self, '_slice_fallbacks', []),
                },
            }
            
        except Exception as e:
            self.logger.error(f"Error calculating crashes metrics: {str(e)}", vtc_id=vtc_id)
            return {
                "status": "error",
                "data": [],
                "message": f"Error calculating metrics: {str(e)}"
            }
    
    def _format_date_value(self, value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, pd.Timestamp):
            return value.strftime('%Y-%m-%d')
        if isinstance(value, datetime):
            return value.strftime('%Y-%m-%d')
        if isinstance(value, str):
            return value.split('T')[0]
        try:
            return pd.to_datetime(value).strftime('%Y-%m-%d')
        except Exception:
            return str(value)

    def _dedupe_filter_values(self, values: Optional[Union[List[Any], Any]]) -> List[str]:
        deduped: List[str] = []
        if values is None:
            return deduped
        iterable = values if isinstance(values, (list, tuple, set)) else [values]
        for value in iterable:
            value_str = str(value).strip()
            if not value_str:
                continue
            if value_str not in deduped:
                deduped.append(value_str)
        return deduped

    def _collect_penetration_tokens(
        self,
        side: str,
        pipeline_filters: Optional[Dict[str, Any]],
        context_filters: Optional[Dict[str, Any]],
        vtc_entry: Optional[Dict[str, Any]],
        extra_filters: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        pipeline_filters = pipeline_filters or {}
        context_filters = context_filters or {}
        extra_filters = extra_filters or {}
        vtc_entry = vtc_entry or {}

        candidates: List[Any] = []
        side_lower = (side or "").strip().lower()

        if side_lower == "base":
            candidates.extend(
                [
                    pipeline_filters.get("base"),
                    context_filters.get("base_filters"),
                    extra_filters.get("base"),
                    extra_filters.get("base_filters"),
                    vtc_entry.get("_resolved_base_penetrations"),
                    vtc_entry.get("base_penetration_normalized"),
                    vtc_entry.get("base_penetration"),
                ]
            )
        else:
            candidates.extend(
                [
                    pipeline_filters.get("compare"),
                    context_filters.get("compare_filters"),
                    extra_filters.get("compare"),
                    extra_filters.get("compare_filters"),
                    vtc_entry.get("_resolved_compare_penetrations"),
                    vtc_entry.get("compare_penetration_normalized"),
                    vtc_entry.get("compare_penetration"),
                    vtc_entry.get("current_penetration"),
                ]
            )

        tokens: List[str] = []
        seen: Set[str] = set()

        for candidate in candidates:
            for token in normalize_penetration_values(candidate):
                token_str = str(token).strip()
                if not token_str:
                    continue
                if token_str in seen:
                    continue
                seen.add(token_str)
                tokens.append(token_str)

        return tokens

    def _should_force_direct_percentages(self, tokens: List[str]) -> bool:
        if not tokens:
            return False

        for token in tokens:
            if token and is_combined_penetration(token):
                return True

        return False

    def _ensure_normalized_xconf_column(
        self, data: Optional[pd.DataFrame]
    ) -> Optional[pd.DataFrame]:
        if data is None or data.empty:
            return data

        if "xconf_group_normalized" in data.columns or "xconf_group" not in data.columns:
            return data

        working = data.copy()
        # VECTORIZED: Use .map() instead of .apply() - normalize_xconf_value handles None/NaN
        working.loc[:, "xconf_group_normalized"] = working["xconf_group"].map(normalize_xconf_value)
        return working

    def _filter_by_penetration_groups(
        self,
        data: pd.DataFrame,
        normalized_groups: Optional[List[str]],
        context: str,
        version_label: Optional[str] = None,
    ) -> pd.DataFrame:
        if data is None or data.empty or not normalized_groups:
            return data

        working = self._ensure_normalized_xconf_column(data)

        if "_is_aggregated" in working.columns:
            aggregated_mask = working["_is_aggregated"].fillna(False).astype(bool)
            aggregated_rows = working[aggregated_mask]
            non_aggregated_rows = working[~aggregated_mask]
        else:
            aggregated_rows = pd.DataFrame(columns=working.columns)
            non_aggregated_rows = working

        column_name = None
        if "xconf_group_normalized" in non_aggregated_rows.columns:
            column_name = "xconf_group_normalized"
        elif "xconf_group" in non_aggregated_rows.columns:
            # VECTORIZED: Use .map() instead of .apply() - normalize_xconf_value handles None/NaN
            non_aggregated_rows = non_aggregated_rows.copy()
            non_aggregated_rows.loc[:, "xconf_group_normalized"] = non_aggregated_rows["xconf_group"].map(normalize_xconf_value)
            column_name = "xconf_group_normalized"

        if not column_name:
            return pd.concat([non_aggregated_rows, aggregated_rows], ignore_index=True, sort=False)

        normalized_match_tokens: List[str] = []
        for token in normalized_groups:
            if token is None:
                continue
            normalized_token = normalize_xconf_value(token)
            if normalized_token and normalized_token not in normalized_match_tokens:
                normalized_match_tokens.append(normalized_token)

        if not normalized_match_tokens:
            normalized_match_tokens = [""]

        filtered_non_aggregated = non_aggregated_rows[
            non_aggregated_rows[column_name].isin(normalized_match_tokens)
        ].copy()

        if not aggregated_rows.empty:
            combined = pd.concat([aggregated_rows, filtered_non_aggregated], ignore_index=True, sort=False)
        else:
            combined = filtered_non_aggregated

        return combined

    def _parse_date_value(self, value: Any) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime()
        if isinstance(value, str):
            try:
                return datetime.strptime(value[:10], '%Y-%m-%d')
            except Exception:
                try:
                    return pd.to_datetime(value).to_pydatetime()
                except Exception:
                    return None
        try:
            return pd.to_datetime(value).to_pydatetime()
        except Exception:
            return None
    
    def _has_hierarchical_structure(self, parameters: Dict) -> bool:
        """
        Check if parameters have hierarchical structure (levelone, leveltwo, etc.).
        
        Args:
            parameters: Parameters dictionary to check
            
        Returns:
            True if hierarchical structure detected
        """
        for param_key, param_value in parameters.items():
            if isinstance(param_value, dict):
                # Check for level arrays
                for level_name in ['levelone', 'leveltwo', 'levelthree', 'levelfour', 'levelfive']:
                    if level_name in param_value and isinstance(param_value[level_name], list):
                        return True
        return False
    
    def _fetch_crashes_data(self, compare_date: str, partner: str, 
                           version: str = None, xconf_group: str = None) -> List[Dict]:
        """
        Fetch crashes data using optimized aggregation.
        
        Args:
            compare_date: Date for analysis
            partner: Partner name
            version: Specific version to fetch (optional)
            xconf_group: Specific xconf_group to fetch (optional)
            
        Returns:
            List of crashes data documents (aggregated)
        """
        try:
            # Use new aggregation path
            self.logger.info(f"Fetching aggregated crashes data for version: {version}, date: {compare_date}")
            
            # Convert date if needed
            if isinstance(compare_date, str):
                try:
                    date_obj = datetime.strptime(compare_date[:10], '%Y-%m-%d')
                except ValueError:
                    date_obj = datetime.fromisoformat(compare_date.replace("Z", "+00:00"))
            else:
                date_obj = compare_date

            # Prepare penetration list
            penetration_list = None
            if xconf_group:
                if isinstance(xconf_group, list):
                    penetration_list = xconf_group
                else:
                    penetration_list = [str(xconf_group)]

            cursor = self.data_fetcher.fetch_crashes_aggregated(
                target_date=date_obj,
                versions=[version] if version else [],
                partner=partner,
                penetration=penetration_list
            )
            
            results = list(cursor)
            
            # Mark as aggregated for downstream handling
            for r in results:
                r['_is_aggregated'] = True
                # Ensure version column matches expected for filtering
                if 'version' not in r and version:
                    r['version'] = version
            
            self.logger.info(f"Fetched {len(results)} aggregated records")
            return results
            
        except Exception as e:
            self.logger.error(f"Error fetching aggregated crashes data: {str(e)}")
            return []
    
    def _validate_single_source(self, df: pd.DataFrame, expected_source: str) -> pd.DataFrame:
        """
        Validate DataFrame contains only data from expected source.
        
        Args:
            df: DataFrame to validate
            expected_source: 'base' or 'compare'
        
        Returns:
            Validated DataFrame
        """
        if df.empty:
            return df
            
        if '_data_source' in df.columns:
            sources = df['_data_source'].unique()
            if len(sources) > 1:
                self.logger.error(f"[CRASHES_FIX] DATA CONTAMINATION DETECTED: Multiple sources {sources} in single DataFrame", extra={})
                # Filter to correct source
                return df[df['_data_source'] == expected_source]
            elif len(sources) == 1 and sources[0] != expected_source:
                self.logger.error(f"[CRASHES_FIX] WRONG SOURCE: Expected {expected_source}, got {sources[0]}")
                return pd.DataFrame()  # Return empty if wrong source
        return df
    
    def _add_data_source_identifiers(self, data: Union[pd.DataFrame, List[Dict]], source_type: str) -> Union[pd.DataFrame, List[Dict]]:
        """
        Add unique identifiers to track data source and prevent contamination.
        
        Args:
            data: DataFrame or List of documents
            source_type: 'base' or 'compare'
        
        Returns:
            Same type as input with added identifiers
        """
        if data is None:
            return data
            
        if isinstance(data, pd.DataFrame):
            if data.empty:
                return data
            # Add columns to DataFrame
            data = data.copy()
            data['_data_source'] = source_type
            data['_doc_id'] = [f"{source_type}_{uuid.uuid4().hex[:8]}" for _ in range(len(data))]
            self.logger.debug(f"[CRASHES_FIX] Added identifiers to {len(data)} {source_type} documents (DataFrame)")
            return data
        else:
            # List path
            if not data:
                return data
            for doc in data:
                doc['_data_source'] = source_type
                doc['_doc_id'] = f"{source_type}_{uuid.uuid4().hex[:8]}"
            self.logger.debug(f"[CRASHES_FIX] Added identifiers to {len(data)} {source_type} documents")
            return data

    def _filter_by_date_window(self, data: Union[pd.DataFrame, List[Dict]], compare_date_str: str, window_days: int) -> pd.DataFrame:
        """Filter data to specific date window using vectorized pandas operations.
        
        Args:
            data: DataFrame or List[Dict] to filter
            compare_date_str: Target date for filtering
            window_days: Number of days in the window
            
        Returns:
            DataFrame with filtered data (empty DataFrame if no matches)
        """
        # Handle empty input - return empty DataFrame
        if data is None:
            return pd.DataFrame()
        if isinstance(data, pd.DataFrame):
            if data.empty:
                return pd.DataFrame()
            df = data.copy()
        elif isinstance(data, list):
            if not data:
                return pd.DataFrame()
            df = pd.DataFrame(data)
        else:
            return pd.DataFrame()
            
        # Convert metrics_date to datetime vectorized
        # metrics_date can be string or datetime
        df['dt_obj'] = pd.to_datetime(df['metrics_date'], errors='coerce')
        df = df.dropna(subset=['dt_obj'])
        
        if df.empty:
            return pd.DataFrame()
            
        # Normalize to date only for comparison
        df['dt'] = df['dt_obj'].dt.date
        
        # Parse compare date
        if isinstance(compare_date_str, str):
            target_date = datetime.strptime(compare_date_str[:10], '%Y-%m-%d').date()
        elif isinstance(compare_date_str, (datetime, pd.Timestamp)):
            target_date = compare_date_str.date()
        else:
            target_date = compare_date_str
            
        if window_days == 1:
            # For single day, exact match
            mask = (df['dt'] == target_date)
        else:
            # For multiple days, use range
            start_date = target_date - timedelta(days=window_days)
            mask = (df['dt'] >= start_date) & (df['dt'] <= target_date)
            
        filtered_df = df[mask]
        
        if filtered_df.empty:
            return pd.DataFrame()
            
        # Remove the temporary columns and return DataFrame (full DataFrame pipeline)
        return filtered_df.drop(columns=['dt_obj', 'dt'])

    def _filter_input_documents(
        self,
        documents: List[Dict[str, Any]],
        partner: Optional[str],
        penetration_filters: Optional[List[str]],
        *,
        dataset_name: str,
        vtc_id: Optional[str],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        diagnostics: Dict[str, Any] = {
            "stage": dataset_name,
            "rows_before": len(documents),
            "partner": partner,
            "penetration_filters": penetration_filters or [],
        }

        if not documents:
            diagnostics["rows_after"] = 0
            diagnostics["status"] = "empty_input"
            return documents, diagnostics

        normalized_partner = self._normalize_partner_value(partner)
        normalized_filters = {
            str(value).strip().lower()
            for value in (penetration_filters or [])
            if value is not None and str(value).strip()
        }

        # Convert to DataFrame for high-performance vectorized filtering
        df = pd.DataFrame(documents)
        
        # VECTORIZED attribute extraction using .map() (FIXED: was using slow .apply())
        # Extract partner and xconf_group from nested 'attributes' dict in one pass
        if 'attributes' in df.columns:
            # Use .map() with dict.get - much faster than .apply(lambda)
            attr_series = df['attributes']
            df['_attr_partner'] = attr_series.map(lambda x: x.get('partner') if isinstance(x, dict) else None)
            df['_attr_xconf'] = attr_series.map(lambda x: x.get('xconf_group') if isinstance(x, dict) else None)
        else:
            df['_attr_partner'] = None
            df['_attr_xconf'] = None
        
        # VECTORIZED unique groups extraction for diagnostics (FIXED: was using df.apply(axis=1))
        # Coalesce xconf_group column with extracted attribute value
        xconf_for_diag = df['xconf_group'] if 'xconf_group' in df.columns else pd.Series([None] * len(df), index=df.index)
        xconf_for_diag = xconf_for_diag.fillna(df['_attr_xconf'])
        diagnostics["unique_groups_before"] = sorted(xconf_for_diag.astype(str).str.lower().unique())

        # VECTORIZED partner extraction with fallback
        if 'partner' in df.columns:
            df['partner_val'] = df['_attr_partner'].fillna(df['partner'])
        else:
            df['partner_val'] = df['_attr_partner']

        # VECTORIZED group extraction - populate xconf_group if missing
        if 'xconf_group' not in df.columns:
            df['xconf_group'] = df['_attr_xconf']
        
        # Clean up temporary columns
        df = df.drop(columns=['_attr_partner', '_attr_xconf'], errors='ignore')

        # Apply vectorized filters
        mask = pd.Series(True, index=df.index)
        
        if normalized_partner:
            mask &= (df['partner_val'].astype(str).str.lower() == normalized_partner)
            
        if normalized_filters:
            mask &= (df['xconf_group'].astype(str).str.lower().isin(normalized_filters))

        filtered_df = df[mask].copy()
        
        # Update diagnostics
        diagnostics["rows_after"] = len(filtered_df)
        diagnostics["status"] = "ok" if not filtered_df.empty else "empty_after_filters"
        
        if not filtered_df.empty:
            diagnostics["unique_groups_after"] = sorted(filtered_df['xconf_group'].astype(str).str.lower().unique())
        else:
            diagnostics["unique_groups_after"] = []

        # OPTION 4: Return DataFrame directly instead of converting to List[Dict]
        if filtered_df.empty:
            self.logger.warning(
                "Crashes input filtering removed all rows",
                extra={
                    "stage": dataset_name,
                    "vtc_id": vtc_id,
                    "partner": normalized_partner,
                    "filters": list(normalized_filters),
                    "groups_before": diagnostics["unique_groups_before"],
                },
            )
        else:
            self.logger.info(
                "Crashes input filter summary",
                extra={
                    "stage": dataset_name,
                    "vtc_id": vtc_id,
                    "rows_before": diagnostics["rows_before"],
                    "rows_after": diagnostics["rows_after"],
                    "partner": normalized_partner,
                    "filters": list(normalized_filters),
                    "groups_before": diagnostics["unique_groups_before"],
                    "groups_after": diagnostics["unique_groups_after"],
                },
            )

        # OPTION 4: Return DataFrame directly
        return filtered_df, diagnostics

    def _normalize_partner_value(self, partner: Optional[str]) -> Optional[str]:
        if partner is None:
            return None
        partner_str = str(partner).strip().lower()
        return partner_str or None
    
    def _process_crashes_data_separated(
        self,
        base_raw_data: Union[pd.DataFrame, List[Dict]],
        compare_raw_data: Union[pd.DataFrame, List[Dict]],
        base_version: str,
        compare_version: str,
        base_version_date,
        compare_version_date,
        partner: str,
        vtc_entry: Dict,
        penetration_filters: Optional[Dict[str, List[str]]] = None,
    ) -> pd.DataFrame:
        """
        Process base and compare crashes data SEPARATELY to prevent cross-contamination.

        Args:
            base_raw_data: Raw crashes data for base version only (DataFrame or List[Dict])
            compare_raw_data: Raw crashes data for compare version only (DataFrame or List[Dict])
            base_version: Base version for comparison
            compare_version: Compare version
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            partner: Partner name
            vtc_entry: VTC entry data
            
        Returns:
            DataFrame of processed metrics with proper separation
        """
        # Extract vtc_id for logging context
        vtc_id = str(vtc_entry.get('_id', 'unknown')) if vtc_entry else None
        
        # Helper functions for DataFrame/List compatibility
        def is_empty(data) -> bool:
            """Check if data is empty (handles DataFrame and list)."""
            if data is None:
                return True
            if isinstance(data, pd.DataFrame):
                return data.empty
            return len(data) == 0
        
        def get_len(data) -> int:
            """Get length of data (handles DataFrame and list)."""
            if data is None:
                return 0
            return len(data)
        
        def get_first_row(data) -> Dict:
            """Get first row as dict (handles DataFrame and list)."""
            if is_empty(data):
                return {}
            if isinstance(data, pd.DataFrame):
                return data.iloc[0].to_dict()
            return data[0]
        
        def is_aggregated(data) -> bool:
            """Check if data is pre-aggregated (handles DataFrame and list)."""
            if is_empty(data):
                return False
            first = get_first_row(data)
            return first.get('_is_aggregated', False)
        
        try:
            self.logger.info("Processing crashes data with SEPARATED base and compare data", vtc_id=vtc_id)
            if penetration_filters:
                self.logger.debug(
                    "Crashes penetration filters",
                    extra={
                        "vtc_id": vtc_id,
                        "base": penetration_filters.get('base'),
                        "compare": penetration_filters.get('compare'),
                    },
                )

            # Early release type detection for proper data filtering
            release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

            # Get time windows from configuration (MUST be loaded in calculate_metrics)
            if not hasattr(self, 'affected_window_days') or not hasattr(self, 'statistical_window_days'):
                raise ValueError(
                    "Time windows not loaded from pipeline config. "
                    "Ensure calculate_metrics() was called first to load pipeline_parameters from crashes.json"
                )

            affected_window = self.affected_window_days
            statistical_window = self.statistical_window_days

            self.logger.info(f"Processing {release_type} release (separated): affected_window={affected_window} days, statistical_window={statistical_window} days", vtc_id=vtc_id)
            
            # Filter data BEFORE flattening based on release type
            if not is_empty(base_raw_data):
                sample_base_date = get_first_row(base_raw_data).get('metrics_date')
                self.logger.info(
                    "Base sample before date filter",
                    extra={
                        "vtc_id": vtc_id,
                        "metrics_date": str(sample_base_date),
                        "target_date": base_version_date,
                        "release_type": release_type,
                    },
                )
            if not is_empty(compare_raw_data):
                sample_compare_date = get_first_row(compare_raw_data).get('metrics_date')
                self.logger.info(
                    "Compare sample before date filter",
                    extra={
                        "vtc_id": vtc_id,
                        "metrics_date": str(sample_compare_date),
                        "target_date": compare_version_date,
                        "release_type": release_type,
                    },
                )

            if release_type == 'post':
                # POST: Use single day for affected counts
                self.logger.info("POST release: Filtering to version-specific dates for affected counts (separated)", vtc_id=vtc_id)
                
                # Optimized path: skip date window filtering if already aggregated by DB
                if is_aggregated(base_raw_data):
                    filtered_base_data = base_raw_data
                    self.statistical_base_data = base_raw_data
                else:
                    filtered_base_data = self._filter_by_date_window(base_raw_data, base_version_date, 1)
                    self.statistical_base_data = self._filter_by_date_window(base_raw_data, base_version_date, statistical_window)

                if is_aggregated(compare_raw_data):
                    filtered_compare_data = compare_raw_data
                else:
                    filtered_compare_data = self._filter_by_date_window(compare_raw_data, compare_version_date, 1)
            else:
                # PRE: Use affected window for averaging BASE VERSION ONLY
                # Compare version uses SINGLE DAY for 1:1 mapping with daily_metrics
                self.logger.info(f"PRE release: Filtering base to {affected_window} days for averaging (separated)", vtc_id=vtc_id)
                self.logger.info(f"PRE release: Filtering compare to SINGLE DAY (date: {compare_version_date}) (separated)", vtc_id=vtc_id)
                
                if is_aggregated(base_raw_data):
                    filtered_base_data = base_raw_data
                    self.statistical_base_data = base_raw_data
                else:
                    filtered_base_data = self._filter_by_date_window(base_raw_data, base_version_date, affected_window)
                    self.statistical_base_data = self._filter_by_date_window(base_raw_data, base_version_date, statistical_window)

                if is_aggregated(compare_raw_data):
                    filtered_compare_data = compare_raw_data
                else:
                    filtered_compare_data = self._filter_by_date_window(compare_raw_data, compare_version_date, 1)  # ← FIXED: Single day only

            
            if hasattr(self, '_slice_diagnostics'):
                self._slice_diagnostics.append({
                    "stage": "base_date_filter",
                    "rows_before": get_len(base_raw_data),
                    "rows_after": get_len(filtered_base_data),
                    "target_date": base_version_date,
                    "release_type": release_type,
                })
                self._slice_diagnostics.append({
                    "stage": "compare_date_filter",
                    "rows_before": get_len(compare_raw_data),
                    "rows_after": get_len(filtered_compare_data),
                    "target_date": compare_version_date,
                    "release_type": release_type,
                })
                if self.statistical_base_data is not None:
                    self._slice_diagnostics.append({
                        "stage": "statistical_window_preserve",
                        "rows_after": get_len(self.statistical_base_data),
                        "window_days": statistical_window,
                    })

            self.logger.info(f"Filtered base data from {get_len(base_raw_data)} to {get_len(filtered_base_data)} documents", vtc_id=vtc_id)
            self.logger.info(f"Filtered compare data from {get_len(compare_raw_data)} to {get_len(filtered_compare_data)} documents", vtc_id=vtc_id)
            
            # Add unique identifiers to track data source (after filtering)
            if not is_empty(filtered_base_data):
                filtered_base_data = self._add_data_source_identifiers(filtered_base_data, 'base')
            if not is_empty(filtered_compare_data):
                filtered_compare_data = self._add_data_source_identifiers(filtered_compare_data, 'compare')
            
            # Process base and compare data completely separately
            import time as _time
            
            # Helper to convert to list for flatten_hierarchical_data (which expects list)
            def to_list_for_flatten(data):
                if isinstance(data, pd.DataFrame):
                    return data.to_dict('records')
                return data
            
            # Step 1: Flatten filtered base data ONLY
            _t_flatten_base_start = _time.time()
            self.logger.info(f"Processing base version data: {get_len(filtered_base_data)} documents", vtc_id=vtc_id)
            if not is_empty(filtered_base_data):
                # Optimized path: if already aggregated, skip expensive flattening
                if is_aggregated(filtered_base_data):
                    self.logger.info("Using pre-aggregated base data", vtc_id=vtc_id)
                    base_flattened = filtered_base_data if isinstance(filtered_base_data, pd.DataFrame) else pd.DataFrame(filtered_base_data)
                else:
                    base_flattened = self.schema_transformer.flatten_hierarchical_data(to_list_for_flatten(filtered_base_data))
                self.logger.info(f"Base data flattened: {base_flattened.shape if not base_flattened.empty else 'empty'}", vtc_id=vtc_id)
            else:
                base_flattened = pd.DataFrame()
                self.logger.debug("No base data to flatten", vtc_id=vtc_id)
            _t_flatten_base = _time.time() - _t_flatten_base_start
            
            # Step 2: Flatten filtered compare data ONLY
            _t_flatten_compare_start = _time.time()
            self.logger.info(f"Processing compare version data: {get_len(filtered_compare_data)} documents", vtc_id=vtc_id)
            if not is_empty(filtered_compare_data):
                # Optimized path: if already aggregated, skip expensive flattening
                if is_aggregated(filtered_compare_data):
                    self.logger.info("Using pre-aggregated compare data", vtc_id=vtc_id)
                    compare_flattened = filtered_compare_data if isinstance(filtered_compare_data, pd.DataFrame) else pd.DataFrame(filtered_compare_data)
                else:
                    compare_flattened = self.schema_transformer.flatten_hierarchical_data(to_list_for_flatten(filtered_compare_data))
                self.logger.info(f"Compare data flattened: {compare_flattened.shape if not compare_flattened.empty else 'empty'}", vtc_id=vtc_id)
            else:
                compare_flattened = pd.DataFrame()
                self.logger.warning("No compare data to flatten", vtc_id=vtc_id)
            _t_flatten_compare = _time.time() - _t_flatten_compare_start
            
            self.logger.info(
                f"[PERF_TIMING] Flattening: base={_t_flatten_base:.2f}s, compare={_t_flatten_compare:.2f}s, "
                f"base_rows={len(base_flattened) if not base_flattened.empty else 0}, "
                f"compare_rows={len(compare_flattened) if not compare_flattened.empty else 0}",
                vtc_id=vtc_id
            )
            
            # Detect version column for filtering - only use 'version' if it exists
            base_version_col = 'version' if not base_flattened.empty and 'version' in base_flattened.columns else None
            compare_version_col = 'version' if not compare_flattened.empty and 'version' in compare_flattened.columns else None
            
            self.logger.debug(f"[CRASHES_FIX] Version columns - base: {base_version_col}, compare: {compare_version_col}")
            
            # Validate and filter to ensure correct version
            if not base_flattened.empty and base_version_col is not None:
                original_base_count = len(base_flattened)
                base_flattened = base_flattened[base_flattened[base_version_col] == base_version]
                self.logger.debug(f"[CRASHES_FIX] Base version filter: {original_base_count} → {len(base_flattened)} rows")
            
            if not compare_flattened.empty and compare_version_col is not None:
                original_compare_count = len(compare_flattened)
                compare_flattened = compare_flattened[compare_flattened[compare_version_col] == compare_version]
                self.logger.debug(f"[CRASHES_FIX] Compare version filter: {original_compare_count} → {len(compare_flattened)} rows")
            
            _t_summarize_start = _time.time()
            base_summary = self._summarize_metrics_by_path(base_flattened, 'base', vtc_id)
            compare_summary = self._summarize_metrics_by_path(compare_flattened, 'compare', vtc_id)
            _t_summarize = _time.time() - _t_summarize_start

            # Ensure summaries are detached copies before merging to avoid chained assignment warnings
            base_summary = base_summary.copy(deep=True)
            compare_summary = compare_summary.copy(deep=True)

            common_cols = ['metric_path', 'marker', 'error_code', 'hierarchy_level', 'metric_level']
            metrics_list: List[Dict[str, Any]] = []

            if base_summary.empty and compare_summary.empty:
                self.logger.info("No metrics available after summarization", vtc_id=vtc_id)
                return metrics_list

            _t_merge_start = _time.time()
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", "ChainedAssignmentError", FutureWarning)
                combined = base_summary.merge(compare_summary, on=common_cols, how='outer')
                combined = combined.copy()

                numeric_cols = [
                    'base_metrics', 'base_affected_count', 'base_total_devices',
                    'compare_metrics', 'compare_affected_count', 'compare_total_devices'
                ]

                for col in numeric_cols:
                    if col in combined.columns:
                        combined.loc[:, col] = combined[col].fillna(0)

                # Ensure hierarchy/metric levels are integers
                for col in ['hierarchy_level', 'metric_level']:
                    if col in combined.columns:
                        combined.loc[:, col] = combined[col].fillna(0).astype(int)

                combined.loc[:, 'marker'] = combined['marker'].fillna('unknown')
                combined.loc[:, 'error_code'] = combined['error_code'].fillna('')
            _t_merge = _time.time() - _t_merge_start

            self.logger.info(
                f"[PERF_TIMING] Summarize={_t_summarize:.2f}s, Merge={_t_merge:.2f}s, "
                f"base_summary={len(base_summary)}, compare_summary={len(compare_summary)}, combined={len(combined)}",
                vtc_id=vtc_id
            )

            base_vtc_total = self._get_vtc_total_devices(vtc_entry, 'base')
            compare_vtc_total = self._get_vtc_total_devices(vtc_entry, 'compare')

            # ============ VECTORIZED PROCESSING (replaces iterrows loop) ============
            _t_vectorized_start = _time.time()
            # Work on a fresh copy to avoid chained assignment warnings
            df = combined.copy()
            
            # Extract parameter from metric_path using vectorized string operations
            metric_paths = df['metric_path'].fillna('')
            path_tokens = metric_paths.str.split('/').str[-1].str.strip()
            
            # Determine parameter values: use path token if valid, else marker
            has_token = path_tokens.astype(bool)
            marker_col = df['marker'].fillna('unknown')
            
            # For numeric tokens, keep as string initially (convert in final dict if needed)
            df.loc[:, '_parameter'] = np.where(has_token, path_tokens, marker_col)
            
            # Resolve total devices vectorized
            base_total_col = df['base_total_devices'].fillna(0).astype(int)
            compare_total_col = df['compare_total_devices'].fillna(0).astype(int)
            df.loc[:, '_base_total'] = np.where(base_total_col > 0, base_total_col, base_vtc_total)
            df.loc[:, '_compare_total'] = np.where(compare_total_col > 0, compare_total_col, compare_vtc_total)
            
            # Calculate affected counts
            df.loc[:, '_base_affected'] = df['base_affected_count'].fillna(0).astype(int)
            df.loc[:, '_compare_affected'] = df['compare_affected_count'].fillna(0).astype(int)
            
            # Calculate percentages vectorized (avoid division by zero)
            base_metrics = np.where(
                df['_base_total'] > 0,
                (df['_base_affected'] / df['_base_total']) * 100,
                0.0
            )
            compare_metrics = np.where(
                df['_compare_total'] > 0,
                (df['_compare_affected'] / df['_compare_total']) * 100,
                0.0
            )
            df.loc[:, '_base_metrics'] = base_metrics
            df.loc[:, '_compare_metrics'] = compare_metrics
            
            # Calculate percentage difference vectorized
            df.loc[:, '_percentage_diff'] = np.where(
                df['_base_metrics'] > 0,
                ((df['_compare_metrics'] - df['_base_metrics']) / df['_base_metrics']) * 100,
                np.where(df['_compare_metrics'] > 0, 100.0, 0.0)
            )
            
            # Round metrics columns
            df.loc[:, '_base_metrics'] = df['_base_metrics'].round(4)
            df.loc[:, '_compare_metrics'] = df['_compare_metrics'].round(4)
            
            # Build result DataFrame with all required columns
            result_df = pd.DataFrame({
                'metric_path': df['metric_path'],
                'hierarchy_level': df['hierarchy_level'].fillna(0).astype(int),
                'compare_date': compare_version_date,
                'base_version': base_version,
                'compare_version': compare_version,
                'parameter': df['_parameter'],
                'partner': partner,
                'marker': marker_col,
                'crash_signature': marker_col,
                'error_code': df['error_code'].fillna(''),
                'comparison_type': vtc_entry.get('comparison_type', 'Version Wise Comparison'),
                'current_penetration': vtc_entry.get('current_penetration', 'general_population'),
                'compare_affected_count': df['_compare_affected'],
                'base_affected_count': df['_base_affected'],
                'base_version_total_devices': df['_base_total'],
                'compare_version_total_devices': df['_compare_total'],
                'base_metrics': df['_base_metrics'],
                'compare_metrics': df['_compare_metrics'],
                'percentage_diff': df['_percentage_diff'],
                'platform': vtc_entry.get('platform', 'rdkb'),
                'metric_level': df['metric_level'].fillna(df['hierarchy_level']).fillna(0).astype(int)
            })
            
            _t_vectorized = _time.time() - _t_vectorized_start
            
            # OPTION 4: Return DataFrame directly - conversion happens at final storage point
            # Convert numeric parameter strings to int vectorized
            param_col = result_df['parameter'].astype(str)
            is_numeric = param_col.str.isdigit()
            result_df.loc[is_numeric, 'parameter'] = pd.to_numeric(param_col[is_numeric], errors='coerce').astype('Int64')
            
            # Add vtc_entry as column (needed for downstream)
            result_df['vtc_entry'] = [vtc_entry] * len(result_df)
            
            self.logger.info(
                f"[PERF_TIMING] Vectorized={_t_vectorized:.2f}s, "
                f"total_metrics={len(result_df)} (returning DataFrame)",
                vtc_id=vtc_id
            )
            # Return DataFrame - single conversion at pipeline end (7.5x faster)
            return result_df
            
        except Exception as e:
            self.logger.error(f"Error in separated crashes data processing: {str(e)}", vtc_id=vtc_id)
            return pd.DataFrame()
    
    def _summarize_metrics_by_path(self, flattened_df: pd.DataFrame, prefix: str, vtc_id: str) -> pd.DataFrame:
        """Summarize flattened hierarchical metrics by metric_path using vectorized operations."""
        if flattened_df is None or flattened_df.empty:
            return pd.DataFrame(columns=[
                'metric_path', 'marker', 'error_code', 'hierarchy_level', 'metric_level',
                f'{prefix}_metrics', f'{prefix}_affected_count', f'{prefix}_total_devices'
            ])

        # Work on a copy to avoid chained-assignment warnings and future pandas COW behavior
        flattened_df = flattened_df.copy()

        # Ensure numeric types
        for col in ['device_reported', 'total_reported', 'metric_level']:
            if col in flattened_df.columns:
                flattened_df.loc[:, col] = pd.to_numeric(flattened_df[col], errors='coerce').fillna(0)

        # Vectorized aggregation by metric_path
        # We take 'first' for counts assuming they are consistent across documents for the same path
        # We take 'max' for total_reported to be safe
        summary = flattened_df.groupby('metric_path').agg({
            'device_reported': 'first',
            'total_reported': 'max',
            'metric_level': 'first'
        }).reset_index()

        summary = summary.copy()

        # Vectorized path parsing (FIXED: was using slow .apply())
        summary.loc[:, 'marker'] = summary['metric_path'].str.split('/').str[0].fillna('unknown')
        summary.loc[:, 'error_code'] = summary['metric_path'].str.split('/', n=1).str[1].fillna('')

        summary.loc[:, 'hierarchy_level'] = summary['metric_level'].astype(int)
        summary.loc[:, 'metric_level'] = summary['hierarchy_level']

        # Rename columns to match expected output
        summary = summary.rename(columns={
            'device_reported': f'{prefix}_affected_count',
            'total_reported': f'{prefix}_total_devices'
        })

        # Vectorized percentage calculation (FIXED: was using slow .apply())
        affected = summary[f'{prefix}_affected_count'].values
        total = summary[f'{prefix}_total_devices'].values
        summary[f'{prefix}_metrics'] = np.where(
            total > 0,
            np.round((affected / total) * 100, 4),
            0.0
        )

        return summary

    @staticmethod
    def _calculate_direct_percentage(affected_count: int, total_devices: int) -> float:
        if total_devices <= 0:
            return 0.0
        return round((affected_count / total_devices) * 100, 4)

    @staticmethod
    def _resolve_total_devices(row_total: int, vtc_total: Optional[int]) -> int:
        if vtc_total and vtc_total > 0:
            return int(vtc_total)
        if row_total and row_total > 0:
            return int(row_total)
        return 0

    @staticmethod
    def _get_vtc_total_devices(vtc_entry: Optional[Dict[str, Any]], side: str) -> int:
        if not vtc_entry:
            return 0

        candidates = []
        if side == 'base':
            candidates = [
                'base_total_device_count',
                'base_total_count',
                'base_total_devices',
                'base_device_count',
            ]
        else:
            candidates = [
                'compare_total_device_count',
                'compare_total_count',
                'compare_total_devices',
                'compare_device_count',
            ]

        for key in candidates:
            value = vtc_entry.get(key)
            if value is None:
                continue
            try:
                value_int = int(value)
            except (TypeError, ValueError):
                continue
            if value_int > 0:
                return value_int

        return 0

    @staticmethod
    def _calculate_percentage_difference(base_percentage: float, compare_percentage: float) -> float:
        if base_percentage > 0:
            return round(((compare_percentage - base_percentage) / base_percentage) * 100, 4)
        return 100.0 if compare_percentage > 0 else 0.0
    
    def _calculate_hierarchical_metrics(self, data: pd.DataFrame, vtc_id: str = 'unknown') -> Dict:
        """
        Calculate metrics from hierarchical data.
        
        Args:
            data: DataFrame with hierarchical data for a specific version and metric_path
            vtc_id: VTC ID for logging context
            
        Returns:
            Dictionary with affected count, total devices, and metrics percentage
        """
        try:
            if data.empty:
                return {
                    'affected_count': 0,
                    'total_devices': 0,
                    'metrics': 0.0
                }
            
            # Do NOT sum - take unique value (all rows should have same value for a metric_path)
            if 'device_reported' in data.columns and not data.empty:
                # All rows for same metric_path should have same value
                non_null_values = data['device_reported'].dropna()
                affected_count = non_null_values.iloc[0] if not non_null_values.empty else 0
                
                # Debug log if multiple values (should not happen with fix)
                if not non_null_values.empty and len(non_null_values.unique()) > 1:
                    # This should now be rare/never happen after date filtering fix
                    self.logger.debug(f"[CRASHES_DEBUG] Unexpected multiple values for metric_path: {non_null_values.unique()}")
            else:
                affected_count = 0
            
            # Get total device count (should be consistent, take max)
            total_devices = 0
            if 'total_device_count' in data.columns:
                total_devices = data['total_device_count'].max()
            elif 'total_reported' in data.columns:
                total_devices = data['total_reported'].max()
            
            metrics = self._calculate_direct_percentage(affected_count, total_devices)
            # self.logger.debug(
            #     "[CRASHES_FIX] Calculated direct percentage",
            #     extra={
            #         "vtc_id": vtc_id,
            #         "affected_count": affected_count,
            #         "total_devices": total_devices,
            #         "metrics": metrics,
            #     },
            # )
            
            return {
                'affected_count': int(affected_count),
                'total_devices': int(total_devices),
                'metrics': metrics
            }
            
        except Exception as e:
            self.logger.error(f"Error calculating hierarchical metrics: {str(e)}")
            return {
                'affected_count': 0,
                'total_devices': 0,
                'metrics': 0.0
            }
    
    def _calculate_base_hierarchical_metrics_with_pre_release_logic(self, all_data: pd.DataFrame, base_data: pd.DataFrame,
                                                                   base_version: str, metric_path: str,
                                                                   vtc_entry: Dict[str, Any]) -> Dict:
        """
        Calculate base hierarchical metrics with pre-release averaging logic.

        For pre-releases: use AVERAGE across all days in the dataset (data is already pre-filtered)
        For other releases: use standard single-day logic (data is already filtered to single day)

        Args:
            all_data: Complete DataFrame with all days of data (now pre-filtered by window)
            base_data: DataFrame filtered to base version and metric path
            base_version: Base version identifier
            metric_path: Specific metric path to calculate
            vtc_entry: VTC entry that may contain release_type

        Returns:
            Dict with metrics calculation
        """
        # Extract vtc_id for logging context
        vtc_id = str(vtc_entry.get('_id', 'unknown')) if vtc_entry else 'unknown'
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        if release_type == 'pre':
            # For PRE: Data is already filtered to affected window, calculate average
            self.logger.debug(f"PRE-RELEASE: Averaging metrics for path '{metric_path}'", extra={})
            
            # Since data is pre-filtered to the affected window, we can work with base_data
            if base_data.empty:
                self.logger.debug(f"No data for base version '{base_version}' and path '{metric_path}'", extra={})
                return {
                    'affected_count': 0,
                    'total_devices': 0,
                    'metrics': 0.0
                }
            
            # Group by date and calculate daily metrics, then take average
            if 'metrics_date' in base_data.columns and base_data['metrics_date'].nunique() > 1:
                daily_metrics = []
                for date, day_data in base_data.groupby('metrics_date'):
                    day_result = self._calculate_hierarchical_metrics(day_data, vtc_id)
                    if day_result['total_devices'] > 0:  # Only include days with data
                        daily_metrics.append(day_result)
                
                if daily_metrics:
                    # Calculate averages
                    avg_affected_count = np.mean([m['affected_count'] for m in daily_metrics])
                    avg_metrics = np.mean([m['metrics'] for m in daily_metrics])
                    max_total_devices = max([m['total_devices'] for m in daily_metrics])
                    
                    self.logger.debug(f"PRE-RELEASE: Path '{metric_path}' - Avg from {len(daily_metrics)} days: "
                                     f"affected={avg_affected_count:.2f}, metrics={avg_metrics:.4f}%")
                    
                    return {
                        'affected_count': int(round(avg_affected_count)),
                        'total_devices': int(max_total_devices),
                        'metrics': round(avg_metrics, 4)
                    }
                else:
                    # No valid daily metrics
                    return {
                        'affected_count': 0,
                        'total_devices': 0,
                        'metrics': 0.0
                    }
            else:
                # Single day or no metrics_date column - just calculate directly
                return self._calculate_hierarchical_metrics(base_data, vtc_id)
        else:
            # For POST: Data is already filtered to single day
            self.logger.debug(f"POST release: Using single-day metrics for path '{metric_path}'", extra={})
            return self._calculate_hierarchical_metrics(base_data, vtc_id)
    
    def _process_statistical_data(self, raw_statistical_data: List[Dict], base_version: str) -> List[Dict]:
        """
        Process the preserved statistical window data for analysis.
        
        Args:
            raw_statistical_data: Raw documents from statistical window
            base_version: Base version to filter for
            
        Returns:
            List of processed metrics for statistical calculation
        """
        try:
            # Handle DataFrame or List input
            if isinstance(raw_statistical_data, pd.DataFrame):
                if raw_statistical_data.empty:
                    self.logger.warning("No statistical data to process (empty DataFrame)", extra={})
                    return pd.DataFrame()
                # DataFrame is already flat, use directly
                flattened_stats = raw_statistical_data
            elif raw_statistical_data is None or len(raw_statistical_data) == 0:
                self.logger.warning("No statistical data to process", extra={})
                return pd.DataFrame()
            elif isinstance(raw_statistical_data[0], dict):
                # List of dicts - need to flatten
                flattened_stats = self.schema_transformer.flatten_hierarchical_data(raw_statistical_data)
            else:
                self.logger.warning(f"Unexpected statistical data type: {type(raw_statistical_data)}")
                return pd.DataFrame()
            
            # Check if flattened data is empty
            if flattened_stats.empty:
                self.logger.warning("Flattened statistical data is empty", extra={})
                return pd.DataFrame()
            
            # Filter to base version - require 'version' column
            if 'version' not in flattened_stats.columns:
                self.logger.warning(
                    f"'version' column missing from statistical data. Available columns: {list(flattened_stats.columns)}"
                )
                return pd.DataFrame()
            
            base_stats = flattened_stats[flattened_stats['version'] == base_version]
            
            # Return DataFrame directly
            if not base_stats.empty:
                return base_stats
            return pd.DataFrame()
        except Exception as e:
            self.logger.error(f"Error processing statistical data: {str(e)}", exc_info=True)
            return pd.DataFrame()

    def _build_historical_percentages(self, historical_records: Union[pd.DataFrame, List[Dict[str, Any]]]) -> Dict[str, np.ndarray]:
        """Convert historical records into a map of metric_path/marker keys to percentage arrays."""
        # Handle DataFrame input directly
        if isinstance(historical_records, pd.DataFrame):
            if historical_records.empty:
                return {}
            df = historical_records.copy()
        elif historical_records is None or len(historical_records) == 0:
            return {}
        else:
            try:
                df = pd.DataFrame(historical_records)
            except Exception as exc:
                self.logger.error(f"Failed to build historical DataFrame: {exc}", extra={})
                return {}
            if df.empty:
                return {}

        if 'metric_path' not in df.columns:
            df['metric_path'] = None

        df['key'] = df['metric_path']

        # VECTORIZED key building (FIXED: was using df.apply(axis=1))
        mask = df['key'].isna()
        if mask.any():
            marker_series = df.loc[mask, 'marker'].fillna('') if 'marker' in df.columns else pd.Series([''] * mask.sum(), index=df.loc[mask].index)
            error_series = df.loc[mask, 'error_code'].fillna('') if 'error_code' in df.columns else pd.Series([''] * mask.sum(), index=df.loc[mask].index)
            # Build key: marker/error_code if both present, else just marker
            df.loc[mask, 'key'] = np.where(
                (marker_series != '') & (error_series != ''),
                marker_series + '/' + error_series,
                marker_series
            )

        df['key'] = df['key'].fillna('')
        df = df[df['key'] != '']

        if df.empty:
            return {}

        if 'metrics_average' in df.columns:
            df['percentage'] = pd.to_numeric(df['metrics_average'], errors='coerce')
        else:
            device_series = None
            if 'device_reported' in df.columns:
                device_series = pd.to_numeric(df['device_reported'], errors='coerce')
            elif 'count' in df.columns:
                device_series = pd.to_numeric(df['count'], errors='coerce')

            total_series = None
            if 'total_device_count' in df.columns:
                total_series = pd.to_numeric(df['total_device_count'], errors='coerce')
            elif 'total_reported' in df.columns:
                total_series = pd.to_numeric(df['total_reported'], errors='coerce')

            if device_series is None or total_series is None:
                df['percentage'] = np.nan
            else:
                with np.errstate(divide='ignore', invalid='ignore'):
                    df['percentage'] = (device_series / total_series) * 100.0

        df = df.dropna(subset=['percentage'])
        if df.empty:
            return {}

        grouped = df.groupby('key')['percentage'].apply(lambda s: s.dropna().to_numpy())
        return {key: values for key, values in grouped.items() if values.size > 0}
    
    def _calculate_statistical_metrics(self, metrics_data: Union[pd.DataFrame, List[Dict]], base_version: str,
                                      compare_date: str, partner: str, base_version_date: Any) -> pd.DataFrame:
        """
        Calculate moving averages and standard deviations for statistical analysis.

        OPTIMIZATION: If stats were pre-computed during batch merge (_stats_computed_in_merge),
        this method uses them directly instead of fetching historical data again.
        This eliminates an expensive database round-trip.

        Args:
            metrics_data: DataFrame or List of calculated metrics
            base_version: Base version for historical data
            compare_date: Analysis date
            partner: Partner name
            base_version_date: Base version's date from VTC - REQUIRED for correct historical window calculation

        Returns:
            DataFrame of metrics enhanced with statistical data
        """
        try:
            # Handle DataFrame input
            if isinstance(metrics_data, pd.DataFrame):
                if metrics_data.empty:
                    return pd.DataFrame()
                # Extract vtc_id from first row if vtc_entry column exists
                if 'vtc_entry' in metrics_data.columns:
                    vtc_entry = metrics_data.iloc[0]['vtc_entry']
                    vtc_id = str(vtc_entry.get('_id', 'unknown')) if isinstance(vtc_entry, dict) else None
                else:
                    vtc_id = None
            else:
                # List path - check empty first
                if not metrics_data:
                    return pd.DataFrame()
                # Extract vtc_id for logging (all metrics have same VTC context)
                vtc_entry = metrics_data[0].get('vtc_entry', {}) if metrics_data else {}
                vtc_id = str(vtc_entry.get('_id', 'unknown')) if vtc_entry else None
            
            # ============ CHECK FOR PRE-COMPUTED STATS FROM BATCH MERGE ============
            # If statistical_base_data has _stats_computed_in_merge, use pre-computed stats directly
            precomputed_stats = self._extract_precomputed_stats_from_base_data()
            
            if precomputed_stats:
                self.logger.info(
                    f"[STATS_OPTIMIZATION] Using pre-computed stats from batch merge for {len(precomputed_stats)} metric paths",
                    vtc_id=vtc_id
                )
                return self._apply_precomputed_stats(metrics_data, precomputed_stats, vtc_id)
            
            # ============ FALLBACK: FETCH HISTORICAL DATA (legacy path) ============
            # Use the statistical window data we preserved during hierarchical processing
            # Handle both DataFrame and list (check for non-empty properly)
            has_stat_data = hasattr(self, 'statistical_base_data') and self.statistical_base_data is not None
            if has_stat_data:
                if isinstance(self.statistical_base_data, pd.DataFrame):
                    has_stat_data = not self.statistical_base_data.empty
                elif isinstance(self.statistical_base_data, list):
                    has_stat_data = len(self.statistical_base_data) > 0
                    
            if has_stat_data:
                stat_data_len = len(self.statistical_base_data)
                self.logger.info(f"Using preserved statistical data: {stat_data_len} documents", vtc_id=vtc_id)
                # Process the preserved data for statistical analysis
                # This data is already filtered to the correct statistical window
                historical_data = self._process_statistical_data(self.statistical_base_data, base_version)
            else:
                filters_context = getattr(self, '_latest_penetration_filters', {})
                base_filter_values = filters_context.get('base') if isinstance(filters_context, dict) else []

                # Extract run_id for ES correlation
                run_id = vtc_entry.get('run_id') if vtc_entry else None

                # CRITICAL: Use base_version_date from VTC for historical window - NO FALLBACKS
                # Historical window is base_version_date - statistical_days (e.g., 2025-11-12 - 7 days)
                # NOT compare_date (e.g., 2025-12-19)
                if not base_version_date:
                    self.logger.error(
                        f"[STATS_ERROR] base_version_date is required for historical fetch but not provided. "
                        f"Cannot calculate statistical metrics for base_version={base_version}",
                        extra={"vtc_id": str(vtc_id), "run_id": run_id}
                    )
                    return pd.DataFrame()

                historical_data = self._fetch_historical_data(
                    base_version,
                    base_version_date,  # Strictly from VTC, no fallback
                    partner,
                    base_filter_values,
                    run_id=run_id,
                )
            
            # ============ VECTORIZED STATISTICAL METRICS CALCULATION ============
            percentages_by_key = self._build_historical_percentages(historical_data)
            
            # Pre-compute stats for all keys in percentages_by_key
            stats_by_key = {}
            for key, values in percentages_by_key.items():
                if values is not None and len(values) > 0:
                    stats_by_key[key] = {
                        'moving_average': round(float(np.mean(values)), 4),
                        'std_dev': round(float(np.std(values, ddof=1)) if len(values) > 1 else 0.0, 4)
                    }
            
            # Vectorized lookup using DataFrame
            df = pd.DataFrame(metrics_data).copy()
            
            # Build lookup keys with priority (metric_path > marker/error_code > marker)
            df.loc[:, '_metric_path'] = df.get('metric_path', pd.Series([''] * len(df))).fillna('')
            df.loc[:, '_marker'] = df.get('marker', pd.Series([''] * len(df))).fillna('')
            df.loc[:, '_error_code'] = df.get('error_code', pd.Series([''] * len(df))).fillna('')
            df.loc[:, '_marker_error'] = df['_marker'] + '/' + df['_error_code']
            
            # VECTORIZED stats lookup using .map() with fallback chain (FIXED: was using df.apply(axis=1))
            ma_lookup = {k: v.get('moving_average', 0.0) for k, v in stats_by_key.items()}
            sd_lookup = {k: v.get('std_dev', 0.0) for k, v in stats_by_key.items()}
            
            # Multi-key fallback with coalesce: metric_path > marker/error_code > marker
            df.loc[:, 'moving_average'] = (
                df['_metric_path'].map(ma_lookup)
                .fillna(df['_marker_error'].map(ma_lookup))
                .fillna(df['_marker'].map(ma_lookup))
                .fillna(0.0)
            )
            df.loc[:, 'std_dev'] = (
                df['_metric_path'].map(sd_lookup)
                .fillna(df['_marker_error'].map(sd_lookup))
                .fillna(df['_marker'].map(sd_lookup))
                .fillna(0.0)
            )
            
            # Drop temporary columns - OPTION 4: return DataFrame directly
            df = df.drop(columns=['_metric_path', '_marker', '_error_code', '_marker_error'], errors='ignore')
            
            self.logger.info(f"Calculated statistical metrics for {len(df)} entries with vectorized operations", vtc_id=vtc_id)
            # Return DataFrame - single conversion at pipeline end
            return df
            
        except Exception as e:
            self.logger.error(f"Error calculating statistical metrics: {str(e)}")
            # Return original data as DataFrame if it was a DataFrame, otherwise empty
            if isinstance(metrics_data, pd.DataFrame):
                return metrics_data
            return pd.DataFrame(metrics_data) if metrics_data else pd.DataFrame()

    def _extract_precomputed_stats_from_base_data(self) -> Optional[Dict[str, Dict[str, float]]]:
        """
        Extract pre-computed statistics from base data if available.
        
        Stats can be pre-computed in two ways:
        1. _stats_computed_in_db=True: Stats computed directly in DocumentDB aggregation
        2. _stats_computed_in_merge=True: Stats computed during Python merge phase
        
        Either way, we can skip the expensive historical data fetch.
        
        Returns:
            Dict mapping metric_path to {'moving_average': float, 'std_dev': float}
            or None if pre-computed stats not available
        """
        # Check for existence and non-empty (handle both DataFrame and list)
        if not hasattr(self, 'statistical_base_data') or self.statistical_base_data is None:
            return None
        if isinstance(self.statistical_base_data, pd.DataFrame):
            if self.statistical_base_data.empty:
                return None
            first_record = self.statistical_base_data.iloc[0].to_dict()
        elif isinstance(self.statistical_base_data, list):
            if not self.statistical_base_data:
                return None
            first_record = self.statistical_base_data[0]
        else:
            return None
        has_precomputed = first_record.get('_stats_computed_in_db') or first_record.get('_stats_computed_in_merge')
        if not has_precomputed:
            return None
        
        # Build stats lookup from pre-computed data
        stats_by_key: Dict[str, Dict[str, float]] = {}
        for record in self.statistical_base_data:
            metric_path = record.get('metric_path', '')
            if not metric_path:
                continue
            
            moving_avg = record.get('moving_average', 0.0)
            std_dev = record.get('std_dev', 0.0)
            
            # Store by metric_path and also by marker for fallback lookup
            stats_by_key[metric_path] = {
                'moving_average': moving_avg,
                'std_dev': std_dev,
            }
            
            # Also store by marker for records that might not have full metric_path
            marker = record.get('marker', '')
            if marker and marker not in stats_by_key:
                stats_by_key[marker] = {
                    'moving_average': moving_avg,
                    'std_dev': std_dev,
                }
        
        return stats_by_key if stats_by_key else None

    def _apply_precomputed_stats(self, metrics_data: List[Dict], 
                                  precomputed_stats: Dict[str, Dict[str, float]],
                                  vtc_id: Optional[str] = None) -> List[Dict]:
        """
        Apply pre-computed statistics to metrics data.
        
        This is the fast path when stats are computed during batch merge.
        
        Args:
            metrics_data: List of calculated metrics
            precomputed_stats: Dict mapping metric_path to stats
            vtc_id: VTC ID for logging
            
        Returns:
            Metrics with stats applied
        """
        df = pd.DataFrame(metrics_data).copy()
        
        # Build lookup keys
        df.loc[:, '_metric_path'] = df.get('metric_path', pd.Series([''] * len(df))).fillna('')
        df.loc[:, '_marker'] = df.get('marker', pd.Series([''] * len(df))).fillna('')
        
        # VECTORIZED stats lookup (FIXED: was using slow .apply(axis=1))
        # Build separate lookup series for moving_average and std_dev
        ma_lookup = {k: v.get('moving_average', 0.0) for k, v in precomputed_stats.items()}
        sd_lookup = {k: v.get('std_dev', 0.0) for k, v in precomputed_stats.items()}
        
        # Try metric_path first, fallback to marker
        ma_by_path = df['_metric_path'].map(ma_lookup)
        ma_by_marker = df['_marker'].map(ma_lookup)
        df.loc[:, 'moving_average'] = ma_by_path.fillna(ma_by_marker).fillna(0.0)
        
        sd_by_path = df['_metric_path'].map(sd_lookup)
        sd_by_marker = df['_marker'].map(sd_lookup)
        df.loc[:, 'std_dev'] = sd_by_path.fillna(sd_by_marker).fillna(0.0)
        
        # Clean up temp columns - OPTION 4: return DataFrame directly
        df = df.drop(columns=['_metric_path', '_marker'], errors='ignore')
        
        self.logger.info(
            f"[STATS_OPTIMIZATION] Applied pre-computed stats to {len(df)} metrics (DB fetch skipped)",
            vtc_id=vtc_id
        )
        
        # Return DataFrame - single conversion at pipeline end
        return df

    def _fetch_historical_data(self, base_version: str, reference_date: str, partner: str,
                              xconf_group: Union[str, List[str]] = None,
                              run_id: Optional[str] = None) -> List[Dict]:
        """
        Fetch historical crashes data for statistical analysis using optimized range query.

        Args:
            base_version: Base version for comparison
            reference_date: Reference date for historical window (typically base_version_date)
            partner: Partner name
            xconf_group: Normalized xconf_group(s) for filtering
            run_id: Optional VTC run_id for Elasticsearch correlation

        Returns:
            List of historical metrics data
        """
        try:
            # Calculate date range for historical data
            # IMPORTANT: reference_date should be base_version_date, NOT compare_date!
            # The window is: [reference_date - window_days, reference_date]
            if isinstance(reference_date, str):
                end_date = datetime.strptime(reference_date, '%Y-%m-%d')
            else:
                end_date = reference_date
            start_date = end_date - timedelta(days=self.window_days)

            self.logger.info(f"Fetching historical data from {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')} ({self.window_days} days)")

            # Build optimized range query
            query = {
                "feature": "crashes",
                "metrics_date": {
                    "$gte": start_date,
                    "$lte": end_date
                },
                "attributes.partner": partner.lower(),
                "attributes.imageName": base_version
            }

            # Add xconf_group filter if provided
            if xconf_group:
                if isinstance(xconf_group, list):
                    normalized_groups = sorted({str(value).lower() for value in xconf_group if value})
                    if normalized_groups:
                        query["xconf_group"] = {"$in": normalized_groups}
                else:
                    query["xconf_group"] = str(xconf_group).lower()

            # ============ RAW MONGODB QUERY LOG ============
            # Log the EXACT query dict that will be passed to collection.find(query)
            log_extra = {
                "raw_query": str(query),
                "collection": "daily_metrics",
                "query_type": "historical_fetch",
                "window_days": self.window_days
            }
            if run_id:
                log_extra["run_id"] = run_id

            self.logger.warning(
                f"[RAW_MONGODB_QUERY_HISTORICAL] collection.find({query})",
                extra=log_extra
            )

            # Fetch all historical data in a single query
            historical_docs = []
            try:
                db = self.connection_manager.get_database(os.environ.get('RELEASE_HOUND_DB_NAME', 'release_hound_2_0'))
                collection = db.daily_metrics
                historical_docs = list(collection.find(query))
                self.logger.info(f"Fetched {len(historical_docs)} historical documents in single query")
            except Exception as e:
                self.logger.error(f"Error fetching historical data: {str(e)}")
                return []
            
            # Process historical data
            historical_data = []
            
            # Group documents by date for processing
            docs_by_date = defaultdict(list)
            for doc in historical_docs:
                date_str = doc['metrics_date'].strftime('%Y-%m-%d')
                docs_by_date[date_str].append(doc)
            
            # self.logger.debug(f"Historical data spans {len(docs_by_date)} unique dates")  # too verbose
            
            for date_str, daily_data in docs_by_date.items():
                
                if daily_data:
                    # Detect schema type for this day's data
                    schema_type = "flat"  # Default
                    if isinstance(daily_data[0], dict):
                        # Check if any document has hierarchical parameters
                        for doc in daily_data:
                            params = doc.get('parameters', {})
                            if self._has_hierarchical_structure(params):
                                schema_type = "hierarchical"
                                break
                    
                    if schema_type == "hierarchical":
                        # Process hierarchical data
                        flattened_df = self.schema_transformer.flatten_hierarchical_data(daily_data)
                        
                        if not flattened_df.empty:
                            crashes_df = flattened_df
                            
                            # Detect version column name - require 'version' column
                            if 'version' not in crashes_df.columns:
                                self.logger.warning(
                                    f"'version' column missing from hierarchical data. Available columns: {list(crashes_df.columns)}"
                                )
                                continue
                            version_col = 'version'
                            
                            # Group by metric_path
                            for metric_path in crashes_df['metric_path'].unique():
                                path_data = crashes_df[
                                    (crashes_df[version_col] == base_version) & 
                                    (crashes_df['metric_path'] == metric_path)
                                ]
                                
                                if not path_data.empty:
                                    metrics = self._calculate_hierarchical_metrics(path_data, 'stat_data')
                                    
                                    # Parse metric path for marker/error_code
                                    path_parts = metric_path.split('/')
                                    marker = path_parts[0] if path_parts else 'unknown'
                                    error_code = '/'.join(path_parts[1:]) if len(path_parts) > 1 else ''
                                    
                                    historical_entry = {
                                        'compare_date': date_str,
                                        'base_version': base_version,
                                        'partner': partner,
                                        'metric_path': metric_path,
                                        'marker': marker,
                                        'error_code': error_code,
                                        'base_metrics': metrics['metrics']
                                    }
                                    
                                    historical_data.append(historical_entry)
                    else:
                        # Processing flat crashes data (unusual for crashes feature) - debug log removed
                        pass
            
            # self.logger.debug(f"Fetched {len(historical_data)} historical data points")  # too verbose
            return historical_data
            
        except Exception as e:
            self.logger.error(f"Error fetching historical data: {str(e)}")
            return []