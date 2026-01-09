"""
Web Config Metrics Calculator

Calculates web configuration failure metrics including penetration percentages,
moving averages, and standard deviations for deployment decision support.
"""

from typing import Dict, List, Any, Optional, Union
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import re
import os

from shared.ATA.business_logic.base import BaseMetricsCalculator
from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.orchestration.penetration_utils import (
    normalize_penetration,
    is_combined_penetration,
    split_penetration,
    normalize_penetration_components
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_results


def _safe_length(data: Optional[Union[pd.DataFrame, List[Dict[str, Any]]]]) -> int:
    if data is None:
        return 0
    if isinstance(data, pd.DataFrame):
        return len(data)
    if isinstance(data, list):
        return len(data)
    return 0


def _extract_penetration_filters(
    pipeline_parameters: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    base_payload = {
        "base_filters": [],
        "compare_filters": [],
        "base_component_filters": [],
        "compare_component_filters": [],
        "sub_type_name": None,
        "sub_type_active": False,
        "sub_type_token_count": 0,
        "sub_type_tokens_truncated": False,
        "sub_type_tokens": [],
        "context": {},
        "pipeline_payload": {},
    }

    if not pipeline_parameters:
        return base_payload

    payload = pipeline_parameters.get("penetration_filters")
    if not isinstance(payload, dict):
        return base_payload

    base_filters = payload.get("base") or payload.get("base_filters") or []
    compare_filters = payload.get("compare") or payload.get("compare_filters") or base_filters

    base_list = list(base_filters) if isinstance(base_filters, (list, tuple, set)) else [base_filters] if base_filters else []
    compare_list = list(compare_filters) if isinstance(compare_filters, (list, tuple, set)) else [compare_filters] if compare_filters else []

    result = {
        "base": base_list,
        "compare": compare_list,
        "base_filters": base_list,
        "compare_filters": compare_list,
        "base_component_filters": list(payload.get("base_component_filters", [])),
        "compare_component_filters": list(payload.get("compare_component_filters", [])),
        "sub_type_name": payload.get("sub_type_name"),
        "sub_type_active": bool(payload.get("sub_type_active")),
        "sub_type_token_count": int(payload.get("sub_type_token_count") or 0),
        "sub_type_tokens_truncated": bool(payload.get("sub_type_tokens_truncated")),
        "sub_type_tokens": list(payload.get("sub_type_tokens", [])),
        "context": dict(payload.get("context", {})),
        "pipeline_payload": dict(payload),
    }

    return result


class WebConfigMetricsCalculator(BaseMetricsCalculator):
    """
    Calculates web configuration failure metrics with statistical analysis.
    
    This calculator processes web configuration failure codes (WCFailCode) from
    device telemetry data to calculate penetration percentages, moving averages,
    and standard deviations for deployment decision support.
    """
    
    def __init__(self, data_fetcher, connection_manager, logger):
        """
        Initialize the Web Config metrics calculator.
        
        Args:
            data_fetcher: Database interface for fetching telemetry data
            connection_manager: Database connection manager
            logger: Structured logger instance
        """
        super().__init__()  # BaseMetricsCalculator expects no arguments
        self.data_fetcher = data_fetcher
        self.connection_manager = connection_manager
        self.schema_transformer = SchemaTransformer()
        self.window_days = 15  # Default time window
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger
        self._slice_diagnostics: List[Dict[str, Any]] = []
        self._slice_context: Dict[str, Any] = {}
        
    @staticmethod
    def _normalize_parameter_token(value: Any, fallback: str = "") -> str:
        """Normalize parameter tokens to trimmed, non-empty strings."""
        if value is None:
            return fallback
        if isinstance(value, str):
            token = value.strip()
        else:
            token = str(value).strip()
        if not token or token.lower() == "nan":
            return fallback
        return token

    def _derive_parameter_from_metric_path(self, metric_path: str, fallback: str) -> str:
        fallback_token = self._normalize_parameter_token(fallback)
        if not isinstance(metric_path, str) or not metric_path:
            return fallback_token
        token = metric_path.split('/')[-1].strip()
        normalized = self._normalize_parameter_token(token, fallback=fallback_token)
        return normalized or fallback_token

    def calculate_metrics(self, raw_data=None, base_version=None, compare_version=None,
                         base_version_date=None, compare_version_date=None,
                         compare_date=None, partner=None, vtc_entry=None,
                         pipeline_parameters=None, **kwargs):
        """
        Calculate web config metrics for the given parameters.

        Args:
            raw_data: Raw web config data from daily_metrics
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
        try:
            self.logger.info("Starting web config metrics calculation", extra={})

            if pipeline_parameters is None:
                raise ValueError("pipeline_parameters is required for web_config metrics calculation")

            self._slice_diagnostics = []
            penetration_filters_payload = _extract_penetration_filters(pipeline_parameters)
            base_filters_pipeline = penetration_filters_payload.get("base_filters", [])
            compare_filters_pipeline = penetration_filters_payload.get("compare_filters", base_filters_pipeline)
            self._slice_context = {
                "penetration_filters": {
                    "base": base_filters_pipeline,
                    "compare": compare_filters_pipeline,
                    "sub_type_name": penetration_filters_payload.get("sub_type_name"),
                    "sub_type_active": penetration_filters_payload.get("sub_type_active"),
                    "sub_type_token_count": penetration_filters_payload.get("sub_type_token_count"),
                    "sub_type_tokens": penetration_filters_payload.get("sub_type_tokens", []),
                }
            }

            self.logger.info(
                "Pipeline penetration metadata resolved",
                extra={
                    "base_filters": base_filters_pipeline,
                    "compare_filters": compare_filters_pipeline,
                    "sub_type_name": penetration_filters_payload.get("sub_type_name"),
                    "sub_type_active": penetration_filters_payload.get("sub_type_active"),
                },
            )

            def _build_metadata(**overrides: Any) -> Dict[str, Any]:
                payload = {
                    "penetration_filters": penetration_filters_payload,
                    "slice_context": self._slice_context,
                    "slice_diagnostics": list(self._slice_diagnostics),
                }
                payload.update(overrides)
                return payload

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
                    "message": f"Missing required parameters: compare_date={compare_date}, partner={partner}, vtc_entry={bool(vtc_entry)}",
                    "metadata": _build_metadata(),
                }
            
            # PHASE 2.1: Extract separated data from kwargs (passed by coordinator)
            base_raw_data_from_coordinator = kwargs.get('base_raw_data')
            compare_raw_data_from_coordinator = kwargs.get('compare_raw_data')
            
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
            
            # Use the directly passed parameters (no longer need to extract from pipeline_parameters)
            # Note: base_version and compare_version are now passed directly as parameters
            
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
            
            # Extract penetrations from VTC entry and normalize them
            base_penetration = vtc_entry.get('base_penetration', '')
            current_penetration = vtc_entry.get('current_penetration', '')
            
            # Normalize penetrations for querying
            normalized_base_pen = self._normalize_penetration_for_query(base_penetration)
            normalized_current_pen = self._normalize_penetration_for_query(current_penetration)
            
            self.logger.info(
                f"VTC Penetrations - Base: {base_penetration} → {normalized_base_pen}, Current: {current_penetration} → {normalized_current_pen}"
            )
            
            # PHASE 2.1 MODIFIED: Check for pre-fetched separated data from coordinator
            if raw_data is None and (base_raw_data_from_coordinator is not None or compare_raw_data_from_coordinator is not None):
                # Use provided separated data directly from coordinator
                self.logger.info("[WEB_CONFIG_FIX] Using pre-fetched separated base and compare data from coordinator", extra={})
                base_raw_data = base_raw_data_from_coordinator if base_raw_data_from_coordinator else []
                compare_raw_data = compare_raw_data_from_coordinator if compare_raw_data_from_coordinator else []
                
                self.logger.info(f"[WEB_CONFIG_FIX] Received {len(base_raw_data)} base records and {len(compare_raw_data)} compare records from coordinator")
                
                # Check if both are empty
                if not base_raw_data and not compare_raw_data:
                    return {
                        "status": "no_data",
                        "data": [],
                        "message": "No web config data provided from coordinator",
                        "metadata": _build_metadata(),
                    }
                
                # Process the separated data
                metrics_data = self._process_web_config_data_separated(
                    base_raw_data, compare_raw_data, base_version, compare_version,
                    base_version_date, compare_version_date, partner, vtc_entry
                )
            elif raw_data is None:
                # Original fetch logic when no data provided
                # Fetch base version data with its penetration using base_version_date
                base_raw_data = self._fetch_web_config_data(
                    base_version_date, partner, base_version, normalized_base_pen
                )

                # Fetch compare version data with its penetration using compare_version_date
                compare_raw_data = self._fetch_web_config_data(
                    compare_version_date, partner, compare_version, normalized_current_pen
                )
                
                self.logger.info(f"Fetched {len(base_raw_data)} base records and {len(compare_raw_data)} compare records")
                
                # Check if both are empty
                if not base_raw_data and not compare_raw_data:
                    return {
                        "status": "no_data",
                        "data": [],
                        "message": "No web config data found for the specified date, partner, and penetrations",
                        "metadata": _build_metadata(),
                    }
                
                # CRITICAL FIX: Process base and compare data SEPARATELY
                # Do NOT combine them before processing
                metrics_data = self._process_web_config_data_separated(
                    base_raw_data, compare_raw_data, base_version, compare_version,
                    base_version_date, compare_version_date, partner, vtc_entry
                )
            else:
                # Legacy path when raw_data is provided
                self.logger.warning("Using legacy combined data processing path", extra={})
                metrics_data = self._process_web_config_data(
                    raw_data, base_version, compare_version, compare_date, partner, vtc_entry
                )
            
            if not metrics_data:
                self.logger.warning("No metrics calculated from web config data", extra={})
                return {
                    "status": "no_data",
                    "data": [],
                    "message": "No metrics calculated from web config data",
                    "metadata": _build_metadata(),
                }
            
            self.logger.info(f"Calculated {len(metrics_data)} initial metrics")
            
            # Calculate moving averages and standard deviations
            enhanced_metrics = self._calculate_statistical_metrics(
                metrics_data, base_version, compare_date, partner
            )
            
            self.logger.info(f"Successfully calculated {len(enhanced_metrics)} web config metrics with statistical enhancements")
            
            # PHASE 4: Validate counts are reasonable (not inflated)
            if enhanced_metrics:
                sample = enhanced_metrics[0] if isinstance(enhanced_metrics, list) else enhanced_metrics
                if isinstance(sample, dict):
                    base_count = sample.get('base_affected_count', 0)
                    compare_count = sample.get('compare_affected_count', 0)
                    
                    # Log counts for verification
                    self.logger.info(f"[WEB_CONFIG_FIX] Sample counts - base: {base_count}, compare: {compare_count}")
                    
                    # Warn if suspiciously high counts (potential contamination)
                    if base_count > 1000000 or compare_count > 1000000:
                        self.logger.warning(f"[WEB_CONFIG_FIX] SUSPICIOUSLY HIGH COUNTS DETECTED: base={base_count}, compare={compare_count} - possible data contamination")

            try:
                output_rows = len(enhanced_metrics)
            except TypeError:
                output_rows = 0

            base_input = locals().get("base_raw_data")
            compare_input = locals().get("compare_raw_data")

            base_diag = {
                "slice": "base",
                "filters": base_filters_pipeline,
                "component_filters": penetration_filters_payload.get("base_component_filters", []),
                "input_rows": _safe_length(base_input),
                "output_rows": output_rows,
                "sub_type": penetration_filters_payload.get("sub_type_name"),
                "sub_type_active": penetration_filters_payload.get("sub_type_active"),
            }
            compare_diag = {
                "slice": "compare",
                "filters": compare_filters_pipeline,
                "component_filters": penetration_filters_payload.get("compare_component_filters", []),
                "input_rows": _safe_length(compare_input),
                "output_rows": output_rows,
                "sub_type": penetration_filters_payload.get("sub_type_name"),
                "sub_type_active": penetration_filters_payload.get("sub_type_active"),
            }

            self._slice_diagnostics.extend([base_diag, compare_diag])
            self._slice_context.setdefault(
                "input_rows",
                {"base": base_diag["input_rows"], "compare": compare_diag["input_rows"]},
            )
            self._slice_context["output_rows"] = output_rows
            
            return {
                "status": "success",
                "data": enhanced_metrics,
                "message": f"Calculated {len(enhanced_metrics)} web config metrics",
                "analysis_settings": {
                    "statistical_window_days": self.statistical_window_days,
                    "affected_window_days": self.affected_window_days,
                    "temporal_config": temporal_config
                },
                "calculation_mode": "strategy_aligned",
                "comparison_type": pipeline_parameters.get('comparison_type', 'Date Wise Comparison'),
                "metadata": _build_metadata(),
                "slice_context": self._slice_context,
                "slice_diagnostics": list(self._slice_diagnostics),
            }
            
        except Exception as e:
            self.logger.error(f"Error calculating web config metrics: {str(e)}")
            return {
                "status": "error",
                "data": [],
                "message": f"Error calculating metrics: {str(e)}",
                "metadata": _build_metadata(),
            }
    
    def _normalize_penetration_for_query(self, penetration: str) -> Union[str, List[str], None]:
        """
        Normalize penetration value for MongoDB query.
        
        Args:
            penetration: Raw penetration value from VTC
            
        Returns:
            Normalized penetration(s) for query, or None if empty
        """
        if not penetration:
            return None
            
        if is_combined_penetration(penetration):
            # Split and normalize each component
            components = split_penetration(penetration)
            normalized = normalize_penetration_components(components)
            self.logger.debug(f"Normalized combined penetration: {penetration} → {normalized}", extra={})
            return normalized
        else:
            # Single penetration normalization
            normalized = normalize_penetration(penetration)
            self.logger.debug(f"Normalized penetration: {penetration} → {normalized}", extra={})
            return normalized
    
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
    
    def _fetch_web_config_data(self, compare_date: str, partner: str, 
                              version: str = None, xconf_group: str = None) -> List[Dict]:
        """
        Fetch web config data from the database for specific version and xconf_group.
        
        Args:
            compare_date: Date for analysis
            partner: Partner name
            version: Specific version to fetch (optional)
            xconf_group: Specific xconf_group to fetch (optional)
            
        Returns:
            List of web config data documents
        """
        try:
            # Build query for web config data
            # Use case-insensitive regex for partner to handle mixed case
            # Convert compare_date string to datetime if needed
            if isinstance(compare_date, str):
                compare_date_obj = datetime.strptime(compare_date, '%Y-%m-%d')
            else:
                compare_date_obj = compare_date
                
            query = {
                "feature": "web_config",
                "metrics_date": compare_date_obj,
                "attributes.partner": partner.lower()  # daily_metrics uses lowercase
            }
            
            # Add version filter if provided
            if version:
                query["attributes.imageName"] = version
                self.logger.debug(f"Filtering for version: {version}", extra={})
            
            # Add xconf_group filter if provided
            if xconf_group:
                if isinstance(xconf_group, list):
                    # For combined penetrations, use $in operator
                    query["xconf_group"] = {"$in": xconf_group}
                    self.logger.debug(f"Filtering for xconf_groups: {xconf_group}", extra={})
                else:
                    query["xconf_group"] = xconf_group
                    self.logger.debug(f"Filtering for xconf_group: {xconf_group}", extra={})
            
            # Fetch data from daily_metrics collection
            # Using a simple query approach for historical data
            results = []
            try:
                db = self.connection_manager.get_database(os.environ.get('RELEASE_HOUND_DB_NAME', 'release_hound_2_0'))
                collection = db.daily_metrics
                results = list(collection.find(query))
            except Exception as e:
                self.logger.error(f"Error fetching web config data: {str(e)}")
                results = []
            
            self.logger.info(f"Query: {query}", extra={})
            self.logger.info(f"Fetched {len(results)} web config records")
            return results
            
        except Exception as e:
            self.logger.error(f"Error fetching web config data: {str(e)}")
            return []
    
    def _validate_single_source(self, df: pd.DataFrame, expected_source: str) -> pd.DataFrame:
        """
        PHASE 3.2: Validate DataFrame contains only data from expected source.
        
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
                self.logger.error(f"[WEB_CONFIG_FIX] DATA CONTAMINATION DETECTED: Multiple sources {sources} in single DataFrame", extra={})
                # Filter to correct source
                return df[df['_data_source'] == expected_source]
            elif len(sources) == 1 and sources[0] != expected_source:
                self.logger.error(f"[WEB_CONFIG_FIX] WRONG SOURCE: Expected {expected_source}, got {sources[0]}")
                return pd.DataFrame()  # Return empty if wrong source
        return df
    
    def _add_data_source_identifiers(self, data_list: List[Dict], source_type: str) -> List[Dict]:
        """
        PHASE 2.2: Add unique identifiers to track data source and prevent contamination.
        
        Args:
            data_list: List of documents
            source_type: 'base' or 'compare'
        
        Returns:
            List with added identifiers
        """
        import uuid
        if not data_list:
            return data_list
            
        for doc in data_list:
            doc['_data_source'] = source_type
            doc['_doc_id'] = f"{source_type}_{uuid.uuid4().hex[:8]}"
        
        self.logger.debug(f"[WEB_CONFIG_FIX] Added identifiers to {len(data_list)} {source_type} documents")
        return data_list

    def _slice_path_with_descendants(self, df: pd.DataFrame, metric_path: str) -> pd.DataFrame:
        """Return rows for the requested metric path, preferring descendant rows when present."""
        if df is None or df.empty or 'metric_path' not in df.columns:
            return pd.DataFrame()

        metric_path = str(metric_path)
        prefix = f"{metric_path}/"
        metric_paths = df['metric_path'].astype(str)
        descendant_mask = metric_paths.str.startswith(prefix)

        if descendant_mask.any():
            return df[descendant_mask].copy()

        direct_mask = metric_paths == metric_path
        if direct_mask.any():
            return df[direct_mask].copy()

        return pd.DataFrame()

    def _determine_path_components(
        self,
        metric_path: str,
        *dataframes: Optional[pd.DataFrame],
    ) -> List[str]:
        """Extract precomputed path components when available, falling back to naive split."""

        for df in dataframes:
            if df is None or not isinstance(df, pd.DataFrame) or df.empty:
                continue
            if 'metric_path_components' not in df.columns:
                continue
            value = df['metric_path_components'].iloc[0]
            if isinstance(value, (list, tuple)):
                tokens = [str(v) for v in value]
                return tokens
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                    if isinstance(parsed, list):
                        return [str(v) for v in parsed]
                except Exception:
                    pass

        if metric_path:
            return metric_path.split('/')
        return []

    @staticmethod
    def _first_non_null_value(series: pd.Series) -> Optional[Any]:
        if series is None:
            return None
        values = series.dropna()
        return values.iloc[0] if not values.empty else None
    
    def _process_web_config_data_separated(self, base_raw_data: List[Dict], compare_raw_data: List[Dict],
                                          base_version: str, compare_version: str,
                                          base_version_date, compare_version_date,
                                          partner: str, vtc_entry: Dict) -> List[Dict]:
        """
        Process base and compare web config data SEPARATELY to prevent cross-contamination.

        Args:
            base_raw_data: Raw web config data for base version only
            compare_raw_data: Raw web config data for compare version only
            base_version: Base version for comparison
            compare_version: Compare version
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            partner: Partner name
            vtc_entry: VTC entry data
            
        Returns:
            List of processed metrics with proper separation
        """
        try:
            self.logger.info("Processing web config data with SEPARATED base and compare data", extra={})
            
            # PHASE 2.2: Add unique identifiers to track data source
            if base_raw_data:
                base_raw_data = self._add_data_source_identifiers(base_raw_data, 'base')
            if compare_raw_data:
                compare_raw_data = self._add_data_source_identifiers(compare_raw_data, 'compare')
            
            # Process base and compare data completely separately
            # This ensures no cross-contamination between xconf_groups
            
            # Step 1: Flatten base data ONLY
            self.logger.info(f"Processing base version data: {len(base_raw_data)} documents")
            if base_raw_data:
                base_flattened = self.schema_transformer.flatten_hierarchical_data(base_raw_data)
                self.logger.info(f"Base data flattened: {base_flattened.shape if not base_flattened.empty else 'empty'}", extra={})
            else:
                base_flattened = pd.DataFrame()
                self.logger.warning("No base data to flatten", extra={})
            
            # Step 2: Flatten compare data ONLY
            self.logger.info(f"Processing compare version data: {len(compare_raw_data)} documents")
            if compare_raw_data:
                compare_flattened = self.schema_transformer.flatten_hierarchical_data(compare_raw_data)
                self.logger.info(f"Compare data flattened: {compare_flattened.shape if not compare_flattened.empty else 'empty'}", extra={})
            else:
                compare_flattened = pd.DataFrame()
                self.logger.warning("No compare data to flatten", extra={})
            
            # PHASE 2.3: Add column detection and version filtering
            # Detect version column for filtering
            base_version_col = 'version' if not base_flattened.empty and 'version' in base_flattened.columns else 'all_fields'
            compare_version_col = 'version' if not compare_flattened.empty and 'version' in compare_flattened.columns else 'all_fields'
            
            self.logger.debug(f"[WEB_CONFIG_FIX] Version columns - base: {base_version_col}, compare: {compare_version_col}")
            
            # Validate and filter to ensure correct version
            if not base_flattened.empty and base_version_col in base_flattened.columns:
                original_base_count = len(base_flattened)
                base_flattened = base_flattened[base_flattened[base_version_col] == base_version]
                self.logger.debug(f"[WEB_CONFIG_FIX] Base version filter: {original_base_count} → {len(base_flattened)} rows")
            
            if not compare_flattened.empty and compare_version_col in compare_flattened.columns:
                original_compare_count = len(compare_flattened)
                compare_flattened = compare_flattened[compare_flattened[compare_version_col] == compare_version]
                self.logger.debug(f"[WEB_CONFIG_FIX] Compare version filter: {original_compare_count} → {len(compare_flattened)} rows")
            
            # Step 3: Get unique metric paths from BOTH datasets
            all_metric_paths = set()
            if not base_flattened.empty and 'metric_path' in base_flattened.columns:
                all_metric_paths.update(base_flattened['metric_path'].dropna().astype(str).unique())
            if not compare_flattened.empty and 'metric_path' in compare_flattened.columns:
                all_metric_paths.update(compare_flattened['metric_path'].dropna().astype(str).unique())

            self.logger.info(f"Found {len(all_metric_paths)} unique metric paths across both versions")
            
            # Step 4: Calculate metrics for each path using ONLY the relevant data
            metrics_list = []
            for metric_path in sorted(all_metric_paths):
                # Get base data for this path (from base_flattened ONLY)
                if not base_flattened.empty:
                    base_path_data = self._slice_path_with_descendants(base_flattened, metric_path)
                    base_path_data = self._validate_single_source(base_path_data, 'base')
                else:
                    base_path_data = pd.DataFrame()
                
                # Get compare data for this path (from compare_flattened ONLY)
                if not compare_flattened.empty:
                    compare_path_data = self._slice_path_with_descendants(compare_flattened, metric_path)
                    compare_path_data = self._validate_single_source(compare_path_data, 'compare')
                else:
                    compare_path_data = pd.DataFrame()
                
                # Skip if neither version has data for this path
                if base_path_data.empty and compare_path_data.empty:
                    continue
                
                # Parse metric path
                path_parts = metric_path.split('/')
                marker = path_parts[0] if path_parts else 'unknown'
                error_code = '/'.join(path_parts[1:]) if len(path_parts) > 1 else ''
                
                # Calculate metrics using separated data with bottom-up recomputation
                base_metrics = self._calculate_hierarchical_metrics(base_path_data)

                compare_metrics = self._calculate_hierarchical_metrics(compare_path_data)

                # Calculate percentage difference
                percentage_diff = 0
                if base_metrics['metrics'] > 0:
                    percentage_diff = ((compare_metrics['metrics'] - base_metrics['metrics']) / base_metrics['metrics']) * 100
                    percentage_diff = round(percentage_diff, 4)

                path_components = self._determine_path_components(
                    metric_path,
                    base_path_data,
                    compare_path_data,
                )

                base_total_reported = int(base_metrics.get('total_reported', 0))
                compare_total_reported = int(compare_metrics.get('total_reported', 0))

                # Build metric entry
                # Use compare_version_date which is passed as a parameter
                parameter_value = self._derive_parameter_from_metric_path(metric_path, marker)
                parameter_value = self._normalize_parameter_token(parameter_value, fallback=marker)
                metrics_entry = {
                    'metric_path': metric_path,
                    'metric_path_components': path_components,
                    'hierarchy_level': len(path_parts) - 1,
                    'compare_date': compare_version_date,
                    'base_version': base_version,
                    'compare_version': compare_version,
                    'parameter': parameter_value,
                    'partner': partner,
                    'marker': marker,
                    'error_code': error_code,
                    'comparison_type': vtc_entry.get('comparison_type', 'Version Wise Comparison'),
                    'current_penetration': vtc_entry.get('current_penetration', 'general_population'),
                    'compare_affected_count': compare_metrics['affected_count'],
                    'base_affected_count': base_metrics['affected_count'],
                    'base_total_reported': base_total_reported,
                    'compare_total_reported': compare_total_reported,
                    'base_version_total_devices': base_metrics['total_devices'],
                    'compare_version_total_devices': compare_metrics['total_devices'],
                    'base_metrics': round(base_metrics['metrics'], 4),
                    'compare_metrics': round(compare_metrics['metrics'], 4),
                    'percentage_diff': percentage_diff,
                    'platform': 'rdkb',
                    'vtc_entry': vtc_entry
                }
                
                metrics_list.append(metrics_entry)
            
            self.logger.info(f"Calculated {len(metrics_list)} metrics with proper separation")
            return metrics_list
            
        except Exception as e:
            self.logger.error(f"Error in separated web config data processing: {str(e)}")
            return []
    
    def _process_web_config_data(self, raw_data: List[Dict], base_version: str, 
                                compare_version: str, compare_date: str, partner: str,
                                vtc_entry: Dict) -> List[Dict]:
        """
        Process raw web config data into metrics format.
        
        Args:
            raw_data: Raw web config data from database
            base_version: Base version for comparison
            compare_version: Compare version
            compare_date: Analysis date
            partner: Partner name
            vtc_entry: VTC entry data
            
        Returns:
            List of processed metrics
        """
        try:
            self.logger.info("Processing web config data with hierarchical support", extra={})
            
            # For web_config feature, always use hierarchical processing
            # The SchemaTransformer will properly flatten the data and create metric_path columns
            return self._process_hierarchical_web_config_data(
                raw_data, base_version, compare_version, compare_date, partner, vtc_entry
            )
            
        except Exception as e:
            self.logger.error(f"Error processing web config data: {str(e)}")
            return []
    
    def _process_hierarchical_web_config_data(self, raw_data: Union[List[Dict], pd.DataFrame], base_version: str,
                                            compare_version: str, compare_date: str, partner: str,
                                            vtc_entry: Dict) -> List[Dict]:
        """
        Process hierarchical web config data with multi-level support.
        
        Supports hierarchical structures like:
        - telemetry → 301 → telemetry2_0#BlobExecutionTimedout
        
        Args:
            raw_data: Raw hierarchical web config data (list or DataFrame)
            base_version: Base version for comparison
            compare_version: Compare version
            compare_date: Analysis date
            partner: Partner name
            vtc_entry: VTC entry data
            
        Returns:
            List of processed metrics with metric_path information
        """
        try:
            self.logger.info("Processing hierarchical web config data", extra={})
            
            # CRITICAL FIX: Extract expected xconf_groups from VTC entry
            base_penetration = vtc_entry.get('base_penetration', '')
            current_penetration = vtc_entry.get('current_penetration', '')
            
            # Normalize penetrations for filtering
            normalized_base_pen = self._normalize_penetration_for_query(base_penetration)
            normalized_current_pen = self._normalize_penetration_for_query(current_penetration)
            
            # Build list of allowed xconf_groups
            allowed_xconf_groups = set()
            if normalized_base_pen:
                if isinstance(normalized_base_pen, list):
                    allowed_xconf_groups.update(normalized_base_pen)
                else:
                    allowed_xconf_groups.add(normalized_base_pen)
            if normalized_current_pen:
                if isinstance(normalized_current_pen, list):
                    allowed_xconf_groups.update(normalized_current_pen)
                else:
                    allowed_xconf_groups.add(normalized_current_pen)
            
            self.logger.info(f"🔍 XCONF_GROUP FILTERING: Expected groups from VTC: {allowed_xconf_groups}", extra={})
            
            # Handle both DataFrame and list input
            if isinstance(raw_data, pd.DataFrame):
                flattened_df = raw_data
                self.logger.debug("Using pre-flattened DataFrame input", extra={})
            else:
                # CRITICAL FIX: Filter raw data by xconf_group BEFORE flattening
                if allowed_xconf_groups and isinstance(raw_data, list):
                    # Get all xconf_groups in the data
                    data_xconf_groups = set()
                    for doc in raw_data:
                        xconf_group = doc.get('xconf_group', '')
                        if xconf_group:
                            data_xconf_groups.add(xconf_group)
                    
                    self.logger.warning(f"⚠️ XCONF_GROUP MISMATCH CHECK:", extra={})
                    self.logger.warning(f"   Expected groups: {allowed_xconf_groups}", extra={})
                    self.logger.warning(f"   Found in data: {data_xconf_groups}", extra={})
                    
                    # Filter to only allowed xconf_groups
                    filtered_data = []
                    for doc in raw_data:
                        xconf_group = doc.get('xconf_group', '')
                        if xconf_group in allowed_xconf_groups:
                            filtered_data.append(doc)
                    
                    if len(filtered_data) != len(raw_data):
                        self.logger.warning(f"❌ FILTERED OUT {len(raw_data) - len(filtered_data)} documents with wrong xconf_groups!")
                        self.logger.warning(f"   Kept {len(filtered_data)} documents with matching xconf_groups")
                    
                    if not filtered_data:
                        self.logger.error(f"❌ NO DATA FOUND for expected xconf_groups: {allowed_xconf_groups}", extra={})
                        self.logger.error(f"   This is likely why phantom results were generated - no matching data!", extra={})
                        return []  # Return empty results when no matching data
                    
                    raw_data = filtered_data
                
                # Flatten hierarchical structure using SchemaTransformer
                self.logger.debug(f"Flattening raw data: {len(raw_data)} documents (after xconf_group filtering)")
                flattened_df = self.schema_transformer.flatten_hierarchical_data(raw_data)
                self.logger.debug(f"Flattened result: {flattened_df.shape if not flattened_df.empty else 'empty'}", extra={})
            
            if flattened_df.empty:
                self.logger.warning("No data after flattening hierarchical structure", extra={})
                return []
            
            # CRITICAL FIX: Additional xconf_group filtering for DataFrame data
            if 'xconf_group' in flattened_df.columns and allowed_xconf_groups:
                # Check what xconf_groups are in the DataFrame
                df_xconf_groups = set(flattened_df['xconf_group'].unique())
                self.logger.info(f"📊 DataFrame xconf_groups: {df_xconf_groups}", extra={})
                
                # Filter DataFrame to only allowed xconf_groups
                mask = flattened_df['xconf_group'].isin(allowed_xconf_groups)
                filtered_df = flattened_df[mask]
                
                if len(filtered_df) != len(flattened_df):
                    self.logger.warning(f"❌ DataFrame filtering: Removed {len(flattened_df) - len(filtered_df)} rows with wrong xconf_groups")
                    self.logger.warning(f"   Kept {len(filtered_df)} rows with matching xconf_groups")
                
                if filtered_df.empty:
                    self.logger.error(f"❌ NO DATA in DataFrame for expected xconf_groups: {allowed_xconf_groups}", extra={})
                    return []
                    
                flattened_df = filtered_df
            
            # Filter for web_config specific metrics (telemetry or WCFailCode related)
            # Check if 'metric_path' column exists
            if 'metric_path' not in flattened_df.columns:
                self.logger.error(f"'metric_path' column not found. Available columns: {list(flattened_df.columns)}")
                return []
            
            # For web_config feature, accept ALL parameters dynamically
            # Originally filtered: 'lan|wan|hotspot|macbinding|privatessid|advsecurity|portforwarding|telemetry|WCFailCode'
            # Now accepting all parameters to ensure nothing is missed (e.g., xdns, etc.)
            web_config_data = flattened_df.copy()
            
            self.logger.debug(f"Filtered to {len(web_config_data)} web config specific rows")
            self.logger.debug(f"Flattened data columns: {list(web_config_data.columns)}")
            if len(web_config_data) > 0:
                self.logger.debug(f"Sample row: {web_config_data.iloc[0].to_dict()}")
                
            # Debug version information
            if 'version' in web_config_data.columns:
                unique_versions = web_config_data['version'].unique()
                self.logger.info(f"🔍 VERSION DEBUG: Unique versions in data: {list(unique_versions)[:5]}")
                self.logger.info(f"🔍 VERSION DEBUG: Looking for base: '{base_version}'", extra={})
                self.logger.info(f"🔍 VERSION DEBUG: Looking for compare: '{compare_version}'", extra={})
            
            # Detect version column name (SchemaTransformer outputs 'version', legacy has 'all_fields')
            version_col = 'version'  # Default to 'version'
            if 'version' not in web_config_data.columns and 'all_fields' in web_config_data.columns:
                version_col = 'all_fields'
                self.logger.info(f"🔧 Using '{version_col}' column for version filtering (legacy schema detected)")
            else:
                self.logger.info(f"🔧 Using '{version_col}' column for version filtering (transformed schema)")
            
            # Group by version and metric_path to calculate metrics
            metrics_list = []
            
            # Get unique metric paths
            unique_paths = web_config_data['metric_path'].unique()
            self.logger.info(f"Found {len(unique_paths)} unique metric paths to process")
            
            for metric_path in unique_paths:
                # Extract base and compare data for this metric path using detected column
                base_data = web_config_data[
                    (web_config_data[version_col] == base_version) & 
                    (web_config_data['metric_path'] == metric_path)
                ]
                compare_data = web_config_data[
                    (web_config_data[version_col] == compare_version) & 
                    (web_config_data['metric_path'] == metric_path)
                ]
                
                if base_data.empty and compare_data.empty:
                    self.logger.debug(f"Skipping metric_path '{metric_path}' - no data for either version", extra={})
                    continue
                
                # Parse metric path to extract marker and error_code
                path_parts = metric_path.split('/')
                
                # For web_config, the structure might be:
                # - telemetry (root)
                # - telemetry/301 (level 1)
                # - telemetry/301/telemetry2_0#BlobExecutionTimedout (level 2)
                marker = path_parts[0] if path_parts else 'unknown'
                
                # Extract error code from path
                if len(path_parts) > 1:
                    # For paths like telemetry/301/telemetry2_0#BlobExecutionTimedout
                    # The error code might be in the middle level (301) or last level
                    error_code = path_parts[1] if len(path_parts) > 1 else ''
                    # If there's a level 2, include that in the error code
                    if len(path_parts) > 2:
                        error_code = f"{error_code}#{path_parts[2]}"
                else:
                    error_code = ''
                
                # Calculate metrics for this path with pre-release logic for base version
                base_metrics = self._calculate_base_hierarchical_metrics_with_pre_release_logic(
                    web_config_data, base_data, base_version, metric_path, vtc_entry
                )
                compare_metrics = self._calculate_hierarchical_metrics(compare_data)
                
                # Calculate percentage difference
                percentage_diff = 0
                if base_metrics['metrics'] > 0:
                    percentage_diff = ((compare_metrics['metrics'] - base_metrics['metrics']) / base_metrics['metrics']) * 100
                    percentage_diff = round(percentage_diff, 4)
                
                path_components = self._determine_path_components(
                    metric_path,
                    base_data,
                    compare_data,
                )

                base_total_reported = int(base_metrics.get('total_reported', 0))
                compare_total_reported = int(compare_metrics.get('total_reported', 0))

                # Build metric entry
                parameter_value = self._derive_parameter_from_metric_path(metric_path, marker)
                parameter_value = self._normalize_parameter_token(parameter_value, fallback=marker)
                metrics_entry = {
                    'metric_path': metric_path,
                    'metric_path_components': path_components,
                    'hierarchy_level': len(path_parts) - 1,
                    'compare_date': compare_date,
                    'base_version': base_version,
                    'compare_version': compare_version,
                    'parameter': parameter_value,
                    'partner': partner,
                    'marker': marker,
                    'error_code': error_code,
                    'comparison_type': vtc_entry.get('comparison_type', 'Version Wise Comparison'),
                    'current_penetration': vtc_entry.get('current_penetration', 'general_population'),
                    'compare_affected_count': compare_metrics['affected_count'],
                    'base_affected_count': base_metrics['affected_count'],
                    'base_total_reported': base_total_reported,
                    'compare_total_reported': compare_total_reported,
                    'base_version_total_devices': base_metrics['total_devices'],
                    'compare_version_total_devices': compare_metrics['total_devices'],
                    'base_metrics': round(base_metrics['metrics'], 4),
                    'compare_metrics': round(compare_metrics['metrics'], 4),
                    'percentage_diff': percentage_diff,
                    'platform': 'rdkb',
                    'vtc_entry': vtc_entry  # Add VTC entry for statistical processing
                }
                
                metrics_list.append(metrics_entry)
            
            self.logger.info(f"Processed {len(metrics_list)} hierarchical web config metrics")
            return metrics_list
            
        except Exception as e:
            self.logger.error(f"Error processing hierarchical web config data: {str(e)}")
            return []
    
    def _calculate_hierarchical_metrics(
        self,
        data: pd.DataFrame,
    ) -> Dict:
        """
        Calculate metrics from hierarchical data using bottom-up aggregation.
        
        Args:
            data: DataFrame with hierarchical data for a specific version and metric_path
            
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
            
            working = data.copy()
            if 'total_reported' not in working.columns:
                self.logger.warning("[WEB_CONFIG_PERCENTAGE] Missing total_reported column for metric slice", extra={})
                return {
                    'affected_count': 0,
                    'total_devices': 0,
                    'metrics': 0.0
                }

            working['total_reported'] = pd.to_numeric(working['total_reported'], errors='coerce')

            affected_columns = [
                'device_reported',
                'device_count',
                'reported_count',
                'count',
                'affected_count'
            ]

            has_aggregated_flag = (
                ('_is_aggregated' in working.columns and working['_is_aggregated'].astype(bool).any()) or
                ('_component_groups' in working.columns and working['_component_groups'].apply(
                    lambda value: isinstance(value, (list, tuple, set)) and len(value) > 1
                ).any())
            )
            is_multi_row = len(working) > 1
            is_aggregated = has_aggregated_flag or is_multi_row

            if is_aggregated:
                affected_count = 0.0
                for column in affected_columns:
                    if column in working.columns:
                        affected_count = pd.to_numeric(working[column], errors='coerce').fillna(0).sum()
                        if affected_count:
                            break

                total_reported = working['total_reported'].fillna(0).sum()
            else:
                affected_count = 0.0
                for column in affected_columns:
                    if column in working.columns:
                        series = pd.to_numeric(working[column], errors='coerce')
                        value = self._first_non_null_value(series)
                        if value is not None:
                            affected_count = value
                            if len(series.dropna().unique()) > 1:
                                self.logger.warning(
                                    f"[WEB_CONFIG_FIX] Multiple different {column} values for same metric_path: {series.dropna().unique()}"
                                )
                            break

                series = working['total_reported']
                total_reported = self._first_non_null_value(series)
                if total_reported is None:
                    total_reported = 0.0

            if total_reported <= 0:
                self.logger.warning("[WEB_CONFIG_PERCENTAGE] total_reported missing or zero for metric slice", extra={})
                metrics = 0.0
            else:
                metrics = (affected_count / total_reported) * 100

            return {
                'affected_count': int(round(affected_count)),
                'total_reported': int(round(total_reported)),
                'total_devices': int(round(total_reported)),
                'metrics': round(metrics, 4)
            }
            
        except Exception as e:
            self.logger.error(f"Error calculating hierarchical metrics: {str(e)}")
            return {
                'affected_count': 0,
                'total_reported': 0,
                'total_devices': 0,
                'metrics': 0.0
            }
    
    def _calculate_base_hierarchical_metrics_with_pre_release_logic(self, all_data: pd.DataFrame, base_data: pd.DataFrame,
                                                                   base_version: str, metric_path: str, 
                                                                   vtc_entry: Dict[str, Any]) -> Dict:
        """
        Calculate base hierarchical metrics with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across all days in the dataset
        For other releases: use standard single-day logic
        
        Args:
            all_data: Complete DataFrame with all days of data
            base_data: DataFrame filtered to base version and metric path
            base_version: Base version identifier
            metric_path: Specific metric path to calculate
            vtc_entry: VTC entry that may contain release_type
            
        Returns:
            Dict with metrics calculation
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        if release_type == 'pre':
            # For pre-releases: use AVERAGE across all days
            self.logger.info(f"PRE-RELEASE detected: Calculating Web Config base hierarchical metrics using averaging for path '{metric_path}'", extra={})
            
            # Detect version column name (SchemaTransformer outputs 'version', legacy has 'all_fields')
            version_col = 'version' if 'version' in all_data.columns else 'all_fields'
            
            # Filter for specific version and metric path from all data
            base_all_days = all_data[(all_data[version_col] == base_version) & (all_data['metric_path'] == metric_path)]
            
            if base_all_days.empty:
                self.logger.warning(f"No data found for base version '{base_version}' and path '{metric_path}' in Web Config pre-release averaging", extra={})
                return {
                    'affected_count': 0,
                    'total_devices': 0,
                    'metrics': 0.0
                }
            
            # Group by date and calculate daily metrics, then take average
            if 'metrics_date' in base_all_days.columns:
                daily_metrics = []
                for date, day_data in base_all_days.groupby('metrics_date'):
                    day_result = self._calculate_hierarchical_metrics(day_data)
                    daily_metrics.append(day_result)
                
                if daily_metrics:
                    # Calculate averages
                    avg_affected_count = np.mean([m['affected_count'] for m in daily_metrics])
                    max_total_reported = max([m.get('total_reported', m.get('total_devices', 0)) for m in daily_metrics])
                    avg_metrics = np.mean([m['metrics'] for m in daily_metrics])
                    
                    self.logger.info(f"PRE-RELEASE Web Config: Path '{metric_path}' - Average metrics = {avg_metrics:.4f} (from {len(daily_metrics)} days)")
                    
                    return {
                        'affected_count': int(round(avg_affected_count)),
                        'total_reported': int(max_total_reported),
                        'total_devices': int(max_total_reported),
                        'metrics': round(avg_metrics, 4)
                    }
                else:
                    return {
                        'affected_count': 0,
                        'total_reported': 0,
                        'total_devices': 0,
                        'metrics': 0.0
                    }
            else:
                # Fallback if no metrics_date column
                return self._calculate_hierarchical_metrics(base_all_days)
        else:
            # Standard logic: use filtered base data (single day)
            self.logger.debug(f"Standard Web Config release type '{release_type}': Using single-day hierarchical metrics for path '{metric_path}'", extra={})
            return self._calculate_hierarchical_metrics(base_data)
    
    def _extract_failure_codes(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Extract WCFailCode name and number from marker values.
        
        Args:
            df: DataFrame with raw web config data
            
        Returns:
            DataFrame with extracted failure codes
        """
        try:
            # Filter for WCFailCode markers
            wc_df = df[df['marker_name'] == 'WCFailCode'].copy()
            
            if wc_df.empty:
                return pd.DataFrame()
            
            # Extract failure code name (alphabetic part)
            wc_df['marker'] = wc_df['marker_value'].str.extract(r'^([a-zA-Z]+)')
            
            # Extract failure code number (numeric part)
            wc_df['error_code'] = wc_df['marker_value'].str.extractall(r'([0-9]+)').groupby(level=0)[0].apply(''.join)
            
            # Filter out empty markers
            wc_df = wc_df.dropna(subset=['marker', 'error_code'])
            wc_df = wc_df[wc_df['marker'].str.len() > 0]
            
            return wc_df
            
        except Exception as e:
            self.logger.error(f"Error extracting failure codes: {str(e)}")
            return pd.DataFrame()
    
    def _calculate_version_metrics(self, df: pd.DataFrame, marker: str, error_code: str) -> Dict:
        """
        Calculate metrics for a specific version, marker, and error code.
        
        Args:
            df: DataFrame with version data
            marker: Failure code marker name
            error_code: Failure code number
            
        Returns:
            Dictionary with affected count, total devices, and metrics
        """
        try:
            # Filter for specific marker and error code
            filtered_df = df[(df['marker'] == marker) & (df['error_code'] == error_code)]
            
            if filtered_df.empty:
                return {
                    'affected_count': 0,
                    'total_devices': 0,
                    'metrics': 0.0
                }
            
            # Count unique affected devices (MACs)
            affected_count = filtered_df['attributes.mac'].nunique()
            
            total_reported = 0.0
            if 'total_reported' in filtered_df.columns:
                total_reported = pd.to_numeric(filtered_df['total_reported'], errors='coerce').dropna().max()
            if total_reported is None or np.isnan(total_reported):
                total_reported = 0.0

            metrics = (affected_count / total_reported) * 100 if total_reported > 0 else 0.0
            
            return {
                'affected_count': affected_count,
                'total_reported': int(total_reported),
                'total_devices': int(total_reported),
                'metrics': round(metrics, 4)
            }
            
        except Exception as e:
            self.logger.error(f"Error calculating version metrics: {str(e)}")
            return {
                'affected_count': 0,
                'total_reported': 0,
                'total_devices': 0,
                'metrics': 0.0
            }
    
    def _calculate_statistical_metrics(self, metrics_data: List[Dict], base_version: str,
                                     compare_date: str, partner: str) -> List[Dict]:
        """
        Calculate moving averages and standard deviations for statistical analysis.
        
        Args:
            metrics_data: List of calculated metrics
            base_version: Base version for historical data
            compare_date: Analysis date
            partner: Partner name
            
        Returns:
            List of metrics enhanced with statistical data
        """
        try:
            # Get VTC entry from first metric (they all have the same VTC context)
            vtc_entry = metrics_data[0].get('vtc_entry', {}) if metrics_data else {}
            base_penetration = vtc_entry.get('base_penetration', '')
            normalized_pen = self._normalize_penetration_for_query(base_penetration)
            
            # Fetch historical data for moving averages with penetration context
            historical_data = self._fetch_historical_data(base_version, compare_date, partner, normalized_pen)
            
            # Calculate statistical metrics for each entry
            enhanced_metrics = []
            
            for metric in metrics_data:
                # For hierarchical data, use metric_path if available
                metric_path = metric.get('metric_path')
                marker = metric['marker']
                error_code = metric['error_code']
                
                # Find historical data for this marker/error_code combination or metric_path
                historical_values = []
                for hist_data in historical_data:
                    if metric_path and hist_data.get('metric_path') == metric_path:
                        # Match by metric_path for hierarchical data
                        historical_values.append(hist_data.get('base_metrics', 0))
                    elif (hist_data.get('marker') == marker and 
                          hist_data.get('error_code') == error_code):
                        # Match by marker/error_code for flat data
                        historical_values.append(hist_data.get('base_metrics', 0))
                
                # Calculate moving average and standard deviation
                if historical_values:
                    moving_average = np.mean(historical_values)
                    std_dev = np.std(historical_values, ddof=1) if len(historical_values) > 1 else 0
                else:
                    moving_average = 0
                    std_dev = 0
                
                # Add statistical data to metric
                enhanced_metric = metric.copy()
                enhanced_metric['moving_average'] = round(moving_average, 4)
                enhanced_metric['std_dev'] = round(std_dev, 4)
                
                enhanced_metrics.append(enhanced_metric)
            
            return enhanced_metrics
            
        except Exception as e:
            self.logger.error(f"Error calculating statistical metrics: {str(e)}")
            return metrics_data
    
    def _fetch_historical_data(self, base_version: str, compare_date: str, partner: str, 
                              xconf_group: Union[str, List[str]] = None) -> List[Dict]:
        """
        Fetch historical web config data for statistical analysis using optimized range query.
        
        Args:
            base_version: Base version for comparison
            compare_date: Analysis date
            partner: Partner name
            xconf_group: Normalized xconf_group(s) for filtering
            
        Returns:
            List of historical metrics data
        """
        try:
            # Calculate date range for historical data
            end_date = datetime.strptime(compare_date, '%Y-%m-%d')
            start_date = end_date - timedelta(days=self.window_days)
            
            self.logger.info(f"Fetching historical data from {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')} ({self.window_days} days)")
            
            # Build optimized range query
            query = {
                "feature": "web_config",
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
                    query["xconf_group"] = {"$in": xconf_group}
                else:
                    query["xconf_group"] = xconf_group
                self.logger.debug(f"Historical query includes xconf_group filter: {xconf_group}", extra={})
            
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
            from collections import defaultdict
            docs_by_date = defaultdict(list)
            for doc in historical_docs:
                date_str = doc['metrics_date'].strftime('%Y-%m-%d')
                docs_by_date[date_str].append(doc)
            
            self.logger.debug(f"Historical data spans {len(docs_by_date)} unique dates")
            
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
                            # Accept all metrics dynamically (no filtering)
                            # Originally filtered: 'telemetry|WCFailCode'
                            web_config_df = flattened_df
                            
                            # Detect version column name (SchemaTransformer outputs 'version', legacy has 'all_fields')
                            version_col = 'version' if 'version' in web_config_df.columns else 'all_fields'
                            
                            # Group by metric_path
                            for metric_path in web_config_df['metric_path'].unique():
                                path_data = web_config_df[
                                    (web_config_df[version_col] == base_version) & 
                                    (web_config_df['metric_path'] == metric_path)
                                ]
                                
                                if not path_data.empty:
                                    metrics = self._calculate_hierarchical_metrics(path_data)
                                    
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
                        # Process flat data (existing logic)
                        df = pd.DataFrame(daily_data)
                        df = self._extract_failure_codes(df)
                        
                        # Calculate metrics for each marker/error_code combination
                        if not df.empty:
                            marker_combos = df.groupby(['marker', 'error_code']).size().index.tolist()
                            
                            for marker, error_code in marker_combos:
                                version_metrics = self._calculate_version_metrics(df, marker, error_code)
                                
                                historical_entry = {
                                    'compare_date': date_str,
                                    'base_version': base_version,
                                    'partner': partner,
                                    'marker': marker,
                                    'error_code': error_code,
                                    'base_metrics': version_metrics['metrics']
                                }
                                
                                historical_data.append(historical_entry)
            
            self.logger.debug(f"Fetched {len(historical_data)} historical data points")
            return historical_data
            
        except Exception as e:
            self.logger.error(f"Error fetching historical data: {str(e)}")
            return []