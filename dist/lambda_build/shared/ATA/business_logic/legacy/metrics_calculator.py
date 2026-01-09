"""
Handles all metric calculations for ATA analysis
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
from typing import Dict, Any, Optional
from ...observability.performance_profiler import profile_operation
from ...ata_result_schema import SchemaTransformer

from src.utils.logger import logger as powertools_logger, log_operation

class MetricsCalculator:
    """Handles all metric calculations for ATA analysis using legacy methodology"""
    def __init__(self, logger: Optional[Any] = None, time_window: int = 15):
        """
        Initialize MetricsCalculator with injected dependencies.
        
        Args:
            logger: Logger instance for metrics calculation logging
            time_window: Analysis window size in days (default: 15, configurable via JSON)
        """
        self.window_days = time_window  # Now configurable instead of hardcoded
        self.logger = logger or powertools_logger
        self._window_summary = None  # Initialize window summary storage

    @profile_operation("metrics_calculation", metadata={"component": "metrics_calculator"})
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
        
        # Schema detection and processing for standardized column names
        try:
            # Check if we have hierarchical data that needs flattening
            if not raw_data.empty and 'parameters' in raw_data.columns:
                # Initialize schema transformer for hierarchical data processing
                schema_transformer = SchemaTransformer()
                
                # Sample the first non-null parameters entry to detect schema type
                sample_params = None
                for params in raw_data['parameters']:
                    if params and isinstance(params, dict):
                        sample_params = params
                        break
                
                if sample_params:
                    schema_type = schema_transformer._detect_schema_type_direct(sample_params)
                    self.logger.info(f"🔍 HIERARCHICAL DATA DETECTED: {schema_type} - flattening for standardized processing", extra={})
                    
                    if schema_type == 'hierarchical':
                        # Convert DataFrame to list of dictionaries for SchemaTransformer
                        daily_metrics_docs = raw_data.to_dict('records')
                        flattened_df = schema_transformer.flatten_hierarchical_data(daily_metrics_docs)
                        
                        if not flattened_df.empty:
                            # Use standardized column names directly (no conversion needed)
                            raw_data = flattened_df
                            self.logger.info(f"✅ HIERARCHICAL PROCESSING: Flattened to {len(raw_data)} records with standardized columns")
                        else:
                            self.logger.warning("Hierarchical flattening resulted in empty data, continuing with original", extra={})
                else:
                    self.logger.info("🔍 FLAT DATA DETECTED: Using standardized column names", extra={})
            else:
                self.logger.info("🔍 STANDARDIZED DATA: Processing with standard column names", extra={})
            
        except Exception as e:
            self.logger.warning(f"Schema processing failed: {e}. Continuing with data as-is.", extra={})
        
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
            self.logger.info(f"No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}")
        
        # Convert string date to datetime if needed
        if isinstance(compare_date, str):
            compare_date = pd.to_datetime(compare_date)
        
        # Handle empty DataFrame early
        if raw_data.empty:
            self.logger.warning(f"No data available for legacy analysis window", extra={})
            return {}
        
        # Ensure required standardized columns exist
        required_columns = ['metrics_date', 'version', 'metric_path', 'device_reported']
        missing_columns = [col for col in required_columns if col not in raw_data.columns]
        
        if missing_columns:
            self.logger.error(f"❌ COLUMN VALIDATION FAILED: Missing required standardized columns: {missing_columns}", extra={})
            self.logger.error(f"📋 AVAILABLE COLUMNS: {list(raw_data.columns)}")
            self.logger.error(f"📊 DATA SHAPE: {raw_data.shape}", extra={})
            return {}
        
        # Log successful column validation
        self.logger.info(f"✅ COLUMN VALIDATION PASSED: All required standardized columns present: {required_columns}", extra={})
        self.logger.debug(f"📋 DATA OVERVIEW: {len(raw_data)} rows with columns: {list(raw_data.columns)}")
            
        # Ensure metrics_date is datetime
        raw_data.loc[:, "metrics_date"] = pd.to_datetime(raw_data["metrics_date"], errors="coerce")
            
        # Phase 1: Direct device count extraction from VTC entry
        if vtc_entry:
            # Phase 1 approach: Direct extraction from VTC
            base_total_device_count = vtc_entry.get('base_total_device_count', 0)
            compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)
            self.logger.info(f"Phase 1 VTC device count extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        elif device_count_map:
            # Backward compatibility: Use device_count_map if provided
            group_normalized = (group or 'general_population').lower()
            base_key = f"{base_version}_{group_normalized}"
            compare_key = f"{compare_version}_{group_normalized}"
            base_total_device_count = device_count_map.get(base_key, 0)
            compare_total_device_count = device_count_map.get(compare_key, 0)
            self.logger.info(f"Legacy device_count_map extraction - Base: {base_total_device_count}, Compare: {compare_total_device_count}")
        else:
            # No device count source available
            self.logger.error("No device count source available: vtc_entry and device_count_map both missing", extra={})
            return {}
        
        # Device count validation
        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(
                f"Zero device counts detected - excluding from legacy analysis: base={base_total_device_count}, compare={compare_total_device_count}, "
                f"base_version='{base_version}', compare_version='{compare_version}'")
            return {}
        
        # Filter data for legacy analysis
        compare_day_data = self._filter_compare_day_data(raw_data, compare_date, partner)
        historical_data = self._filter_historical_data(raw_data, compare_date, partner)
        
        # Calculate total data days available
        total_data_days = 0
        if not raw_data.empty and 'metrics_date' in raw_data.columns:
            total_data_days = len(raw_data['metrics_date'].dropna().unique())
        if total_data_days == 0:
            self.logger.warning(f"No valid data days found in 15-day window for legacy analysis", extra={})
            return {}
        
        
        # Legacy calculations: focus on base version historical analysis
        # Use pre-release logic for base version if applicable
        base_affected_counts_current = self._calculate_base_affected_with_pre_release_logic(
            raw_data, compare_day_data, base_version, vtc_entry, compare_date
        )
        compare_affected_counts_current = self._calculate_affected_counts(compare_day_data, compare_version)
        
        # Legacy 15-day moving statistics for BASE VERSION ONLY (key difference from previous system)
        base_historical_stats = self._calculate_legacy_rolling_statistics(historical_data, base_version)
        
        # Process all unique metric paths from both current day and historical data
        all_metric_paths = set(base_affected_counts_current.keys()).union(
            set(compare_affected_counts_current.keys())).union(
            set(base_historical_stats.keys()))
        
        raw_details = []
        
        for metric_path in all_metric_paths:
            # Current day counts
            base_affected_count = base_affected_counts_current.get(metric_path, 0)
            compare_affected_count = compare_affected_counts_current.get(metric_path, 0)
            
            # Rolling statistics for base version
            base_stats = base_historical_stats.get(metric_path, {})
            base_moving_average_count = base_stats.get("moving_average", 0.0)
            base_standard_deviation = base_stats.get("standard_deviation", 0.0)
            
            # Calculate percentages (exact legacy formula from backup/ata_logic.py lines 88-91)
            base_moving_average_percentage = (base_moving_average_count / base_total_device_count) * 100
            compare_percentage = (compare_affected_count / compare_total_device_count) * 100
            base_current_percentage = (base_affected_count / base_total_device_count) * 100
            
            # Convert standard deviation to percentage terms
            base_standard_deviation_percentage = (base_standard_deviation / base_total_device_count) * 100
            
            # Calculate R.Freq.Diff using relative percentage change
            # Formula: ((compare_percentage - base_percentage) / base_percentage) × 100
            if base_current_percentage > 0:
                r_freq_diff = ((compare_percentage - base_current_percentage) / base_current_percentage) * 100
            else:
                r_freq_diff = 0.0
            
            # Build metrics object with proper percentages for decision engine
            raw_details.append({
                "marker": metric_path,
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
            'calculation_mode': 'legacy'
        }

    def _filter_compare_day_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"❌ FILTER ERROR: Empty data or missing metrics_date column in compare_day_data filtering", extra={})
            self.logger.warning(f"📋 AVAILABLE COLUMNS: {list(raw_data.columns) if not raw_data.empty else 'N/A'}")
            return pd.DataFrame()
        
        filtered_data = raw_data[raw_data["metrics_date"] == compare_date]
        if partner and partner.strip():
            filtered_data = filtered_data[filtered_data["partner"] == partner.lower()]
        
        # Enhanced logging for data flow tracking
        self.logger.debug(f"📅 COMPARE DAY FILTER: {len(raw_data)} → {len(filtered_data)} rows for date {compare_date}")
        if filtered_data.empty:
            self.logger.warning(f"⚠️ NO COMPARE DAY DATA: No data found for date: {compare_date}, partner: {partner}")
            self.logger.debug(f"📊 AVAILABLE DATES: {sorted(raw_data['metrics_date'].unique())}")
        
        return filtered_data

    def _filter_historical_data(self, raw_data: pd.DataFrame, compare_date: datetime, partner: str) -> pd.DataFrame:
        if raw_data.empty or 'metrics_date' not in raw_data.columns:
            self.logger.warning(f"Empty data or missing metrics_date column in historical_data filtering", extra={})
            return pd.DataFrame()
        
        start_date = compare_date - timedelta(days=self.window_days)
        filtered_data = raw_data[(raw_data["metrics_date"] < compare_date) & (raw_data["metrics_date"] >= start_date)]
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
                'metric_path': 'nunique',  # unique metric paths per day
                'metrics_date': 'count'  # total records per day
            }).rename(columns={'metric_path': 'error_codes', 'metrics_date': 'total_records'})
            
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
            
            self.logger.info(f"{self.window_days}DAY_WINDOW_VALIDATED: unique_days={total_unique_days}, total_records={total_records}, date_range={date_range}")
        else:
            self.logger.warning(f"No historical data found for date range: {start_date} to {compare_date}, partner: {partner}")
            self._window_summary = None
        
        return filtered_data

    def _calculate_affected_counts(self, data: pd.DataFrame, version: str) -> Dict[str, int]:
        """
        Calculate affected counts using standardized column names.
        
        Uses exact filtering pattern from legacy system but with standardized names:
        version_data = data[(data['version'] == version) & (data['metric_path'] == metric_path)]
        # Group by date first to handle potential duplicates from grouped bulk fetch
        if not version_data.empty and 'metrics_date' in version_data.columns:
            daily_counts = version_data.groupby('metrics_date')['device_reported'].first()
            affected_count = daily_counts.sum()
        else:
            affected_count = version_data['device_reported'].sum()
        
        Args:
            data: DataFrame with standardized columns ['version', 'metric_path', 'device_reported']
            version: Exact version string to match (must match daily_metrics imageName exactly)
            
        Returns:
            Dict mapping metric_path -> affected_count
        """
        # Validate required data structure
        if data.empty:
            self.logger.warning(f"Empty data passed for version '{version}'", extra={})
            return {}
            
        if 'version' not in data.columns:
            self.logger.error(f"Missing 'version' column. Available: {list(data.columns)}")
            return {}
            
        if 'metric_path' not in data.columns:
            self.logger.error(f"Missing 'metric_path' column. Available: {list(data.columns)}")
            return {}
        
        if 'device_reported' not in data.columns:
            self.logger.error(f"Missing 'device_reported' column. Available: {list(data.columns)}")
            return {}
        
        # EXACT FILTERING: Use exact pandas filtering with standardized column names
        version_data = data[data['version'] == version]
        
        if version_data.empty:
            # Log version mismatch for troubleshooting but only key info
            unique_versions = data['version'].unique()
            self.logger.warning(f"No exact match found for version '{version}'. Available versions: {len(unique_versions)} total")
            # Only log first few versions to avoid log spam
            if len(unique_versions) <= 5:
                self.logger.warning(f"Available versions: {list(unique_versions)}")
            else:
                self.logger.warning(f"Available versions (first 5): {list(unique_versions)[:5]}")
            return {}
        
        # Extract affected counts with standardized column names
        affected_counts = {}
        unique_metric_paths = version_data['metric_path'].unique()
        
        for metric_path in unique_metric_paths:
            # Use standardized column names: data[(data['version'] == version) & (data['metric_path'] == metric_path)]
            metric_data = version_data[version_data['metric_path'] == metric_path]
            # Group by date first to handle potential duplicates from grouped bulk fetch
            if not metric_data.empty and 'metrics_date' in metric_data.columns:
                daily_counts = metric_data.groupby('metrics_date')['device_reported'].first()
                affected_count = daily_counts.sum()
            else:
                affected_count = metric_data['device_reported'].sum()
            affected_counts[metric_path] = int(affected_count)
        
        return affected_counts


    def _calculate_rolling_statistics(self, data: pd.DataFrame) -> Dict[str, Dict[str, float]]:
        """Legacy rolling statistics calculation (delegates to _calculate_legacy_rolling_statistics)"""
        # For backward compatibility, delegate to legacy implementation
        return self._calculate_legacy_rolling_statistics(data, None)

    def _calculate_legacy_rolling_statistics(self, data: pd.DataFrame, version: str) -> Dict[str, Dict[str, float]]:
        """
        Calculate rolling statistics using standardized column names.
        
        Uses same statistical methodology as legacy system but with standardized names:
        - Calculate statistics for specific version only (if version provided)
        - Use raw count averages (not percentages)
        - Standard deviation calculation matches numpy.std() from legacy code
        
        Args:
            data: Historical data DataFrame (last N days before compare_date)
            version: Version to calculate statistics for (None for all versions)
            
        Returns:
            Dict mapping metric_path -> {moving_average, standard_deviation}
        """
        
        if data.empty or 'metric_path' not in data.columns or 'device_reported' not in data.columns:
            return {}
        
        # Filter for specific version if provided
        if version and 'version' in data.columns:
            version_data = data[data['version'] == version]
            if version_data.empty:
                self.logger.warning(f"No historical data found for version {version} in rolling statistics", extra={})
                return {}
        else:
            version_data = data
        
        # Group by metric path and calculate statistics
        stats = {}
        
        for metric_path in version_data['metric_path'].unique():
            metric_data = version_data[version_data['metric_path'] == metric_path]
            counts = metric_data['device_reported'].values
            
            if len(counts) > 0:
                # Same calculations as legacy (matching numpy functions from original ata_logic.py)
                moving_average = float(np.mean(counts))  # sum(counts) / len(counts) in legacy
                standard_deviation = float(np.std(counts))  # np.std(counts) in legacy
                
                stats[metric_path] = {
                    "moving_average": moving_average,
                    "standard_deviation": standard_deviation,
                    "data_points": len(counts)
                }
            else:
                stats[metric_path] = {
                    "moving_average": 0.0,
                    "standard_deviation": 0.0,
                    "data_points": 0
                }
        
        return stats
    
    def _calculate_base_affected_with_pre_release_logic(self, all_data: pd.DataFrame, compare_day_data: pd.DataFrame, 
                                                        base_version: str, vtc_entry: Dict[str, Any], 
                                                        compare_date: datetime) -> Dict[str, int]:
        """
        Calculate base affected counts with pre-release averaging logic.
        
        For pre-releases: use AVERAGE across configured time window days
        For other releases: use standard single-day logic
        
        Args:
            all_data: Complete DataFrame with all days of data
            compare_day_data: DataFrame filtered to just the compare date
            base_version: Base version identifier
            vtc_entry: VTC entry that may contain release_type
            compare_date: Comparison date
            
        Returns:
            Dict mapping error_code -> affected_count
        """
        release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'
        
        if release_type == 'pre':
            # For pre-releases: use AVERAGE across configured affected device count window
            self.logger.info(f"PRE-RELEASE detected: Calculating base affected counts using {self.affected_window_days}-day averaging", extra={})
            
            # Filter data to time window
            start_date = compare_date - timedelta(days=self.affected_window_days - 1)  # -1 because compare_date is included
            self.logger.info(f"PRE-RELEASE: Using date range {start_date.strftime('%Y-%m-%d')} to {compare_date.strftime('%Y-%m-%d')} ({self.affected_window_days} days)")
            
            # Filter to time window first
            time_window_data = all_data[
                (all_data['metrics_date'] >= start_date) & 
                (all_data['metrics_date'] <= compare_date)
            ]
            
            # Get base version data from time window
            base_data = time_window_data[time_window_data['version'] == base_version]
            
            if base_data.empty:
                self.logger.warning(f"No data found for base version '{base_version}' in pre-release averaging", extra={})
                return {}
            
            # Calculate daily counts for each error code (using 'metric_path' column)
            affected_counts = {}
            unique_codes = base_data['metric_path'].unique()
            
            for code in unique_codes:
                code_data = base_data[base_data['metric_path'] == code]
                
                # Group by date and sum, then take average
                if 'metrics_date' in code_data.columns:
                    daily_counts = code_data.groupby('metrics_date')['device_reported'].sum()
                    avg_count = daily_counts.mean()
                    self.logger.info(f"PRE-RELEASE: Code '{code}' - Average affected count = {avg_count:.2f} (from {len(daily_counts)} days)")
                    affected_counts[code] = int(round(avg_count))
                else:
                    # Fallback if metrics_date not available
                    total_count = code_data['device_reported'].sum()
                    num_days = len(all_data['metrics_date'].unique()) if 'metrics_date' in all_data.columns else 1
                    avg_count = total_count / max(num_days, 1)
                    self.logger.info(f"PRE-RELEASE: Code '{code}' - Average affected count = {avg_count:.2f} (estimated from {num_days} days)")
                    affected_counts[code] = int(round(avg_count))
            
            return affected_counts
        else:
            # Standard logic: use only compare day
            self.logger.debug(f"Standard release type '{release_type}': Using single-day affected counts", extra={})
            return self._calculate_affected_counts(compare_day_data, base_version)

    def _calculate_percentage(self, affected_count: int, total_devices: int) -> float:
        """Safe percentage calculation with division by zero handling"""
        try:
            return (affected_count / total_devices) * 100 if total_devices > 0 else 0.0
        except Exception as e:
            self.logger.error(f"Error in percentage calculation: {e}", extra={})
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
            self.logger.info(f"{self.window_days}DAY_WINDOW_SUMMARY: No window data available", extra={})