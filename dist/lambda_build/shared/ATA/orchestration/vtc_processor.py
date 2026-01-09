"""
VTC Processor Module

Handles VTC entry validation, filtering, and preparation to ensure only valid entries
are processed by the main ATA pipeline. This improves Lambda performance by eliminating
wasted processing cycles on invalid VTC entries with missing device counts.

Author: ATA Team
Created: 2025-07-30
"""

from typing import List, Dict, Any, Optional, Tuple
import logging
from datetime import datetime
try:
    import boto3
    from botocore.exceptions import ClientError
    boto3_available = True
except ImportError:
    boto3 = None
    ClientError = None
    boto3_available = False
# Import logger utilities
from src.utils.logger import logger, log_operation, is_debug_enabled


class VTCProcessor:
    """
    Handles VTC entry validation, filtering, and preparation.
    
    This processor ensures that only valid VTC entries with proper device counts
    are passed to the main analysis pipeline, preventing wasted processing cycles
    and improving Lambda performance.
    
    Key responsibilities:
    - Validate VTC entries for required fields and device counts
    - Filter out invalid entries before processing
    - Collect and report statistics on filtered entries
    - Send metrics to CloudWatch for monitoring
    """
    
    def __init__(self, logger: Optional[logging.Logger] = None):
        """
        Initialize VTC Processor with optional logger.
        
        Args:
            logger: Optional logger instance. If not provided, creates a new one.
        """
        # Use provided logger or Powertools logger
        self.logger = logger or powertools_logger
        self.reset_statistics()
        
    def reset_statistics(self) -> None:
        """Reset filtering statistics for a new processing run."""
        self.filtering_stats = {
            "run_id": datetime.utcnow().isoformat(),
            "total_processed": 0,
            "valid_entries": 0,
            "filtered_entries": 0,
            "invalid_base_count": 0,
            "invalid_compare_count": 0,
            "both_counts_zero": 0,
            "base_equals_compare": 0,
            "missing_required_fields": 0,
            "filtered_vtc_ids": [],
            "sample_filtered_entries": []  # Keep first 5 for debugging
        }
    
    def process_vtc_entries(self, vtc_entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Main entry point for VTC processing.
        Filters out invalid VTC entries and returns only valid ones.
        
        Args:
            vtc_entries: List of raw VTC entries from database
            
        Returns:
            List of valid VTC entries ready for processing
        """
        if not vtc_entries:
            self.logger.warning("No VTC entries provided for processing",
                extra={
                    "module": "vtc_processor",
                    "function": "filter_vtcs"
                })
            return []
        
        self.reset_statistics()
        valid_entries = []
        
        # Log start at DEBUG level to reduce verbosity
        self.logger.debug(
            f"Starting VTC validation for {len(vtc_entries)} entries",
            extra={"total_entries": len(vtc_entries)}
        )
        
        for vtc in vtc_entries:
            self.filtering_stats["total_processed"] += 1
            
            validation_result = self._validate_vtc_entry(vtc)
            
            if validation_result["is_valid"]:
                valid_entries.append(vtc)
                self.filtering_stats["valid_entries"] += 1
            else:
                self._handle_invalid_vtc(vtc, validation_result["reasons"])
                
        self._log_filtering_summary()
        self._send_cloudwatch_metrics()
        
        return valid_entries
    
    def _validate_vtc_entry(self, vtc: Dict[str, Any]) -> Dict[str, Any]:
        """
        Validate a single VTC entry.
        
        Args:
            vtc: VTC entry to validate
            
        Returns:
            Dict with 'is_valid' boolean and 'reasons' list
        """
        reasons = []
        
        # Check required fields
        required_fields = ['base_version', 'compare_version', 'partner', 'compare_date']
        missing_fields = [field for field in required_fields if not vtc.get(field)]
        
        if missing_fields:
            reasons.append(f"Missing required fields: {missing_fields}")
            self.filtering_stats["missing_required_fields"] += 1
        
        # Check device counts
        base_count = vtc.get('base_total_device_count', 0)
        compare_count = vtc.get('compare_total_device_count', 0)
        
        if base_count == 0:
            reasons.append("base_total_device_count is 0")
            self.filtering_stats["invalid_base_count"] += 1
            
        if compare_count == 0:
            reasons.append("compare_total_device_count is 0")
            self.filtering_stats["invalid_compare_count"] += 1
            
        if base_count == 0 and compare_count == 0:
            self.filtering_stats["both_counts_zero"] += 1
        
        # Check if base and compare versions are identical
        if vtc.get('base_version') and vtc.get('base_version') == vtc.get('compare_version'):
            reasons.append("base_version equals compare_version")
            self.filtering_stats["base_equals_compare"] += 1
        
        return {
            "is_valid": len(reasons) == 0,
            "reasons": reasons
        }
    
    def _handle_invalid_vtc(self, vtc: Dict[str, Any], reasons: List[str]) -> None:
        """
        Handle invalid VTC entry by logging and collecting statistics.
        
        Args:
            vtc: Invalid VTC entry
            reasons: List of validation failure reasons
        """
        self.filtering_stats["filtered_entries"] += 1
        
        vtc_id = vtc.get('_id', 'unknown')
        self.filtering_stats["filtered_vtc_ids"].append(str(vtc_id))
        
        # Keep first 5 examples for debugging
        if len(self.filtering_stats["sample_filtered_entries"]) < 5:
            self.filtering_stats["sample_filtered_entries"].append({
                "vtc_id": str(vtc_id),
                "base_version": vtc.get('base_version', ''),
                "compare_version": vtc.get('compare_version', ''),
                "base_count": vtc.get('base_total_device_count', 0),
                "compare_count": vtc.get('compare_total_device_count', 0),
                "partner": vtc.get('partner', ''),
                "reasons": reasons
            })
        
        # Individual logging removed - consolidated in summary to reduce log volume
        # Statistics are still collected for the summary report
    
    def _log_filtering_summary(self) -> None:
        """Log comprehensive filtering summary.

        Emits VTC metrics as top-level OTEL attributes matching ES mapping:
        - Attributes.total_vtc_entries
        - Attributes.filtered_entries
        - Attributes.remaining_vtc_entries
        - Attributes.filtered_percentage
        """
        stats = self.filtering_stats
        filtered_percentage = (
            (stats["filtered_entries"] / stats["total_processed"] * 100)
            if stats["total_processed"] > 0 else 0
        )

        # Build filter reason breakdown for clarity
        filter_reasons = []
        if stats["invalid_base_count"] > 0:
            filter_reasons.append(f"zero_base_count={stats['invalid_base_count']}")
        if stats["invalid_compare_count"] > 0:
            filter_reasons.append(f"zero_compare_count={stats['invalid_compare_count']}")
        if stats["both_counts_zero"] > 0:
            filter_reasons.append(f"both_zero={stats['both_counts_zero']}")
        if stats["base_equals_compare"] > 0:
            filter_reasons.append(f"base_equals_compare={stats['base_equals_compare']}")
        if stats["missing_required_fields"] > 0:
            filter_reasons.append(f"missing_fields={stats['missing_required_fields']}")

        # Human-readable details (non-metric info)
        details = {
            "filter_breakdown": ", ".join(filter_reasons) if filter_reasons else "none",
            "sample_filtered_ids": [entry["vtc_id"] for entry in stats["sample_filtered_entries"][:3]]
        }

        # Add detailed breakdown if in debug mode
        if is_debug_enabled() and stats["sample_filtered_entries"]:
            details["sample_details"] = stats["sample_filtered_entries"][:3]

        # Log with appropriate level based on filtering rate
        log_level = "warning" if filtered_percentage > 20 else "info"

        # Emit VTC metrics as top-level OTEL attributes (matching ES mapping)
        log_operation(
            "VTC Filtering Summary",
            details=details,
            status=log_level,
            # Top-level attributes for ES/Grafana queries
            total_vtc_entries=stats["total_processed"],
            filtered_entries=stats["filtered_entries"],
            remaining_vtc_entries=stats["valid_entries"],
            filtered_percentage=round(filtered_percentage, 2)
        )
        
        # Additional warning if high filtering rate
        if filtered_percentage > 20:
            log_operation(
                "VTC_PROCESSOR: High filtering rate detected - investigate upstream data quality",
                details={
                    "filtered_percentage": filtered_percentage,
                    "action_required": "Review VTC generation process"
                },
                status="warning"
            )
    
    def _send_cloudwatch_metrics(self) -> None:
        """Send filtering statistics to CloudWatch."""
        try:
            # Check if boto3 is available and we're running in Lambda
            if not boto3_available or not self._is_aws_environment():
                self.logger.info(
                    f"VTC_PROCESSOR: Running locally - skipping CloudWatch metrics. "
                    f"Would have sent: Filtered {self.filtering_stats['filtered_entries']} entries"
                )
                return
                
            cloudwatch = boto3.client('cloudwatch')
            
            # Calculate percentage
            filtered_percentage = (
                (self.filtering_stats['filtered_entries'] / 
                 self.filtering_stats['total_processed'] * 100)
                if self.filtering_stats['total_processed'] > 0 else 0
            )
            
            # Send key metrics
            metrics = [
                {
                    'MetricName': 'VTCFilteredCount',
                    'Value': self.filtering_stats['filtered_entries'],
                    'Unit': 'Count'
                },
                {
                    'MetricName': 'VTCFilteredPercentage',
                    'Value': filtered_percentage,
                    'Unit': 'Percent'
                },
                {
                    'MetricName': 'VTCProcessedCount',
                    'Value': self.filtering_stats['total_processed'],
                    'Unit': 'Count'
                },
                {
                    'MetricName': 'VTCValidCount',
                    'Value': self.filtering_stats['valid_entries'],
                    'Unit': 'Count'
                }
            ]
            
            # Add dimension for feature if available
            dimensions = [
                {
                    'Name': 'Environment',
                    'Value': 'Production'
                }
            ]
            
            for metric in metrics:
                metric['Dimensions'] = dimensions
                
            cloudwatch.put_metric_data(
                Namespace='ATA/VTCProcessor',
                MetricData=metrics
            )
            
            self.logger.info(
                f"VTC_PROCESSOR: Successfully sent CloudWatch metrics - "
                f"Filtered {self.filtering_stats['filtered_entries']} entries ({filtered_percentage:.1f}%)"
            )
            
        except ClientError as e:
            self.logger.error(f"Failed to send CloudWatch metrics: {e}",
                extra={
                    "component": "vtc_processor",
                    "function": "_send_cloudwatch_metrics",
                    "error_type": "ClientError"
                })
        except Exception as e:
            self.logger.error(f"Unexpected error sending CloudWatch metrics: {e}",
                extra={
                    "component": "vtc_processor",
                    "function": "_send_cloudwatch_metrics",
                    "error_type": type(e).__name__
                })
    
    def _is_aws_environment(self) -> bool:
        """Check if running in AWS environment (Lambda or EC2)."""
        import os
        return any([
            os.environ.get('AWS_LAMBDA_FUNCTION_NAME'),
            os.environ.get('AWS_EXECUTION_ENV'),
            os.environ.get('AWS_REGION')
        ])
    
    def get_statistics(self) -> Dict[str, Any]:
        """
        Get current filtering statistics.
        
        Returns:
            Copy of current filtering statistics
        """
        return self.filtering_stats.copy()
    
    def get_filtering_report(self) -> str:
        """
        Generate a human-readable filtering report.
        
        Returns:
            Formatted string report of filtering statistics
        """
        stats = self.filtering_stats
        filtered_percentage = (
            (stats["filtered_entries"] / stats["total_processed"] * 100)
            if stats["total_processed"] > 0 else 0
        )
        
        report = f"""
VTC Filtering Report
====================
Run ID: {stats["run_id"]}
Total Processed: {stats["total_processed"]}
Valid Entries: {stats["valid_entries"]}
Filtered Entries: {stats["filtered_entries"]} ({filtered_percentage:.1f}%)

Filtering Reasons Breakdown:
- Invalid Base Count (0): {stats["invalid_base_count"]}
- Invalid Compare Count (0): {stats["invalid_compare_count"]}
- Both Counts Zero: {stats["both_counts_zero"]}
- Base Equals Compare: {stats["base_equals_compare"]}
- Missing Required Fields: {stats["missing_required_fields"]}
"""
        
        if stats["sample_filtered_entries"]:
            report += "\nSample Filtered Entries:\n"
            for i, entry in enumerate(stats["sample_filtered_entries"], 1):
                report += f"\n{i}. VTC ID: {entry['vtc_id']}\n"
                report += f"   Base: {entry['base_version']} (count: {entry['base_count']})\n"
                report += f"   Compare: {entry['compare_version']} (count: {entry['compare_count']})\n"
                report += f"   Reasons: {', '.join(entry['reasons'])}\n"
        
        return report