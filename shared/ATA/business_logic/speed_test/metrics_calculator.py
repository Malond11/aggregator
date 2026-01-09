"""
Speed Test Metrics Calculator

Calculates speed test performance metrics including penetration percentages,
moving averages, and standard deviations for deployment decision support.

This implementation achieves full parity with web_config metrics calculator
while handling speed test specific data structures and performance ranges.
"""

import os
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Union

import numpy as np
import pandas as pd

from src.utils.logger import logger as powertools_logger, log_operation
from shared.ATA.ata_result_schema import SchemaTransformer
from shared.ATA.business_logic.base import BaseMetricsCalculator
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_results,
)
from shared.ATA.orchestration.penetration_utils import (
    is_combined_penetration,
    normalize_penetration,
    normalize_penetration_components,
    normalize_penetration_values,
    split_penetration,
)


class SpeedTestMetricsCalculator(BaseMetricsCalculator):
    """
    Calculates speed test performance metrics with statistical analysis.

    This calculator processes speed test performance data from device telemetry
    to calculate penetration percentages, moving averages, and standard deviations
    for deployment decision support. Achieves full parity with web_config implementation.

    Key Features:
    - Separated base/compare data processing
    - Version-specific date handling with VersionDateResolver
    - Combined penetration support
    - Hierarchical data structure support (levelone/leveltwo)
    - Statistical metrics calculation
    """

    def __init__(self, data_fetcher, connection_manager, logger):
        """
        Initialize the Speed Test metrics calculator.

        Args:
            data_fetcher: Database interface for fetching telemetry data
            connection_manager: Database connection manager
            logger: Structured logger instance
        """
        super().__init__()  # BaseMetricsCalculator expects no arguments
        self.data_fetcher = data_fetcher
        self.connection_manager = connection_manager
        self.schema_transformer = SchemaTransformer()
        self.window_days = 15  # Default time window for statistical analysis
        # Override the logger from base class if a specific one is provided
        self.logger = logger or powertools_logger

        # Speed test specific configuration
        self.performance_ranges = ["less than 20%", "between 20%-90%", "90%+"]

        self.protocols = [
            "ipv4_download",
            "ipv6_download",
            "ipv4_upload",
            "ipv6_upload",
        ]

        self.cmts_types = ["E6K", "VCMTS", "CBR", "XER10"]

    def _normalize_to_date(self, value):
        """Normalize arbitrary date/time input to a midnight pandas Timestamp."""
        if value is None:
            return None

        try:
            ts = pd.to_datetime(value)
        except Exception:
            return None

        if pd.isna(ts):
            return None

        return ts.normalize()

    def _filter_dataframe_for_release(
        self, df, reference_date, release_type, is_base, window_days
    ):
        """Filter DataFrame rows according to release window rules."""
        if (
            df is None
            or df.empty
            or reference_date is None
            or "metrics_date" not in df.columns
        ):
            return df

        normalized_ref = self._normalize_to_date(reference_date)
        if normalized_ref is None:
            return df

        try:
            normalized_series = pd.to_datetime(df["metrics_date"]).dt.normalize()
        except Exception:
            normalized_series = pd.to_datetime(
                df["metrics_date"], errors="coerce"
            ).dt.normalize()

        if is_base and release_type == "pre" and window_days and window_days > 1:
            start_date = normalized_ref - pd.Timedelta(days=window_days - 1)
            mask = normalized_series.between(
                start_date, normalized_ref, inclusive="both"
            )
        else:
            mask = normalized_series == normalized_ref

        filtered = df[mask]
        if filtered.empty:
            self.logger.warning(
                "[SPEED_TEST_COUNTS] No DataFrame rows matched release window",
                extra={
                    "release_type": release_type,
                    "is_base": is_base,
                    "window_days": window_days,
                    "reference_date": str(reference_date),
                },
            )

        return filtered

    def _select_rows_for_release(
        self, rows, reference_date, release_type, is_base, window_days, vtc_entry=None
    ):
        """Filter flattened hierarchical rows by release rules.

        Args:
            rows: List of data rows to filter
            reference_date: Target date for filtering
            release_type: Release type (pre/post)
            is_base: Whether this is base version data
            window_days: Number of days in the window
            vtc_entry: VTC entry dict for error reporting (optional)

        Returns:
            Filtered list of rows (may be empty when no data matches reference date)
        """
        if not rows or reference_date is None:
            return rows

        normalized_ref = self._normalize_to_date(reference_date)
        if normalized_ref is None:
            return rows

        processed = []
        for row in rows:
            metrics_date = row.get("metrics_date") or row.get("_metrics_date_raw")
            normalized_date = self._normalize_to_date(metrics_date)
            processed.append((row, normalized_date))

        if is_base and release_type == "pre" and window_days and window_days > 1:
            start_date = normalized_ref - pd.Timedelta(days=window_days - 1)
            filtered = [
                row
                for row, norm in processed
                if norm is not None and start_date <= norm <= normalized_ref
            ]
        else:
            filtered = [row for row, norm in processed if norm == normalized_ref]

        if filtered:
            return filtered

        # No rows matched; log diagnostic information for observability while returning zero counts
        available_dates = sorted(
            set(str(norm) for _, norm in processed if norm is not None)
        )
        unique_dates_count = len(available_dates)

        # Prefer VTC context for version/penetration details
        vtc_id = str(vtc_entry.get("_id", "unknown")) if vtc_entry else "unknown"
        version = (
            (
                vtc_entry.get("base_version")
                if is_base
                else vtc_entry.get("compare_version")
            )
            if vtc_entry
            else "unknown"
        )
        penetration = (
            (
                vtc_entry.get("base_penetration")
                if is_base
                else vtc_entry.get("current_penetration")
            )
            if vtc_entry
            else "unknown"
        )

        # Fallback to sampled row details if available
        if penetration in (None, ""):
            sample_row = processed[0][0] if processed else {}
            penetration = sample_row.get(
                "penetration_normalized", sample_row.get("xconf_group", "unknown")
            )
        if version in (None, ""):
            sample_row = processed[0][0] if processed else {}
            version = sample_row.get("version", "unknown")

        self.logger.warning(
            "[SPEED_TEST_COUNTS] No data matched reference date; emitting zero counts",
            extra={
                "vtc_id": vtc_id,
                "release_type": release_type,
                "is_base": is_base,
                "window_days": window_days,
                "reference_date": str(reference_date),
                "total_rows": len(processed),
                "unique_dates_available": unique_dates_count,
                "available_dates": available_dates,
                "penetration": penetration,
                "version": version,
            },
        )

        return []

    def _aggregate_hierarchical_metrics(
        self, rows, fallback_rows, release_type, is_base
    ):
        """Aggregate counts and percentages for hierarchical rows with release logic."""
        source_rows = rows or []
        if not source_rows:
            return 0, 0, 0.0

        if is_base and release_type == "pre" and len(source_rows) > 1:
            device_values = []
            total_values = []
            percentage_values = []

            for row in source_rows:
                device = row.get("device_count", 0) or 0
                total = row.get("total_count", 0) or 0

                device_values.append(int(device))
                total_values.append(int(total))

                metrics = row.get("full_metrics", {})
                percentage = metrics.get("metrics_average")
                if percentage is None:
                    percentage = metrics.get("metrics_percentage")
                if percentage is None and total:
                    try:
                        percentage = (device / total) * 100 if total else 0
                    except Exception:
                        percentage = 0
                if percentage is not None:
                    percentage_values.append(float(percentage))

            avg_device = int(round(np.mean(device_values))) if device_values else 0
            max_total = int(max(total_values)) if total_values else 0
            avg_percentage = (
                float(np.mean(percentage_values)) if percentage_values else 0.0
            )

            return avg_device, max_total, avg_percentage

        # Check if data is aggregated (has multiple component groups)
        is_aggregated = any(
            "_is_aggregated" in row.get("full_metrics", {}) for row in source_rows
        )

        if is_aggregated or len(source_rows) > 1:
            # For aggregated penetrations or multiple rows, SUM device counts
            device_values = [row.get("device_count", 0) or 0 for row in source_rows]
            total_values = [row.get("total_count", 0) or 0 for row in source_rows]

            device = sum(device_values)  # Sum all components
            total = (
                max(total_values) if total_values else 0
            )  # Total population (use max, not sum)

            # Average the percentages
            percentage_values = []
            for row in source_rows:
                metrics = row.get("full_metrics", {})
                pct = metrics.get("metrics_average") or metrics.get(
                    "metrics_percentage"
                )
                if pct is not None:
                    percentage_values.append(float(pct))

            percentage = float(np.mean(percentage_values)) if percentage_values else 0.0
        else:
            # Single row, use it directly
            preferred_row = source_rows[0]
            device = preferred_row.get("device_count", 0) or 0
            total = preferred_row.get("total_count", 0) or 0

            metrics = preferred_row.get("full_metrics", {})
            percentage = metrics.get("metrics_average") or metrics.get(
                "metrics_percentage"
            )
            if percentage is None and total:
                try:
                    percentage = (device / total) * 100 if total else 0
                except Exception:
                    percentage = 0
            else:
                percentage = percentage or 0.0

        return int(device), int(total), float(percentage)

    def _add_data_source_identifiers(self, data_list, source_type):
        """
        Add source identifiers to data for tracking throughout processing.
        This prevents data contamination by clearly marking origin.

        Args:
            data_list: List of data documents
            source_type: 'base' or 'compare'

        Returns:
            List of data with source identifiers added
        """
        if not data_list:
            return []

        # Generate a unique identifier for this batch
        batch_id = str(uuid.uuid4())[:8]

        for item in data_list:
            if isinstance(item, dict):
                item["_data_source"] = source_type
                item["_batch_id"] = batch_id
                item["_original_source"] = f"{source_type}_{batch_id}"

        self.logger.debug(
            f"[SPEED_TEST_COUNTS] Added source identifiers: {source_type} with batch {batch_id}"
        , extra={})
        return data_list

    def _validate_single_source(self, data_df):
        """
        Validate that all data in DataFrame comes from single source.
        This detects contamination where base and compare data mix.

        Args:
            data_df: DataFrame to validate

        Returns:
            bool: True if single source, False if contaminated
        """
        if data_df.empty:
            return True

        if "_data_source" not in data_df.columns:
            self.logger.warning(
                "[SPEED_TEST_COUNTS] Missing _data_source column - cannot validate"
            , extra={})
            return False

        unique_sources = data_df["_data_source"].unique()
        if len(unique_sources) > 1:
            self.logger.error(
                f"[SPEED_TEST_COUNTS] Data contamination detected! Sources: {unique_sources}"
            , extra={})
            return False

        self.logger.debug(
            f"[SPEED_TEST_COUNTS] Validation passed - single source: {unique_sources[0]}"
        , extra={})
        return True

    def _process_speed_test_data_separated(self, base_data, compare_data):
        """
        Process base and compare data separately to prevent contamination.
        Each dataset maintains its own processing pipeline.

        Args:
            base_data: Base version data
            compare_data: Compare version data

        Returns:
            Tuple of (processed_base_df, processed_compare_df)
        """
        self.logger.info(
            "[SPEED_TEST_COUNTS] Processing speed test data with separation"
        , extra={})

        # Add source identifiers
        base_data = self._add_data_source_identifiers(base_data, "base")
        compare_data = self._add_data_source_identifiers(compare_data, "compare")

        # Convert to DataFrames separately
        base_df = pd.DataFrame(base_data) if base_data else pd.DataFrame()
        compare_df = pd.DataFrame(compare_data) if compare_data else pd.DataFrame()

        # Validate no contamination
        if not base_df.empty and not self._validate_single_source(base_df):
            self.logger.error("[SPEED_TEST_COUNTS] Base data contamination detected", extra={})

        if not compare_df.empty and not self._validate_single_source(compare_df):
            self.logger.error("[SPEED_TEST_COUNTS] Compare data contamination detected", extra={})

        # Log data flow
        self.logger.info(f"[SPEED_TEST_COUNTS] Base data: {len(base_df)} rows")
        self.logger.info(f"[SPEED_TEST_COUNTS] Compare data: {len(compare_df)} rows")

        return base_df, compare_df

    def calculate_metrics(
        self,
        raw_data=None,
        base_version=None,
        compare_version=None,
        base_version_date=None,
        compare_version_date=None,
        compare_date=None,
        partner=None,
        vtc_entry=None,
        pipeline_parameters=None,
        **kwargs,
    ):
        """
        Calculate speed test metrics for the given parameters.

        This method follows the exact pattern from web_config to ensure parity,
        processing separated base and compare data with proper date handling.

        Args:
            raw_data: Raw speed test data from daily_metrics (usually None for separated processing)
            base_version: Base version for comparison
            compare_version: Compare version
            base_version_date: Base version specific date for analysis
            compare_version_date: Compare version specific date for analysis
            compare_date: Analysis date (fallback for version dates)
            partner: Partner name
            vtc_entry: VTC entry data
            pipeline_parameters: Pipeline configuration parameters
            **kwargs: Additional parameters including base_raw_data and compare_raw_data

        Returns:
            Dict containing metrics status, data, and message
        """
        try:
            self.logger.info("Starting speed test metrics calculation", extra={})

            # Resolve version-specific dates with fallback to compare_date (web_config pattern)
            if base_version_date:
                if isinstance(base_version_date, str):
                    base_version_date = pd.to_datetime(base_version_date)
            else:
                base_version_date = (
                    compare_date
                    if isinstance(compare_date, datetime)
                    else pd.to_datetime(compare_date)
                    if compare_date
                    else None
                )

            if compare_version_date:
                if isinstance(compare_version_date, str):
                    compare_version_date = pd.to_datetime(compare_version_date)
            else:
                compare_version_date = (
                    compare_date
                    if isinstance(compare_date, datetime)
                    else pd.to_datetime(compare_date)
                    if compare_date
                    else None
                )

            # Validate required parameters (web_config pattern)
            if not all(
                [
                    compare_date or (base_version_date and compare_version_date),
                    partner,
                    vtc_entry,
                ]
            ):
                return {
                    "status": "error",
                    "data": [],
                    "message": f"Missing required parameters: compare_date={compare_date}, partner={partner}, vtc_entry={bool(vtc_entry)}",
                }

            # Extract separated data from kwargs (passed by coordinator) - web_config pattern
            base_raw_data_from_coordinator = kwargs.get("base_raw_data")
            compare_raw_data_from_coordinator = kwargs.get("compare_raw_data")

            # Extract time windows from pipeline parameters if provided (matching web_config)
            release_type = (
                vtc_entry.get("release_type", "post") if vtc_entry else "post"
            )

            # New format: separate windows for different purposes
            if "affected_device_count_window" in pipeline_parameters:
                self.affected_window_days = pipeline_parameters.get(
                    "affected_device_count_window", 60 if release_type == "pre" else 1
                )
                self.statistical_window_days = pipeline_parameters.get(
                    "statistical_analysis_window", 15
                )
                self.window_days = (
                    self.statistical_window_days
                )  # For backward compatibility
                self.logger.info(
                    f"Using new split time windows: affected={self.affected_window_days} days, statistical={self.statistical_window_days} days (release_type='{release_type}')"
                )
            # Fall back to legacy single time_window
            elif "time_window" in pipeline_parameters:
                time_window_days = pipeline_parameters.get("time_window", 15)
                # Convert based on release type
                if release_type == "pre":
                    self.affected_window_days = time_window_days
                    self.statistical_window_days = 15
                else:
                    self.affected_window_days = 1
                    self.statistical_window_days = time_window_days
                self.window_days = (
                    self.statistical_window_days
                )  # For backward compatibility
                self.logger.warning(
                    f"Using legacy time_window format: {time_window_days} days → affected={self.affected_window_days}, statistical={self.statistical_window_days}"
                )
            else:
                # No time window config at all - use defaults
                self.affected_window_days = 60 if release_type == "pre" else 1
                self.statistical_window_days = 15
                self.window_days = (
                    self.statistical_window_days
                )  # For backward compatibility
                self.logger.debug(
                    f"No time window configuration, using defaults: affected={self.affected_window_days}, statistical={self.statistical_window_days}"
                )

            # Get versions from parameters (preferred) or fallback to VTC entry
            if not base_version:
                base_version = vtc_entry.get("base_version") or vtc_entry.get(
                    "lkg_version"
                )
            if not compare_version:
                compare_version = vtc_entry.get("compare_version") or vtc_entry.get(
                    "version_to_compare"
                )

            if not all([base_version, compare_version]):
                return {
                    "status": "error",
                    "data": [],
                    "message": "Missing version information in VTC entry",
                }

            self.logger.info(
                f"[SPEED_TEST_SEPARATED] Processing with separated data - "
                f"base: {len(base_raw_data_from_coordinator) if base_raw_data_from_coordinator else 0}, "
                f"compare: {len(compare_raw_data_from_coordinator) if compare_raw_data_from_coordinator else 0}"
            )

            # Check for pre-fetched separated data from coordinator (matching web_config)
            if raw_data is None and (
                base_raw_data_from_coordinator is not None
                or compare_raw_data_from_coordinator is not None
            ):
                # Use provided separated data directly from coordinator
                self.logger.info(
                    "[SPEED_TEST_FIX] Using pre-fetched separated base and compare data from coordinator"
                , extra={})
                base_raw_data = (
                    base_raw_data_from_coordinator
                    if base_raw_data_from_coordinator
                    else []
                )
                compare_raw_data = (
                    compare_raw_data_from_coordinator
                    if compare_raw_data_from_coordinator
                    else []
                )

                self.logger.info(
                    f"[SPEED_TEST_FIX] Received {len(base_raw_data)} base records and {len(compare_raw_data)} compare records from coordinator"
                )

                # Check if both are empty
                if not base_raw_data and not compare_raw_data:
                    return {
                        "status": "no_data",
                        "data": [],
                        "message": "No speed test data provided from coordinator",
                    }

                # Process the separated data
                metrics_data = self._process_separated_data(
                    base_raw_data,
                    compare_raw_data,
                    base_version,
                    compare_version,
                    base_version_date,
                    compare_version_date,
                    partner,
                    vtc_entry,
                    pipeline_parameters,
                )
            elif raw_data is None:
                # Original fetch logic when no data provided (matching web_config)
                # Extract penetrations for fetching
                base_penetration = vtc_entry.get("base_penetration", "")
                current_penetration = vtc_entry.get("current_penetration", "")

                # Normalize penetrations for querying
                normalized_base_pen = self._normalize_penetration_for_query(
                    base_penetration
                )
                normalized_current_pen = self._normalize_penetration_for_query(
                    current_penetration
                )

                self.logger.info(
                    f"VTC Penetrations - Base: {base_penetration} → {normalized_base_pen}, Current: {current_penetration} → {normalized_current_pen}"
                )

                # Fetch base version data with its penetration using base_version_date
                base_raw_data = self._fetch_speed_test_data(
                    base_version_date, partner, base_version, normalized_base_pen
                )

                # Fetch compare version data with its penetration using compare_version_date
                compare_raw_data = self._fetch_speed_test_data(
                    compare_version_date,
                    partner,
                    compare_version,
                    normalized_current_pen,
                )

                self.logger.info(
                    f"Fetched {len(base_raw_data)} base records and {len(compare_raw_data)} compare records"
                )

                # Check if both are empty
                if not base_raw_data and not compare_raw_data:
                    return {
                        "status": "no_data",
                        "data": [],
                        "message": "No speed test data found for the specified date, partner, and penetrations",
                    }

                # Process base and compare data SEPARATELY
                metrics_data = self._process_separated_data(
                    base_raw_data,
                    compare_raw_data,
                    base_version,
                    compare_version,
                    base_version_date,
                    compare_version_date,
                    partner,
                    vtc_entry,
                    pipeline_parameters,
                )
            else:
                # Legacy path when raw_data is provided
                self.logger.warning(
                    "[SPEED_TEST] Using legacy combined data processing path - not recommended"
                , extra={})
                metrics_data = self._process_combined_data(
                    raw_data,
                    base_version,
                    compare_version,
                    base_version_date,
                    compare_version_date,
                    partner,
                    vtc_entry,
                    pipeline_parameters,
                )

            # Return the calculated metrics data
            return metrics_data

        except Exception as e:
            self.logger.error(
                f"Error in speed test metrics calculation: {str(e)}", exc_info=True
            )
            return {
                "status": "error",
                "data": [],
                "message": f"Metrics calculation failed: {str(e)}",
            }

    def _process_separated_data(
        self,
        base_raw_data,
        compare_raw_data,
        base_version,
        compare_version,
        base_version_date,
        compare_version_date,
        partner,
        vtc_entry,
        pipeline_parameters,
    ):
        """
        Process separated base and compare data to calculate metrics.

        This method follows web_config pattern for separated data processing,
        ensuring complete isolation between base and compare versions.
        """
        try:
            # Use the window values already set in calculate_metrics (avoiding duplication)
            affected_window = getattr(
                self,
                "affected_window_days",
                60 if vtc_entry.get("release_type") == "pre" else 1,
            )
            statistical_window = getattr(self, "statistical_window_days", 15)
            release_type = (
                vtc_entry.get("release_type", "post") if vtc_entry else "post"
            )

            self.logger.info(
                f"[SPEED_TEST] Using windows - affected: {affected_window}, statistical: {statistical_window}"
            )

            # Extract penetrations from VTC entry and normalize them (matching web_config)
            base_penetration = vtc_entry.get("base_penetration", "")
            current_penetration = vtc_entry.get("current_penetration", "")

            # Normalize penetrations for querying
            normalized_base_pen = self._normalize_penetration_for_query(
                base_penetration
            )
            normalized_current_pen = self._normalize_penetration_for_query(
                current_penetration
            )

            self.logger.info(
                f"VTC Penetrations - Base: {base_penetration} → {normalized_base_pen}, Current: {current_penetration} → {normalized_current_pen}"
            )

            # Use separated processing to prevent contamination (crashes approach)
            base_df, compare_df = self._process_speed_test_data_separated(
                base_raw_data, compare_raw_data
            )

            # Check for hierarchical data
            base_has_hierarchy = self._has_hierarchical_structure(base_df)
            compare_has_hierarchy = self._has_hierarchical_structure(compare_df)
            has_hierarchy = base_has_hierarchy or compare_has_hierarchy

            self.logger.info(
                f"[SPEED_TEST_HIERARCHY_CHECK] Base has hierarchy: {base_has_hierarchy}, "
                f"Compare has hierarchy: {compare_has_hierarchy}, Combined: {has_hierarchy}"
            )

            if has_hierarchy:
                self.logger.info(
                    "[SPEED_TEST] Detected hierarchical data structure - processing hierarchically"
                , extra={})
                # Process hierarchical data directly instead of returning raw
                metrics_list = self._process_hierarchical_metrics(
                    base_df,
                    compare_df,
                    base_version,
                    compare_version,
                    base_version_date,
                    compare_version_date,
                    vtc_entry,
                    affected_window,
                    statistical_window,
                    release_type,
                )
            else:
                # Process flat data
                metrics_list = []

                # Get unique parameters from both datasets
                all_parameters = self._extract_unique_parameters(base_df, compare_df)

                for parameter in all_parameters:
                    # Calculate metrics for this parameter
                    metric_result = self._calculate_parameter_metrics(
                        parameter,
                        base_df,
                        compare_df,
                        base_version,
                        compare_version,
                        base_version_date,
                        compare_version_date,
                        vtc_entry,
                        affected_window,
                        statistical_window,
                        release_type,
                    )

                    if metric_result:
                        metrics_list.append(metric_result)

            # Handle combined penetrations if needed
            if vtc_entry.get("current_penetration") and is_combined_penetration(
                vtc_entry["current_penetration"]
            ):
                metrics_list = self._aggregate_combined_penetrations(
                    metrics_list, vtc_entry
                )

            # Debug log before returning
            self.logger.info(
                f"[SPEED_TEST_METRICS_DEBUG] Returning {len(metrics_list)} metrics"
            )
            if metrics_list:
                self.logger.info(
                    f"[SPEED_TEST_METRICS_DEBUG] First metric keys: {list(metrics_list[0].keys()) if metrics_list else 'empty'}"
                )

            return {
                "status": "success",
                "data": metrics_list,
                "message": f"Calculated metrics for {len(metrics_list)} parameters",
            }

        except Exception as e:
            self.logger.error(
                f"Error processing separated data: {str(e)}", exc_info=True
            )
            return {
                "status": "error",
                "data": [],
                "message": f"Failed to process separated data: {str(e)}",
            }

    def _process_combined_data(
        self,
        raw_data,
        base_version,
        compare_version,
        base_version_date,
        compare_version_date,
        partner,
        vtc_entry,
        pipeline_parameters,
    ):
        """
        Process combined data (fallback method, not recommended).

        This method exists for compatibility but separated processing is preferred.
        """
        self.logger.warning(
            "[SPEED_TEST] Combined data processing - splitting into base/compare"
        , extra={})

        # Convert to DataFrame if needed
        if isinstance(raw_data, list):
            df = pd.DataFrame(raw_data)
        else:
            df = raw_data

        # Split into base and compare
        base_df = (
            df[df["version"] == base_version]
            if "version" in df.columns
            else pd.DataFrame()
        )
        compare_df = (
            df[df["version"] == compare_version]
            if "version" in df.columns
            else pd.DataFrame()
        )

        # Process as separated data
        return self._process_separated_data(
            base_df,
            compare_df,
            base_version,
            compare_version,
            base_version_date,
            compare_version_date,
            partner,
            vtc_entry,
            pipeline_parameters,
        )

    def _has_hierarchical_structure(self, data):
        """
        Check if data has hierarchical structure.

        Speed test data is hierarchical if it contains:
        - parameters with Download/Upload keys
        - levelone/leveltwo/levelthree nested structure
        """
        if data is None or (hasattr(data, "empty") and data.empty):
            return False

        if isinstance(data, pd.DataFrame):
            # Check if any row has hierarchical parameters
            if "parameters" in data.columns:
                for _, row in data.iterrows():
                    params = row.get("parameters", {})
                    # Check for Download/Upload structure with levelone
                    if isinstance(params, dict):
                        for proto in ["Download", "Upload"]:
                            if proto in params and isinstance(params[proto], dict):
                                if "levelone" in params[proto]:
                                    return True
            return False

        elif isinstance(data, list) and data:
            # Check first item for hierarchical indicators
            first_item = data[0]
            if "parameters" in first_item:
                params = first_item["parameters"]
                if isinstance(params, dict):
                    # Check for Download/Upload with levelone structure
                    for proto in ["Download", "Upload"]:
                        if proto in params and isinstance(params[proto], dict):
                            if "levelone" in params[proto]:
                                return True
        return False

    def _extract_unique_parameters(self, base_df, compare_df):
        """
        Extract unique parameters from both datasets.

        For speed test, parameters are combinations of:
        - Protocol (ipv4_download, ipv6_download, etc.)
        - CMTS type (E6K, VCMTS, CBR)
        - Performance range
        """
        parameters = set()

        # Extract from base data
        if not base_df.empty and "parameter" in base_df.columns:
            parameters.update(base_df["parameter"].unique())
        elif not base_df.empty and "marker" in base_df.columns:
            # Build parameters from marker combinations
            for marker in base_df["marker"].unique():
                parameters.add(marker)

        # Extract from compare data
        if not compare_df.empty and "parameter" in compare_df.columns:
            parameters.update(compare_df["parameter"].unique())
        elif not compare_df.empty and "marker" in compare_df.columns:
            for marker in compare_df["marker"].unique():
                parameters.add(marker)

        return sorted(list(parameters))

    def _calculate_parameter_metrics(
        self,
        parameter,
        base_df,
        compare_df,
        base_version,
        compare_version,
        base_version_date,
        compare_version_date,
        vtc_entry,
        affected_window,
        statistical_window,
        release_type,
    ):
        """
        Calculate metrics for a single parameter.

        This includes:
        - Affected counts for base and compare
        - Percentages
        - Statistical metrics (moving average, std deviation)
        - Percentage difference
        """
        try:
            # Filter data for this parameter
            if not base_df.empty:
                base_param_data = (
                    base_df[base_df["parameter"] == parameter]
                    if "parameter" in base_df.columns
                    else base_df[base_df["marker"] == parameter]
                    if "marker" in base_df.columns
                    else pd.DataFrame()
                )
            else:
                base_param_data = pd.DataFrame()

            if not compare_df.empty:
                compare_param_data = (
                    compare_df[compare_df["parameter"] == parameter]
                    if "parameter" in compare_df.columns
                    else compare_df[compare_df["marker"] == parameter]
                    if "marker" in compare_df.columns
                    else pd.DataFrame()
                )
            else:
                compare_param_data = pd.DataFrame()
            base_window = affected_window if release_type == "pre" else 1

            base_filtered = self._filter_dataframe_for_release(
                base_param_data, base_version_date, release_type, True, base_window
            )
            compare_filtered = self._filter_dataframe_for_release(
                compare_param_data, compare_version_date, release_type, False, 1
            )

            base_selected = (
                base_filtered if base_filtered is not None else pd.DataFrame()
            )
            compare_selected = (
                compare_filtered if compare_filtered is not None else pd.DataFrame()
            )

            base_average = release_type == "pre" and base_window > 1

            base_affected = self._calculate_affected_count(
                base_selected, base_version_date, base_window, average=base_average
            )
            compare_affected = self._calculate_affected_count(
                compare_selected, compare_version_date, 1, average=False
            )

            base_total_fallback = vtc_entry.get("base_total_device_count", 0)
            compare_total_fallback = vtc_entry.get("compare_total_device_count", 0)

            def resolve_total(df, fallback, average):
                if df is not None and not df.empty and "total_reported" in df.columns:
                    totals = pd.to_numeric(
                        df["total_reported"], errors="coerce"
                    ).dropna()
                    if not totals.empty:
                        if average and len(totals) > 1:
                            return int(totals.max())
                        return int(totals.iloc[0])
                return int(fallback or 0)

            def resolve_percentage(df, affected, total_devices, average):
                if df is not None and not df.empty and "metrics_average" in df.columns:
                    values = pd.to_numeric(
                        df["metrics_average"], errors="coerce"
                    ).dropna()
                    if not values.empty:
                        if average and len(values) > 1:
                            return float(values.mean())
                        return float(values.iloc[0])

                if df is not None and not df.empty and "total_reported" in df.columns:
                    totals = pd.to_numeric(
                        df["total_reported"], errors="coerce"
                    ).dropna()
                    if not totals.empty:
                        total_value = (
                            totals.mean()
                            if average and len(totals) > 1
                            else totals.iloc[0]
                        )
                        total_value = float(total_value)
                        if total_value > 0:
                            return float((affected / total_value) * 100)

                if total_devices and total_devices > 0:
                    return float((affected / total_devices) * 100)

                return 0.0

            base_total = resolve_total(base_selected, base_total_fallback, base_average)
            compare_total = resolve_total(
                compare_selected, compare_total_fallback, False
            )

            base_percentage = resolve_percentage(
                base_selected, base_affected, base_total, base_average
            )
            compare_percentage = resolve_percentage(
                compare_selected, compare_affected, compare_total, False
            )

            statistical_base_total = (
                base_total if base_total else int(base_total_fallback or 0)
            )
            statistical_metrics = self._calculate_statistical_metrics(
                base_param_data,
                base_version_date,
                statistical_window,
                statistical_base_total,
            )

            if base_percentage != 0:
                percentage_diff = (
                    (compare_percentage - base_percentage) / base_percentage
                ) * 100
            else:
                percentage_diff = 0.0

            return {
                "marker": parameter,
                "base_affected_count": int(base_affected),
                "compare_affected_count": int(compare_affected),
                "base_total_device_count": int(base_total),
                "compare_total_device_count": int(compare_total),
                "base_metrics": round(base_percentage, 4),
                "compare_metrics": round(compare_percentage, 4),
                "percentage_diff": round(percentage_diff, 4),
                "moving_average": round(
                    statistical_metrics.get("moving_average", 0), 4
                ),
                "std_dev": round(statistical_metrics.get("std_dev", 0), 4),
                "base_version": base_version,
                "compare_version": compare_version,
            }

        except Exception as e:
            self.logger.error(
                f"Error calculating metrics for parameter {parameter}: {str(e)}"
            )
            return None

    def _calculate_affected_count(
        self, data, reference_date, window_days, average=False
    ):
        """Calculate affected device counts respecting window averaging when required."""
        if data is None or getattr(data, "empty", True) or reference_date is None:
            return 0

        normalized_ref = self._normalize_to_date(reference_date)
        if normalized_ref is None:
            return 0

        window_days = max(window_days or 1, 1)
        start_date = normalized_ref - pd.Timedelta(days=window_days - 1)

        if "metrics_date" in data.columns:
            try:
                normalized_series = pd.to_datetime(data["metrics_date"]).dt.normalize()
            except Exception:
                normalized_series = pd.to_datetime(
                    data["metrics_date"], errors="coerce"
                ).dt.normalize()
            mask = normalized_series.between(
                start_date, normalized_ref, inclusive="both"
            )
            filtered = data[mask]
        else:
            filtered = data

        if filtered.empty:
            return 0

        for column in ["device_reported", "device_count", "count"]:
            if column in filtered.columns:
                series = pd.to_numeric(filtered[column], errors="coerce").dropna()
                if series.empty:
                    continue
                if average and len(series) > 1:
                    return int(round(series.mean()))
                return int(series.sum())

        return 0

    def _calculate_statistical_metrics(
        self, data, reference_date, window_days, total_devices
    ):
        """
        Calculate moving average and standard deviation.

        This follows web_config pattern for statistical calculations.
        """
        if data.empty or reference_date is None:
            return {"moving_average": 0, "std_dev": 0}

        ref_norm = self._normalize_to_date(reference_date)
        if ref_norm is None:
            return {"moving_average": 0, "std_dev": 0}

        window_days = max(window_days or 1, 1)
        start_date = ref_norm - pd.Timedelta(days=window_days - 1)

        if "metrics_date" in data.columns:
            try:
                normalized_series = pd.to_datetime(data["metrics_date"]).dt.normalize()
            except Exception:
                normalized_series = pd.to_datetime(
                    data["metrics_date"], errors="coerce"
                ).dt.normalize()
            mask = normalized_series.between(start_date, ref_norm, inclusive="both")
            filtered = data[mask]
        else:
            filtered = data

        if filtered.empty:
            return {"moving_average": 0, "std_dev": 0}

        normalized_filtered_dates = None
        if "metrics_date" in filtered.columns:
            try:
                normalized_filtered_dates = pd.to_datetime(
                    filtered["metrics_date"]
                ).dt.normalize()
            except Exception:
                normalized_filtered_dates = pd.to_datetime(
                    filtered["metrics_date"], errors="coerce"
                ).dt.normalize()

        # Calculate daily percentages
        daily_stats = []
        for date in pd.date_range(start_date, ref_norm):
            if normalized_filtered_dates is not None:
                day_data = filtered[normalized_filtered_dates == date]
            else:
                day_data = filtered

            if not day_data.empty:
                if "device_count" in day_data.columns:
                    count = day_data["device_count"].sum()
                elif "device_reported" in day_data.columns:
                    count = day_data["device_reported"].sum()
                else:
                    count = len(day_data)

                percentage = (count / total_devices * 100) if total_devices > 0 else 0
                daily_stats.append(percentage)

        if daily_stats:
            return {
                "moving_average": np.mean(daily_stats),
                "std_dev": np.std(daily_stats),
            }
        else:
            return {"moving_average": 0, "std_dev": 0}

    def _aggregate_combined_penetrations(self, metrics_list, vtc_entry):
        """
        Handle combined penetration aggregation if needed.

        This follows web_config pattern for combined penetrations like I1_I2_PP1_PP2.
        """
        current_penetration = vtc_entry.get("current_penetration", "")

        if not is_combined_penetration(current_penetration):
            return metrics_list

        self.logger.info(
            f"[SPEED_TEST] Aggregating combined penetration: {current_penetration}"
        , extra={})

        # Use penetration aggregator for compatibility; ensure downstream consumers receive a list
        aggregated_results = aggregate_penetration_results(metrics_list)

        if isinstance(aggregated_results, dict) and aggregated_results:
            flattened_results: List[Dict[str, Any]] = []
            for value in aggregated_results.values():
                if isinstance(value, dict):
                    flattened_results.append(value)
            if flattened_results:
                return flattened_results

        return metrics_list

    def _normalize_penetration_for_query(
        self, penetration: Optional[Union[str, List[str]]]
    ) -> Optional[List[str]]:
        """Normalize penetration(s) for MongoDB queries, preserving combined values."""
        normalized = normalize_penetration_values(penetration)
        if normalized:
            self.logger.debug(
                f"Normalized penetration input {penetration} → {normalized}"
            , extra={})
        return normalized or None

    def _fetch_speed_test_data(
        self,
        compare_date: str,
        partner: str,
        version: str = None,
        xconf_group: str = None,
    ) -> List[Dict]:
        """
        Fetch speed test data from the database for specific version and xconf_group.

        Args:
            compare_date: Date for analysis
            partner: Partner name
            version: Specific version to fetch (optional)
            xconf_group: Specific xconf_group to fetch (optional)

        Returns:
            List of speed test data documents
        """
        try:
            # Build query for speed test data
            # Convert compare_date string to datetime if needed
            if isinstance(compare_date, str):
                compare_date_obj = datetime.strptime(compare_date, "%Y-%m-%d")
            else:
                compare_date_obj = compare_date

            query = {
                "feature": "speed_test",
                "metrics_date": compare_date_obj,
                "attributes.partner": partner.lower(),  # daily_metrics uses lowercase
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
            results = []
            try:
                db = self.connection_manager.get_database(
                    os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
                )
                collection = db.daily_metrics
                results = list(collection.find(query))
            except Exception as e:
                self.logger.error(f"Error fetching speed test data: {str(e)}")
                results = []

            self.logger.info(f"Query: {query}", extra={})
            self.logger.info(f"Fetched {len(results)} speed test records")
            return results

        except Exception as e:
            self.logger.error(f"Error fetching speed test data: {str(e)}")
            return []

    def _fetch_historical_data(
        self,
        base_version: str,
        compare_date: str,
        partner: str,
        xconf_group: Optional[Union[str, List[str]]] = None,
        allow_general_population_fallback: bool = True,
    ) -> List[Dict]:
        """
        Fetch historical speed test data for statistical analysis using optimized range query.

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
            end_date = datetime.strptime(compare_date, "%Y-%m-%d")
            start_date = end_date - timedelta(days=self.window_days)

            self.logger.info(
                f"Fetching historical data from {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')} ({self.window_days} days)"
            )

            # Build optimized range query
            query = {
                "feature": "speed_test",
                "metrics_date": {"$gte": start_date, "$lte": end_date},
                "attributes.partner": partner.lower(),
                "attributes.imageName": base_version,
            }

            # Add xconf_group filter if provided
            if xconf_group:
                if isinstance(xconf_group, list):
                    query["xconf_group"] = {"$in": xconf_group}
                else:
                    query["xconf_group"] = xconf_group
                self.logger.debug(
                    f"Historical query includes xconf_group filter: {xconf_group}"
                , extra={})

            # Fetch all historical data in a single query
            historical_docs = []
            try:
                db = self.connection_manager.get_database(
                    os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
                )
                collection = db.daily_metrics
                historical_docs = list(collection.find(query))
                self.logger.info(
                    f"Fetched {len(historical_docs)} historical documents in single query"
                )
            except Exception as e:
                self.logger.error(f"Error fetching historical data: {str(e)}")
                return []

            if (
                not historical_docs
                and xconf_group
                and allow_general_population_fallback
            ):
                normalized = (
                    xconf_group if isinstance(xconf_group, list) else [xconf_group]
                )
                if "general_population" not in normalized:
                    self.logger.warning(
                        "[SPEED_TEST] Historical data missing for penetration %s; retrying with general_population",
                        normalized,
                    )
                    return self._fetch_historical_data(
                        base_version,
                        compare_date,
                        partner,
                        ["general_population"],
                        allow_general_population_fallback=False,
                    )

            return historical_docs

        except Exception as e:
            self.logger.error(f"Error fetching historical data: {str(e)}")
            return []

    def _process_hierarchical_metrics(
        self,
        base_df,
        compare_df,
        base_version,
        compare_version,
        base_version_date,
        compare_version_date,
        vtc_entry,
        affected_window,
        statistical_window,
        release_type,
    ):
        """
        Process hierarchical speed test data to calculate metrics.

        This method flattens hierarchical data, calculates metrics for each leaf node,
        and returns a list of metrics ready for hierarchical reconstruction.

        Args:
            base_df: Base version DataFrame
            compare_df: Compare version DataFrame
            base_version: Base version string
            compare_version: Compare version string
            base_version_date: Base version date
            compare_version_date: Compare version date
            vtc_entry: VTC entry dictionary
            affected_window: Window for affected device count
            statistical_window: Window for statistical analysis

        Returns:
            List of metric dictionaries with hierarchical metadata
        """
        try:
            metrics_list = []

            # Flatten base data
            base_flat = (
                self._flatten_hierarchical_dataframe(base_df)
                if not base_df.empty
                else []
            )

            # Flatten compare data
            compare_flat = (
                self._flatten_hierarchical_dataframe(compare_df)
                if not compare_df.empty
                else []
            )

            # Get all unique metric paths
            all_paths = set()
            for row in base_flat:
                if "metric_path" in row:
                    all_paths.add(row["metric_path"])
            for row in compare_flat:
                if "metric_path" in row:
                    all_paths.add(row["metric_path"])

            self.logger.info(
                f"[SPEED_TEST_HIERARCHICAL] Processing {len(all_paths)} unique metric paths"
            )

            # Process each unique metric path
            for metric_path in all_paths:
                # Get data for this path
                base_rows = [
                    r for r in base_flat if r.get("metric_path") == metric_path
                ]
                compare_rows = [
                    r for r in compare_flat if r.get("metric_path") == metric_path
                ]

                # Get the first row for metadata (all rows for same path should have same metadata)
                sample_row = (
                    base_rows[0]
                    if base_rows
                    else compare_rows[0]
                    if compare_rows
                    else {}
                )

                # Extract actual values from the data
                protocol_cmts = sample_row.get(
                    "marker", ""
                )  # e.g., "ipv4_download E6K"
                speed_tier = sample_row.get("speed_tier", "")  # e.g., "500 Mbps"
                performance_range = sample_row.get(
                    "performance_range", ""
                )  # e.g., "90%+"
                proto_type = sample_row.get("proto_type", "")  # Download or Upload

                base_rows_filtered = self._select_rows_for_release(
                    base_rows,
                    base_version_date,
                    release_type,
                    True,
                    affected_window,
                    vtc_entry,
                )
                compare_rows_filtered = self._select_rows_for_release(
                    compare_rows,
                    compare_version_date,
                    release_type,
                    False,
                    1,
                    vtc_entry,
                )

                base_device_count, base_total_count, base_value = (
                    self._aggregate_hierarchical_metrics(
                        base_rows_filtered, base_rows, release_type, True
                    )
                )
                compare_device_count, compare_total_count, compare_value = (
                    self._aggregate_hierarchical_metrics(
                        compare_rows_filtered, compare_rows, release_type, False
                    )
                )

                if base_total_count == 0:
                    base_total_count = int(
                        vtc_entry.get("base_total_device_count", 0) or 0
                    )
                if compare_total_count == 0:
                    compare_total_count = int(
                        vtc_entry.get("compare_total_device_count", 0) or 0
                    )

                if base_value > 0:
                    percentage_diff = ((compare_value - base_value) / base_value) * 100
                else:
                    percentage_diff = 100.0 if compare_value > 0 else 0.0

                # Create metric result with all actual data
                metric_result = {
                    "marker": protocol_cmts,  # The actual protocol-cmts combination from data
                    "metric_path": metric_path,  # Full path preserving hierarchy
                    "speed_tier": speed_tier,  # Actual speed tier from data
                    "performance_range": performance_range,  # Actual performance range from data
                    "proto_type": proto_type,  # Download or Upload
                    "metric_level": sample_row.get(
                        "metric_level", 3
                    ),  # Preserve metric depth
                    "hierarchy_level": sample_row.get("hierarchy_level", 3),
                    # Actual metrics values
                    "base_value": round(base_value, 4),
                    "compare_value": round(compare_value, 4),
                    "percentage_diff": round(percentage_diff, 2),
                    "base_device_count": int(base_device_count or 0),
                    "compare_device_count": int(compare_device_count or 0),
                    "base_total_count": int(base_total_count or 0),
                    "compare_total_count": int(compare_total_count or 0),
                    "is_performance_range": self._is_performance_range(
                        performance_range
                    ),
                    # For hierarchical reconstructor compatibility
                    "base_percentage": round(base_value, 4),
                    "compare_percentage": round(compare_value, 4),
                    # For decision engine compatibility
                    "base_metrics": base_value,
                    "compare_metrics": compare_value,
                    "base_affected_count": int(base_device_count or 0),
                    "compare_affected_count": int(compare_device_count or 0),
                }

                # Log affected counts being set
                if base_device_count > 0 or compare_device_count > 0:
                    self.logger.info(
                        f"[SPEED_TEST_AFFECTED] Setting affected counts for {protocol_cmts}: base={base_device_count}, compare={compare_device_count}"
                    )

                if base_device_count == 0 and compare_device_count == 0:
                    continue

                metrics_list.append(metric_result)

            self.logger.info(
                f"[SPEED_TEST_HIERARCHICAL] Calculated {len(metrics_list)} hierarchical metrics"
            )
            if metrics_list:
                self.logger.debug(
                    f"[SPEED_TEST_HIERARCHICAL] Sample metric: {metrics_list[0]}"
                , extra={})

            return metrics_list

        except Exception as e:
            self.logger.error(
                f"Error processing hierarchical metrics: {str(e)}", exc_info=True
            )
            return []

    def _flatten_hierarchical_dataframe(self, df):
        """
        Flatten a hierarchical DataFrame into a list of flat dictionaries.

        Speed test hierarchy from daily_metrics is:
        - Download/Upload (proto_type)
        - levelone (speed tier, e.g., "500 Mbps")
        - levelthree (performance range, e.g., "90%+")
        - leveltwo (protocol-cmts, e.g., "ipv4_download E6K")

        Args:
            df: DataFrame with hierarchical parameters structure

        Returns:
            List of flattened metric dictionaries
        """
        flat_list = []

        try:
            for _, row in df.iterrows():
                params = row.get("parameters", {})

                # Process each protocol type (Download/Upload)
                for proto_type, proto_data in params.items():
                    if not isinstance(proto_data, dict):
                        continue

                    # Get ROOT-level counts for reference (but don't use in flattened entries)
                    proto_metrics = proto_data.get("metrics", {})
                    root_device_count = proto_metrics.get("device_reported", 0)
                    root_total_count = proto_metrics.get("total_reported", 0)

                    self.logger.info(
                        f"[SPEED_TEST_COUNTS] Root {proto_type} has device_reported: {root_device_count}"
                    , extra={})

                    # Store root counts to pass them through for reconstruction
                    # We'll use these in the hierarchical reconstructor
                    root_counts = {
                        "root_device_count": root_device_count,
                        "root_total_count": root_total_count,
                    }

                    # Process levelone (speed tiers like "500 Mbps")
                    for level1 in proto_data.get("levelone", []):
                        level1_name = level1.get("parameter", "")
                        level1_metrics = level1.get("metrics", {})

                        # Process levelthree (performance ranges like "90%+")
                        for level3 in level1.get("levelthree", []):
                            level3_name = level3.get("parameter", "")
                            level3_metrics = level3.get("metrics", {})

                            # Process leveltwo (protocol-cmts like "ipv4_download E6K")
                            for level2 in level3.get("leveltwo", []):
                                level2_name = level2.get("parameter", "")
                                level2_metrics = level2.get("metrics", {})

                                # Build the actual metric path from the data
                                # This is the deepest level with actual metrics
                                metric_path = f"{proto_type}/{level1_name}/{level3_name}/{level2_name}"

                                device_count = int(
                                    level2_metrics.get("device_reported", 0) or 0
                                )
                                total_count = int(
                                    level2_metrics.get("total_reported", 0) or 0
                                )

                                self.logger.debug(
                                    f"[SPEED_TEST_COUNTS] Leaf entry {level2_name} captured counts: device={device_count}, total={total_count}"
                                )

                                # Preserve data source if available
                                data_source = row.get("_data_source", "unknown")

                                metrics_date_raw = row.get("metrics_date")
                                normalized_metrics_date = self._normalize_to_date(
                                    metrics_date_raw
                                )

                                # Add the complete metric with all actual values
                                flat_list.append(
                                    {
                                        "metric_path": metric_path,
                                        "marker": level2_name,  # The protocol-cmts combination
                                        "speed_tier": level1_name,  # Preserve speed tier
                                        "performance_range": level3_name,  # Preserve performance range
                                        "proto_type": proto_type,  # Download or Upload
                                        "value": level2_metrics.get(
                                            "metrics_percentage", 0
                                        ),
                                        "metric_level": 3,  # Deepest level
                                        "device_count": device_count,
                                        "total_count": total_count,
                                        "metrics_average": level2_metrics.get(
                                            "metrics_average", 0
                                        ),
                                        "attributes": row.get("attributes", {}),
                                        "_data_source": data_source,  # Preserve source tracking
                                        "metrics_date": normalized_metrics_date,
                                        "_metrics_date_raw": metrics_date_raw,
                                        # Pass root counts for use in reconstruction
                                        "_root_device_count": root_device_count,
                                        "_root_total_count": root_total_count,
                                        # Include all metrics for proper calculation
                                        "full_metrics": level2_metrics,
                                    }
                                )

            self.logger.info(
                f"[SPEED_TEST_FLATTEN] Flattened to {len(flat_list)} metrics from hierarchy"
            )
            if flat_list:
                self.logger.debug(
                    f"[SPEED_TEST_FLATTEN] Sample flattened metric: {flat_list[0]}"
                , extra={})

            return flat_list

        except Exception as e:
            self.logger.error(f"Error flattening hierarchical dataframe: {str(e)}")
            return []

    def _is_performance_range(self, marker):
        """Check if a marker represents a performance range."""
        performance_ranges = ["less than 20%", "between 20%-90%", "90%+", "20%", "90%"]
        return any(
            range_text in str(marker).lower()
            for range_text in [r.lower() for r in performance_ranges]
        )
