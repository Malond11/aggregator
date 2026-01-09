"""
Speed Test Hierarchical Reconstructor

Transforms speed test data to match web_config hierarchical structure exactly:
download_speeds/upload_speeds → Speed Tier → Protocol-CMTS → Performance Range

This module handles the complex data transformation required for speed test metrics,
ensuring consistency with web_config format and proper hierarchy organization.
"""

import re
from datetime import datetime
from typing import Any, Dict, List, Optional
from src.utils.logger import logger as powertools_logger

import pandas as pd


class SpeedTestHierarchicalReconstructor:
    """
    Reconstructs hierarchical structure for speed test data to match web_config format exactly.

    Output structure matches web_config:
        download_speeds/upload_speeds (with root metrics) →
            levelone (speed tiers with metrics) →
                leveltwo (protocol-cmts with metrics) →
                    levelthree (performance ranges with metrics)

    This transformation ensures consistency with web_config formatting standards
    and proper organization for ATA result storage.
    """

    def __init__(self, logger=None):
        """
        Initialize the hierarchical reconstructor.

        Args:
            logger: Logger instance for debugging and error reporting
        """
        self.logger = logger or powertools_logger

        # Performance ranges used in speed test
        self.performance_ranges = ["90%+", "between 20%-90%", "less than 20%"]

        # Valid protocols
        self.valid_protocols = [
            "ipv4_download",
            "ipv6_download",
            "ipv4_upload",
            "ipv6_upload",
        ]

        # Valid CMTS types
        self.valid_cmts = ["E6K", "VCMTS", "CBR", "XER10"]

    def reconstruct_from_flat_parameters(
        self, flat_parameters: List[Dict]
    ) -> Dict[str, Any]:
        """
        Reconstruct hierarchical structure from flat parameters list to match web_config format exactly.

        Args:
            flat_parameters: List of flat parameter dictionaries from metrics calculation

        Returns:
            Hierarchical dictionary matching web_config structure exactly
        """
        try:
            if self.logger:
                self.logger.info(
                    f"[SPEED_TEST_HIERARCHY] Starting reconstruction with {len(flat_parameters)} parameters"
                )

            # Initialize result with download_speeds and upload_speeds (matching web_config naming)
            result = {}

            # Group by proto_type (Download/Upload)
            download_params = []
            upload_params = []

            for param in flat_parameters:
                proto_type = param.get("proto_type", "")

                # Infer proto_type if missing
                if not proto_type:
                    marker = param.get("marker", "").lower()
                    metric_path = param.get("metric_path", "").lower()
                    if "download" in marker or "download" in metric_path:
                        proto_type = "Download"
                    elif "upload" in marker or "upload" in metric_path:
                        proto_type = "Upload"
                    else:
                        if self.logger:
                            self.logger.warning(
                                f"[SPEED_TEST_HIERARCHY] Could not determine proto_type for {param.get('marker')}"
                            )
                        continue

                if proto_type == "Download":
                    download_params.append(param)
                elif proto_type == "Upload":
                    upload_params.append(param)

            # Build Download structure (matching daily_metrics format exactly)
            if download_params:
                result["Download"] = self._create_proto_type_entry(
                    "Download", download_params
                )

            # Build Upload structure (matching daily_metrics format exactly)
            if upload_params:
                result["Upload"] = self._create_proto_type_entry(
                    "Upload", upload_params
                )

            if self.logger:
                self.logger.info(
                    f"[SPEED_TEST_HIERARCHY] Reconstructed parameters: {list(result.keys())}"
                )

            return result

        except Exception as e:
            if self.logger:
                self.logger.error(
                    f"Error in hierarchical reconstruction: {str(e)}", exc_info=True
                )
            return {}

    def _create_proto_type_entry(
        self, param_name: str, proto_data: List[Dict]
    ) -> Dict[str, Any]:
        """
        Create a proto_type level entry matching web_config format exactly.

        Args:
            param_name: 'download_speeds' or 'upload_speeds'
            proto_data: List of parameters for this proto_type

        Returns:
            Hierarchical entry matching web_config structure
        """
        # Create root-level metrics (aggregated from all data)
        # Pass is_root_level=True since this is the root (Download/Upload)
        root_metrics = self._create_metrics_object(proto_data, is_root_level=True)

        entry = {
            "parameter": param_name,  # Add parameter field matching web_config format
            "metrics": root_metrics,  # Root-level aggregated metrics (like web_config)
            "levelone": [],  # Speed tiers
        }

        # Group by speed tier
        speed_tier_groups = {}
        for param in proto_data:
            speed_tier = param.get("speed_tier", "")
            if speed_tier:
                if speed_tier not in speed_tier_groups:
                    speed_tier_groups[speed_tier] = []
                speed_tier_groups[speed_tier].append(param)

        # Process each speed tier
        for speed_tier, tier_data in sorted(speed_tier_groups.items()):
            tier_entry = self._create_speed_tier_entry(speed_tier, tier_data)
            if tier_entry:
                entry["levelone"].append(tier_entry)

        return entry

    def _create_speed_tier_entry(
        self, speed_tier: str, tier_data: List[Dict]
    ) -> Dict[str, Any]:
        """
        Create a speed tier (levelone) entry matching web_config format.

        Args:
            speed_tier: Speed tier name (e.g., "2 Gbps", "500 Mbps")
            tier_data: List of parameters for this speed tier

        Returns:
            Hierarchical entry for this speed tier
        """
        # Create metrics for this speed tier
        # Pass is_root_level=False since this is a child level
        tier_metrics = self._create_metrics_object(tier_data, is_root_level=False)

        entry = {
            "parameter": speed_tier,
            "metrics": tier_metrics,
            "leveltwo": [],  # Protocol-CMTS combinations
        }

        # Group by protocol-cmts (marker)
        protocol_cmts_groups = {}
        for param in tier_data:
            marker = param.get("marker", "")  # e.g., "ipv4_download E6K"
            if marker:
                if marker not in protocol_cmts_groups:
                    protocol_cmts_groups[marker] = []
                protocol_cmts_groups[marker].append(param)

        # Process each protocol-cmts combination
        for marker, marker_data in sorted(protocol_cmts_groups.items()):
            protocol_cmts_entry = self._create_protocol_cmts_entry(marker, marker_data)
            if protocol_cmts_entry:
                entry["leveltwo"].append(protocol_cmts_entry)

        # Maintain backward compatibility: expose performance ranges directly under levelone
        range_groups: Dict[str, List[Dict[str, Any]]] = {}
        for param in tier_data:
            perf_range = param.get("performance_range")
            if perf_range:
                range_groups.setdefault(perf_range, []).append(param)

        ordered_ranges = ["90%+", "between 20%-90%", "less than 20%"]
        levelthree_aggregated: List[Dict[str, Any]] = []

        for perf_range in ordered_ranges:
            grouped_params = range_groups.get(perf_range)
            if not grouped_params:
                continue

            leveltwo_entries: List[Dict[str, Any]] = []
            for protocol_entry in entry["leveltwo"]:
                matching_ranges = [
                    lr
                    for lr in protocol_entry.get("levelthree", [])
                    if lr.get("parameter") == perf_range
                ]
                if not matching_ranges:
                    continue

                for lr in matching_ranges:
                    leveltwo_entries.append(
                        {
                            "parameter": protocol_entry["parameter"],
                            "metrics": dict(lr.get("metrics", {})),
                            "levelthree": [dict(lr)],
                        }
                    )

            aggregated_entry: Dict[str, Any] = {
                "parameter": perf_range,
                "metrics": self._create_metrics_object(grouped_params, is_root_level=False),
            }

            if leveltwo_entries:
                aggregated_entry["leveltwo"] = leveltwo_entries

            levelthree_aggregated.append(aggregated_entry)

        if levelthree_aggregated:
            entry["levelthree"] = levelthree_aggregated

        return entry

    def _create_protocol_cmts_entry(
        self, marker: str, marker_data: List[Dict]
    ) -> Dict[str, Any]:
        """
        Create a protocol-cmts (leveltwo) entry matching web_config format.

        Args:
            marker: Protocol-CMTS combination (e.g., "ipv4_download E6K")
            marker_data: List of parameters for this marker

        Returns:
            Hierarchical entry for this protocol-cmts
        """
        # Create metrics for this protocol-cmts combination
        # Pass is_root_level=False since this is a child level
        cmts_metrics = self._create_metrics_object(marker_data, is_root_level=False)

        entry = {
            "parameter": marker,
            "metrics": cmts_metrics,
            "levelthree": [],  # Performance ranges
        }

        # Group by performance range
        perf_range_groups = {}
        for param in marker_data:
            perf_range = param.get("performance_range", "")
            if perf_range:
                if perf_range not in perf_range_groups:
                    perf_range_groups[perf_range] = []
                perf_range_groups[perf_range].append(param)

        # Process each performance range (order matters: 90%+, between 20%-90%, less than 20%)
        ordered_ranges = ["90%+", "between 20%-90%", "less than 20%"]
        for perf_range in ordered_ranges:
            if perf_range in perf_range_groups:
                range_data = perf_range_groups[perf_range]
                range_entry = self._create_performance_range_entry(
                    perf_range, range_data
                )
                if range_entry:
                    entry["levelthree"].append(range_entry)

        return entry

    def _create_performance_range_entry(
        self, perf_range: str, range_data: List[Dict]
    ) -> Dict[str, Any]:
        """
        Create a performance range (levelthree) entry matching web_config format.

        Args:
            perf_range: Performance range (e.g., "90%+", "between 20%-90%")
            range_data: List of parameters for this range

        Returns:
            Hierarchical entry for this performance range
        """
        if not range_data:
            return None

        # Create metrics for this performance range (leaf level)
        # Pass is_root_level=False since this is a leaf level
        range_metrics = self._create_metrics_object(range_data, is_root_level=False)

        range_entry = {"parameter": perf_range, "metrics": range_metrics}

        return range_entry

    def _create_metrics_object(
        self, data_list: List[Dict], is_root_level: bool = False
    ) -> Dict[str, Any]:
        """
        Create a metrics object matching web_config format exactly.

        Args:
            data_list: List of data dictionaries with metrics
            is_root_level: True if creating metrics for root level (Download/Upload)

        Returns:
            Metrics dictionary matching web_config schema exactly
        """
        if not data_list:
            # Return empty metrics with all required fields
            return {
                "base_device_count": 0,
                "compare_device_count": 0,
                "metrics_percentage": 0.0,
                "base_percentage": 0.0,
                "compare_percentage": 0.0,
                "base_moving_average": 0.0,
                "base_standard_deviation": 0.0,
                "decision": "Go",
                "tickets": "n/a",
                "moving_average": 0.0,
                "std_dev": 0.0,
                "difference": 0.0,
                "impact_score": 0.0,
            }

        base_counts = []
        compare_counts = []

        for entry in data_list:
            base_count = entry.get("base_device_count")
            if base_count in (None, ""):
                base_count = entry.get("base_affected_count")
            compare_count = entry.get("compare_device_count")
            if compare_count in (None, ""):
                compare_count = entry.get("compare_affected_count")

            base_counts.append(int(base_count or 0))
            compare_counts.append(int(compare_count or 0))

        total_base_count = sum(base_counts)
        total_compare_count = sum(compare_counts)

        if is_root_level and self.logger:
            self.logger.debug(
                "[SPEED_TEST_RECONSTRUCT] Root level counts aggregated: base=%s, compare=%s",
                total_base_count,
                total_compare_count,
            )
        elif self.logger:
            self.logger.debug(
                "[SPEED_TEST_RECONSTRUCT] Child level counts aggregated: base=%s, compare=%s",
                total_base_count,
                total_compare_count,
            )

        # Get percentages - prioritize performance ranges in order:
        # 1. 90%+ (high performance)
        # 2. between 20%-90% (middle performance)
        # 3. less than 20% (low performance)
        base_percentages = []
        compare_percentages = []
        high_perf_base = None
        high_perf_compare = None
        middle_perf_base = None
        middle_perf_compare = None
        low_perf_base = None
        low_perf_compare = None

        for d in data_list:
            perf_range = d.get("performance_range", "")

            # Capture percentages for each performance range
            if perf_range == "90%+":
                # Highest priority: high performance range
                high_perf_base = d.get("base_percentage") or d.get("base_metrics", 0)
                high_perf_compare = d.get("compare_percentage") or d.get(
                    "compare_metrics", 0
                )
            elif perf_range == "between 20%-90%":
                # Second priority: middle performance range
                middle_perf_base = d.get("base_percentage") or d.get("base_metrics", 0)
                middle_perf_compare = d.get("compare_percentage") or d.get(
                    "compare_metrics", 0
                )
            elif perf_range == "less than 20%":
                # Third priority: low performance range
                low_perf_base = d.get("base_percentage") or d.get("base_metrics", 0)
                low_perf_compare = d.get("compare_percentage") or d.get(
                    "compare_metrics", 0
                )

            # Also collect all percentages for ultimate fallback (averaging)
            base_pct = d.get("base_percentage") or d.get("base_metrics", 0)
            compare_pct = d.get("compare_percentage") or d.get("compare_metrics", 0)

            if base_pct is not None:
                base_percentages.append(float(base_pct))
            if compare_pct is not None:
                compare_percentages.append(float(compare_pct))

        # Apply fallback hierarchy for selecting percentages
        if high_perf_base is not None and high_perf_compare is not None:
            # Priority 1: Use 90%+ range values
            avg_base_percentage = float(high_perf_base)
            avg_compare_percentage = float(high_perf_compare)
            if self.logger:
                self.logger.debug(
                    f"[SPEED_TEST_HIERARCHY] Using 90%+ range percentages: base={avg_base_percentage:.4f}, compare={avg_compare_percentage:.4f}"
                )
        elif middle_perf_base is not None and middle_perf_compare is not None:
            # Priority 2: Use between 20%-90% range values
            avg_base_percentage = float(middle_perf_base)
            avg_compare_percentage = float(middle_perf_compare)
            if self.logger:
                self.logger.debug(
                    f"[SPEED_TEST_HIERARCHY] 90%+ not found, using 'between 20%-90%' percentages: base={avg_base_percentage:.4f}, compare={avg_compare_percentage:.4f}"
                )
        elif low_perf_base is not None and low_perf_compare is not None:
            # Priority 3: Use less than 20% range values
            avg_base_percentage = float(low_perf_base)
            avg_compare_percentage = float(low_perf_compare)
            if self.logger:
                self.logger.debug(
                    f"[SPEED_TEST_HIERARCHY] Higher ranges not found, using 'less than 20%' percentages: base={avg_base_percentage:.4f}, compare={avg_compare_percentage:.4f}"
                )
        else:
            # Ultimate fallback: average all available percentages
            avg_base_percentage = (
                sum(base_percentages) / len(base_percentages)
                if base_percentages
                else 0.0
            )
            avg_compare_percentage = (
                sum(compare_percentages) / len(compare_percentages)
                if compare_percentages
                else 0.0
            )
            if self.logger:
                self.logger.debug(
                    f"[SPEED_TEST_HIERARCHY] No specific ranges found, using average: base={avg_base_percentage:.4f}, compare={avg_compare_percentage:.4f}"
                )

        # Calculate percentage difference (metrics_percentage)
        if avg_base_percentage > 0:
            percentage_diff = (
                (avg_compare_percentage - avg_base_percentage) / avg_base_percentage
            ) * 100
        else:
            percentage_diff = -100.0 if avg_compare_percentage > 0 else 0.0

        # Get other metrics (use first value or average)
        moving_averages = [
            d.get("moving_average", 0) or d.get("base_moving_average", 0)
            for d in data_list
        ]
        std_devs = [
            d.get("std_dev", 0) or d.get("base_standard_deviation", 0)
            for d in data_list
        ]

        avg_moving_average = (
            sum(moving_averages) / len(moving_averages) if moving_averages else 0.0
        )
        avg_std_dev = sum(std_devs) / len(std_devs) if std_devs else 0.0

        # Aggregate decision (conservative: No Go > Requires Investigation > Go)
        decisions = [d.get("decision", "Go") for d in data_list]
        if "No Go" in decisions:
            final_decision = "No Go"
        elif "Requires Investigation" in decisions:
            final_decision = "Requires Investigation"
        else:
            final_decision = "Go"

        # Build metrics object matching web_config format exactly
        return {
            "base_device_count": int(total_base_count),
            "compare_device_count": int(total_compare_count),
            "metrics_percentage": round(percentage_diff, 4),
            "base_percentage": round(avg_base_percentage, 4),
            "compare_percentage": round(avg_compare_percentage, 4),
            "base_moving_average": round(avg_moving_average, 4),
            "base_standard_deviation": round(avg_std_dev, 4),
            "decision": final_decision,
            "tickets": "n/a",
            "moving_average": round(
                avg_moving_average, 4
            ),  # Duplicate for compatibility
            "std_dev": round(avg_std_dev, 4),  # Duplicate for compatibility
            "difference": round(percentage_diff, 4),  # Duplicate for compatibility
            "impact_score": 0.0,  # Default to 0.0 as per web_config
        }

    def _extract_protocol(self, marker: str) -> Optional[str]:
        """
        Extract protocol from marker string.

        Examples:
            "ipv4_download CBR" → "ipv4_download"
            "IPV4 Download VCMTS" → "ipv4_download"
        """
        marker_lower = marker.lower()

        # Direct match
        for protocol in self.valid_protocols:
            if protocol in marker_lower:
                return protocol

        # Try pattern matching for formatted strings
        if "ipv4" in marker_lower and "download" in marker_lower:
            return "ipv4_download"
        elif "ipv6" in marker_lower and "download" in marker_lower:
            return "ipv6_download"
        elif "ipv4" in marker_lower and "upload" in marker_lower:
            return "ipv4_upload"
        elif "ipv6" in marker_lower and "upload" in marker_lower:
            return "ipv6_upload"

        return None

    def _extract_cmts(self, marker: str) -> Optional[str]:
        """
        Extract CMTS type from marker string.

        Examples:
            "ipv4_download CBR" → "CBR"
            "ipv4_download E6K" → "E6K"
        """
        parts = marker.split()
        if len(parts) >= 2:
            potential_cmts = parts[-1].upper()
            if potential_cmts in self.valid_cmts:
                return potential_cmts

        # Fallback: Check for direct CMTS matches
        for cmts in self.valid_cmts:
            if cmts in marker.upper():
                return cmts

        return None
