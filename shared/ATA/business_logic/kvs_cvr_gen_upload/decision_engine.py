"""kvs_cvr_gen_upload decision engine implementing feature-specific decision logic."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from src.utils.logger import logger as powertools_logger


class kvs_cvr_gen_uploadDecisionEngine:
    """Handles kvs_cvr_gen_upload Go/No-Go determinations using simplified and 3-sigma modes."""

    def __init__(self, logger: Optional[Any] = None) -> None:
        self.logger = logger or powertools_logger
        self.decision_mode: Optional[str] = None

    def calculate_decision_for_all_markers(
        self,
        metrics_result: Dict[str, Any],
        pipeline_parameters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if pipeline_parameters is None:
            pipeline_parameters = {}

        parameters = pipeline_parameters.get("parameters", {})

        if isinstance(metrics_result, dict):
            actual_metrics = metrics_result.get("metrics_result", metrics_result)
        else:
            self.logger.error("kvs_cvr_gen_upload: Invalid metrics_result type %s", type(metrics_result))
            return self._create_error_response("Invalid metrics result format")

        raw_details = actual_metrics.get("raw_details", [])
        if not raw_details:
            self.logger.warning("kvs_cvr_gen_upload: No raw details found in metrics result", extra={})
            return self._create_no_data_response()

        vtc_entry = actual_metrics.get("vtc_entry", {})
        decision_modes = pipeline_parameters.get("decision_modes", {})
        decision_mode_field = pipeline_parameters.get("decision_mode_field", "release_type")

        release_type = vtc_entry.get(decision_mode_field, "default")
        mode_config = decision_modes.get(
            release_type,
            decision_modes.get("default", {"algorithm": "simplified", "time_window": 15}),
        )

        if isinstance(mode_config, dict):
            self.decision_mode = mode_config.get("algorithm", "simplified")
            time_window = mode_config.get("time_window", 15)
        else:
            self.decision_mode = mode_config
            time_window = 15

        self.logger.info(
            "kvs_cvr_gen_upload: Using decision mode '%s' for release_type '%s'",
            self.decision_mode,
            release_type,
        )

        parameter_decisions: List[Dict[str, Any]] = []
        for entry in raw_details:
            marker = entry.get("marker", "unknown")
            if self.decision_mode == "3sigma":
                decision, reasoning, decision_metrics = self._calculate_3sigma_decision(entry, parameters)
            else:
                decision, reasoning, decision_metrics = self._calculate_simplified_decision(entry)

            parameter_decisions.append(
                {
                    "marker": marker,
                    "decision": self._format_decision(decision),
                    "reasoning": reasoning,
                    "decision_metrics": decision_metrics,
                    "base_version": entry.get("base_version", ""),
                    "compare_version": entry.get("compare_version", ""),
                    "base_affected_count": entry.get("base_affected_count", 0),
                    "compare_affected_count": entry.get("compare_affected_count", 0),
                    "base_total_device_count": entry.get("base_total_device_count", 0),
                    "compare_total_devices": entry.get("compare_total_devices", 0),
                    "base_metrics": entry.get("base_metrics", 0.0),
                    "compare_metrics": entry.get("compare_metrics", 0.0),
                    "difference": entry.get("difference", 0.0),
                    "base_moving_average": entry.get("base_moving_average", 0.0),
                    "base_standard_deviation": entry.get("base_standard_deviation", 0.0),
                    "moving_average": entry.get("moving_average", 0.0),
                    "std_dev": entry.get("std_dev", 0.0),
                }
            )

        overall_decision = self.evaluate_overall_decision(parameter_decisions)
        no_go_count = sum(1 for p in parameter_decisions if p["decision"] == "No Go")

        # Structured decision summary logging for OTEL
        if no_go_count > 0:
            no_go_markers = [p["marker"] for p in parameter_decisions if p["decision"] == "No Go"][:5]
            self.logger.info(
                f"KVS CVR Gen Upload Decision Summary: {no_go_count} No Go markers out of {len(parameter_decisions)} total",
                extra={
                    "total_markers": len(parameter_decisions),
                    "no_go_count": no_go_count,
                    "no_go_markers": no_go_markers,
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "kvs_cvr_gen_upload"
                }
            )
        else:
            self.logger.info(
                f"KVS CVR Gen Upload Decision Summary: All {len(parameter_decisions)} markers passed (Go)",
                extra={
                    "total_markers": len(parameter_decisions),
                    "no_go_count": 0,
                    "final_decision": overall_decision,
                    "decision_mode": self.decision_mode,
                    "feature": "kvs_cvr_gen_upload"
                }
            )

        return {
            "decision": overall_decision,
            "parameters": parameter_decisions,
            "metadata": {
                "decision_mode": self.decision_mode,
                "algorithm": self.decision_mode,
                "decision_mode_field": decision_mode_field,
                "release_type": release_type,
                "analysis_type": "simple_comparison" if self.decision_mode == "simplified" else "3sigma_statistical",
                "decision_logic": "compare_less_than_base" if self.decision_mode == "simplified" else "3sigma_with_rules",
                "total_markers": len(parameter_decisions),
                "no_go_markers": no_go_count,
                "time_window": time_window if isinstance(mode_config, dict) else None,
            },
        }

    def _calculate_simplified_decision(self, entry: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """Simplified decision: compare_percentage >= base_percentage → Go."""
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)

        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go",
            }

        if compare_percentage >= base_current:
            decision = "Go"
            reasoning = "compare_greater_than_or_equal_base"
        else:
            decision = "No Go"
            reasoning = "compare_less_than_base"

        metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "decision_logic": "simple_comparison_success",
        }

        marker = entry.get("marker", "unknown")
        self.logger.debug(
            "kvs_cvr_gen_upload Simplified Decision - %s: base=%.4f%% compare=%.4f%% diff=%.2f%% → %s",
            marker,
            base_current,
            compare_percentage,
            r_freq_diff,
            decision,
        )

        return decision, reasoning, metrics

    def _calculate_3sigma_decision(self, entry: Dict[str, Any], parameters: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
        """3-Sigma decision with threshold, significant drop, and minimum checks."""
        base_current = entry.get("base_metrics", 0.0)
        compare_percentage = entry.get("compare_metrics", 0.0)
        base_affected_count = entry.get("base_affected_count", 0)
        r_freq_diff = entry.get("difference", 0.0)
        base_moving_average = entry.get("base_moving_average", 0.0)
        base_standard_deviation = entry.get("base_standard_deviation", 0.0)

        std_multiplier = parameters.get("CONFIG_ATA_STD_MULTIPLIER", 3.0)
        min_acceptable_success = 95.0  # Customize per feature

        if base_affected_count == 0:
            return "No Go", "base_zero_no_go_rule", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "base_zero_automatic_no_go",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation,
            }

        if compare_percentage >= 99.9:
            return "Go", "ultra_high_success", {
                "base_current": base_current,
                "compare_percentage": compare_percentage,
                "r_freq_diff": r_freq_diff,
                "decision_logic": "ultra_high_success",
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation,
            }

        threshold = base_moving_average - (std_multiplier * base_standard_deviation)

        if base_current > 0:
            percentage_decrease = ((base_current - compare_percentage) / base_current) * 100
        else:
            percentage_decrease = 0.0

        threshold_breached = compare_percentage < threshold
        significant_drop = percentage_decrease > 50.0
        below_minimum = compare_percentage < min_acceptable_success

        if threshold_breached and significant_drop and below_minimum:
            final_decision = "No Go"
            final_reasoning = "threshold_breached_with_significant_drop"
        else:
            final_decision = "Go"
            final_reasoning = "within_acceptable_limits"

        metrics = {
            "base_current": base_current,
            "compare_percentage": compare_percentage,
            "r_freq_diff": r_freq_diff,
            "base_moving_average": base_moving_average,
            "base_standard_deviation": base_standard_deviation,
            "threshold": threshold,
            "threshold_breached": threshold_breached,
            "percentage_decrease": percentage_decrease,
            "significant_drop": significant_drop,
            "below_minimum": below_minimum,
            "decision_logic": "3sigma_statistical_success",
        }

        marker = entry.get("marker", "unknown")
        self.logger.debug(
            "kvs_cvr_gen_upload 3-Sigma Decision - %s: threshold=%.4f%% compare=%.4f%% conditions=[thr:%s drop:%s min:%s] → %s",
            marker,
            threshold,
            compare_percentage,
            threshold_breached,
            significant_drop,
            below_minimum,
            final_decision,
        )

        return final_decision, final_reasoning, metrics

    def evaluate_overall_decision(self, parameter_decisions: List[Dict[str, Any]]) -> str:
        """ANY No-Go marker → overall No-Go."""
        if not parameter_decisions:
            return "Go"
        return "No Go" if any(p.get("decision") == "No Go" for p in parameter_decisions) else "Go"

    def _format_decision(self, decision: str) -> str:
        if not decision:
            return "No Go"
        normalized = str(decision).lower().strip()
        if normalized in {"go", "pass", "success", "yes", "true", "1"}:
            return "Go"
        if normalized in {"no go", "no-go", "nogo", "fail", "failure", "no", "false", "0"}:
            return "No Go"
        self.logger.warning("kvs_cvr_gen_upload: Unknown decision format: %s", decision)
        return "No Go"

    def _create_error_response(self, error_message: str) -> Dict[str, Any]:
        return {
            "decision": "No Go",
            "parameters": [],
            "metadata": {
                "error": error_message,
                "decision_mode": self.decision_mode or "unknown",
                "analysis_type": "error",
                "total_markers": 0,
                "no_go_markers": 0,
            },
        }

    def _create_no_data_response(self) -> Dict[str, Any]:
        return {
            "decision": "Go",
            "parameters": [
                {
                    "marker": "NO_DATA",
                    "decision": "Go",
                    "reasoning": "no_data_available",
                    "decision_metrics": {},
                }
            ],
            "metadata": {
                "decision_mode": self.decision_mode or "simplified",
                "analysis_type": "no_data",
                "total_markers": 0,
                "no_go_markers": 0,
            },
        }
