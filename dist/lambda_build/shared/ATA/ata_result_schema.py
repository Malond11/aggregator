"""
ATA Result Schema Module
Defines the schema structure and validation for ATA analysis results stored in DocumentDB
UPDATED SCHEMA: Uses attributes object and parameters object structure as per requirements
"""

import json
import logging
import math
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, List, Optional, Union

import numpy as np
import pandas as pd

# pandas import for DataFrame operations
# Note: Polars optimization has been removed from the system


class SchemaTransformer:
    """
    Centralized schema transformation utilities for ATA features.

    This class provides common schema transformation methods that were previously
    duplicated across multiple feature modules (CIR, Tickets, Truckroll).
    """

    def __init__(self):
        """
        Initialize schema transformer.
        """
        from src.utils.logger import logger

        self.logger = logger

    def _transform_modern_to_legacy_schema(
        self, modern_data: pd.DataFrame
    ) -> pd.DataFrame:
        """
        Transform modern daily_metrics schema to legacy format for compatibility.

        Uses pandas vectorized operations for high performance (15-26x speedup).

        Modern schema has nested structure:
        {
          "attributes": {"imageName": "version", "partner": "partner"},
          "parameters": {"error_code": {"metrics": {"device_reported": count}}},
          "metrics_date": "2025-06-29T00:00:00"
        }

        Legacy schema expects flat structure:
        {
          "all_fields": "version",
          "code": "error_code",
          "count": device_count,
          "insert_day": date,
          "partner": "partner"
        }

        Args:
            modern_data: DataFrame with modern daily_metrics schema

        Returns:
            DataFrame with legacy schema format
        """
        if modern_data.empty:
            self.logger.warning(
                "Empty DataFrame provided for vectorized schema transformation"
            )
            return pd.DataFrame()

        self.logger.info(
            f"Transforming modern schema to legacy format (vectorized): {len(modern_data)} rows"
        )

        try:
            # Step 1: Extract attributes using vectorized operations
            modern_data = modern_data.copy()  # Avoid modifying original

            # Extract firmware version vectorized
            modern_data["firmware_version"] = modern_data["attributes"].apply(
                lambda x: x.get("imageName", "unknown")
                if isinstance(x, dict)
                else "unknown"
            )

            # Extract partner vectorized
            modern_data["partner_extracted"] = modern_data["attributes"].apply(
                lambda x: x.get("partner", "unknown").lower()
                if isinstance(x, dict)
                else "unknown"
            )

            # Step 2: Convert metrics_date to datetime vectorized
            modern_data["insert_day"] = pd.to_datetime(
                modern_data["metrics_date"], errors="coerce"
            )

            # Step 3: Explode parameters dictionary using vectorized approach
            # Use pd.json_normalize to flatten nested parameters structure

            # First, create a function to extract parameters data vectorized
            def extract_parameters_vectorized(row):
                """Extract all error codes and counts from parameters dict."""
                try:
                    parameters = (
                        row["parameters"]
                        if isinstance(row.get("parameters"), dict)
                        else {}
                    )
                    extracted = []
                    feature = row.get("feature", "")

                    for error_code, error_data in parameters.items():
                        if isinstance(error_data, dict) and "metrics" in error_data:
                            metrics = error_data["metrics"]
                            affected_count = metrics.get("device_reported", 0)
                            total_reported = (
                                metrics.get("total_reported")
                                or metrics.get("total_device_count")
                                or metrics.get("total_devices")
                                or metrics.get("total_count")
                                or 0
                            )
                            result = {
                                "error_code": error_code,
                                "count": int(affected_count),
                                "total_reported": int(total_reported)
                                if total_reported is not None
                                else 0,
                            }

                            # Preserve metrics_average for all features
                            if "metrics_average" in metrics:
                                result["metrics_average"] = metrics["metrics_average"]

                            # Preserve percentile fields for features that surface percentile metrics
                            if feature in [
                                "unscheduled_reboots",
                                "bootup_time",
                                "rss_cpu",
                                "rss_memory",
                                "storm_ready",
                                "XfinityWifi_Tonnage",
                                "cpu_info_video",
                            ]:
                                if "metrics_25_percentile" in metrics:
                                    result["metrics_25_percentile"] = metrics[
                                        "metrics_25_percentile"
                                    ]
                                if "metrics_50_percentile" in metrics:
                                    result["metrics_50_percentile"] = metrics[
                                        "metrics_50_percentile"
                                    ]
                                if "metrics_75_percentile" in metrics:
                                    result["metrics_75_percentile"] = metrics[
                                        "metrics_75_percentile"
                                    ]
                                if "metrics_90_percentile" in metrics:
                                    result["metrics_90_percentile"] = metrics[
                                        "metrics_90_percentile"
                                    ]
                                if "metrics_95_percentile" in metrics:
                                    result["metrics_95_percentile"] = metrics[
                                        "metrics_95_percentile"
                                    ]
                                if "metrics_99_percentile" in metrics:
                                    result["metrics_99_percentile"] = metrics[
                                        "metrics_99_percentile"
                                    ]

                            extracted.append(result)

                    return (
                        extracted if extracted else [{"error_code": None, "count": 0}]
                    )
                except Exception:
                    return [{"error_code": None, "count": 0}]

            # Apply parameter extraction vectorized
            modern_data["extracted_params"] = modern_data.apply(
                extract_parameters_vectorized, axis=1
            )

            # Step 4: Explode the extracted parameters to create separate rows
            # Reset index to track original rows
            modern_data_indexed = modern_data.reset_index(drop=False)
            modern_data_indexed.rename(columns={"index": "original_row"}, inplace=True)

            if "xconf_group" not in modern_data_indexed.columns:
                modern_data_indexed["xconf_group"] = "unknown"
            else:
                modern_data_indexed["xconf_group"] = modern_data_indexed[
                    "xconf_group"
                ].fillna("unknown")

            # Explode the parameters list
            exploded_df = modern_data_indexed.explode("extracted_params")

            # Normalize the extracted parameters
            params_normalized = pd.json_normalize(exploded_df["extracted_params"])

            # Combine with the base data
            combined_df = pd.concat(
                [
                    exploded_df[
                        [
                            "firmware_version",
                            "partner_extracted",
                            "insert_day",
                            "xconf_group",
                        ]
                    ].reset_index(drop=True),
                    params_normalized.reset_index(drop=True),
                ],
                axis=1,
            )

            # Filter out rows with no valid error codes
            combined_df = combined_df[combined_df["error_code"].notna()].copy()

            # Step 5: Create final DataFrame with standardized column names
            legacy_df = pd.DataFrame(
                {
                    "all_fields": combined_df[
                        "firmware_version"
                    ],  # Add all_fields for consistency with all_issues_error_compare
                    "version": combined_df["firmware_version"],
                    "metric_path": combined_df["error_code"],
                    "device_reported": combined_df["count"],
                    "metrics_date": combined_df["insert_day"],
                    "partner": combined_df["partner_extracted"],
                    "xconf_group": combined_df["xconf_group"],
                    # Add aliases for CIR compatibility
                    "code": combined_df["error_code"],  # CIR expects 'code' column
                    "count": combined_df["count"],  # CIR expects 'count' column
                }
            )

            # Add additional fields if they exist in the normalized params
            if "metrics_average" in params_normalized.columns:
                legacy_df["metrics_average"] = params_normalized["metrics_average"]
            if "metrics_25_percentile" in params_normalized.columns:
                legacy_df["metrics_25_percentile"] = params_normalized[
                    "metrics_25_percentile"
                ]
            if "metrics_50_percentile" in params_normalized.columns:
                legacy_df["metrics_50_percentile"] = params_normalized[
                    "metrics_50_percentile"
                ]
            if "metrics_75_percentile" in params_normalized.columns:
                legacy_df["metrics_75_percentile"] = params_normalized[
                    "metrics_75_percentile"
                ]
            if "metrics_90_percentile" in params_normalized.columns:
                legacy_df["metrics_90_percentile"] = params_normalized[
                    "metrics_90_percentile"
                ]
            if "metrics_95_percentile" in params_normalized.columns:
                legacy_df["metrics_95_percentile"] = params_normalized[
                    "metrics_95_percentile"
                ]
            if "metrics_99_percentile" in params_normalized.columns:
                legacy_df["metrics_99_percentile"] = params_normalized[
                    "metrics_99_percentile"
                ]

            numeric_columns = [
                "metrics_average",
                "metrics_25_percentile",
                "metrics_50_percentile",
                "metrics_75_percentile",
                "metrics_90_percentile",
                "metrics_95_percentile",
                "metrics_99_percentile",
            ]
            for col in numeric_columns:
                if col in legacy_df.columns:
                    legacy_df[col] = pd.to_numeric(legacy_df[col], errors="coerce")
            if "total_reported" in params_normalized.columns:
                legacy_df["total_reported"] = pd.to_numeric(
                    params_normalized["total_reported"], errors="coerce"
                ).fillna(0)
                legacy_df["total_device_count"] = legacy_df["total_reported"]
            elif "total_device_count" in params_normalized.columns:
                legacy_df["total_device_count"] = pd.to_numeric(
                    params_normalized["total_device_count"], errors="coerce"
                ).fillna(0)

            # Remove any rows with missing data
            legacy_df = legacy_df.dropna(
                subset=["version", "metric_path", "metrics_date"]
            )

            self.logger.info(
                f"Vectorized schema transformation completed: {len(legacy_df)} legacy rows from {len(modern_data)} modern rows. "
                f"Error codes: {legacy_df['metric_path'].unique()}, Versions: {len(legacy_df['version'].unique())}, "
                f"Total device count: {legacy_df['device_reported'].sum()}"
            )

            return legacy_df

        except Exception as e:
            self.logger.error(f"Error in vectorized schema transformation: {e}")
            # Return empty DataFrame on error
            return pd.DataFrame()

    def _transform_modern_to_legacy_tonnage_schema(
        self, modern_data: pd.DataFrame
    ) -> pd.DataFrame:
        """
        Transform modern daily_metrics schema to legacy format for XfinityWifi_Tonnage.

        Uses pandas vectorized operations for high performance.

        Modern schema has nested structure:
        {
          "attributes": {"imageName": "version", "partner": "partner"},
          "parameters": {"ssid_type": {"metrics": {"metrics_average": tonnage, "device_reported": count}}},
          "metrics_date": "2025-06-29T00:00:00"
        }

        Legacy schema expects flat structure:
        {
          "all_fields": "version",
          "code": "ssid_type",
          "tonnage": tonnage_value,
          "called_mac_count": device_count,
          "total_device_count": total_count,
          "metrics_date": date,
          "partner": "partner"
        }

        Args:
            modern_data: DataFrame with modern daily_metrics schema

        Returns:
            DataFrame with legacy schema format for tonnage
        """
        if modern_data.empty:
            self.logger.warning(
                "Empty DataFrame provided for tonnage schema transformation"
            )
            return pd.DataFrame()

        self.logger.info(
            f"Transforming modern schema to legacy format for tonnage analysis (vectorized): {len(modern_data)} rows"
        )

        try:
            # Step 1: Extract attributes using vectorized operations
            modern_data = modern_data.copy()  # Avoid modifying original

            # Extract firmware version vectorized
            modern_data["firmware_version"] = modern_data["attributes"].apply(
                lambda x: x.get("imageName", "unknown")
                if isinstance(x, dict)
                else "unknown"
            )

            # Extract partner vectorized
            modern_data["partner_extracted"] = modern_data["attributes"].apply(
                lambda x: x.get("partner", "unknown").lower()
                if isinstance(x, dict)
                else "unknown"
            )

            # Step 2: Convert metrics_date to datetime vectorized
            modern_data["metrics_date"] = pd.to_datetime(
                modern_data["metrics_date"], errors="coerce"
            )

            # Step 3: Extract tonnage parameters using vectorized approach
            def extract_tonnage_parameters(row):
                """Extract all SSID types and tonnage metrics from parameters dict."""
                try:
                    parameters = (
                        row["parameters"]
                        if isinstance(row.get("parameters"), dict)
                        else {}
                    )
                    extracted = []

                    for ssid_type, ssid_data in parameters.items():
                        if isinstance(ssid_data, dict) and "metrics" in ssid_data:
                            metrics = ssid_data["metrics"]
                            # Handle actual XfinityWifi_Tonnage field names
                            # metrics_average already represents per-device tonnage
                            per_device_tonnage = metrics.get(
                                "metrics_average", metrics.get("tonnage", 0)
                            )
                            called_mac_count = metrics.get(
                                "device_reported", metrics.get("called_mac_count", 0)
                            )
                            total_device_count = metrics.get(
                                "total_reported", metrics.get("total_device_count", 0)
                            )

                            # Calculate total tonnage from per-device average (for legacy compatibility)
                            tonnage_value = (
                                per_device_tonnage * called_mac_count
                                if called_mac_count > 0
                                else per_device_tonnage
                            )

                            # Apply SSID mapping logic (Open -> Unsecured)
                            if ssid_type.lower() == "open":
                                mapped_ssid = "Unsecured"
                            else:
                                mapped_ssid = ssid_type

                            extracted.append(
                                {
                                    "code": mapped_ssid,
                                    "tonnage": float(tonnage_value),
                                    "called_mac_count": int(called_mac_count),
                                    "total_device_count": int(total_device_count),
                                    "ssid": ssid_type,  # Keep original for reference
                                    "parameter": "Wifi_Tonnage",  # Match SQL output
                                }
                            )

                    return (
                        extracted
                        if extracted
                        else [
                            {
                                "code": None,
                                "tonnage": 0.0,
                                "called_mac_count": 0,
                                "total_device_count": 0,
                                "ssid": None,
                                "parameter": "Wifi_Tonnage",
                            }
                        ]
                    )
                except Exception:
                    return [
                        {
                            "code": None,
                            "tonnage": 0.0,
                            "called_mac_count": 0,
                            "total_device_count": 0,
                            "ssid": None,
                            "parameter": "Wifi_Tonnage",
                        }
                    ]

            # Apply parameter extraction vectorized
            modern_data["extracted_params"] = modern_data.apply(
                extract_tonnage_parameters, axis=1
            )

            # Step 4: Explode the extracted parameters to create separate rows
            modern_data_indexed = modern_data.reset_index(drop=False)
            modern_data_indexed.rename(columns={"index": "original_row"}, inplace=True)

            # Explode the parameters list
            exploded_df = modern_data_indexed.explode("extracted_params")

            # Normalize the extracted parameters
            params_normalized = pd.json_normalize(exploded_df["extracted_params"])

            # Combine with the base data
            combined_df = pd.concat(
                [
                    exploded_df[
                        ["firmware_version", "partner_extracted", "metrics_date"]
                    ].reset_index(drop=True),
                    params_normalized.reset_index(drop=True),
                ],
                axis=1,
            )

            # Filter out rows with no valid codes
            combined_df = combined_df[combined_df["code"].notna()].copy()

            # Step 5: Create final legacy format DataFrame
            legacy_df = pd.DataFrame(
                {
                    "all_fields": combined_df["firmware_version"],
                    "version": combined_df[
                        "firmware_version"
                    ],  # Add version field for compatibility
                    "code": combined_df["code"],
                    "metric_path": combined_df[
                        "code"
                    ],  # Add metric_path for compatibility
                    "tonnage": combined_df["tonnage"],
                    "called_mac_count": combined_df["called_mac_count"],
                    "device_reported": combined_df[
                        "called_mac_count"
                    ],  # Add device_reported for compatibility
                    "total_device_count": combined_df["total_device_count"],
                    "metrics_date": combined_df["metrics_date"],
                    "partner": combined_df["partner_extracted"],
                    "ssid": combined_df["ssid"],
                    "parameter": combined_df["parameter"],
                }
            )

            # Remove any rows with missing data
            legacy_df = legacy_df.dropna(subset=["all_fields", "code", "metrics_date"])

            self.logger.info(
                f"Tonnage schema transformation completed: {len(legacy_df)} legacy rows from {len(modern_data)} modern rows. "
                f"SSID types: {list(legacy_df['code'].unique())}, Versions: {len(legacy_df['all_fields'].unique())}, "
                f"Total tonnage: {legacy_df['tonnage'].sum():.2f}, Total devices: {legacy_df['called_mac_count'].sum()}"
            )

            return legacy_df

        except Exception as e:
            self.logger.error(f"Error in vectorized tonnage schema transformation: {e}")
            # Return empty DataFrame on error
            return pd.DataFrame()

    def _detect_schema_type(self, data: pd.DataFrame) -> str:
        """
        Detect whether DataFrame uses modern or legacy schema.

        Args:
            data: DataFrame to analyze

        Returns:
            "modern", "legacy", or "unknown"
        """
        if data.empty:
            return "unknown"

        # Check for modern schema indicators - UPDATED for CIR compatibility
        # CIR modern schema has 'parameters' nested field but may not have 'attributes'
        has_parameters = "parameters" in data.columns
        has_date = any(col in data.columns for col in ["metrics_date", "insert_day"])

        # Check if parameters column contains nested structure (modern CIR format)
        if has_parameters and has_date:
            # Verify parameters contains nested data (not empty/null)
            if not data["parameters"].empty:
                first_param = data["parameters"].iloc[0]
                # Check if it's a list/array of parameter objects
                if isinstance(first_param, (list, dict)) or (
                    isinstance(first_param, str)
                    and (first_param.startswith("[") or first_param.startswith("{"))
                ):
                    return "modern"  # CIR modern format with nested parameters

        # Standard modern schema check (original logic for other features)
        modern_indicators = ["attributes", "parameters", "metrics_date"]
        has_modern_full = all(col in data.columns for col in modern_indicators)

        # Check for standardized schema indicators (new standard format)
        standardized_indicators = [
            "version",
            "metric_path",
            "device_reported",
            "metrics_date",
        ]
        has_standardized = all(col in data.columns for col in standardized_indicators)

        # Check for legacy schema indicators (old format - for backward compatibility)
        # Support both 'insert_day' and 'metrics_date' for date column
        legacy_indicators_base = ["all_fields", "code", "count"]
        legacy_date_options = ["insert_day", "metrics_date"]
        has_legacy_base = all(col in data.columns for col in legacy_indicators_base)
        has_legacy_date = any(col in data.columns for col in legacy_date_options)
        has_legacy = has_legacy_base and has_legacy_date

        if has_modern_full:
            return "modern"
        elif has_standardized:
            return "standardized"  # New standardized format
        elif has_legacy:
            return "legacy"  # Old legacy format - for backward compatibility
        else:
            return "unknown"

    @lru_cache(maxsize=128)
    def detect_schema_type(self, parameters_json_str: str) -> str:
        """
        Detect if parameters use flat, hierarchical, or subprocess schema with caching.

        This method checks if the daily_metrics parameters contain hierarchical
        structure (levelone arrays within metrics), flat structure, or subprocess patterns.

        Args:
            parameters_json_str: JSON string of parameters object

        Returns:
            'flat', 'hierarchical', 'subprocess', or 'unknown'
        """
        # 🔍 DEBUG ENTRY POINT: Log schema detection start with data preview
        preview = (
            parameters_json_str[:200] + "..."
            if len(parameters_json_str) > 200
            else parameters_json_str
        )
        self.logger.debug(
            f"🔍 SCHEMA DETECTION ENTRY: JSON length={len(parameters_json_str)}, preview={preview}"
        )

        try:
            parameters = json.loads(parameters_json_str)

            if not isinstance(parameters, dict):
                return "unknown"

            # EARLY SUBPROCESS DETECTION: Check parameter names first
            # This allows subprocess detection regardless of internal structure
            subprocess_range_patterns = [
                "Processes",  # Common in subprocess parameter names
                " to ",  # Range indicator
                " MB",  # Memory unit
                "+",  # Plus indicator for upper ranges
            ]

            subprocess_metric_patterns = [
                "receiver_cpu",
                "receiver_mem",
                "wpe_process_cpu",
                "wpe_process_mem",
                "wpe_web_process_cpu",
                "wpe_web_process_mem",
                # Additional production subprocess metrics
                "netflix_memory",
                "netflix_cpu",
                "wpe_network_process_cpu",
                "wpe_network_process_mem",
                "cobalt_memory",
                "cobalt_cpu",
                "mediarite_mem",
                "wpe_framework_cpu",
                "wpe_framework_mem",
            ]

            # Count matching subprocess patterns
            matching_range_params = 0
            matching_metric_params = 0

            for param_name in parameters.keys():
                # Check range patterns
                if any(pattern in param_name for pattern in subprocess_range_patterns):
                    matching_range_params += 1
                # Check exact metric names
                if param_name in subprocess_metric_patterns:
                    matching_metric_params += 1

            # If most parameters match either pattern, it's subprocess
            total_matches = matching_range_params + matching_metric_params
            if total_matches >= len(parameters) * 0.5:  # At least 50% match
                self.logger.debug(
                    f"🔍 SUBPROCESS SCHEMA DETECTED (EARLY): Found {matching_range_params} range patterns and {matching_metric_params} metric patterns (total: {total_matches}/{len(parameters)})"
                )
                return "subprocess"

            # Continue with existing hierarchical vs flat detection
            hierarchical_details = []
            flat_details = []

            for param_key, param_value in parameters.items():
                if isinstance(param_value, dict) and "metrics" in param_value:
                    metrics = param_value["metrics"]

                    # Check for hierarchical structure: levelone array at parameter level (NOT inside metrics)
                    # FIXED: Level arrays are siblings to metrics, not children of metrics
                    if "levelone" in param_value and isinstance(
                        param_value["levelone"], list
                    ):
                        # Analyze depth for more detailed logging
                        depth_info = self._analyze_single_parameter_depth_fixed(
                            param_value
                        )
                        hierarchical_details.append(
                            f"{param_key}(depth:{depth_info['max_depth']}, levels:{depth_info['level_counts']})"
                        )

                        self.logger.debug(
                            f"🔍 Detected hierarchical schema in parameter '{param_key}': "
                            f"max_depth={depth_info['max_depth']}, "
                            f"level_counts={depth_info['level_counts']}"
                        )
                    else:
                        # Track flat parameters for debugging
                        if isinstance(metrics, dict) and "device_reported" in metrics:
                            flat_details.append(
                                f"{param_key}(device_reported:{metrics['device_reported']})"
                            )

            # Enhanced debug logging for schema detection
            if hierarchical_details:
                self.logger.debug(
                    f"🔍 HIERARCHICAL DETECTION SUMMARY: {', '.join(hierarchical_details)}"
                )
                return "hierarchical"
            elif flat_details:
                self.logger.debug(
                    f"🔍 FLAT SCHEMA DETECTED: Parameters with device_reported: {', '.join(flat_details)}"
                )
            else:
                self.logger.debug(
                    f"🔍 SCHEMA STRUCTURE DEBUG: Parameters={list(parameters.keys())[:3]}, checking structure..."
                )
                # Log structure of first parameter for debugging
                if parameters:
                    sample_key = next(iter(parameters.keys()))
                    sample_value = parameters[sample_key]
                    self.logger.debug(
                        f"🔍 SAMPLE PARAMETER '{sample_key}': structure={type(sample_value)}, keys={list(sample_value.keys()) if isinstance(sample_value, dict) else 'not_dict'}"
                    )
                    if isinstance(sample_value, dict) and "metrics" in sample_value:
                        metrics_keys = (
                            list(sample_value["metrics"].keys())
                            if isinstance(sample_value["metrics"], dict)
                            else "not_dict"
                        )
                        self.logger.debug(f"🔍 SAMPLE METRICS: keys={metrics_keys}")

            if hierarchical_details:
                return "hierarchical"

            # Check for flat schema (direct metrics objects without levels)
            if parameters:
                # Sample first parameter to check structure
                sample_param_key = next(iter(parameters.keys()))
                sample_param = parameters[sample_param_key]
                self.logger.debug(
                    f"🔍 FLAT SCHEMA CHECK: Analyzing sample parameter '{sample_param_key}', type={type(sample_param)}"
                )

                if isinstance(sample_param, dict) and "metrics" in sample_param:
                    metrics = sample_param["metrics"]
                    has_device_reported = (
                        "device_reported" in metrics
                        if isinstance(metrics, dict)
                        else False
                    )
                    # FIXED: Check for levelone at parameter level, not inside metrics
                    has_levelone = "levelone" in sample_param

                    self.logger.debug(
                        f"🔍 FLAT SCHEMA METRICS ANALYSIS: has_device_reported={has_device_reported}, has_levelone={has_levelone}, metrics_type={type(metrics)}"
                    )

                    # Check for subprocess patterns before returning flat
                    if (
                        isinstance(metrics, dict)
                        and has_device_reported
                        and not has_levelone
                    ):
                        # Check for subprocess schema patterns
                        subprocess_range_patterns = [
                            "Processes",  # Common in subprocess parameter names
                            " to ",  # Range indicator
                            " MB",  # Memory unit
                            "+",  # Plus indicator for upper ranges
                        ]

                        # Also check for simple subprocess metric patterns
                        subprocess_metric_patterns = [
                            "receiver_cpu",
                            "receiver_mem",
                            "wpe_process_cpu",
                            "wpe_process_mem",
                            "wpe_web_process_cpu",
                            "wpe_web_process_mem",
                            # Additional production subprocess metrics
                            "netflix_memory",
                            "netflix_cpu",
                            "wpe_network_process_cpu",
                            "wpe_network_process_mem",
                            "cobalt_memory",
                            "cobalt_cpu",
                            "mediarite_mem",
                            "wpe_framework_cpu",
                            "wpe_framework_mem",
                        ]

                        # Check if multiple parameters follow subprocess naming patterns
                        matching_range_params = 0
                        matching_metric_params = 0

                        for param_name in parameters.keys():
                            # Check range patterns
                            if any(
                                pattern in param_name
                                for pattern in subprocess_range_patterns
                            ):
                                matching_range_params += 1
                            # Check exact metric names
                            if param_name in subprocess_metric_patterns:
                                matching_metric_params += 1

                        # If most parameters match either pattern, it's likely subprocess
                        total_matches = matching_range_params + matching_metric_params
                        if total_matches >= len(parameters) * 0.5:  # At least 50% match
                            self.logger.debug(
                                f"🔍 SUBPROCESS SCHEMA DETECTED: Found {matching_range_params} range patterns and {matching_metric_params} metric patterns (total: {total_matches})"
                            )
                            return "subprocess"

                        # Not subprocess, it's regular flat
                        self.logger.debug(
                            f"🔍 FLAT SCHEMA CONFIRMED: Parameter '{sample_param_key}' has device_reported without levelone structure"
                        )
                        return "flat"
                else:
                    self.logger.debug(
                        f"🔍 INVALID PARAMETER STRUCTURE: Parameter '{sample_param_key}' missing 'metrics' field or not dict"
                    )

            self.logger.warning(
                f"🔍 SCHEMA DETECTION FAILED: Could not determine schema type for parameters: {list(parameters.keys())}"
            )
            return "unknown"

        except (json.JSONDecodeError, AttributeError, TypeError) as e:
            self.logger.error(f"🔍 SCHEMA DETECTION ERROR: {e}")
            return "unknown"

    def detect_schema_from_documents(self, daily_metrics_docs: List[dict]) -> str:
        """
        Detect schema type from a list of daily_metrics documents.

        Args:
            daily_metrics_docs: List of daily_metrics documents

        Returns:
            'flat', 'hierarchical', or 'unknown'
        """
        if not daily_metrics_docs:
            return "unknown"

        # Use first document to detect schema
        sample_doc = daily_metrics_docs[0]
        parameters = sample_doc.get("parameters", {})

        # Use direct dict analysis to avoid JSON serialization data loss
        return self._detect_schema_type_direct(parameters)

    def _detect_schema_type_direct(self, parameters: dict) -> str:
        """
        Detect schema type directly from parameters dict without JSON serialization.
        This prevents data loss from type conversion during JSON serialization.

        FIXED: Now correctly looks for levelone arrays at parameter level, not inside metrics.
        FIXED: Check subprocess patterns first before structure validation.

        Args:
            parameters: Parameters dict from daily_metrics document

        Returns:
            'flat', 'hierarchical', 'subprocess', or 'unknown'
        """
        self.logger.debug(
            f"🔍 DIRECT SCHEMA DETECTION: Analyzing {len(parameters)} parameters"
        )

        if not isinstance(parameters, dict):
            self.logger.debug(
                f"🔍 INVALID PARAMETERS: Expected dict, got {type(parameters)}"
            )
            return "unknown"

        # EARLY SUBPROCESS DETECTION: Check parameter names first
        # This allows subprocess detection regardless of internal structure
        subprocess_range_patterns = [
            "Processes",  # Common in subprocess parameter names
            " to ",  # Range indicator
            " MB",  # Memory unit
            "+",  # Plus indicator for upper ranges
        ]

        subprocess_metric_patterns = [
            "receiver_cpu",
            "receiver_mem",
            "wpe_process_cpu",
            "wpe_process_mem",
            "wpe_web_process_cpu",
            "wpe_web_process_mem",
            # Additional production subprocess metrics
            "netflix_memory",
            "netflix_cpu",
            "wpe_network_process_cpu",
            "wpe_network_process_mem",
            "cobalt_memory",
            "cobalt_cpu",
            "mediarite_mem",
            "wpe_framework_cpu",
            "wpe_framework_mem",
        ]

        # Count matching subprocess patterns
        matching_range_params = 0
        matching_metric_params = 0

        for param_name in parameters.keys():
            # Check range patterns
            if any(pattern in param_name for pattern in subprocess_range_patterns):
                matching_range_params += 1
            # Check exact metric names
            if param_name in subprocess_metric_patterns:
                matching_metric_params += 1

        # If most parameters match either pattern, it's subprocess
        total_matches = matching_range_params + matching_metric_params
        if total_matches >= len(parameters) * 0.5:  # At least 50% match
            self.logger.debug(
                f"🔍 SUBPROCESS SCHEMA DETECTED (EARLY): Found {matching_range_params} range patterns and {matching_metric_params} metric patterns (total: {total_matches}/{len(parameters)})"
            )
            return "subprocess"

        # Continue with existing hierarchical vs flat detection
        hierarchical_details = []
        flat_details = []

        for param_key, param_value in parameters.items():
            if isinstance(param_value, dict) and "metrics" in param_value:
                metrics = param_value["metrics"]

                # FIXED: Check for hierarchical structure at parameter level (not inside metrics)
                # Look for levelone, leveltwo, etc. arrays at the same level as 'metrics'
                found_levels = []
                level_names = [
                    "levelone",
                    "leveltwo",
                    "levelthree",
                    "levelfour",
                    "levelfive",
                ]

                for level_name in level_names:
                    if level_name in param_value and isinstance(
                        param_value[level_name], list
                    ):
                        if (
                            len(param_value[level_name]) > 0
                        ):  # Only count non-empty arrays
                            found_levels.append(
                                f"{level_name}({len(param_value[level_name])})"
                            )

                if found_levels:
                    # This is hierarchical - analyze full depth recursively
                    depth_info = self._analyze_single_parameter_depth_fixed(param_value)
                    hierarchical_details.append(
                        f"{param_key}(depth:{depth_info['max_depth']}, levels:{depth_info['level_counts']})"
                    )

                    # self.logger.debug(
                    #     f"🔍 HIERARCHICAL PARAMETER DETECTED: '{param_key}' has levels: {', '.join(found_levels)}, "
                    #     f"max_depth={depth_info['max_depth']}, level_counts={depth_info['level_counts']}"
                    # )
                else:
                    # Track flat parameters for debugging
                    if isinstance(metrics, dict) and "device_reported" in metrics:
                        flat_details.append(
                            f"{param_key}(device_reported:{metrics['device_reported']})"
                        )

        # Enhanced debug logging for schema detection
        if hierarchical_details:
            # Commented out - too verbose for CloudWatch
            # self.logger.debug(
            #     f"🔍 HIERARCHICAL SCHEMA DETECTED: Found {len(hierarchical_details)} hierarchical parameters: {', '.join(hierarchical_details)}"
            # )
            return "hierarchical"

        # Check for subprocess patterns before returning flat
        if flat_details and parameters:
            self.logger.debug(
                f"🔍 FLAT SCHEMA DETECTED: Parameters with device_reported: {', '.join(flat_details)}"
            )

            # Check if this could be subprocess
            sample_param_key = next(iter(parameters.keys()))
            sample_param = parameters[sample_param_key]

            if isinstance(sample_param, dict) and "metrics" in sample_param:
                metrics = sample_param["metrics"]
                has_device_reported = (
                    "device_reported" in metrics if isinstance(metrics, dict) else False
                )
                has_level_arrays = any(
                    level_name in sample_param
                    for level_name in [
                        "levelone",
                        "leveltwo",
                        "levelthree",
                        "levelfour",
                        "levelfive",
                    ]
                )

                # Check for subprocess schema patterns
                is_subprocess = False
                if (
                    isinstance(metrics, dict)
                    and has_device_reported
                    and not has_level_arrays
                ):
                    # Check parameter names for subprocess patterns
                    subprocess_range_patterns = [
                        "Processes",  # Common in subprocess parameter names
                        " to ",  # Range indicator
                        " MB",  # Memory unit
                        "+",  # Plus indicator for upper ranges
                    ]

                    # Also check for simple subprocess metric patterns
                    subprocess_metric_patterns = [
                        "receiver_cpu",
                        "receiver_mem",
                        "wpe_process_cpu",
                        "wpe_process_mem",
                        "wpe_web_process_cpu",
                        "wpe_web_process_mem",
                        # Additional production subprocess metrics
                        "netflix_memory",
                        "netflix_cpu",
                        "wpe_network_process_cpu",
                        "wpe_network_process_mem",
                        "cobalt_memory",
                        "cobalt_cpu",
                        "mediarite_mem",
                        "wpe_framework_cpu",
                        "wpe_framework_mem",
                    ]

                    # Check if multiple parameters follow subprocess naming patterns
                    matching_range_params = 0
                    matching_metric_params = 0

                    for param_name in parameters.keys():
                        # Check range patterns
                        if any(
                            pattern in param_name
                            for pattern in subprocess_range_patterns
                        ):
                            matching_range_params += 1
                        # Check exact metric names
                        if param_name in subprocess_metric_patterns:
                            matching_metric_params += 1

                    # If most parameters match either pattern, it's likely subprocess
                    total_matches = matching_range_params + matching_metric_params
                    if total_matches >= len(parameters) * 0.5:  # At least 50% match
                        is_subprocess = True
                        self.logger.debug(
                            f"🔍 SUBPROCESS SCHEMA DETECTED: Found {matching_range_params} range patterns and {matching_metric_params} metric patterns (total: {total_matches})"
                        )

                if is_subprocess:
                    self.logger.debug(
                        f"🔍 SUBPROCESS SCHEMA CONFIRMED: Flat parameters detected (range-based or simple metrics)"
                    )
                    return "subprocess"

            # Not subprocess, return flat
            return "flat"

        else:
            self.logger.debug(
                f"🔍 SCHEMA STRUCTURE DEBUG: Parameters={list(parameters.keys())[:3]}, checking structure..."
            )
            # Log structure of first parameter for debugging
            if parameters:
                sample_key = next(iter(parameters.keys()))
                sample_value = parameters[sample_key]
                self.logger.debug(
                    f"🔍 SAMPLE PARAMETER '{sample_key}': structure={type(sample_value)}, keys={list(sample_value.keys()) if isinstance(sample_value, dict) else 'not_dict'}"
                )
                if isinstance(sample_value, dict) and "metrics" in sample_value:
                    metrics_keys = (
                        list(sample_value["metrics"].keys())
                        if isinstance(sample_value["metrics"], dict)
                        else "not_dict"
                    )
                    self.logger.debug(f"🔍 SAMPLE METRICS: keys={metrics_keys}")

            # Check for flat schema or subprocess schema (metrics objects without levels)
            if parameters:
                # Sample first parameter to check structure
                sample_param_key = next(iter(parameters.keys()))
                sample_param = parameters[sample_param_key]
                self.logger.debug(
                    f"🔍 FLAT SCHEMA CHECK: Analyzing sample parameter '{sample_param_key}', type={type(sample_param)}"
                )

                if isinstance(sample_param, dict) and "metrics" in sample_param:
                    metrics = sample_param["metrics"]
                    has_device_reported = (
                        "device_reported" in metrics
                        if isinstance(metrics, dict)
                        else False
                    )
                    # FIXED: Check for level arrays at parameter level, not metrics level
                    has_level_arrays = any(
                        level_name in sample_param
                        for level_name in [
                            "levelone",
                            "leveltwo",
                            "levelthree",
                            "levelfour",
                            "levelfive",
                        ]
                    )

                    self.logger.debug(
                        f"🔍 FLAT SCHEMA ANALYSIS: has_device_reported={has_device_reported}, has_level_arrays={has_level_arrays}, metrics_type={type(metrics)}"
                    )

                    # Check for subprocess schema: flat parameters with either range patterns or metric names
                    # Subprocess has two formats:
                    # 1. Range-based: "CPU Processes 0 to 10", "Memory Processes 50 to 100 MB"
                    # 2. Simple metrics: "receiver_cpu", "wpe_process_mem", etc.
                    is_subprocess = False
                    if (
                        isinstance(metrics, dict)
                        and has_device_reported
                        and not has_level_arrays
                    ):
                        # Check parameter names for subprocess patterns
                        subprocess_range_patterns = [
                            "Processes",  # Common in subprocess parameter names
                            " to ",  # Range indicator
                            " MB",  # Memory unit
                            "+",  # Plus indicator for upper ranges
                        ]

                        # Also check for simple subprocess metric patterns
                        subprocess_metric_patterns = [
                            "receiver_cpu",
                            "receiver_mem",
                            "wpe_process_cpu",
                            "wpe_process_mem",
                            "wpe_web_process_cpu",
                            "wpe_web_process_mem",
                            # Additional production subprocess metrics
                            "netflix_memory",
                            "netflix_cpu",
                            "wpe_network_process_cpu",
                            "wpe_network_process_mem",
                            "cobalt_memory",
                            "cobalt_cpu",
                            "mediarite_mem",
                            "wpe_framework_cpu",
                            "wpe_framework_mem",
                        ]

                        # Check if multiple parameters follow subprocess naming patterns
                        matching_range_params = 0
                        matching_metric_params = 0

                        for param_name in parameters.keys():
                            # Check range patterns
                            if any(
                                pattern in param_name
                                for pattern in subprocess_range_patterns
                            ):
                                matching_range_params += 1
                            # Check exact metric names
                            if param_name in subprocess_metric_patterns:
                                matching_metric_params += 1

                        # If most parameters match either pattern, it's likely subprocess
                        total_matches = matching_range_params + matching_metric_params
                        if total_matches >= len(parameters) * 0.5:  # At least 50% match
                            is_subprocess = True
                            self.logger.debug(
                                f"🔍 SUBPROCESS SCHEMA DETECTED: Found {matching_range_params} range patterns and {matching_metric_params} metric patterns (total: {total_matches})"
                            )

                    if is_subprocess:
                        self.logger.debug(
                            f"🔍 SUBPROCESS SCHEMA CONFIRMED: Flat parameters detected (range-based or simple metrics)"
                        )
                        return "subprocess"

                    # Flat schema has device_reported directly in metrics without level arrays
                    elif (
                        isinstance(metrics, dict)
                        and has_device_reported
                        and not has_level_arrays
                    ):
                        self.logger.debug(
                            f"🔍 FLAT SCHEMA CONFIRMED: Parameter '{sample_param_key}' has device_reported without level arrays"
                        )
                        return "flat"
                else:
                    self.logger.debug(
                        f"🔍 INVALID PARAMETER STRUCTURE: Parameter '{sample_param_key}' missing 'metrics' field or not dict"
                    )

            self.logger.warning(
                f"🔍 SCHEMA DETECTION FAILED: Could not determine schema type for parameters: {list(parameters.keys())}"
            )
            return "unknown"

    def analyze_schema_depth(self, daily_metrics_docs: List[dict]) -> dict:
        """
        Analyze hierarchical schema depth and provide detailed statistics.

        This method counts metrics at each hierarchical level and determines
        the maximum depth across all parameters for early logging and monitoring.

        Args:
            daily_metrics_docs: List of daily_metrics documents

        Returns:
            Dict with schema analysis:
            {
                'schema_type': 'flat'|'hierarchical'|'unknown',
                'total_parameters': int,
                'max_hierarchy_depth': int,
                'level_statistics': {
                    'levelone': {'count': int, 'parameters': [str]},
                    'leveltwo': {'count': int, 'parameters': [str]},
                    ...
                },
                'total_metric_paths': int,
                'complexity_score': float  # 0-1 based on depth and breadth
            }
        """
        if not daily_metrics_docs:
            return {
                "schema_type": "unknown",
                "total_parameters": 0,
                "max_hierarchy_depth": 0,
                "level_statistics": {},
                "total_metric_paths": 0,
                "complexity_score": 0.0,
            }

        self.logger.debug("🔍 SCHEMA ANALYSIS: Starting hierarchical depth analysis")

        # Detect overall schema type
        schema_type = self.detect_schema_from_documents(daily_metrics_docs)

        level_statistics = {
            "levelone": {"count": 0, "parameters": []},
            "leveltwo": {"count": 0, "parameters": []},
            "levelthree": {"count": 0, "parameters": []},
            "levelfour": {"count": 0, "parameters": []},
            "levelfive": {"count": 0, "parameters": []},
        }

        total_parameters = 0
        max_depth = 0
        total_paths = 0

        # Analyze each document for hierarchical structure
        for doc in daily_metrics_docs:
            parameters = doc.get("parameters", {})
            total_parameters += len(parameters)

            for param_key, param_value in parameters.items():
                if isinstance(param_value, dict) and "metrics" in param_value:
                    # FIXED: Count paths and analyze depth for this parameter
                    # Pass the complete parameter object, not just metrics
                    param_depth, param_paths = self._analyze_parameter_depth(
                        param_key, param_value, level_statistics
                    )
                    max_depth = max(max_depth, param_depth)
                    total_paths += param_paths

        # Calculate complexity score (0-1 based on depth and breadth)
        complexity_score = self._calculate_complexity_score(
            max_depth, total_paths, total_parameters
        )

        analysis_result = {
            "schema_type": schema_type,
            "total_parameters": total_parameters,
            "max_hierarchy_depth": max_depth,
            "level_statistics": level_statistics,
            "total_metric_paths": total_paths,
            "complexity_score": complexity_score,
        }

        self.logger.debug(
            f"🔍 SCHEMA ANALYSIS: Complete - {schema_type} schema, max_depth={max_depth}, paths={total_paths}"
        )
        return analysis_result

    def _analyze_parameter_depth(
        self, param_key: str, param_value: dict, level_stats: dict
    ) -> tuple:
        """
        FIXED: Recursively analyze depth of a single parameter.

        Now correctly analyzes level arrays at parameter level, not inside metrics.

        Args:
            param_key: Parameter name for tracking
            param_value: Complete parameter object (contains 'metrics' and level arrays)
            level_stats: Statistics dictionary to update

        Returns:
            Tuple[int, int]: (max_depth_found, total_paths_counted)
        """
        max_depth = 0
        total_paths = 1  # Count this level

        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]

        # FIXED: Look for level arrays at parameter level, not inside metrics
        for level_idx, level_name in enumerate(level_names):
            if level_name in param_value and isinstance(param_value[level_name], list):
                level_count = len(param_value[level_name])
                if level_count > 0:
                    max_depth = max(max_depth, level_idx + 1)
                    level_stats[level_name]["count"] += level_count
                    level_stats[level_name]["parameters"].append(
                        f"{param_key}({level_count})"
                    )

                    # Recursively analyze nested levels in each item
                    for item in param_value[level_name]:
                        if isinstance(item, dict) and "parameter" in item:
                            sub_param_key = (
                                f"{param_key}/{item.get('parameter', 'unknown')}"
                            )
                            # Recursively analyze this item (which may have its own level arrays)
                            sub_depth, sub_paths = self._analyze_parameter_depth(
                                sub_param_key,
                                item,  # Pass the complete item, not just metrics
                                level_stats,
                            )
                            max_depth = max(max_depth, sub_depth + level_idx + 1)
                            total_paths += sub_paths

        return max_depth, total_paths

    def _calculate_complexity_score(
        self, max_depth: int, total_paths: int, total_params: int
    ) -> float:
        """
        Calculate complexity score based on hierarchy depth and breadth.

        Args:
            max_depth: Maximum hierarchy depth found
            total_paths: Total number of metric paths
            total_params: Total number of root parameters

        Returns:
            float: Complexity score from 0.0 (simple) to 1.0 (very complex)
        """
        if max_depth == 0 and total_paths == 0:
            return 0.0

        # Depth factor (0-5 levels normalized to 0-1)
        depth_factor = min(max_depth / 5.0, 1.0)

        # Breadth factor (normalized by typical ranges)
        # 1-10 paths = low, 11-50 = medium, 51+ = high
        breadth_factor = min(total_paths / 50.0, 1.0) if total_paths > 0 else 0.0

        # Parameter density factor
        density_factor = (
            min((total_paths / max(total_params, 1)) / 10.0, 1.0)
            if total_params > 0
            else 0.0
        )

        # Weighted combination: depth is most important, then breadth, then density
        complexity = (
            (depth_factor * 0.5) + (breadth_factor * 0.3) + (density_factor * 0.2)
        )

        return min(complexity, 1.0)

    def _analyze_single_parameter_depth(self, metrics: dict) -> dict:
        """
        LEGACY METHOD: Analyze depth of a single parameter's metrics for detailed logging.

        Args:
            metrics: Metrics object to analyze

        Returns:
            Dict with depth analysis: {'max_depth': int, 'level_counts': dict}
        """
        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]
        level_counts = {}
        max_depth = 0

        for level_idx, level_name in enumerate(level_names):
            if level_name in metrics and isinstance(metrics[level_name], list):
                count = len(metrics[level_name])
                if count > 0:
                    level_counts[level_name] = count
                    max_depth = max(max_depth, level_idx + 1)

                    # Check for deeper nesting in items
                    for item in metrics[level_name]:
                        if isinstance(item, dict) and "metrics" in item:
                            sub_analysis = self._analyze_single_parameter_depth(
                                item["metrics"]
                            )
                            if sub_analysis["max_depth"] > 0:
                                max_depth = max(
                                    max_depth, sub_analysis["max_depth"] + level_idx + 1
                                )
                                # Merge sub-level counts
                                for sub_level, sub_count in sub_analysis[
                                    "level_counts"
                                ].items():
                                    level_counts[sub_level] = (
                                        level_counts.get(sub_level, 0) + sub_count
                                    )

        return {"max_depth": max_depth, "level_counts": level_counts}

    def _analyze_single_parameter_depth_fixed(self, param_value: dict) -> dict:
        """
        FIXED VERSION: Analyze depth of a single parameter for detailed logging.

        Correctly looks for level arrays at parameter level, not inside metrics.

        Args:
            param_value: Complete parameter object (contains 'metrics' and level arrays)

        Returns:
            Dict with depth analysis: {'max_depth': int, 'level_counts': dict}
        """
        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]
        level_counts = {}
        max_depth = 0

        # Recursively analyze starting from parameter level
        def analyze_level(level_data, current_depth=0, level_name_idx=0):
            nonlocal max_depth, level_counts

            if level_name_idx >= len(level_names):
                return  # Max levels reached

            level_name = level_names[level_name_idx]

            # Check if this level exists and has items
            if level_name in level_data and isinstance(level_data[level_name], list):
                count = len(level_data[level_name])
                if count > 0:
                    level_counts[level_name] = level_counts.get(level_name, 0) + count
                    max_depth = max(max_depth, current_depth + 1)

                    # Recursively analyze each item in this level
                    for item in level_data[level_name]:
                        if isinstance(item, dict) and "parameter" in item:
                            # Continue analyzing deeper levels
                            analyze_level(item, current_depth + 1, level_name_idx + 1)

        # Start analysis from the parameter level
        analyze_level(param_value, 0, 0)

        return {"max_depth": max_depth, "level_counts": level_counts}

    def flatten_hierarchical_data(self, daily_metrics_docs: List[dict]) -> pd.DataFrame:
        """
        Flatten hierarchical parameters into a processable DataFrame.

        Handles the new schema where levels are arrays within metrics objects.
        This implements the "Flatten" part of the "Flatten-Process-Reconstruct" pattern.

        Input: List of daily_metrics documents with hierarchical structure
        Output: Flat DataFrame with metric_path, device_reported, and metadata

        Args:
            daily_metrics_docs: List of daily_metrics documents

        Returns:
            pd.DataFrame: Flattened data with columns:
                - metric_path: Hierarchical path (e.g., "speedtest/ipv4/download")
                - metric_level: Depth in hierarchy (0, 1, 2, etc.)
                - metric_name: Name of this metric level
                - device_reported: Device count for this metric
                - total_reported: Total count for this metric
                - metrics_percentage: Percentage for this metric
                - version: Firmware version (imageName)
                - metrics_date: Date of metrics
                - partner: Partner information
                - feature: Feature type
                - xconf_group: Group information
                - rdk_type: RDK type
        """
        if not daily_metrics_docs:
            self.logger.warning(
                "Empty daily_metrics_docs provided for hierarchical flattening"
            )
            return pd.DataFrame()

        import time as _time
        _t_flatten_start = _time.time()
        
        # Quick schema analysis for entry point logging
        schema_preview = self.analyze_schema_depth(daily_metrics_docs)

        self.logger.info(
            f"🔧 FLATTENING START: Processing {len(daily_metrics_docs)} documents with "
            f"{schema_preview['schema_type']} schema (max_depth: {schema_preview['max_hierarchy_depth']}, "
            f"total_paths: {schema_preview['total_metric_paths']})"
        )

        if (
            schema_preview["schema_type"] == "hierarchical"
            and schema_preview["max_hierarchy_depth"] > 0
        ):
            level_info = []
            for level_name, stats in schema_preview["level_statistics"].items():
                if stats["count"] > 0:
                    level_info.append(f"{level_name}:{stats['count']}")
            if level_info:
                self.logger.debug(f"🔧 FLATTENING LEVELS: {' | '.join(level_info)}")

        flattened_rows = []

        for doc in daily_metrics_docs:
            base_info = {
                "version": doc.get("attributes", {}).get("imageName"),
                "metrics_date": doc.get("metrics_date"),
                "partner": doc.get("attributes", {}).get("partner"),
                "feature": doc.get("feature"),
                "xconf_group": doc.get("xconf_group"),
                "rdk_type": doc.get("rdk_type"),
            }

            # Process each parameter in the document
            parameters = doc.get("parameters", {})
            for param_key, param_value in parameters.items():
                if isinstance(param_value, dict) and "metrics" in param_value:
                    # FIXED: Pass the complete parameter object for hierarchical processing
                    self._flatten_parameter_node(
                        param_key=param_key,
                        param_value=param_value,
                        base_info=base_info,
                        rows=flattened_rows,
                        path=[str(param_key)],
                        level=0,
                    )

        if flattened_rows:
            _t_df_create_start = _time.time()
            flattened_df = pd.DataFrame(flattened_rows)
            _t_df_create = _time.time() - _t_df_create_start
            _t_flatten_total = _time.time() - _t_flatten_start

            # Enhanced completion logging with hierarchy analysis
            unique_paths = flattened_df["metric_path"].nunique()
            max_level_achieved = int(flattened_df["metric_level"].max())
            level_distribution = (
                flattened_df["metric_level"].value_counts().sort_index().to_dict()
            )

            self.logger.info(
                f"[PERF_TIMING] flatten_hierarchical: total={_t_flatten_total:.2f}s, "
                f"df_create={_t_df_create:.2f}s, rows={len(flattened_rows)}, docs={len(daily_metrics_docs)}"
            )
            self.logger.info(
                f"🔧 FLATTENING COMPLETE: {len(flattened_df)} rows → {unique_paths} unique paths, "
                f"max_depth_achieved: {max_level_achieved}, "
                f"level_distribution: {level_distribution}"
            )

            # Performance insight based on complexity
            if max_level_achieved >= 4:
                self.logger.info(
                    f"🔧 DEEP HIERARCHY: Processed {max_level_achieved}-level hierarchy successfully"
                )
            elif unique_paths > 100:
                self.logger.info(
                    f"🔧 WIDE HIERARCHY: Processed {unique_paths} metric paths efficiently"
                )

            return flattened_df
        else:
            self.logger.warning(
                "🔧 FLATTENING FAILED: No data flattened from hierarchical documents"
            )
            return pd.DataFrame()

    # Polars optimization method has been removed - use flatten_hierarchical_data() instead

    def _flatten_parameter_node(
        self,
        param_key: str,
        param_value: dict,
        base_info: dict,
        rows: list,
        path: list,
        level: int,
    ):
        """
        FIXED: Recursively flatten a parameter node and its nested levels.

        CORRECTED SCHEMA: levelone/leveltwo arrays are at parameter level, not inside metrics.
        Each array item has 'parameter' and 'metrics' fields.

        Args:
            param_key: Key name of the current parameter
            param_value: Complete parameter object (contains 'metrics' and level arrays)
            base_info: Base document information (version, date, etc.)
            rows: List to append flattened rows to
            path: Current hierarchical path (list of parameter names)
            level: Current depth level (0-based)
        """
        try:
            # Extract metrics from parameter value
            metrics = param_value.get("metrics", {})

            # Construct row directly to avoid expensive dict.copy() and update() operations
            # This provides a 2-3x speedup in deep hierarchies
            rows.append({
                "version": base_info.get("version"),
                "metrics_date": base_info.get("metrics_date"),
                "partner": base_info.get("partner"),
                "feature": base_info.get("feature"),
                "xconf_group": base_info.get("xconf_group"),
                "rdk_type": base_info.get("rdk_type"),
                "metric_path": "/".join(str(p) for p in path),
                "metric_path_components": list(path),
                "metric_level": level,
                "metric_name": param_key,
                "device_reported": metrics.get("device_reported", 0),
                "total_reported": metrics.get("total_reported", 0),
                "metrics_percentage": metrics.get("metrics_percentage", 0.0),
                "metrics_average": metrics.get("metrics_average", 0.0),
                "metrics_sum": metrics.get("metrics_sum", 0.0),
            })

            # FIXED: Process nested levels at parameter level (not inside metrics)
            level_names = [
                "levelone",
                "leveltwo",
                "levelthree",
                "levelfour",
                "levelfive",
            ]

            for level_idx, level_name in enumerate(level_names):
                if level_name in param_value and isinstance(
                    param_value[level_name], list
                ):
                    # self.logger.debug(
                    #     f"🔧 PROCESSING LEVEL: {level_name} for {'/'.join(str(p) for p in path)} with {len(param_value[level_name])} items"
                    # )

                    # Each level is an array of objects with 'parameter' and 'metrics'
                    for item in param_value[level_name]:
                        if (
                            isinstance(item, dict)
                            and "parameter" in item
                            and "metrics" in item
                        ):
                            # Convert parameter to string if it's not already (handles integer error codes)
                            sub_param = str(item["parameter"])
                            sub_path = path + [sub_param]

                            # Recursively process this sub-parameter
                            # Pass the complete item (which may have its own level arrays)
                            self._flatten_parameter_node(
                                param_key=sub_param,
                                param_value=item,
                                base_info=base_info,
                                rows=rows,
                                path=sub_path,
                                level=level + 1,
                            )
                        else:
                            self.logger.warning(
                                f"Invalid item structure in {level_name} for path {'/'.join(str(p) for p in path)}: "
                                f"expected 'parameter' and 'metrics' fields, got: {list(item.keys()) if isinstance(item, dict) else type(item)}"
                            )

        except Exception as e:
            self.logger.error(
                f"Error flattening parameter node {'/'.join(str(p) for p in path)}: {e}"
            )
            # Continue processing other nodes even if one fails

    def _flatten_metrics_node(
        self,
        param_name: str,
        metrics: dict,
        base_info: dict,
        rows: list,
        path: list,
        level: int,
    ):
        """
        LEGACY METHOD: Recursively flatten a metrics node and its nested levels.

        Kept for backward compatibility. New code should use _flatten_parameter_node.

        Args:
            param_name: Name of the current parameter
            metrics: Metrics object containing data and potential nested levels
            base_info: Base document information (version, date, etc.)
            rows: List to append flattened rows to
            path: Current hierarchical path (list of parameter names)
            level: Current depth level (0-based)
        """
        try:
            # Add current level metrics to flattened data
            row = base_info.copy()
            row.update(
                {
                    "metric_path": "/".join(str(p) for p in path),
                    "metric_path_components": list(path),
                    "metric_level": level,
                    "metric_name": param_name,
                    "device_reported": metrics.get("device_reported", 0),
                    "total_reported": metrics.get("total_reported", 0),
                    "metrics_percentage": metrics.get("metrics_percentage", 0.0),
                    "metrics_average": metrics.get("metrics_average", 0.0),
                    "metrics_sum": metrics.get("metrics_sum", 0.0),
                }
            )
            rows.append(row)

            # Process nested levels (levelone through levelfive)
            level_names = [
                "levelone",
                "leveltwo",
                "levelthree",
                "levelfour",
                "levelfive",
            ]

            for level_idx, level_name in enumerate(level_names):
                if level_name in metrics and isinstance(metrics[level_name], list):
                    # Each level is an array of objects with 'parameter' and 'metrics'
                    for item in metrics[level_name]:
                        if (
                            isinstance(item, dict)
                            and "parameter" in item
                            and "metrics" in item
                        ):
                            sub_param = item["parameter"]
                            sub_metrics = item["metrics"]
                            sub_path = path + [sub_param]

                            # Recursively process this sub-metric
                            self._flatten_metrics_node(
                                param_name=sub_param,
                                metrics=sub_metrics,
                                base_info=base_info,
                                rows=rows,
                                path=sub_path,
                                level=level + 1,
                            )
                        else:
                            self.logger.warning(
                                f"Invalid item structure in {level_name} for path {'/'.join(str(p) for p in path)}: "
                                f"expected 'parameter' and 'metrics' fields"
                            )

        except Exception as e:
            self.logger.error(
                f"Error flattening metrics node {'/'.join(str(p) for p in path)}: {e}"
            )
            # Continue processing other nodes even if one fails

    def prune_empty_branches(self, parameters: dict, min_device_count: int = 0) -> dict:
        """
        Remove branches with no meaningful data before processing.

        Handles new schema where levels are arrays within metrics objects.
        This optimization improves performance by eliminating empty or low-data branches.

        Args:
            parameters: Parameters object from daily_metrics document
            min_device_count: Minimum device count to keep a branch (default: 0)

        Returns:
            dict: Pruned parameters object
        """
        if not isinstance(parameters, dict):
            return parameters

        pruned = {}
        pruned_count = 0
        total_count = 0

        for key, value in parameters.items():
            total_count += 1

            if isinstance(value, dict) and "metrics" in value:
                metrics = value["metrics"]

                # Check device count threshold for this level
                device_count = metrics.get("device_reported", 0)

                # Ensure device_count is numeric for comparison
                try:
                    device_count = int(device_count) if device_count is not None else 0
                except (ValueError, TypeError):
                    device_count = 0

                if device_count > min_device_count:
                    # Keep this branch, but prune its nested levels
                    pruned_value = value.copy()
                    pruned_value["metrics"] = self._prune_metrics_levels(
                        metrics.copy(), min_device_count
                    )

                    # Prune levelone array if it exists
                    if "levelone" in pruned_value and isinstance(
                        pruned_value["levelone"], list
                    ):
                        pruned_levelone = []
                        for item in pruned_value["levelone"]:
                            if isinstance(item, dict) and "metrics" in item:
                                item_device_count = item["metrics"].get(
                                    "device_reported", 0
                                )
                                # Ensure item_device_count is numeric for comparison
                                try:
                                    item_device_count = (
                                        int(item_device_count)
                                        if item_device_count is not None
                                        else 0
                                    )
                                except (ValueError, TypeError):
                                    item_device_count = 0
                                if item_device_count > min_device_count:
                                    pruned_levelone.append(item)
                        pruned_value["levelone"] = pruned_levelone

                    # Only keep if there's still data after pruning
                    final_device_count = pruned_value["metrics"].get(
                        "device_reported", 0
                    )
                    # Ensure final_device_count is numeric for comparison
                    try:
                        final_device_count = (
                            int(final_device_count)
                            if final_device_count is not None
                            else 0
                        )
                    except (ValueError, TypeError):
                        final_device_count = 0
                    if (
                        final_device_count > min_device_count
                        or len(pruned_value.get("levelone", [])) > 0
                    ):
                        pruned[key] = pruned_value
                    else:
                        pruned_count += 1
                        self.logger.debug(
                            f"Pruned parameter '{key}' - no meaningful data after nested pruning"
                        )
                else:
                    pruned_count += 1
                    self.logger.debug(
                        f"Pruned parameter '{key}' - device count {device_count} <= {min_device_count}"
                    )
            else:
                # Keep non-metrics parameters as-is
                pruned[key] = value

        if pruned_count > 0:
            self.logger.debug(
                f"Pruned {pruned_count}/{total_count} parameters (min_device_count={min_device_count})"
            )

        return pruned

    def _prune_metrics_levels(self, metrics: dict, min_device_count: int) -> dict:
        """
        Recursively prune levels within a metrics object.

        Args:
            metrics: Metrics object that may contain level arrays
            min_device_count: Minimum device count threshold

        Returns:
            dict: Pruned metrics object
        """
        pruned_metrics = metrics.copy()
        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]

        for level_name in level_names:
            if level_name in pruned_metrics and isinstance(
                pruned_metrics[level_name], list
            ):
                pruned_level = []

                # Process each item in this level's array
                for item in pruned_metrics[level_name]:
                    if isinstance(item, dict) and "metrics" in item:
                        item_metrics = item["metrics"]
                        item_device_count = item_metrics.get("device_reported", 0)

                        if item_device_count > min_device_count:
                            # Recursively prune this item's nested levels
                            pruned_item = item.copy()
                            pruned_item["metrics"] = self._prune_metrics_levels(
                                item_metrics.copy(), min_device_count
                            )

                            # Keep if still has meaningful data
                            if pruned_item["metrics"].get(
                                "device_reported", 0
                            ) > min_device_count or self._has_meaningful_nested_data(
                                pruned_item["metrics"]
                            ):
                                pruned_level.append(pruned_item)

                # Update or remove this level based on remaining items
                if pruned_level:
                    pruned_metrics[level_name] = pruned_level
                else:
                    # Remove empty level array
                    pruned_metrics.pop(level_name, None)

        return pruned_metrics

    def _has_meaningful_nested_data(self, metrics: dict) -> bool:
        """
        Check if metrics object has meaningful nested data in any level.

        Args:
            metrics: Metrics object to check

        Returns:
            bool: True if any nested level has meaningful data
        """
        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]

        for level_name in level_names:
            if level_name in metrics and isinstance(metrics[level_name], list):
                for item in metrics[level_name]:
                    if isinstance(item, dict) and "metrics" in item:
                        item_device_count = item["metrics"].get("device_reported", 0)
                        if item_device_count > 0:
                            return True
                        # Recursively check nested levels
                        if self._has_meaningful_nested_data(item["metrics"]):
                            return True

        return False

    def build_hierarchical_parameters(
        self, results_df: pd.DataFrame, vtc_entry: dict
    ) -> dict:
        """
        Build hierarchical parameters matching the new ATA schema.
        Each level (levelone, leveltwo, etc.) is an array within metrics.

        NEW SCHEMA IMPLEMENTATION: This method reconstructs the hierarchical structure
        from flattened analysis results, building arrays for levelone through levelfive.

        Args:
            results_df: DataFrame with flattened analysis results containing metric_path and decisions
            vtc_entry: VTC entry with run metadata

        Returns:
            Dict: Hierarchical parameters structure for ATA result document
        """
        if results_df.empty:
            self.logger.warning(
                "Empty results_df provided for hierarchical parameter building"
            )
            return {}

        self.logger.debug(
            f"Building hierarchical parameters from {len(results_df)} flattened results"
        )

        # Convert DataFrame to list of dicts for compatibility with existing logic
        analysis_params_list = results_df.to_dict("records")

        # 🏗️ HIERARCHICAL_FIX: Apply hierarchical reconstruction for speed_test feature
        # Check if this is speed_test data that needs hierarchical reconstruction
        feature = vtc_entry.get("feature", "")

        # Debug log to see what's in vtc_entry
        self.logger.info(
            f"🏗️ HIERARCHICAL_FIX DEBUG: vtc_entry keys: {list(vtc_entry.keys())}"
        )
        self.logger.info(
            f"🏗️ HIERARCHICAL_FIX DEBUG: feature from vtc_entry: '{feature}'"
        )

        # Check for speed_test or web_config markers in the analysis parameters
        should_reconstruct = False
        if feature == "speed_test" or any(
            "speedtest" in str(param.get("marker", "")).lower()
            or any(
                keyword in str(param.get("marker", "")).lower()
                for keyword in ["ipv4", "ipv6", "cbr", "e6k", "vcmts", "xer10"]
            )
            for param in analysis_params_list
        ):
            should_reconstruct = True

        # Also check for web_config feature
        if feature == "web_config":
            should_reconstruct = True

        self.logger.info(
            f"🏗️ HIERARCHICAL_FIX DEBUG: should_reconstruct: {should_reconstruct}"
        )
        if analysis_params_list and len(analysis_params_list) > 0:
            sample_param = analysis_params_list[0]
            self.logger.debug(
                f"🏗️ HIERARCHICAL_FIX DEBUG: sample parameter keys: {list(sample_param.keys())}"
            )
            self.logger.debug(
                f"🏗️ HIERARCHICAL_FIX DEBUG: sample parameter marker: {sample_param.get('marker', 'N/A')}"
            )

        if should_reconstruct:
            self.logger.debug(
                "🏗️ HIERARCHICAL_FIX: Applying hierarchical reconstruction in build_hierarchical_parameters"
            )
            try:
                if feature == "speed_test":
                    # Use universal schema module for speed_test
                    self.logger.info(
                        "🚀 Speed_test using UNIVERSAL schema module in SchemaTransformer"
                    )

                    from shared.ATA.schema.hierarchy_builder import HierarchyBuilder
                    from shared.ATA.schema.hierarchy_consolidator import (
                        HierarchyConsolidator,
                    )
                    from shared.ATA.schema.smart_hierarchy_fixer import (
                        SmartHierarchyFixer,
                    )

                    # Build hierarchy
                    builder = HierarchyBuilder(feature=feature)
                    hierarchical_params = builder.build_hierarchy(analysis_params_list)

                    if hierarchical_params:
                        # Apply smart hierarchy fixer for semantic ordering
                        fixer = SmartHierarchyFixer(logger=self.logger)
                        fixed_params = fixer.detect_and_fix(hierarchical_params)

                        # Apply hierarchy consolidator to remove duplicates
                        consolidator = HierarchyConsolidator(logger=self.logger)
                        hierarchical_params = consolidator.consolidate(fixed_params)

                        self.logger.info(
                            f"✅ Speed_test: Applied universal schema processing (builder → fixer → consolidator)"
                        )
                        self.logger.debug(
                            f"🏗️ HIERARCHICAL_FIX: Successfully reconstructed {len(hierarchical_params)} hierarchical parameters"
                        )
                        return hierarchical_params
                    else:
                        self.logger.warning(
                            "🏗️ HIERARCHICAL_FIX: Reconstruction returned empty result, falling back to original logic"
                        )
                else:
                    # Try to use hierarchical processor for other features (may not exist)
                    from shared.ATA.orchestration.hierarchical_processor import (
                        get_hierarchical_processor,
                    )

                    processor = get_hierarchical_processor(feature, logger=self.logger)

                    # Reconstruct using unified processor
                    hierarchical_result = processor.reconstruct_hierarchical_result(
                        results_df, vtc_entry, feature=feature
                    )
                    hierarchical_params = hierarchical_result.get("parameters", {})

                    if hierarchical_params:
                        self.logger.debug(
                            f"🏗️ HIERARCHICAL_FIX: Successfully reconstructed {len(hierarchical_params)} hierarchical parameters"
                        )
                        return hierarchical_params
                    else:
                        self.logger.warning(
                            "🏗️ HIERARCHICAL_FIX: Reconstruction returned empty result, falling back to original logic"
                        )
            except Exception as e:
                self.logger.error(
                    f"🏗️ HIERARCHICAL_FIX: Error during reconstruction: {e}, falling back to original logic"
                )

        # Original logic for non-speed_test or fallback cases
        # Group results by their metric paths
        path_results = {}
        for _, row in results_df.iterrows():
            metric_path = row.get("metric_path", "unknown")
            path_results[metric_path] = row.to_dict()

        # Build hierarchical structure starting from root levels
        parameters = {}

        # Find all root-level paths (no '/' in path)
        root_paths = [path for path in path_results.keys() if "/" not in path]

        for root_path in root_paths:
            result = path_results[root_path]
            parameters[root_path] = self._build_metric_node(
                result_row=result, all_results=path_results, current_path=root_path
            )

        self.logger.debug(
            f"Built hierarchical parameters for {len(parameters)} root metrics"
        )
        return parameters

    def _build_metric_node(
        self, result_row: dict, all_results: dict, current_path: str
    ) -> dict:
        """
        Build a metric node with nested levels as arrays.
        FIXED: Matches new ATA schema where levelone/leveltwo are arrays as SIBLINGS to metrics.

        Args:
            result_row: Analysis result for this metric path
            all_results: All results indexed by metric_path
            current_path: Current hierarchical path

        Returns:
            Dict: Metric node with level arrays as siblings to metrics
        """
        # Build base metrics for this node with proper data types for DocumentDB
        metrics = {
            "base_device_count": int(result_row.get("base_device_count", 0)),
            "compare_device_count": int(result_row.get("compare_device_count", 0)),
            "base_total_reported": int(result_row.get("base_total_reported", 0)),
            "compare_total_reported": int(
                result_row.get("compare_total_reported", 0)
            ),
            "metrics_percentage": round(
                float(result_row.get("metrics_percentage", 0.0)), 4
            ),
            "base_percentage": round(float(result_row.get("base_percentage", 0.0)), 4),
            "compare_percentage": round(
                float(result_row.get("compare_percentage", 0.0)), 4
            ),
            "base_moving_average": round(
                float(result_row.get("base_moving_average", 0.0)), 4
            ),
            "base_standard_deviation": round(
                float(result_row.get("base_standard_deviation", 0.0)), 4
            ),
            "decision": result_row.get("decision", "Go"),
            "tickets": result_row.get("tickets", "n/a"),
            # Additional fields for API compatibility
            "moving_average": round(float(result_row.get("moving_average", 0.0)), 4),
            "std_dev": round(float(result_row.get("std_dev", 0.0)), 4),
            "difference": round(float(result_row.get("difference", 0.0)), 4),
            # Impact score field for all_issues_error_compare feature
            "impact_score": round(float(result_row.get("impact_score", 0.0)), 2),
        }

        # Include percentile fields when present in flattened results
        percentile_keys = [
            "base_25_percentile",
            "base_50_percentile",
            "base_75_percentile",
            "base_90_percentile",
            "base_95_percentile",
            "base_99_percentile",
            "compare_25_percentile",
            "compare_50_percentile",
            "compare_75_percentile",
            "compare_90_percentile",
            "compare_95_percentile",
            "compare_99_percentile",
        ]
        for k in percentile_keys:
            if k in result_row:
                try:
                    metrics[k] = round(float(result_row.get(k, 0.0)), 4)
                except (TypeError, ValueError):
                    metrics[k] = 0.0

        # Initialize node with metrics
        node = {"metrics": metrics}

        # Find and build children for this path
        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]
        current_level = current_path.count("/")  # 0 for root, 1 for level one, etc.

        if current_level < len(level_names):
            level_name = level_names[current_level]
            children = []

            # Find all direct children of this path
            for path, child_result in all_results.items():
                if (
                    path.startswith(current_path + "/")
                    and path.count("/") == current_level + 1
                ):
                    child_name = path.split("/")[-1]  # Get the last part of the path

                    # Recursively build child node
                    child_node_data = self._build_metric_node(
                        result_row=child_result,
                        all_results=all_results,
                        current_path=path,
                    )

                    # Build child structure with metrics and any sub-levels
                    child_node = {
                        "parameter": child_name,
                        "metrics": child_node_data["metrics"],
                    }

                    # Add any sub-levels from the child to maintain hierarchy
                    for sub_level in level_names:
                        if sub_level in child_node_data:
                            child_node[sub_level] = child_node_data[sub_level]

                    children.append(child_node)

            # Add children array as SIBLING to metrics (not inside!)
            if children:
                node[level_name] = children
                self.logger.debug(
                    f"Added {len(children)} children to {level_name} for path '{current_path}'"
                )

        return node

    def build_hierarchical_result(
        self, results_df: pd.DataFrame, vtc_entry: dict, sample_daily_metrics_doc: dict
    ) -> dict:
        """
        Build complete ATA result document with hierarchical parameters.

        This is the main entry point for creating hierarchical ATA results,
        combining the hierarchical parameters with proper document structure.

        Args:
            results_df: DataFrame with flattened analysis results
            vtc_entry: VTC entry with run information
            sample_daily_metrics_doc: Sample document for metadata

        Returns:
            Dict: Complete ATA result document ready for storage
        """
        if results_df.empty:
            self.logger.warning(
                "Empty results_df provided for hierarchical result building"
            )
            return self._create_empty_hierarchical_result(
                vtc_entry, sample_daily_metrics_doc
            )

        self.logger.debug(
            f"Building hierarchical result from {len(results_df)} analysis results"
        )

        # Build hierarchical parameters from flattened results
        parameters = self.build_hierarchical_parameters(results_df, vtc_entry)

        # Calculate aggregate device counts from root-level results only
        root_level_results = results_df[results_df["metric_level"] == 0]
        base_total = (
            int(root_level_results["base_device_count"].sum())
            if not root_level_results.empty
            else 0
        )
        compare_total = (
            int(root_level_results["compare_device_count"].sum())
            if not root_level_results.empty
            else 0
        )

        # Build attributes using existing method
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=base_total,
            compare_total_count=compare_total,
            sample_daily_metrics_doc=sample_daily_metrics_doc,
        )

        # Create final document using existing method
        result_doc = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc=sample_daily_metrics_doc,
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=parameters,
            analysis_date=vtc_entry.get("compare_date"),
        )

        # Add hierarchical metadata
        result_doc["hierarchical_metadata"] = {
            "schema_type": "hierarchical",
            "total_metric_paths": len(results_df),
            "max_hierarchy_level": int(results_df["metric_level"].max())
            if not results_df.empty
            else 0,
            "root_parameters": len(parameters),
            "schema_version": ATAResultSchema.SCHEMA_VERSION,
        }

        self.logger.info(
            f"Built hierarchical result document with {len(parameters)} root parameters, "
            f"max level: {result_doc['hierarchical_metadata']['max_hierarchy_level']}"
        )

        return result_doc

    def create_error_hierarchical_result(
        self, vtc_entry: dict, error_info: dict, sample_daily_metrics_doc: dict = None
    ) -> dict:
        """
        Create a hierarchical result document for error cases.

        Args:
            vtc_entry: VTC entry information
            error_info: Error information with error message and context
            sample_daily_metrics_doc: Optional sample document for metadata

        Returns:
            Dict: Error ATA result document with hierarchical structure
        """
        # Create sample document if not provided
        if not sample_daily_metrics_doc:
            sample_daily_metrics_doc = self._create_sample_document_for_error(vtc_entry)

        # Create error attributes
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=0,
            compare_total_count=0,
            sample_daily_metrics_doc=sample_daily_metrics_doc,
        )

        # Create error parameters with "No Go" decision
        error_metric_path = error_info.get("metric_path", "error_metric")
        parameters = {
            error_metric_path: {
                "metrics": {
                    "base_device_count": 0,
                    "compare_device_count": 0,
                    "metrics_percentage": 0.0,
                    "base_percentage": 0.0,
                    "compare_percentage": 0.0,
                    "base_moving_average": 0.0,
                    "base_standard_deviation": 0.0,
                    "decision": "No Go",
                    "tickets": "n/a",
                    "moving_average": 0.0,
                    "std_dev": 0.0,
                    "difference": 0.0,
                    "impact_score": 0.0,
                    "error_message": error_info.get("error", "Unknown error"),
                    "processing_status": "failed",
                }
            }
        }

        # Create document with error structure
        result_doc = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc=sample_daily_metrics_doc,
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=parameters,
            analysis_date=vtc_entry.get("compare_date"),
        )

        # Add hierarchical error metadata
        result_doc["hierarchical_metadata"] = {
            "schema_type": "hierarchical",
            "total_metric_paths": 1,
            "max_hierarchy_level": 0,
            "root_parameters": 1,
            "schema_version": ATAResultSchema.SCHEMA_VERSION,
            "error_result": True,
            "error_info": error_info,
        }

        # Mark document as error result
        result_doc["processing_status"] = "failed"
        result_doc["error_message"] = error_info.get("error", "Unknown error")

        self.logger.warning(
            f"Created error hierarchical result: {error_info.get('error', 'Unknown error')}"
        )

        return result_doc

    def build_partial_hierarchical_result(
        self,
        successful_results: pd.DataFrame,
        failed_paths: List[Dict],
        vtc_entry: dict,
        sample_daily_metrics_doc: dict,
    ) -> dict:
        """
        Build a hierarchical result document with both successful and failed metric paths.

        This method handles cases where some metric paths succeeded while others failed,
        creating a comprehensive result that includes both success and error information.

        Args:
            successful_results: DataFrame with successful analysis results
            failed_paths: List of failed metric paths with error information
            vtc_entry: VTC entry information
            sample_daily_metrics_doc: Sample document for metadata

        Returns:
            Dict: Partial ATA result document with mixed success/error status
        """
        # Start with successful results if any
        if not successful_results.empty:
            result_doc = self.build_hierarchical_result(
                successful_results, vtc_entry, sample_daily_metrics_doc
            )
        else:
            # Create empty result as base
            result_doc = self._create_empty_hierarchical_result(
                vtc_entry, sample_daily_metrics_doc
            )

        # Add failed paths to parameters with error status
        parameters = result_doc.get("parameters", {})

        for failed_path in failed_paths:
            metric_path = failed_path.get("metric_path", "unknown_failed_metric")
            error_message = failed_path.get("error", "Unknown error")

            # Add error metric to parameters
            parameters[f"{metric_path}_error"] = {
                "metrics": {
                    "base_device_count": 0,
                    "compare_device_count": 0,
                    "metrics_percentage": 0.0,
                    "base_percentage": 0.0,
                    "compare_percentage": 0.0,
                    "base_moving_average": 0.0,
                    "base_standard_deviation": 0.0,
                    "decision": "No Go",
                    "tickets": "n/a",
                    "moving_average": 0.0,
                    "std_dev": 0.0,
                    "difference": 0.0,
                    "impact_score": 0.0,
                    "error_message": error_message,
                    "processing_status": "failed",
                    "original_metric_path": metric_path,
                }
            }

        # Update document with mixed parameters
        result_doc["parameters"] = parameters

        # Update hierarchical metadata for partial result
        hierarchical_metadata = result_doc.get("hierarchical_metadata", {})
        hierarchical_metadata.update(
            {
                "partial_result": True,
                "successful_paths": len(successful_results)
                if not successful_results.empty
                else 0,
                "failed_paths": len(failed_paths),
                "total_paths_attempted": len(successful_results) + len(failed_paths)
                if not successful_results.empty
                else len(failed_paths),
                "success_rate": (
                    len(successful_results)
                    / (len(successful_results) + len(failed_paths))
                )
                * 100
                if not successful_results.empty
                else 0.0,
            }
        )
        result_doc["hierarchical_metadata"] = hierarchical_metadata

        # Add overall processing status
        if successful_results.empty:
            result_doc["processing_status"] = "failed"
            result_doc["overall_decision"] = "No Go"
        else:
            result_doc["processing_status"] = "partial_success"
            # Calculate overall decision from successful results
            result_doc["overall_decision"] = self._calculate_overall_decision(
                successful_results
            )

        self.logger.info(
            f"Built partial hierarchical result: {len(successful_results)} successful, "
            f"{len(failed_paths)} failed paths"
        )

        return result_doc

    def _calculate_overall_decision(self, results_df: pd.DataFrame) -> str:
        """
        Calculate overall decision from multiple metric results.

        Uses conservative approach: if any metric says "No Go", overall is "No Go".

        Args:
            results_df: DataFrame with analysis results containing decisions

        Returns:
            str: Overall decision ("Go" or "No Go")
        """
        if results_df.empty:
            return "No Go"

        # Check if any result has "No Go" decision
        decisions = results_df.get("decision", pd.Series(["Go"] * len(results_df)))
        no_go_count = sum(
            1
            for decision in decisions
            if str(decision).lower() in ["no go", "no_go", "nogo"]
        )

        if no_go_count > 0:
            self.logger.info(
                f"Overall decision: No Go ({no_go_count}/{len(decisions)} metrics failed)"
            )
            return "No Go"
        else:
            self.logger.info(
                f"Overall decision: Go (all {len(decisions)} metrics passed)"
            )
            return "Go"

    def _create_sample_document_for_error(self, vtc_entry: dict) -> dict:
        """
        Create a minimal sample document for error cases when no real sample is available.

        Args:
            vtc_entry: VTC entry information

        Returns:
            Dict: Minimal sample document
        """
        from datetime import datetime

        return {
            "created_date": datetime.now(),
            "timestamp": int(datetime.now().timestamp() * 1000),
            "rdk_type": vtc_entry.get("platform", "unknown"),
            "xconf_group": vtc_entry.get("current_penetration", "unknown"),
            "tenant_id": "comcast",
            "feature": vtc_entry.get("feature", "unknown"),
            "metrics_date": datetime.now(),
            "attributes": {
                "imageName": vtc_entry.get("base_version", "unknown"),
                "partner": vtc_entry.get("partner", "unknown"),
            },
        }

    def _create_empty_hierarchical_result(
        self, vtc_entry: dict, sample_daily_metrics_doc: dict
    ) -> dict:
        """
        Create an empty hierarchical result document when no data is available.

        Args:
            vtc_entry: VTC entry information
            sample_daily_metrics_doc: Sample document for metadata

        Returns:
            Dict: Empty ATA result document
        """
        # Create minimal attributes
        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=0,
            compare_total_count=0,
            sample_daily_metrics_doc=sample_daily_metrics_doc,
        )

        # Create empty parameters
        parameters = {}

        # Create document with empty structure
        result_doc = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc=sample_daily_metrics_doc,
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=parameters,
            analysis_date=vtc_entry.get("compare_date"),
        )

        # Add hierarchical metadata for empty result
        result_doc["hierarchical_metadata"] = {
            "schema_type": "hierarchical",
            "total_metric_paths": 0,
            "max_hierarchy_level": 0,
            "root_parameters": 0,
            "schema_version": ATAResultSchema.SCHEMA_VERSION,
            "empty_result": True,
            "empty_reason": "No analysis results available",
        }

        return result_doc

    def build_hierarchical_parameters_legacy(
        self, flattened_results: Union[List[Dict], Dict], original_docs: List[dict]
    ) -> Dict[str, Any]:
        """
        LEGACY METHOD: Reconstruct hierarchical parameters from flattened analysis results.

        This method is kept for backward compatibility with existing code that may
        still use the old parameter format. New code should use build_hierarchical_parameters().

        Args:
            flattened_results: Flattened metric results with decisions
            original_docs: Original hierarchical documents for structure reference

        Returns:
            Dict with reconstructed hierarchical parameters
        """
        if not flattened_results:
            return {}

        # Handle different result formats
        if isinstance(flattened_results, dict) and "parameters" in flattened_results:
            results_list = flattened_results["parameters"]
        elif isinstance(flattened_results, list):
            results_list = flattened_results
        else:
            # Fallback: treat as single result
            results_list = [flattened_results] if flattened_results else []

        # Group results by metric path for reconstruction
        path_results = {}
        for result in results_list:
            if isinstance(result, dict):
                metric_path = result.get("metric_path") or result.get(
                    "marker", "unknown_metric"
                )
                path_results[metric_path] = result

        # Start reconstruction with root-level parameters
        reconstructed_params = {}

        # Process each original document to maintain structure
        for doc in original_docs:
            doc_params = doc.get("parameters", {})
            for root_param, root_data in doc_params.items():
                if root_param not in reconstructed_params:
                    reconstructed_params[root_param] = {"metrics": {}}

                # Add root-level metrics
                root_metrics = root_data.get("metrics", {})
                base_metrics = {
                    k: v
                    for k, v in root_metrics.items()
                    if k
                    not in [
                        "levelone",
                        "leveltwo",
                        "levelthree",
                        "levelfour",
                        "levelfive",
                    ]
                }
                reconstructed_params[root_param]["metrics"].update(base_metrics)

                # Add decision from flattened results if available
                if root_param in path_results:
                    root_result_metrics = path_results[root_param].get("metrics", {})
                    reconstructed_params[root_param]["metrics"].update(
                        {
                            "decision": root_result_metrics.get("decision", "Go"),
                            "base_percentage": root_result_metrics.get(
                                "base_percentage", 0.0
                            ),
                            "compare_percentage": root_result_metrics.get(
                                "compare_percentage", 0.0
                            ),
                            "difference": root_result_metrics.get("difference", 0.0),
                        }
                    )

                # Reconstruct hierarchical levels
                self._reconstruct_hierarchical_levels(
                    root_metrics,
                    reconstructed_params[root_param]["metrics"],
                    path_results,
                    root_param,
                )

        self.logger.debug(
            f"Reconstructed {len(reconstructed_params)} hierarchical parameters (legacy)"
        )
        return reconstructed_params

    def _reconstruct_hierarchical_levels(
        self,
        original_metrics: dict,
        target_metrics: dict,
        path_results: dict,
        parent_path: str,
        level: int = 1,
    ):
        """
        Recursively reconstruct hierarchical levels.

        Args:
            original_metrics: Original metrics structure with hierarchy
            target_metrics: Target metrics being built
            path_results: Flattened results indexed by metric path
            parent_path: Parent metric path for building full paths
            level: Current hierarchy level (1-5)
        """
        level_names = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]

        if level > len(level_names):
            return  # Max depth reached

        level_name = level_names[level - 1]

        if level_name in original_metrics and isinstance(
            original_metrics[level_name], list
        ):
            target_metrics[level_name] = []

            for item in original_metrics[level_name]:
                if isinstance(item, dict) and "parameter" in item and "metrics" in item:
                    param_name = item["parameter"]
                    item_path = f"{parent_path}/{param_name}"

                    # Reconstruct this level's item
                    reconstructed_item = {"parameter": param_name, "metrics": {}}

                    # Copy base metrics (non-level fields)
                    item_metrics = item.get("metrics", {})
                    base_metrics = {
                        k: v for k, v in item_metrics.items() if k not in level_names
                    }
                    reconstructed_item["metrics"].update(base_metrics)

                    # Add decision from flattened results if available
                    if item_path in path_results:
                        item_result_metrics = path_results[item_path].get("metrics", {})
                        reconstructed_item["metrics"].update(
                            {
                                "decision": item_result_metrics.get("decision", "Go"),
                                "base_percentage": item_result_metrics.get(
                                    "base_percentage", 0.0
                                ),
                                "compare_percentage": item_result_metrics.get(
                                    "compare_percentage", 0.0
                                ),
                                "difference": item_result_metrics.get(
                                    "difference", 0.0
                                ),
                            }
                        )

                    # Recursively process deeper levels
                    self._reconstruct_hierarchical_levels(
                        item_metrics,
                        reconstructed_item["metrics"],
                        path_results,
                        item_path,
                        level + 1,
                    )

                    target_metrics[level_name].append(reconstructed_item)


class ATAResultSchema:
    """
    Schema definition and management for ATA analysis results
    UPDATED APPROACH: Use attributes object and parameters object with metrics structure
    """

    # Schema version for tracking changes
    SCHEMA_VERSION = "5.0.0"  # Major version for hierarchical schema support

    # Core fields from daily_metrics (used as-is)
    DAILY_METRICS_CORE_FIELDS = [
        "created_date",
        "timestamp",
        "rdk_type",
        "xconf_group",
        "tenant_id",
        "feature",
        "metrics_date",
    ]

    # VTC fields that get added
    VTC_FIELDS = ["run_id", "comparison_type"]

    # Attributes structure
    ATTRIBUTES_STRUCTURE = {
        "base_image_name": "",
        "compare_image_name": "",
        "model": "",
        "base_version": "",
        "compare_version": "",
        "cmts_type": "unknown",
        "partner": "unknown",
        "region": "unknown",
        "division": "unknown",
        "tenure": "unknown",
        "base_total_count": 0,
        "compare_total_count": 0,
    }

    # Parameters structure (each marker becomes a key) - UPDATED FOR HIERARCHICAL SUPPORT
    PARAMETERS_STRUCTURE = {
        "marker_name": {
            "metrics": {
                "base_device_count": 0,
                "compare_device_count": 0,
                "metrics_percentage": 0.0,  # Must be float for DocumentDB schema compliance
                "base_percentage": 0.0,  # Must be float for DocumentDB schema compliance
                "compare_percentage": 0.0,  # Must be float for DocumentDB schema compliance
                "base_moving_average": 0.0,  # Must be float for DocumentDB schema compliance
                "base_standard_deviation": 0.0,  # Must be float for DocumentDB schema compliance
                "moving_average": 0.0,  # Must be float for DocumentDB schema compliance
                "std_dev": 0.0,  # Must be float for DocumentDB schema compliance
                "difference": 0.0,  # Must be float for DocumentDB schema compliance
                "decision": "Go",
                "tickets": "n/a",
            }
        }
    }

    @classmethod
    def create_ata_result_document(
        cls,
        sample_daily_metrics_doc: Dict,
        vtc_entry: Dict,
        attributes: Dict,
        parameters: Dict,
        analysis_date: str = None,
    ) -> Optional[Dict]:
        """
        Create ATA result document using the new schema structure

        Args:
            sample_daily_metrics_doc: Sample document from daily_metrics collection
            vtc_entry: VTC entry with run_id information
            attributes: Attributes object with version and device count information
            parameters: Parameters object with metrics for each marker
            analysis_date: The actual analysis date (compare_date) to use for created_date and metrics_date

        Returns:
            Dict: Formatted ATA result document ready for storage
        """
        import time
        from datetime import datetime

        # Use analysis_date if provided, otherwise fall back to sample document dates
        if analysis_date:
            # Convert analysis_date to proper format
            if isinstance(analysis_date, str):
                if "T" in analysis_date:
                    # ISO format: "2025-06-02T00:00:00Z"
                    analysis_datetime = datetime.fromisoformat(
                        analysis_date.replace("Z", "+00:00")
                    )
                else:
                    # Simple date format: "2025-06-02"
                    analysis_datetime = datetime.strptime(analysis_date, "%Y-%m-%d")
            else:
                analysis_datetime = analysis_date

            # Use datetime objects for BSON date compliance
            date_object = analysis_datetime
            timestamp = int(
                analysis_datetime.timestamp() * 1000
            )  # Convert to milliseconds
        else:
            # Fallback to sample document dates - convert to datetime if string
            sample_date = sample_daily_metrics_doc["created_date"]
            if isinstance(sample_date, str):
                # Parse string date to datetime object
                if "T" in sample_date:
                    date_object = datetime.fromisoformat(
                        sample_date.replace("Z", "+00:00")
                    )
                else:
                    date_object = datetime.strptime(sample_date, "%Y-%m-%d %H:%M:%S")
            else:
                date_object = sample_date
            timestamp = sample_daily_metrics_doc.get("timestamp", datetime.now())

        # Safe feature access - handle subprocess and other features missing 'feature' field after hierarchical processing
        feature_name = sample_daily_metrics_doc.get(
            "feature", "subprocess"
        )  # Default to subprocess for hierarchical processed data

        # Determine xconf_group - use base_penetration from VTC and map it
        xconf_group = sample_daily_metrics_doc.get("xconf_group")
        if not xconf_group or xconf_group == "unknown":
            # Try to map from base_penetration in VTC entry
            from shared.ATA.orchestration.penetration_utils import (
                resolve_xconf_group_from_vtc,
            )

            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)
            if xconf_group == "unknown":
                xconf_group = vtc_entry.get("xconf_group", "unknown")

        # ZERO-COUNT FILTERING: Filter parameters to remove markers with zero counts in both versions
        # This prevents cluttering results with meaningless zero-count markers
        filtered_parameters = {}
        zero_count_filtered = 0

        # Features that should keep zero counts (e.g., tune features where zero is meaningful)
        tune_features_with_zero_counts = [
            "tune_metrics_success_rate",
            "tune_latency_time",
            "post_tune_success_rate",
        ]

        # Use shared Powertools logger (already configured with suppression/OTEL)
        from src.utils.logger import logger

        # Initialize counter for tracking filtered items
        zero_count_filtered = 0

        level_keys = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]

        def prune_zero_count_leaves(node):
            nonlocal zero_count_filtered

            if not isinstance(node, dict):
                return node

            working = node.copy()
            has_children_retained = False

            for level in level_keys:
                if level in node and isinstance(node[level], list):
                    pruned_children = []
                    for child in node[level]:
                        pruned_child = prune_zero_count_leaves(child)
                        if pruned_child is not None:
                            pruned_children.append(pruned_child)
                        else:
                            zero_count_filtered += 1

                    if pruned_children:
                        working[level] = pruned_children
                        has_children_retained = True
                    else:
                        working.pop(level, None)

            metrics = working.get("metrics")
            allow_zero = feature_name in tune_features_with_zero_counts
            has_children_retained = has_children_retained or any(
                level in working and isinstance(working[level], list) and working[level]
                for level in level_keys
            )

            if metrics and not allow_zero:
                base_count = metrics.get("base_device_count", 0)
                compare_count = metrics.get("compare_device_count", 0)
                if base_count == 0 and compare_count == 0 and not has_children_retained:
                    zero_count_filtered += 1
                    return None

            # Drop nodes that are left without metrics and without children
            if not has_children_retained and "metrics" not in working:
                return None

            return working

        # Apply filtering to parameters
        for marker, marker_data in parameters.items():
            # DEBUG: Log reflex data structure
            if feature_name == "reflex" and marker == "Reflex":
                logger.info(
                    f"[REFLEX_SCHEMA_DEBUG] Reflex marker_data keys: {marker_data.keys() if isinstance(marker_data, dict) else 'not dict'}"
                )
                if isinstance(marker_data, dict):
                    logger.info(
                        f"[REFLEX_SCHEMA_DEBUG] Reflex marker_data sample: {str(marker_data)[:500]}"
                    )
                    if "metrics" in marker_data:
                        metrics = marker_data["metrics"]
                        logger.info(
                            f"[REFLEX_SCHEMA_DEBUG] metrics.base_device_count={metrics.get('base_device_count')}, compare_device_count={metrics.get('compare_device_count')}"
                        )

            # Apply recursive filtering to hierarchical levels
            # This will handle both parent and child filtering logic
            filtered_marker_data = prune_zero_count_leaves(marker_data)

            # Only add to results if we have valid data after filtering
            if filtered_marker_data:
                has_metrics = "metrics" in filtered_marker_data
                has_children = any(
                    level in filtered_marker_data
                    and isinstance(filtered_marker_data[level], list)
                    and filtered_marker_data[level]
                    for level in level_keys
                )

                if has_metrics or has_children:
                    filtered_parameters[marker] = filtered_marker_data

        # Log if any markers were filtered
        if zero_count_filtered > 0:
            logger.info(
                f"Filtered {zero_count_filtered} zero-count markers in create_ata_result_document",
                extra={
                    "feature": feature_name,
                    "markers_filtered": zero_count_filtered,
                    "markers_kept": len(filtered_parameters),
                    "total_markers": len(parameters),
                },
            )

        # Skip documents that have no parameters after filtering
        if not filtered_parameters:
            return None

        result = {
            # Core fields - use datetime objects for DocumentDB BSON date compliance
            "created_date": date_object
            if isinstance(date_object, datetime)
            else datetime.strptime(str(date_object), "%Y-%m-%d %H:%M:%S"),
            "timestamp": timestamp,
            "rdk_type": sample_daily_metrics_doc.get(
                "rdk_type", vtc_entry.get("platform", "unknown")
            ),
            "xconf_group": xconf_group,
            "tenant_id": sample_daily_metrics_doc.get("tenant_id", "default_tenant"),
            "feature": feature_name,
            "metrics_date": date_object
            if isinstance(date_object, datetime)
            else datetime.strptime(str(date_object), "%Y-%m-%d %H:%M:%S"),
            # VTC fields - with fallback for missing run_id
            "run_id": vtc_entry.get(
                "run_id",
                f"{vtc_entry.get('platform', 'unknown')}_{vtc_entry.get('base_version', 'unknown')}_{vtc_entry.get('compare_version', 'unknown')}_{analysis_date}",
            ),
            "comparison_type": vtc_entry.get("comparison_type", "Date Wise Comparison"),
            # New structure
            "attributes": attributes,
            "parameters": filtered_parameters,  # Use filtered parameters instead of original
        }

        return result

    @classmethod
    def build_attributes(
        cls,
        vtc_entry: Dict,
        base_total_count: int,
        compare_total_count: int,
        sample_daily_metrics_doc: Dict = None,
    ) -> Dict:
        """
        Build attributes object from VTC entry and device counts

        Args:
            vtc_entry: VTC entry with version information
            base_total_count: Total device count for base version
            compare_total_count: Total device count for compare version
            sample_daily_metrics_doc: Optional sample document for additional attributes

        Returns:
            Dict: Attributes object in the expected format
        """
        # Extract model from base_version (e.g., "CGA4332COM_8.0p3s1_PROD_sey" -> "CGA4332COM")
        base_image_name = vtc_entry.get("base_version", "")
        compare_image_name = vtc_entry.get("compare_version", "")

        # Extract model (part before first underscore)
        model = (
            base_image_name.split("_")[0] if "_" in base_image_name else base_image_name
        )

        # Extract version numbers (e.g., "CGA4332COM_8.0p3s1_PROD_sey" -> "8.0p3s1")
        base_version = (
            base_image_name.split("_")[1]
            if "_" in base_image_name and len(base_image_name.split("_")) > 1
            else base_image_name
        )
        compare_version = (
            compare_image_name.split("_")[1]
            if "_" in compare_image_name and len(compare_image_name.split("_")) > 1
            else compare_image_name
        )

        attributes = {
            "base_image_name": base_image_name,
            "compare_image_name": compare_image_name,
            "model": model,
            "base_version": base_version,
            "compare_version": compare_version,
            "cmts_type": "unknown",  # Default value
            "partner": vtc_entry.get("partner", "unknown"),
            "region": "unknown",  # Default value
            "division": "unknown",  # Default value
            "tenure": "unknown",  # Default value
            "base_total_count": base_total_count,
            "compare_total_count": compare_total_count,
        }

        return attributes

    @classmethod
    def clean_numpy_types(cls, obj: Any) -> Any:
        """Convert numpy types to native Python types for MongoDB compatibility"""
        if isinstance(obj, np.integer):
            return int(obj)
        elif isinstance(obj, np.floating):
            return float(obj)
        elif isinstance(obj, np.ndarray):
            return obj.tolist()
        elif isinstance(obj, dict):
            return {k: cls.clean_numpy_types(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [cls.clean_numpy_types(item) for item in obj]
        return obj

    @classmethod
    def build_parameters_from_dataframe(
        cls, 
        analysis_df: pd.DataFrame, 
        feature_name: str = None,
        vtc_entry: Dict = None
    ) -> Dict:
        """
        Build parameters from DataFrame with optimized conversion.
        
        This is the SINGLE conversion point for the entire crashes pipeline.
        Uses fast_to_dict_records pattern for 7.5x speedup over to_dict('records').
        
        Args:
            analysis_df: DataFrame containing analysis results
            feature_name: Optional feature name to control hierarchical reconstruction
            vtc_entry: Optional VTC entry for context
            
        Returns:
            Dict: Parameters object with each marker as a key
        """
        from src.utils.logger import logger
        
        if analysis_df is None or (isinstance(analysis_df, pd.DataFrame) and analysis_df.empty):
            logger.debug("Empty DataFrame provided to build_parameters_from_dataframe")
            return {}
        
        # Single fast conversion at the end of pipeline - 7.5x faster than to_dict('records')
        columns = analysis_df.columns.tolist()
        analysis_results = [dict(zip(columns, row)) for row in analysis_df.values]
        
        logger.debug(f"Converted DataFrame ({len(analysis_df)} rows) to records using fast conversion")
        
        # Delegate to existing build_parameters logic
        return cls.build_parameters(analysis_results, feature_name)

    @classmethod
    def build_parameters(
        cls, analysis_results: List[Dict], feature_name: str = None
    ) -> Dict:
        """
        Build parameters object from analysis results

        Args:
            analysis_results: List of analysis result objects
            feature_name: Optional feature name to control hierarchical reconstruction

        Returns:
            Dict: Parameters object with each marker as a key
        """
        parameters = {}

        # Use shared Powertools logger (already configured with suppression/OTEL)
        from src.utils.logger import logger

        # Handle different input types
        # logger.info(
        #     f"🏗️ BUILD_PARAMS_INPUT: type={type(analysis_results)}, keys={list(analysis_results.keys()) if isinstance(analysis_results, dict) else 'not_dict'}"
        # )

        if not analysis_results:
            logger.warning("Empty analysis_results provided to build_parameters")
            return parameters

        # EARLY CHECK: Handle unscheduled_reboots/aamp_error dict format
        # This format has marker names as keys, each containing a 'metrics' dict
        if isinstance(analysis_results, dict) and not isinstance(
            analysis_results, list
        ):
            # Check if this looks like parameters dict (not wrapped in decision/parameters/metadata)
            if (
                "decision" not in analysis_results
                and "parameters" not in analysis_results
            ):
                # This might be a direct parameters dict
                if analysis_results:
                    first_key = next(iter(analysis_results.keys()), None)
                    if first_key and isinstance(analysis_results[first_key], dict):
                        first_value = analysis_results[first_key]
                        # Check for metrics structure
                        if "metrics" in first_value:
                            logger.debug(
                                f"Direct parameters dict detected (unscheduled_reboots/aamp_error format) with {len(analysis_results)} markers"
                            )
                            return analysis_results
                        # Check if it's unwrapped metrics
                        elif any(
                            k in first_value
                            for k in [
                                "base_count",
                                "compare_count",
                                "base_percentage",
                                "compare_percentage",
                            ]
                        ):
                            logger.debug(
                                f"Unwrapped metrics dict detected, wrapping {len(analysis_results)} markers"
                            )
                            wrapped_params = {}
                            for marker, metrics in analysis_results.items():
                                wrapped_params[marker] = {"metrics": metrics}
                            return wrapped_params

        # HIERARCHICAL FIX: Check if this is speed_test with hierarchical metric paths
        # Apply hierarchical reconstruction before standard processing
        analysis_params_list = None

        if isinstance(analysis_results, list):
            analysis_params_list = analysis_results
        elif isinstance(analysis_results, dict) and "parameters" in analysis_results:
            # Handle dict format: {'decision': ..., 'parameters': [...], 'metadata': ...}
            analysis_params_list = analysis_results.get("parameters", [])

        if analysis_params_list and isinstance(analysis_params_list, list):
            # Check if this looks like speed_test analysis with metric paths
            # CRITICAL FIX: Handle cases where metric_path is explicitly None
            has_metric_paths = any(
                isinstance(item, dict)
                and (item.get("metric_path") or "").count("/") > 0
                for item in analysis_params_list
            )

            # Check if any marker indicates speed_test (broader detection)
            has_speed_test_markers = any(
                isinstance(item, dict)
                and (
                    "ipv4" in str(item.get("marker", ""))
                    or "ipv6" in str(item.get("marker", ""))
                    or "CBR" in str(item.get("marker", ""))
                    or "E6K" in str(item.get("marker", ""))
                    or "VCMTS" in str(item.get("marker", ""))
                    or "XER10" in str(item.get("marker", ""))
                    or "%"
                    in str(
                        item.get("marker", "")
                    )  # Performance ranges like "Less Than 20%", "90%+"
                    or "speedtest" in str(item.get("marker", "")).lower()
                    or "less than" in str(item.get("marker", "")).lower()
                    or "between" in str(item.get("marker", "")).lower()
                )
                for item in analysis_params_list
            )

            # logger.info(
            #     f"🏗️ HIERARCHICAL_CHECK: has_metric_paths={has_metric_paths}, has_speed_test_markers={has_speed_test_markers}, analysis_count={len(analysis_params_list)}, feature_name={feature_name}"
            # )

            # Check for subprocess markers
            has_subprocess_markers = any(
                isinstance(item, dict)
                and (
                    "MEMORY" in str(item.get("marker", "")).upper()
                    or "CPU" in str(item.get("marker", "")).upper()
                    or "PROCESS" in str(item.get("marker", "")).upper()
                    or "RECEIVER" in str(item.get("marker", "")).upper()
                    or "WPE" in str(item.get("marker", "")).upper()
                    or "NETFLIX" in str(item.get("marker", "")).upper()
                    or "COBALT" in str(item.get("marker", "")).upper()
                    or "MEDIARITE" in str(item.get("marker", "")).upper()
                    or " MB" in str(item.get("marker", ""))
                    or " to " in str(item.get("marker", ""))
                )
                for item in analysis_params_list
            )

            # CRITICAL FIX: Apply hierarchical reconstruction for speed_test, crashes, and subprocess features
            # This prevents all_issues_error_compare from incorrectly triggering reconstruction
            should_reconstruct = (
                (
                    feature_name == "speed_test"  # Speed test feature guard
                    and (
                        (has_metric_paths and has_speed_test_markers)
                        or (has_speed_test_markers and len(analysis_params_list) > 1)
                    )
                )
                or (
                    feature_name == "crashes" and has_metric_paths
                )  # Crashes feature support
                or (
                    feature_name == "subprocess" and has_subprocess_markers
                )  # Subprocess feature support
            )

            if should_reconstruct:
                logger.debug(
                    f"🏗️ HIERARCHICAL_FIX: Applying hierarchical reconstruction for {feature_name} in build_parameters"
                )
                try:
                    # Use appropriate reconstructor based on feature
                    if feature_name == "speed_test":
                        # SPEED_TEST NOW USES UNIVERSAL SCHEMA MODULE
                        logger.info(
                            "🚀 Speed_test using UNIVERSAL schema module approach"
                        )

                        # Use hierarchy_builder from universal schema module
                        from shared.ATA.schema.hierarchy_builder import HierarchyBuilder

                        builder = HierarchyBuilder(feature=feature_name)

                        # Build hierarchical structure using universal approach
                        hierarchical_params = builder.build_hierarchy(
                            analysis_params_list
                        )

                        if hierarchical_params:
                            # Apply smart hierarchy fixer for semantic ordering
                            from shared.ATA.schema.smart_hierarchy_fixer import (
                                SmartHierarchyFixer,
                            )

                            fixer = SmartHierarchyFixer(logger=logger)
                            fixed_params = fixer.detect_and_fix(hierarchical_params)

                            # Apply hierarchy consolidator to remove any duplicates
                            from shared.ATA.schema.hierarchy_consolidator import (
                                HierarchyConsolidator,
                            )

                            consolidator = HierarchyConsolidator(logger=logger)
                            hierarchical_params = consolidator.consolidate(fixed_params)

                            logger.info(
                                f"✅ Speed_test: Applied universal schema processing pipeline (builder → fixer → consolidator)"
                            )

                    elif feature_name == "crashes":
                        from shared.ATA.business_logic.crashes.hierarchical_reconstructor import (
                            CrashesHierarchicalReconstructor,
                        )

                        reconstructor = CrashesHierarchicalReconstructor(logger)
                        hierarchical_params = (
                            reconstructor.reconstruct_from_flat_parameters(
                                analysis_params_list
                            )
                        )
                    elif feature_name == "subprocess":
                        from shared.ATA.business_logic.subprocess.hierarchical_reconstructor import (
                            SubprocessHierarchicalReconstructor,
                        )

                        reconstructor = SubprocessHierarchicalReconstructor(logger)
                        hierarchical_params = (
                            reconstructor.reconstruct_from_flat_parameters(
                                analysis_params_list
                            )
                        )
                    else:
                        logger.error(
                            f"🏗️ HIERARCHICAL_FIX: Unknown feature for reconstruction: {feature_name}"
                        )
                        raise ValueError(
                            f"No hierarchical reconstructor available for feature: {feature_name}"
                        )

                    if hierarchical_params:
                        logger.debug(
                            f"🏗️ HIERARCHICAL_FIX: Successfully reconstructed {len(hierarchical_params)} {feature_name} hierarchical parameters"
                        )
                        return cls.clean_numpy_types(hierarchical_params)
                    else:
                        logger.warning(
                            f"🏗️ HIERARCHICAL_FIX: {feature_name} reconstruction returned empty, continuing with standard processing"
                        )
                except Exception as e:
                    logger.error(
                        f"🏗️ HIERARCHICAL_FIX: {feature_name} reconstruction failed: {e}"
                    )
                    import traceback

                    logger.error(
                        f"🏗️ HIERARCHICAL_FIX: Traceback: {traceback.format_exc()}"
                    )
                    # Continue with standard processing

        if isinstance(analysis_results, dict):
            # Handle feature analysis nested structures - support multiple feature types
            feature_analysis_key = None
            feature_analysis = None

            # Check for different feature analysis types
            if "cir_analysis" in analysis_results:
                feature_analysis_key = "cir_analysis"
                feature_analysis = analysis_results["cir_analysis"]
            elif "tickets_analysis" in analysis_results:
                feature_analysis_key = "tickets_analysis"
                feature_analysis = analysis_results["tickets_analysis"]
            elif "truckroll_analysis" in analysis_results:
                feature_analysis_key = "truckroll_analysis"
                feature_analysis = analysis_results["truckroll_analysis"]
            elif "WIFI_TONNAGE" in analysis_results:
                feature_analysis_key = "WIFI_TONNAGE"
                feature_analysis = analysis_results["WIFI_TONNAGE"]
            elif (
                "decision" in analysis_results
                and "parameters" in analysis_results
                and "metadata" in analysis_results
            ):
                # Handle DecisionEngine output structure: {"decision": "Go", "parameters": [list] or {dict}, "metadata": {...}}
                decision_engine_parameters = analysis_results["parameters"]
                if isinstance(decision_engine_parameters, list):
                    # Parameters is a list from DecisionEngine - use directly
                    analysis_results = decision_engine_parameters
                elif isinstance(decision_engine_parameters, dict):
                    # Check if this is unscheduled_reboots format (dict with marker names as keys)
                    # Each marker should have a 'metrics' dict
                    first_key = (
                        next(iter(decision_engine_parameters.keys()))
                        if decision_engine_parameters
                        else None
                    )
                    if (
                        first_key
                        and isinstance(decision_engine_parameters[first_key], dict)
                        and "metrics" in decision_engine_parameters[first_key]
                    ):
                        # This is already in the correct parameters format (unscheduled_reboots)
                        logger.debug(
                            f"DecisionEngine parameters already in correct dict format with {len(decision_engine_parameters)} markers"
                        )
                        return decision_engine_parameters
                    else:
                        logger.error(f"Unexpected DecisionEngine dict structure")
                        return parameters
                else:
                    logger.error(
                        f"Expected list or dict in DecisionEngine parameters, got {type(decision_engine_parameters)}"
                    )
                    return parameters
            elif "parameters" in analysis_results:
                # Check within parameters for nested structure
                params = analysis_results["parameters"]

                # Check if this is unscheduled_reboots or similar format (marker names as direct keys with metrics)
                # This format has marker/parameter names directly as keys, each containing a metrics dict
                if params and isinstance(params, dict):
                    # Sample the first key to check structure
                    first_key = next(iter(params.keys())) if params else None
                    if (
                        first_key
                        and isinstance(params[first_key], dict)
                        and "metrics" in params[first_key]
                    ):
                        # Check if this looks like reboot markers or other direct parameter format
                        # Common patterns: contains 'reset', 'reboot', or has metrics structure
                        sample_value = params[first_key]
                        if isinstance(sample_value.get("metrics"), dict):
                            # This is already in the correct parameters format
                            # Used by unscheduled_reboots and potentially other features
                            logger.debug(
                                f"Parameters already in correct format with {len(params)} markers/parameters"
                            )
                            return params

                # Continue checking for feature-specific nested structures
                if "cir_analysis" in params:
                    feature_analysis_key = "cir_analysis"
                    feature_analysis = params["cir_analysis"]
                elif "tickets_analysis" in params:
                    feature_analysis_key = "tickets_analysis"
                    feature_analysis = params["tickets_analysis"]
                elif "truckroll_analysis" in params:
                    feature_analysis_key = "truckroll_analysis"
                    feature_analysis = params["truckroll_analysis"]
                elif "WIFI_TONNAGE" in params:
                    feature_analysis_key = "WIFI_TONNAGE"
                    feature_analysis = params["WIFI_TONNAGE"]
                elif "web_config" in params:
                    # Handle web_config feature - it's already in the right format
                    return params["web_config"]

                if feature_analysis:
                    # Extract results from the feature analysis
                    if "results" in feature_analysis:
                        analysis_results = feature_analysis["results"]
                    elif (
                        "metrics_received" in feature_analysis
                        and "cir_metrics" in feature_analysis["metrics_received"]
                        and "data"
                        in feature_analysis["metrics_received"]["cir_metrics"]
                    ):
                        # Legacy CIR structure
                        analysis_results = feature_analysis["metrics_received"][
                            "cir_metrics"
                        ]["data"]
                    else:
                        logger.error(
                            f"Unexpected {feature_analysis_key} structure: {list(feature_analysis.keys())}"
                        )
                        return parameters
                else:
                    logger.error(
                        f"Unexpected dict structure: {list(analysis_results.keys())}"
                    )
                    return parameters
            else:
                logger.error(
                    f"Unexpected dict structure: {list(analysis_results.keys())}"
                )
                return parameters

        if not isinstance(analysis_results, list):
            logger.error(f"Expected list, got {type(analysis_results)}")
            return parameters

        # Process analysis results for parameters
        logger.debug(
            f"🏗️ BUILD_PARAMS_START: Processing {len(analysis_results)} analysis results"
        )

        # Track missing markers and zero-count filtering for summary logging (avoid log spam)
        missing_marker_count = 0
        zero_count_filtered = 0

        for i, result in enumerate(analysis_results):
            if not isinstance(result, dict):
                logger.error(f"Result {i} is not a dict: {type(result)}")
                continue

            marker = result.get("marker", "")
            if not marker:
                missing_marker_count += 1
                continue

            # Debug logging for our test case
            if marker == "SYS_ERROR_LAN_WCNACK":
                logger.info(
                    f"🏗️ BUILD_PARAMS_DEBUG: {marker} | "
                    f"result_keys={list(result.keys())} | "
                    f"decision_field={result.get('decision', 'MISSING')}"
                )

            # Process result data

            # Build metrics object for this marker - ensure all numeric fields are floats for DocumentDB schema compliance
            # ONLY include fields that are defined in the DocumentDB schema to avoid validation errors
            # pre-existing schema validation rule on the DocumentDB collection that is likely set up outside of this codebase forsees us to use float for percentage fields

            # GLOBAL FIX: Handle both legacy (top-level) and modern (nested) field structures for all features
            # Modern features (like speed_test) nest metrics in a 'metrics' sub-object
            # Legacy features provide fields directly at the top level
            result_metrics = result.get("metrics", {})

            # Helper function to get value from either nested metrics or top-level (fallback)
            def get_metric_value(nested_key, legacy_key, default=0.0, value_type=float):
                """Get metric value from nested metrics first, then modern top-level, then legacy top-level field."""
                # 1. Check nested metrics first (modern features like speed_test)
                nested_value = result_metrics.get(nested_key)
                if nested_value is not None:
                    return value_type(nested_value)

                # 2. CRITICAL FIX: Check modern field names at top level (decision engine output)
                # Decision engines (like crashes) output modern field names directly at top level
                modern_value = result.get(nested_key)
                if modern_value is not None:
                    return value_type(modern_value)

                # 3. Fallback to legacy field names at top level
                legacy_value = result.get(legacy_key)
                if legacy_value is not None:
                    return value_type(legacy_value)

                return value_type(default)

            # CRITICAL FIX FOR BOOTUP_TIME: Handle boot time values correctly
            # For bootup_time feature, base_metrics and compare_metrics contain boot times in seconds, not percentages
            if feature_name == "bootup_time":
                # For bootup_time, we need to map boot times to the percentage fields
                # This is because the schema expects these fields, but for bootup_time they represent seconds
                base_value = round(
                    get_metric_value("base_metrics", "base_metrics", 0.0), 4
                )
                compare_value = round(
                    get_metric_value("compare_metrics", "compare_metrics", 0.0), 4
                )

                logger.info(
                    f"🏗️ BOOTUP_TIME_MAPPING: {marker} | base_value={base_value}s, compare_value={compare_value}s"
                )

                metrics = {
                    # Device counts
                    "base_device_count": int(
                        get_metric_value(
                            "base_device_count", "base_affected_count", 0, int
                        )
                    ),
                    "compare_device_count": int(
                        get_metric_value(
                            "compare_device_count", "compare_affected_count", 0, int
                        )
                    ),
                    # For bootup_time, these "percentage" fields actually contain boot times in seconds
                    "metrics_percentage": round(
                        get_metric_value("percentage_diff", "difference", 0.0), 4
                    ),  # This is the % difference
                    "base_percentage": base_value,  # Boot time in seconds for base version
                    "compare_percentage": compare_value,  # Boot time in seconds for compare version
                    # Statistical fields
                    "base_moving_average": round(
                        float(result.get("moving_average", 0.0)), 4
                    ),  # Boot time moving average
                    "base_standard_deviation": round(
                        float(result.get("std_dev", 0.0)), 4
                    ),  # Boot time std dev
                    # Additional fields
                    "moving_average": round(
                        float(result.get("moving_average", 0.0)), 4
                    ),
                    "std_dev": round(float(result.get("std_dev", 0.0)), 4),
                    "difference": round(float(result.get("difference", 0.0)), 4),
                    # Decision
                    "decision": result_metrics.get("decision")
                    or result.get("decision", "Go"),
                    # Tickets
                    "tickets": result.get("tickets", "n/a"),
                }

                # ZERO-COUNT FILTERING for bootup_time: Skip markers where both base and compare counts are zero
                if (
                    metrics.get("base_device_count", 0) == 0
                    and metrics.get("compare_device_count", 0) == 0
                ):
                    logger.debug(
                        f"Skipping bootup_time marker '{marker}' - both base and compare device counts are zero"
                    )
                    zero_count_filtered += 1
                    continue
            else:
                # Standard processing for other features
                metrics = {
                    # Device counts - handle both modern (base_device_count) and legacy (base_affected_count) naming
                    "base_device_count": int(
                        get_metric_value(
                            "base_device_count", "base_affected_count", 0, int
                        )
                    ),
                    "compare_device_count": int(
                        get_metric_value(
                            "compare_device_count", "compare_affected_count", 0, int
                        )
                    ),
                    # Percentage difference - handle both modern (percentage_diff) and legacy (difference) naming
                    "metrics_percentage": round(
                        get_metric_value("percentage_diff", "difference", 0.0), 4
                    ),
                    # Base and compare percentages - handle both modern and legacy naming
                    "base_percentage": round(
                        get_metric_value("base_percentage", "base_metrics", 0.0), 4
                    ),
                    "compare_percentage": round(
                        get_metric_value("compare_percentage", "compare_metrics", 0.0),
                        4,
                    ),
                    # Statistical fields - these are typically only in legacy format
                    "base_moving_average": round(
                        float(
                            result.get("base_moving_average", 0.0)
                            or result.get("moving_average", 0.0)
                        ),
                        4,
                    ),
                    "base_standard_deviation": round(
                        float(
                            result.get("base_standard_deviation", 0.0)
                            or result.get("std_dev", 0.0)
                        ),
                        4,
                    ),
                    # CRITICAL FIX: Add the original field names that are expected in the output
                    # These fields are required by the ATA schema but were missing
                    "moving_average": round(
                        float(result.get("moving_average", 0.0)), 4
                    ),
                    "std_dev": round(float(result.get("std_dev", 0.0)), 4),
                    "difference": round(float(result.get("difference", 0.0)), 4),
                    # Decision - handle both nested and top-level
                    "decision": result_metrics.get("decision")
                    or result.get("decision", "Go"),
                    # Tickets
                    "tickets": result.get("tickets", "n/a")
                    or "n/a",  # Ensure tickets has default value
                }

                if feature_name == "web_config":
                    metrics["base_total_reported"] = int(
                        result.get("base_total_reported", 0)
                    )
                    metrics["compare_total_reported"] = int(
                        result.get("compare_total_reported", 0)
                    )

                # Add percentile field values for specific features
                if feature_name in {"rss_cpu", "rss_memory", "storm_ready", "XfinityWifi_Tonnage", "cpu_info_video"}:
                    percentile_keys = [
                        "base_25_percentile",
                        "base_50_percentile",
                        "base_75_percentile",
                        "base_90_percentile",
                        "base_95_percentile",
                        "base_99_percentile",
                        "compare_25_percentile",
                        "compare_50_percentile",
                        "compare_75_percentile",
                        "compare_90_percentile",
                        "compare_95_percentile",
                        "compare_99_percentile",
                    ]

                    for percentile_key in percentile_keys:
                        value = result.get(percentile_key)
                        if value is None and result_metrics:
                            value = result_metrics.get(percentile_key)
                        logger.info(
                            "RSS_CPU_PERCENTILE_DEBUG marker=%s percentile=%s raw_value=%s",
                            marker,
                            percentile_key,
                            value,
                        )
                        try:
                            numeric_value = 0.0 if value is None else float(value)
                            if math.isnan(numeric_value):
                                numeric_value = 0.0
                            metrics[percentile_key] = round(numeric_value, 4)
                        except (TypeError, ValueError):
                            logger.debug(
                                "Skipping percentile %s due to non-numeric value: %s",
                                percentile_key,
                                value,
                            )
                            metrics[percentile_key] = 0.0

                if feature_name == "performance_metrics":
                    for unwanted_key in [
                        "base_count_by_occurance",
                        "compare_count_by_occurance",
                        "base_reboot_perc_by_occurance",
                        "compare_reboot_perc_by_occurance",
                        "impact_score",
                    ]:
                        metrics.pop(unwanted_key, None)

                    percentile_key_pairs = {
                        "base_25_percentile": (
                            "base_25_percentile",
                            "base_25_percentile",
                        ),
                        "base_50_percentile": (
                            "base_50_percentile",
                            "base_50_percentile",
                        ),
                        "base_75_percentile": (
                            "base_75_percentile",
                            "base_75_percentile",
                        ),
                        "base_90_percentile": (
                            "base_90_percentile",
                            "base_90_percentile",
                        ),
                        "base_95_percentile": (
                            "base_95_percentile",
                            "base_95_percentile",
                        ),
                        "base_99_percentile": (
                            "base_99_percentile",
                            "base_99_percentile",
                        ),
                        "compare_25_percentile": (
                            "compare_25_percentile",
                            "compare_25_percentile",
                        ),
                        "compare_50_percentile": (
                            "compare_50_percentile",
                            "compare_50_percentile",
                        ),
                        "compare_75_percentile": (
                            "compare_75_percentile",
                            "compare_75_percentile",
                        ),
                        "compare_90_percentile": (
                            "compare_90_percentile",
                            "compare_90_percentile",
                        ),
                        "compare_95_percentile": (
                            "compare_95_percentile",
                            "compare_95_percentile",
                        ),
                        "compare_99_percentile": (
                            "compare_99_percentile",
                            "compare_99_percentile",
                        ),
                    }

                    for output_field, (
                        nested_key,
                        legacy_key,
                    ) in percentile_key_pairs.items():
                        metrics[output_field] = get_metric_value(
                            nested_key, legacy_key, 0.0
                        )

                # Add percentile field values for unscheduled_reboots feature
                if feature_name == "unscheduled_reboots":
                    # Extract percentile fields from results (both base and compare)
                    metrics["base_count_by_occurance"] = int(
                        result.get("base_count_by_occurance", 0)
                    )
                    metrics["compare_count_by_occurance"] = int(
                        result.get("compare_count_by_occurance", 0)
                    )
                    metrics["base_reboot_perc_by_occurance"] = round(
                        float(result.get("base_reboot_perc_by_occurance", 0.0)), 4
                    )
                    metrics["compare_reboot_perc_by_occurance"] = round(
                        float(result.get("compare_reboot_perc_by_occurance", 0.0)), 4
                    )

            # ZERO-COUNT FILTERING: Skip markers where both base and compare counts are zero
            # This prevents cluttering results with meaningless zero-count markers
            # EXCEPTION: Tune features should show zero counts
            base_count = metrics.get("base_device_count", 0)
            compare_count = metrics.get("compare_device_count", 0)

            # Check if this is a tune feature that should show zero counts
            tune_features_with_zero_counts = [
                "tune_metrics_success_rate",
                "tune_latency_time",
                "post_tune_success_rate",
            ]

            # Skip zero counts only for non-tune features
            if feature_name not in tune_features_with_zero_counts:
                if base_count == 0 and compare_count == 0:
                    # No log here to prevent spam. Aggregated log is generated after the loop.
                    zero_count_filtered += 1
                    continue
            else:
                # Log that we're keeping zero counts for tune features
                if base_count == 0 and compare_count == 0:
                    logger.debug(
                        f"Keeping marker '{marker}' with zero counts (tune feature: {feature_name})"
                    )

            parameters[marker] = {"metrics": metrics}

            # Metrics object completed

        # Parameters processing complete
        if missing_marker_count > 0:
            logger.warning(
                f"Skipped {missing_marker_count} results with missing marker fields (log spam suppressed)"
            )

        if zero_count_filtered > 0:
            logger.info(
                "Filtered zero-count markers",
                extra={
                    "markers_skipped": zero_count_filtered,
                    "reason": "Markers with zero device counts in both base and compare versions are statistically irrelevant and were filtered to reduce noise.",
                },
            )

        if parameters:
            # logger.info(
            #     f"Built parameters for {len(parameters)} markers: {list(parameters.keys())}"
            # )
            pass
        else:
            logger.warning("No parameters built - parameters object is empty")

        return cls.clean_numpy_types(parameters)

    @classmethod
    def validate_result_document(cls, result_document: Dict) -> tuple[bool, List[str]]:
        """
        Validate the result document against the new schema

        Args:
            result_document: Document to validate

        Returns:
            tuple: (is_valid, list_of_errors)
        """
        errors = []

        # Check daily_metrics core fields
        for field in cls.DAILY_METRICS_CORE_FIELDS:
            if field not in result_document:
                errors.append(f"Missing daily_metrics field: {field}")

        # Check VTC fields
        for field in cls.VTC_FIELDS:
            if field not in result_document:
                errors.append(f"Missing VTC field: {field}")

        # Check attributes structure
        if "attributes" not in result_document:
            errors.append("Missing attributes field")
        elif not isinstance(result_document["attributes"], dict):
            errors.append("attributes must be a dictionary")
        else:
            attributes = result_document["attributes"]
            required_attr_fields = [
                "base_image_name",
                "compare_image_name",
                "model",
                "base_version",
                "compare_version",
                "base_total_count",
                "compare_total_count",
            ]
            for field in required_attr_fields:
                if field not in attributes:
                    errors.append(f"Missing attributes field: {field}")

        # Check parameters structure
        if "parameters" not in result_document:
            errors.append("Missing parameters field")
        elif not isinstance(result_document["parameters"], dict):
            errors.append("parameters must be a dictionary")
        else:
            parameters = result_document["parameters"]
            for marker, marker_data in parameters.items():
                if not isinstance(marker_data, dict):
                    errors.append(f"Parameter {marker} must be a dictionary")
                    continue
                if "metrics" not in marker_data:
                    errors.append(f"Parameter {marker} missing metrics field")
                    continue
                if not isinstance(marker_data["metrics"], dict):
                    errors.append(f"Parameter {marker} metrics must be a dictionary")

        return len(errors) == 0, errors

    @classmethod
    def get_schema_info(cls) -> Dict:
        """
        Get information about the schema structure

        Returns:
            Dict: Schema information including version, required fields, and structure
        """
        return {
            "schema_version": cls.SCHEMA_VERSION,
            "collection_name": "ata_results",
            "database_name": "release_hound_2_0",
            "daily_metrics_core_fields": cls.DAILY_METRICS_CORE_FIELDS,
            "vtc_fields": cls.VTC_FIELDS,
            "attributes_structure": cls.ATTRIBUTES_STRUCTURE,
            "parameters_structure": cls.PARAMETERS_STRUCTURE,
            "document_structure": {
                "daily_metrics_fields": "Used as-is from daily_metrics collection",
                "vtc_fields": "Added from VTC entry",
                "attributes": {
                    "description": "Version information and device counts",
                    "required_fields": [
                        "base_image_name",
                        "compare_image_name",
                        "model",
                        "base_version",
                        "compare_version",
                        "base_total_count",
                        "compare_total_count",
                    ],
                },
                "parameters": {
                    "description": "Each marker as a key with metrics object",
                    "structure": "marker_name: { metrics: { ... } }",
                },
            },
        }


# Convenience functions for easy import - UPDATED SCHEMA
def create_ata_result_document(
    sample_daily_metrics_doc: Dict,
    vtc_entry: Dict,
    attributes: Dict,
    parameters: Dict,
    analysis_date: str = None,
) -> Dict:
    """Convenience function to create ATA result document with updated schema"""
    return ATAResultSchema.create_ata_result_document(
        sample_daily_metrics_doc, vtc_entry, attributes, parameters, analysis_date
    )


def build_attributes(
    vtc_entry: Dict,
    base_total_count: int,
    compare_total_count: int,
    sample_daily_metrics_doc: Dict = None,
) -> Dict:
    """Convenience function to build attributes from VTC entry and device counts"""
    return ATAResultSchema.build_attributes(
        vtc_entry, base_total_count, compare_total_count, sample_daily_metrics_doc
    )


def build_parameters(analysis_results: List[Dict]) -> Dict:
    """Convenience function to build parameters from analysis results"""
    return ATAResultSchema.build_parameters(analysis_results)


def validate_ata_result(result_document: Dict) -> tuple[bool, List[str]]:
    """Convenience function to validate ATA result document"""
    return ATAResultSchema.validate_result_document(result_document)


def get_ata_schema_info() -> Dict:
    """Convenience function to get schema information"""
    return ATAResultSchema.get_schema_info()


# Convenience functions for schema transformation
def create_schema_transformer(logger=None):
    """Convenience function to create SchemaTransformer instance"""
    return SchemaTransformer()


def transform_modern_to_legacy_schema(
    modern_data: pd.DataFrame, logger=None
) -> pd.DataFrame:
    """Convenience function for schema transformation"""
    transformer = SchemaTransformer()
    return transformer._transform_modern_to_legacy_schema(modern_data)


def detect_schema_type(data: pd.DataFrame, logger=None) -> str:
    """Convenience function for schema detection"""
    transformer = SchemaTransformer()
    return transformer._detect_schema_type(data)
