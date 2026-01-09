#!/usr/bin/env python3
"""
Tune Metrics Success Rate Metrics Calculator

This module implements metrics calculation for tune metrics success rate analysis,
following the exact implementation of post_tune_success_rate to ensure consistency.

Key Features:
- Complete data separation between base and compare versions
- Flat schema processing (all_fields, code, count, metrics_average)
- Dynamic marker discovery from data
- Percentage-based historical statistics
- Full parity with post_tune_success_rate except for decision logic
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
import logging
import uuid

from src.utils.logger import logger as global_logger, log_operation
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.orchestration.penetration_utils import build_penetration_filter_sets


class TuneMetricsSuccessRateMetricsCalculator:
    """
    Metrics calculator for tune metrics success rate analysis.

    Implements identical logic to PostTuneSuccessRateMetricsCalculator
    to ensure consistent data processing across both features.
    """

    def __init__(self, logger: Optional[Any] = None, data_fetcher: Optional[DataFetcher] = None):
        """
        Initialize TuneMetricsSuccessRateMetricsCalculator.

        Args:
            logger: Logger instance for metrics calculation logging
            data_fetcher: DataFetcher instance for database operations
        """
        self.logger = logger or global_logger
        self.data_fetcher = data_fetcher

        # Default time windows (overridable via pipeline parameters)
        self.affected_window_days = 1  # Post-release default
        self.statistical_window_days = 15  # Historical statistics window

        self.logger.info("TuneMetricsSuccessRateMetricsCalculator initialized", extra={})

    def calculate_metrics_separated(self,
                                   base_data: pd.DataFrame,
                                   compare_data: pd.DataFrame,
                                   base_version: str,
                                   compare_version: str,
                                   compare_date: Optional[datetime] = None,
                                   vtc_entry: Optional[Dict[str, Any]] = None,
                                   pipeline_parameters: Optional[Dict[str, Any]] = None,
                                   platform: Optional[str] = None) -> Dict[str, Any]:
        """
        Calculate metrics with complete data separation between base and compare.

        This method ensures no data contamination between versions, matching
        the post_tune_success_rate implementation exactly.

        Args:
            base_data: DataFrame with base version data (tagged with _data_source='base')
            compare_data: DataFrame with compare version data (tagged with _data_source='compare')
            base_version: Base version identifier
            compare_version: Compare version identifier
            compare_date: Target comparison date
            vtc_entry: VTC entry with version metadata
            pipeline_parameters: Pipeline configuration parameters
            platform: Platform identifier

        Returns:
            Dict with status and metrics data for all markers
        """
        try:
            # Validate inputs
            if base_data is None or compare_data is None:
                self.logger.warning("Missing data for metrics calculation", extra={})
                return {"status": "error", "message": "Missing base or compare data"}

            # Handle different return types from bulk_enhanced
            if isinstance(base_data, list):
                base_data = pd.DataFrame(base_data) if base_data else pd.DataFrame()
            elif base_data is None:
                base_data = pd.DataFrame()

            if isinstance(compare_data, list):
                compare_data = pd.DataFrame(compare_data) if compare_data else pd.DataFrame()
            elif compare_data is None:
                compare_data = pd.DataFrame()

            # Ensure data source tags are present
            if '_data_source' not in base_data.columns:
                base_data['_data_source'] = 'base'
            if '_data_source' not in compare_data.columns:
                compare_data['_data_source'] = 'compare'

            # Apply penetration-aware filtering before combining datasets
            penetration_context = self._resolve_penetration_filters(vtc_entry, pipeline_parameters)
            base_filter = penetration_context.get('base_filters', [])
            compare_filter = penetration_context.get('compare_filters', [])
            effective_base = penetration_context.get('effective_base')
            effective_compare = penetration_context.get('effective_compare')

            if base_filter and 'xconf_group' in base_data.columns:
                before_rows = len(base_data)
                available_groups = base_data['xconf_group'].dropna().unique().tolist()
                base_data = base_data[base_data['xconf_group'].isin(base_filter)]
                self.logger.info(
                    "TuneMetricsSuccessRate: Applied base penetration filter",
                    extra={
                        "effective_penetration": effective_base,
                        "filters": base_filter,
                        "before_rows": before_rows,
                        "after_rows": len(base_data),
                    },
                )

                if base_data.empty and before_rows > 0:
                    self.logger.warning(
                        "TuneMetricsSuccessRate: No base data after penetration filtering",
                        extra={
                            "effective_penetration": effective_base,
                            "filters": base_filter,
                            "available_groups": available_groups,
                        },
                    )
                    return {
                        "status": "no_data",
                        "message": "No base data available after penetration filtering",
                    }
            elif base_filter:
                self.logger.warning(
                    "TuneMetricsSuccessRate: xconf_group column missing in base data; cannot apply penetration filter",
                    extra={"filters": base_filter, "effective_penetration": effective_base},
                )

            if compare_filter and 'xconf_group' in compare_data.columns:
                before_rows = len(compare_data)
                available_groups = compare_data['xconf_group'].dropna().unique().tolist()
                compare_data = compare_data[compare_data['xconf_group'].isin(compare_filter)]
                self.logger.info(
                    "TuneMetricsSuccessRate: Applied compare penetration filter",
                    extra={
                        "effective_penetration": effective_compare,
                        "filters": compare_filter,
                        "before_rows": before_rows,
                        "after_rows": len(compare_data),
                    },
                )

                if compare_data.empty and before_rows > 0:
                    self.logger.warning(
                        "TuneMetricsSuccessRate: No compare data after penetration filtering",
                        extra={
                            "effective_penetration": effective_compare,
                            "filters": compare_filter,
                            "available_groups": available_groups,
                        },
                    )
                    return {
                        "status": "no_data",
                        "message": "No compare data available after penetration filtering",
                    }
            elif compare_filter:
                self.logger.warning(
                    "TuneMetricsSuccessRate: xconf_group column missing in compare data; cannot apply penetration filter",
                    extra={"filters": compare_filter, "effective_penetration": effective_compare},
                )

            # Combine for processing (but maintain separation via tags)
            all_data = pd.concat([base_data, compare_data], ignore_index=True)

            # Extract time windows from pipeline parameters
            if pipeline_parameters:
                release_type = vtc_entry.get('release_type', 'post') if vtc_entry else 'post'

                # Check for decision modes configuration
                decision_modes = pipeline_parameters.get('decision_modes', {})
                if decision_modes:
                    mode_config = decision_modes.get(release_type, decision_modes.get('default', {}))
                    self.affected_window_days = mode_config.get('affected_device_count_window',
                                                                60 if release_type == 'pre' else 1)
                    self.statistical_window_days = mode_config.get('statistical_analysis_window', 15)
                else:
                    # Fallback to direct parameters
                    self.affected_window_days = pipeline_parameters.get('affected_device_count_window',
                                                                       60 if release_type == 'pre' else 1)
                    self.statistical_window_days = pipeline_parameters.get('statistical_analysis_window', 15)

                self.logger.debug(f"Using time windows: affected={self.affected_window_days} days, "
                               f"statistical={self.statistical_window_days} days (release_type='{release_type}')")

            # Process markers
            markers_result = self._process_markers_vectorized(
                all_data,
                base_version,
                compare_version,
                compare_date,
                vtc_entry,
                platform
            )

            # Enhanced logging for debugging
            self.logger.info(
                f"✅ Tune metrics success rate calculation completed",
                extra={
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "markers_processed": len(markers_result),
                    "base_records": len(base_data),
                    "compare_records": len(compare_data),
                    "affected_window": self.affected_window_days,
                    "statistical_window": self.statistical_window_days
                }
            )

            return {
                "status": "success",
                "data": markers_result,
                "metadata": {
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "markers_count": len(markers_result),
                    "affected_window_days": self.affected_window_days,
                    "statistical_window_days": self.statistical_window_days
                }
            }

        except Exception as e:
            self.logger.error(f"Error in calculate_metrics_separated: {str(e)}")
            return {"status": "error", "message": str(e)}

    def _process_markers_vectorized(self,
                                   all_data: pd.DataFrame,
                                   base_version: str,
                                   compare_version: str,
                                   compare_date: Optional[datetime],
                                   vtc_entry: Optional[Dict[str, Any]],
                                   platform: Optional[str]) -> List[Dict[str, Any]]:
        """
        Process markers using vectorized operations for efficiency.

        Implements the same marker processing logic as post_tune_success_rate
        for flat DataFrame schema with columns: all_fields, code, count, metrics_average.

        Args:
            all_data: Combined DataFrame with flat schema (all_fields, code, count columns)
            base_version: Base version identifier
            compare_version: Compare version identifier
            compare_date: Target comparison date
            vtc_entry: VTC entry with metadata
            platform: Platform identifier

        Returns:
            List of marker dictionaries with calculated metrics
        """
        markers_result = []

        # Check if we have flat schema data with required columns
        if all_data.empty:
            self.logger.warning("No data found for processing", extra={})
            return markers_result

        # Validate required flat schema columns
        required_columns = ['all_fields', 'code', 'count']
        missing_columns = [col for col in required_columns if col not in all_data.columns]
        if missing_columns:
            self.logger.error(f"Missing required flat schema columns: {missing_columns}. "
                            f"Available columns: {list(all_data.columns)}")
            return markers_result

        # Discover unique markers from the data (same pattern as post_tune_success_rate)
        unique_markers = all_data['code'].unique() if 'code' in all_data.columns else []

        if len(unique_markers) == 0:
            self.logger.warning("No markers found in data 'code' column", extra={})
            return markers_result

        self.logger.info(f"Processing {len(unique_markers)} discovered markers for tune metrics success rate")

        # Process each discovered marker
        for marker in unique_markers:
            try:
                marker_stats = self._calculate_marker_statistics(
                    all_data,
                    marker,
                    base_version,
                    compare_version,
                    compare_date,
                    vtc_entry
                )

                if marker_stats:
                    markers_result.append(marker_stats)

            except Exception as e:
                self.logger.warning(f"Error processing marker {marker}: {str(e)}")
                continue

        return markers_result

    def _calculate_marker_statistics(self,
                                    all_data: pd.DataFrame,
                                    marker: str,
                                    base_version: str,
                                    compare_version: str,
                                    compare_date: Optional[datetime],
                                    vtc_entry: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Calculate statistics for a single marker using flat schema data.

        Follows post_tune_success_rate pattern with columns: all_fields, code, count.

        Args:
            all_data: DataFrame with flat schema (all_fields, code, count columns)
            marker: Marker name (same as 'code' column value)
            base_version: Base version identifier
            compare_version: Compare version identifier
            compare_date: Target comparison date
            vtc_entry: VTC entry with metadata

        Returns:
            Dict with marker statistics following post_tune_success_rate format
        """
        # Extract device counts from VTC entry
        if not vtc_entry:
            self.logger.warning(f"No VTC entry provided for marker {marker}", extra={})
            return None

        base_total_device_count = vtc_entry.get('base_total_device_count', 0)
        compare_total_device_count = vtc_entry.get('compare_total_device_count', 0)

        if base_total_device_count == 0 or compare_total_device_count == 0:
            self.logger.warning(f"Zero device counts for marker {marker}: base={base_total_device_count}, compare={compare_total_device_count}")
            return None

        # Filter data to this specific marker (code)
        marker_data = all_data[all_data['code'] == marker].copy()
        if marker_data.empty:
            self.logger.debug(f"No data found for marker {marker}", extra={})
            return None

        # Separate base and compare data using _data_source tags
        base_data = marker_data[marker_data['_data_source'] == 'base'].copy()
        compare_data = marker_data[marker_data['_data_source'] == 'compare'].copy()

        # FOR TUNE_METRICS_SUCCESS_RATE: Use metrics_average directly (already percentages)
        # This is the same as post_tune_success_rate
        base_percentage = self._extract_metrics_average(base_data, base_version)
        compare_percentage = self._extract_metrics_average(compare_data, compare_version)

        # Calculate device counts for compatibility (but don't use for percentage calculation)
        base_affected_count = self._calculate_affected_counts_flat(base_data, base_version)
        compare_affected_count = self._calculate_affected_counts_flat(compare_data, compare_version)

        # Calculate difference using same formula as post_tune_success_rate
        if base_percentage > 0:
            difference = ((compare_percentage - base_percentage) / base_percentage) * 100
        else:
            difference = -9999.0 if compare_percentage > 0 else 0.0

        # Calculate historical statistics from base data only
        historical_stats = self._calculate_historical_statistics_flat(base_data, base_version)

        # Return same format as post_tune_success_rate
        return {
            'marker': marker,
            'base_affected_count': int(base_affected_count),
            'compare_affected_count': int(compare_affected_count),
            'base_metrics': base_percentage,
            'compare_metrics': compare_percentage,
            'base_device_count': int(base_affected_count),  # Add for decision engine
            'compare_device_count': int(compare_affected_count),  # Add for decision engine
            'difference': round(difference, 4),
            'moving_average': historical_stats.get('moving_average', 0.0),
            'standard_deviation': historical_stats.get('standard_deviation', 0.0),  # Note: not std_dev
            'base_moving_average': historical_stats.get('moving_average', 0.0),
            'base_standard_deviation': historical_stats.get('standard_deviation', 0.0),
            'base_total_device_count': base_total_device_count,
            'compare_total_devices': compare_total_device_count,
            'calculation_mode': 'flat_schema',
            'comparison_type': 'Date Wise Comparison'
        }

    def _extract_metrics_average(self, data: pd.DataFrame, version: str) -> float:
        """
        Extract metrics_average from tune_metrics_success_rate data.

        For tune_metrics_success_rate, metrics_average contains the actual success rate percentage.
        This is the same as post_tune_success_rate.

        Args:
            data: DataFrame with flat schema (all_fields, code, metrics_average columns)
            version: Version identifier to match against all_fields column

        Returns:
            Average metrics_average value for the version
        """
        if data.empty:
            return 0.0

        # Filter to exact version match
        version_data = data[data['all_fields'] == version]

        if version_data.empty:
            return 0.0

        # Use metrics_average directly (already a percentage)
        if 'metrics_average' in version_data.columns:
            avg_value = version_data['metrics_average'].mean()
            return float(avg_value) if not pd.isna(avg_value) else 0.0
        else:
            self.logger.warning(f"No metrics_average column found for {version}", extra={})
            return 0.0

    def _calculate_affected_counts_flat(self, data: pd.DataFrame, version: str) -> int:
        """
        Calculate affected counts from flat schema data.

        Follows the same pattern as post_tune_success_rate._calculate_affected_counts.

        Args:
            data: DataFrame with flat schema (all_fields, code, count columns)
            version: Version identifier to match against all_fields column

        Returns:
            Sum of counts for the version
        """
        if data.empty:
            return 0

        # Filter to exact version match (same as post_tune_success_rate)
        version_data = data[data['all_fields'] == version]

        if version_data.empty:
            return 0

        # Sum all counts for this version
        return int(version_data['count'].sum())

    def _calculate_historical_statistics_flat(self, data: pd.DataFrame, version: str) -> Dict[str, float]:
        """
        Calculate historical statistics from flat schema data.

        Follows the same pattern as post_tune_success_rate._calculate_historical_statistics_flat.

        Args:
            data: DataFrame with flat schema containing historical data
            version: Version identifier

        Returns:
            Dict with moving_average and standard_deviation (percentages)
        """
        if data.empty or 'metrics_date' not in data.columns:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}

        # Filter to specific version
        version_data = data[data['all_fields'] == version]
        if version_data.empty:
            return {'moving_average': 0.0, 'standard_deviation': 0.0}

        # Group by date and calculate daily percentages
        if 'total_count' in version_data.columns:
            # Group by date: sum count and total_count for each day
            daily = version_data.groupby('metrics_date').agg({
                'count': 'sum',
                'total_count': 'sum'
            })
            # Calculate daily percentage for each day
            daily['daily_percentage'] = (daily['count'] / daily['total_count']) * 100
            # Remove days with zero total_count
            daily = daily[daily['total_count'] > 0]
            daily_percentages = daily['daily_percentage'].values
        elif 'total_devices' in version_data.columns:
            # Alternative column name for total devices
            daily = version_data.groupby('metrics_date').agg({
                'count': 'sum',
                'total_devices': 'sum'
            })
            daily['daily_percentage'] = (daily['count'] / daily['total_devices']) * 100
            daily = daily[daily['total_devices'] > 0]
            daily_percentages = daily['daily_percentage'].values
        else:
            # No total count available - cannot calculate percentages
            self.logger.warning("No total_count or total_devices column found - cannot calculate percentages", extra={})
            return {'moving_average': 0.0, 'standard_deviation': 0.0}

        # Calculate statistics
        if len(daily_percentages) > 0:
            moving_average = float(np.mean(daily_percentages))
            standard_deviation = float(np.std(daily_percentages, ddof=0))  # Population std dev
            return {
                'moving_average': moving_average,
                'standard_deviation': standard_deviation
            }

        return {'moving_average': 0.0, 'standard_deviation': 0.0}

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        pipeline_parameters: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Resolve penetration filters for base and compare datasets."""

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

        self.logger.info(
            "Tune Metrics Success Rate: Penetration filter sets resolved",
            extra={
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": context.get("effective_base_penetration"),
                "effective_compare": context.get("effective_compare_penetration"),
                "comparison_type": vtc_entry.get("comparison_type"),
            },
        )

        return {
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base": context.get("effective_base_penetration"),
            "effective_compare": context.get("effective_compare_penetration"),
        }