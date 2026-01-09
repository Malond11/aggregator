"""CPU Info Video Workflow Coordinator following the golden data-separation pattern."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from typing import Any, Dict, List, Optional

import pandas as pd

from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.data_layer.connection_manager import ConnectionManager
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_orchestrator import (
    PenetrationFilterResult,
    PenetrationOrchestrator,
)
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    determine_version_type,
    normalize_penetration,
    tag_dataframe_with_version_info,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.business_logic.cpu_info_video.metrics_calculator import CpuInfoVideoMetricsCalculator
from shared.ATA.business_logic.cpu_info_video.decision_engine import CpuInfoVideoDecisionEngine
from src.utils.logger import logger as global_logger


class CpuInfoVideoWorkflowCoordinator:
    """Dedicated workflow coordinator for cpu_info_video analysis."""

    def __init__(self, connection_manager: ConnectionManager, service_registry: Any) -> None:
        self.connection_manager = connection_manager
        self.service_registry = service_registry

        try:
            self.logger = service_registry.get_service("logger")
        except Exception:
            self.logger = global_logger

        try:
            self.data_fetcher = service_registry.get_service("data_fetcher")
        except Exception:
            self.data_fetcher = DataFetcher(connection_manager)

        self.pipeline_config = self._load_pipeline_config()

        self.metrics_calculator = CpuInfoVideoMetricsCalculator(self.logger)
        self.decision_engine = CpuInfoVideoDecisionEngine(self.logger)
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)
        self.feature_name = "cpu_info_video"

        self.logger.info(
            "CpuInfoVideoWorkflowCoordinator initialized with data-separation safeguards"
        , extra={})

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        parameters = parameters or {}
        pipeline_defaults = dict(self.pipeline_config.get("parameters", {}))

        results: List[Dict[str, Any]] = []

        for vtc_entry in vtc_entries:
            event = {
                "feature": parameters.get("feature", self.feature_name),
                "platform": parameters.get("platform") or vtc_entry.get("platform"),
                "partner": parameters.get("partner") or vtc_entry.get("partner"),
                "compare_date": parameters.get("compare_date") or vtc_entry.get("compare_date"),
            }

            try:
                result = self.process_single_vtc_entry(
                    vtc_entry,
                    parameters,
                    dict(pipeline_defaults),
                    event,
                )

                if result and result.get("parameters"):
                    results.append(result)
                else:
                    self.logger.info(
                        "CPU Info Video: skipping empty result",
                        extra={
                            "base_version": vtc_entry.get("base_version"),
                            "compare_version": vtc_entry.get("compare_version"),
                        },
                    )
            except Exception as exc:
                self.logger.exception(
                    "CPU Info Video: Failed to process VTC entry",
                    extra={
                        "base_version": vtc_entry.get("base_version"),
                        "compare_version": vtc_entry.get("compare_version"),
                        "error": str(exc),
                    },
                )
                results.append(self._build_error_result(vtc_entry, event, str(exc)))

        return results

    def process_single_vtc_entry(
        self,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        pipeline_defaults: Dict[str, Any],
        event: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        vtc_id = str(vtc_entry.get("_id") or vtc_entry.get("vtc_id") or "unknown")
        run_id = str(vtc_entry.get("run_id") or vtc_id)

        apply_gate_wise_override(vtc_entry)

        base_version = vtc_entry.get("base_version")
        compare_version = vtc_entry.get("compare_version")
        partner = vtc_entry.get("partner") or parameters.get("partner")
        platform = vtc_entry.get("platform") or parameters.get("platform")
        compare_date_value = vtc_entry.get("compare_date") or parameters.get("compare_date")

        if not all([base_version, compare_version, compare_date_value, partner]):
            self.logger.warning(
                "CPU Info Video: Missing required VTC fields",
                extra={
                    "vtc_id": vtc_id,
                    "base_version": base_version,
                    "compare_version": compare_version,
                    "partner": partner,
                },
            )
            return None

        comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
        release_type = vtc_entry.get("release_type", parameters.get("release_type", "post"))

        strategy = ComparisonStrategyFactory.get_strategy(comparison_type)
        strategy_metadata = strategy.get_comparison_metadata(vtc_entry)
        strategy_windows = strategy.get_data_windows(release_type, self.pipeline_config)

        resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
        base_version_date = self._coerce_date(resolved_dates.get("base_version_date") or compare_date_value)
        compare_version_date = self._coerce_date(
            resolved_dates.get("compare_version_date") or compare_date_value
        )
        compare_date = self._coerce_date(compare_date_value)

        if base_version_date is None or compare_version_date is None or compare_date is None:
            self.logger.error(
                "CPU Info Video: Unable to resolve version dates",
                extra={
                    "vtc_id": vtc_id,
                    "base_version_date": resolved_dates.get("base_version_date"),
                    "compare_version_date": resolved_dates.get("compare_version_date"),
                    "compare_date": compare_date_value,
                },
            )
            return None

        temporal_config = None
        base_date_str = base_version_date.strftime("%Y-%m-%d")
        compare_date_str = compare_version_date.strftime("%Y-%m-%d")
        if base_date_str and compare_date_str:
            temporal_config = strategy.should_use_compare_historical(base_date_str, compare_date_str)

        time_windows = self._resolve_time_windows(release_type, pipeline_defaults, strategy_windows)
        affected_window = max(time_windows.get("affected_days", 1), 1)
        statistical_window = max(time_windows.get("statistical_days", 15), 1)
        base_fetch_window = max(statistical_window, affected_window)
        compare_fetch_window = affected_window

        filter_result = self._resolve_penetration_filters(vtc_entry, strategy_metadata)
        pen_context = filter_result.penetration_context
        sanitized_filters = dict(filter_result)

        pipeline_parameters = self._build_pipeline_parameters(
            base_version_date=base_date_str,
            compare_version_date=compare_date_str,
            partner=partner,
            comparison_type=comparison_type,
            strategy_metadata=strategy_metadata,
            strategy_windows=strategy_windows,
            temporal_config=temporal_config,
            time_windows={
                "affected_days": affected_window,
                "statistical_days": statistical_window,
            },
            penetration_context=pen_context.pipeline_parameters,
            resolved_dates=resolved_dates,
            base_parameters=pipeline_defaults,
            vtc_entry=vtc_entry,
        )

        pipeline_parameters["penetration_filters"] = pen_context.pipeline_parameters
        pipeline_parameters["penetration_filters_metadata"] = sanitized_filters
        pipeline_parameters["penetration_filters_context"] = pen_context.raw_context
        pipeline_parameters["penetration_tag_type"] = pen_context.tag_name
        pipeline_parameters["penetration_tag_active"] = pen_context.tag_active
        pipeline_parameters["penetration_sub_type"] = pen_context.sub_type_name
        pipeline_parameters["release_type"] = release_type
        pipeline_parameters["affected_device_count_window"] = affected_window
        pipeline_parameters["statistical_analysis_window"] = statistical_window
        pipeline_parameters["partner"] = partner
        pipeline_parameters["resolved_dates"] = resolved_dates

        base_raw_df = self._fetch_version_slice(
            version=base_version,
            version_date=base_version_date,
            partner=partner,
            platform=platform,
            window_days=base_fetch_window,
            filters=pen_context.base_fetch_filters,
            components=pen_context.base_components,
            sub_type=pen_context.sub_type_name,
            tag_type=pen_context.tag_name if pen_context.tag_active else None,
            is_combined=pen_context.is_base_combined,
            vtc_entry=vtc_entry,
            run_id=run_id,
            vtc_id=vtc_id,
            context_label="base",
        )

        compare_raw_df = self._fetch_version_slice(
            version=compare_version,
            version_date=compare_version_date,
            partner=partner,
            platform=platform,
            window_days=compare_fetch_window,
            filters=pen_context.compare_fetch_filters,
            components=pen_context.compare_components,
            sub_type=pen_context.sub_type_name,
            tag_type=pen_context.tag_name if pen_context.tag_active else None,
            is_combined=pen_context.is_compare_combined,
            vtc_entry=vtc_entry,
            run_id=run_id,
            vtc_id=vtc_id,
            context_label="compare",
        )

        if base_raw_df.empty or compare_raw_df.empty:
            self.logger.warning(
                "CPU Info Video: No data fetched for analysis window",
                extra={
                    "vtc_id": vtc_id,
                    "base_rows": len(base_raw_df),
                    "compare_rows": len(compare_raw_df),
                },
            )
            return None

        base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, affected_window)
        base_statistical_df = self._filter_by_date_window(base_raw_df, base_version_date, statistical_window)
        compare_affected_df = self._filter_by_date_window(
            compare_raw_df,
            compare_version_date,
            compare_fetch_window,
        )

        self.logger.info(
            "CPU Info Video: Coordinator windows applied",
            extra={
                "vtc_id": vtc_id,
                "run_id": run_id,
                "base_fetch_rows": len(base_raw_df),
                "compare_fetch_rows": len(compare_raw_df),
                "base_affected_rows": len(base_affected_df),
                "base_statistical_rows": len(base_statistical_df),
                "compare_affected_rows": len(compare_affected_df),
                "affected_window": affected_window,
                "statistical_window": statistical_window,
            },
        )

        metrics_result = self.metrics_calculator.calculate_metrics_separated(
            base_raw_data=base_affected_df,
            base_statistical_data=base_statistical_df,
            compare_raw_data=compare_affected_df,
            base_version=base_version,
            compare_version=compare_version,
            base_version_date=base_version_date,
            compare_version_date=compare_version_date,
            compare_date=compare_date,
            partner=partner,
            vtc_entry=vtc_entry,
            pipeline_parameters=pipeline_parameters,
        )

        if not metrics_result or not metrics_result.get("raw_details"):
            self.logger.warning(
                "CPU Info Video: Metrics calculation returned no data",
                extra={"vtc_id": vtc_id, "run_id": run_id},
            )
            return None

        decision_result = self.decision_engine.calculate_decision_for_all_markers(
            metrics_result,
            pipeline_parameters,
        )

        return self._build_result_document(
            decision_result,
            vtc_entry,
            event,
            pipeline_parameters,
        )

    # ------------------------------------------------------------------
    # Helper methods
    # ------------------------------------------------------------------
    def _load_pipeline_config(self) -> Dict[str, Any]:
        config_path = "shared/ATA/configuration/pipelines/cpu_info_video.json"
        try:
            with open(config_path, "r") as handle:
                config = json.load(handle)
                self.logger.info(
                    "CPU Info Video: Loaded pipeline configuration",
                    extra={"config_path": config_path},
                )
                return config
        except Exception as exc:
            self.logger.warning(
                "CPU Info Video: Unable to load pipeline config, defaulting",
                extra={"error": str(exc)},
            )
            return {
                "decision_modes": {
                    "pre": {"affected_device_count_window": 60, "statistical_analysis_window": 15},
                    "post": {"affected_device_count_window": 1, "statistical_analysis_window": 15},
                }
            }

    def _resolve_time_windows(
        self,
        release_type: str,
        pipeline_parameters: Dict[str, Any],
        strategy_windows: Optional[Dict[str, Any]],
    ) -> Dict[str, int]:
        decision_modes = self.pipeline_config.get("decision_modes", {})
        mode_config = decision_modes.get(release_type, decision_modes.get("post", {}))

        strategy_windows = strategy_windows or {}

        affected_days = mode_config.get(
            "affected_device_count_window",
            strategy_windows.get("affected", pipeline_parameters.get("affected_device_count_window", 1)),
        )
        statistical_days = mode_config.get(
            "statistical_analysis_window",
            strategy_windows.get("statistical", pipeline_parameters.get("statistical_analysis_window", 15)),
        )

        return {
            "affected_days": int(affected_days or 1),
            "statistical_days": int(statistical_days or 15),
        }

    def _build_pipeline_parameters(
        self,
        *,
        base_version_date: str,
        compare_version_date: str,
        partner: Optional[str],
        comparison_type: Optional[str],
        strategy_metadata: Optional[Dict[str, Any]],
        strategy_windows: Optional[Dict[str, Any]],
        temporal_config: Optional[Dict[str, Any]],
        time_windows: Dict[str, int],
        penetration_context: Dict[str, Any],
        resolved_dates: Dict[str, Any],
        base_parameters: Dict[str, Any],
        vtc_entry: Dict[str, Any],
    ) -> Dict[str, Any]:
        params = {
            "parameters": base_parameters,
            "decision_modes": self.pipeline_config.get("decision_modes", {}),
            "decision_mode_field": self.pipeline_config.get("decision_mode_field", "release_type"),
            "time_window": time_windows.get("statistical_days", 15),
            "affected_device_count_window": time_windows.get("affected_days", 1),
            "statistical_analysis_window": time_windows.get("statistical_days", 15),
            "penetration_filters": penetration_context,
            "comparison_type": comparison_type,
            "comparison_strategy_metadata": strategy_metadata,
            "comparison_temporal_config": temporal_config,
            "comparison_windows": strategy_windows,
            "resolved_dates": resolved_dates,
            "partner": partner,
            "base_version_date": base_version_date,
            "compare_version_date": compare_version_date,
            "vtc_entry": vtc_entry,
        }
        return params

    def _resolve_penetration_filters(
        self,
        vtc_entry: Optional[Dict[str, Any]],
        strategy_metadata: Optional[Dict[str, Any]],
    ) -> PenetrationFilterResult:
        pen_context = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry or {},
            strategy_metadata,
        )

        metadata = pen_context.to_pipeline_metadata()
        metadata.update(
            {
                "base_filters": metadata.get("base"),
                "compare_filters": metadata.get("compare"),
                "effective_base": pen_context.raw_context.get("effective_base_penetration"),
                "effective_compare": pen_context.raw_context.get("effective_compare_penetration"),
            }
        )

        return PenetrationFilterResult(pen_context, metadata)

    def _fetch_version_slice(
        self,
        *,
        version: str,
        version_date: datetime,
        partner: Optional[str],
        platform: Optional[str],
        window_days: int,
        filters: Optional[List[str]],
        components: Optional[List[str]],
        sub_type: Optional[str],
        tag_type: Optional[str],
        is_combined: bool,
        vtc_entry: Dict[str, Any],
        run_id: str,
        vtc_id: str,
        context_label: str,
    ) -> pd.DataFrame:
        def _fetch(
            override_filters: Optional[List[str]],
            data_source: str,
        ) -> pd.DataFrame:
            start_date = version_date - timedelta(days=window_days - 1)
            df = self._run_daily_metrics_fetch(
                version=version,
                partner=partner,
                platform=platform,
                start_date=start_date,
                end_date=version_date,
                penetration_filters=override_filters,
            )
            if df.empty:
                return df

            version_hint = determine_version_type(version, vtc_entry)
            return tag_dataframe_with_version_info(
                df,
                vtc_entry,
                data_source=data_source,
                version_hint=version_hint,
                run_id=run_id,
            )

        if is_combined and components:
            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=components,
                sub_type=sub_type,
                fetch_callback=lambda component_filters, component_label: _fetch(
                    component_filters,
                    f"{context_label}_{component_label}",
                ),
                run_id=run_id,
                vtc_id=vtc_id,
                context=context_label,
                tag_type=tag_type,
            )

            if component_results:
                aggregated_df = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=vtc_entry.get(
                        "base_total_device_count"
                        if context_label == "base"
                        else "compare_total_device_count",
                        0,
                    ),
                    feature_name=self.feature_name,
                )

                version_hint = determine_version_type(version, vtc_entry)
                aggregated_df["_original_penetration"] = (
                    vtc_entry.get("base_penetration")
                    if context_label == "base"
                    else vtc_entry.get("current_penetration")
                )

                return tag_dataframe_with_version_info(
                    aggregated_df,
                    vtc_entry,
                    data_source=context_label,
                    version_hint=version_hint,
                    run_id=run_id,
                )

            return pd.DataFrame()

        direct_df = _fetch(filters, context_label)
        return self._prepare_dataframe(direct_df, context_label)

    def _prepare_dataframe(self, data: pd.DataFrame, data_source: str) -> pd.DataFrame:
        df = self._ensure_dataframe(data)
        if df.empty:
            return df

        if "metrics_date" in df.columns:
            df = df.copy()
            df["metrics_date"] = pd.to_datetime(df["metrics_date"], errors="coerce")
            df["metrics_date"] = df["metrics_date"].dt.tz_localize(None)
            df = df[df["metrics_date"].notna()]
            df["metrics_date"] = df["metrics_date"].dt.normalize()

        df["_data_source"] = data_source
        return df

    def _run_daily_metrics_fetch(
        self,
        *,
        version: str,
        partner: Optional[str],
        platform: Optional[str],
        start_date: datetime,
        end_date: datetime,
        penetration_filters: Optional[List[str]],
    ) -> pd.DataFrame:
        versions = self._expand_versions([version])

        try:
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=versions,
                start_date=start_date,
                end_date=end_date,
                feature=self.feature_name,
                platform=platform,
                partner=partner,
                penetration=penetration_filters,
            )
        except Exception as exc:
            self.logger.error(
                "CPU Info Video: Failed to fetch daily metrics",
                extra={"error": str(exc), "version": version},
            )
            return pd.DataFrame()

        return self._ensure_dataframe(data)

    def _filter_by_date_window(
        self,
        df: pd.DataFrame,
        reference_date: datetime,
        window_days: int,
    ) -> pd.DataFrame:
        if df.empty or window_days <= 0 or reference_date is None:
            return df.copy()

        working = df.copy()

        if "metrics_date" not in working.columns:
            self.logger.warning("CPU Info Video: metrics_date column missing for date filtering", extra={})
            return working

        reference_ts = pd.Timestamp(reference_date).normalize()
        start_ts = reference_ts - pd.Timedelta(days=window_days - 1)

        mask = (working["metrics_date"] >= start_ts) & (working["metrics_date"] <= reference_ts)
        filtered = working[mask]

        self.logger.debug(
            "CPU Info Video: Date filtering applied",
            extra={
                "reference_date": reference_ts.strftime("%Y-%m-%d"),
                "start_date": start_ts.strftime("%Y-%m-%d"),
                "before_rows": len(working),
                "after_rows": len(filtered),
                "window_days": window_days,
            },
        )

        return filtered

    def _expand_versions(self, versions: List[str]) -> List[str]:
        expanded: List[str] = []
        for version in versions:
            if not version:
                continue
            if " + " in version:
                expanded.extend(v.strip() for v in version.split(" + ") if v.strip())
            else:
                expanded.append(version)
        return list(dict.fromkeys(expanded))

    def _coerce_date(self, value: Optional[Any]) -> Optional[datetime]:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, pd.Timestamp):
            return value.to_pydatetime()
        try:
            parsed = pd.to_datetime(value, errors="coerce")
        except Exception:
            return None
        if pd.isna(parsed):
            return None
        try:
            return parsed.to_pydatetime()
        except AttributeError:
            return None

    def _ensure_dataframe(self, data: Any) -> pd.DataFrame:
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data) if data else pd.DataFrame()
        if isinstance(data, dict):
            return pd.DataFrame([data])
        if data is None:
            return pd.DataFrame()
        return pd.DataFrame(data)

    def _build_result_document(
        self,
        decision_result: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        event: Dict[str, Any],
        pipeline_parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        parameters = {}
        for marker_data in decision_result.get("parameters", []):
            marker_name = marker_data.get("marker")
            if not marker_name:
                continue

            base_moving_average = round(float(marker_data.get("base_moving_average", 0.0)), 4)
            base_standard_deviation = round(
                float(marker_data.get("base_standard_deviation", 0.0)), 4
            )
            difference_value = round(float(marker_data.get("difference", 0.0)), 4)
            metrics = {
                "base_device_count": int(marker_data.get("base_affected_count", 0)),
                "compare_device_count": int(marker_data.get("compare_affected_count", 0)),
                "base_percentage": round(float(marker_data.get("base_metrics", 0.0)), 4),
                "compare_percentage": round(float(marker_data.get("compare_metrics", 0.0)), 4),
                "difference": difference_value,
                "metrics_percentage": difference_value,
                "moving_average": round(float(marker_data.get("moving_average", 0.0)), 4),
                "std_dev": round(float(marker_data.get("std_dev", 0.0)), 4),
                "base_moving_average": base_moving_average,
                "base_standard_deviation": base_standard_deviation,
                "decision": marker_data.get("decision", "Go"),
                "tickets": marker_data.get("tickets", "n/a"),
                "impact_score": 0.0,
            }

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
            for key in percentile_keys:
                raw_value = marker_data.get(key)
                if raw_value is None:
                    metrics[key] = 0.0
                    continue
                try:
                    metrics[key] = round(float(raw_value), 4)
                except (TypeError, ValueError):
                    metrics[key] = 0.0
            parameters[marker_name] = {"metrics": metrics}

        if not parameters:
            return None

        compare_date = event.get("compare_date") or vtc_entry.get("compare_date")
        if isinstance(compare_date, str) and compare_date:
            compare_date_obj = datetime.strptime(compare_date, "%Y-%m-%d")
        elif isinstance(compare_date, datetime):
            compare_date_obj = compare_date
        else:
            compare_date_obj = datetime.utcnow()
        compare_timestamp_ms = int(compare_date_obj.timestamp() * 1000)

        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc={
                "feature": self.feature_name,
                "metrics_date": compare_date_obj,
                "xconf_group": normalize_penetration(vtc_entry.get("base_penetration", "")),
                "rdk_type": vtc_entry.get("platform", "rdkv"),
                "tenant_id": "default",
                "timestamp": compare_timestamp_ms,
            },
            vtc_entry=vtc_entry,
            attributes=ATAResultSchema.build_attributes(
                vtc_entry=vtc_entry,
                base_total_count=vtc_entry.get("base_total_device_count", 0),
                compare_total_count=vtc_entry.get("compare_total_device_count", 0),
            ),
            parameters=parameters,
            analysis_date=compare_date,
        )

        if result is None:
            self.logger.info(
                "[CPU_INFO_VIDEO] Skipping result due to empty parameters",
                extra={
                    "vtc_id": str(vtc_entry.get("_id", "unknown")),
                    "run_id": vtc_entry.get("run_id"),
                },
            )
            return None

        return result

    def _build_error_result(self, vtc_entry: Dict[str, Any], event: Dict[str, Any], error_msg: str) -> Dict[str, Any]:
        return {
            "created_date": datetime.utcnow(),
            "timestamp": int(datetime.utcnow().timestamp() * 1000),
            "attributes": {
                "feature": self.feature_name,
                "base_version": vtc_entry.get("base_version"),
                "compare_version": vtc_entry.get("compare_version"),
                "platform": event.get("platform"),
                "partner": event.get("partner"),
            },
            "parameters": {},
            "status": "error",
            "error_message": error_msg,
        }
