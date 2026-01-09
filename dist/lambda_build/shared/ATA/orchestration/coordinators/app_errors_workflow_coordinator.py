#!/usr/bin/env python3
"""
App Error-specific Workflow Coordinator

Provides dedicated orchestration for the app_error feature,
handling hierarchical data processing and complete data separation.
"""

from typing import Any, Dict, Iterable, List, Optional, Union
from datetime import datetime, timedelta
import importlib
import json
import uuid

import pandas as pd

from shared.ATA.business_logic.app_errors.hierarchical_reconstructor import (
    AppErrorHierarchicalReconstructor,
)
from shared.ATA.ata_result_schema import ATAResultSchema, SchemaTransformer
from src.utils.logger import logger, log_operation, set_vtc_context, clear_vtc_context
from shared.ATA.orchestration.penetration_orchestrator import (
    PenetrationFilterResult,
    PenetrationOrchestrator,
)
from shared.ATA.orchestration.penetration_aggregator import (
    aggregate_penetration_metrics,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from shared.ATA.orchestration.comparison_strategies import ComparisonStrategyFactory
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    determine_version_type,
    is_combined_penetration,
    is_subtype_strict,
    normalize_penetration,
    normalize_penetration_components,
    normalize_xconf_value,
    resolve_xconf_group_from_vtc,
    split_penetration,
    tag_dataframe_with_version_info,
)


class AppErrorsWorkflowCoordinator:
    """
    Dedicated workflow coordinator for the app_error feature.
    Handles hierarchical orchestration, penetration filtering, and schema compliance.
    """

    def __init__(self, connection_manager, service_registry):
        """Initialize app_error workflow coordinator."""
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        self.logger = logger or powertools_logger
        self.data_fetcher = service_registry.get_service("data_fetcher")

        self.reconstructor = AppErrorHierarchicalReconstructor(self.logger)
        self.schema_transformer = SchemaTransformer()

        self.pipeline_config = self._load_pipeline_config()

        self._initialize_business_logic()

        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)
        self.feature_name = "app_errors"

        self.logger.info(
            "🧩 AppErrorsWorkflowCoordinator initialized with hierarchical support "
            "[DEPLOYMENT_MARKER: 2024-01-10-partner-case-fix-v2]"
        , extra={})

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load app_errors pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/app_errors.json"
        try:
            with open(config_path, "r") as f:
                config = json.load(f)
                self.logger.info("Loaded app_errors pipeline configuration", extra={})
                return config
        except Exception as exc:
            self.logger.error(f"Failed to load pipeline config: {exc}", extra={})
            return {}

    def _initialize_business_logic(self):
        """Initialize business logic modules."""
        try:
            # Import metrics calculator
            from shared.ATA.business_logic.app_errors.metrics_calculator import (
                AppErrorMetricsCalculator,
            )

            self.metrics_calculator = AppErrorMetricsCalculator(
                self.data_fetcher, self.connection_manager, self.logger
            )

            # Import decision engine
            from shared.ATA.business_logic.app_errors.decision_engine import (
                AppErrorDecisionEngine,
            )

            self.decision_engine = AppErrorDecisionEngine(self.logger)

            self.logger.info("Business logic modules initialized for app_error", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic: {e}", extra={})
            raise

    def process_vtc_entries(
        self, vtc_entries: List[Dict[str, Any]], parameters: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """
        Process multiple VTC entries through the app_error pipeline.

        Args:
            vtc_entries: List of VTC entries to process
            parameters: Pipeline parameters (includes bulk_daily_metrics)

        Returns:
            List of analysis results
        """
        all_results = []

        parameters = parameters or {}
        self.logger.info(
            f"[APP_ERRORS] Processing {len(vtc_entries)} VTC entries with dedicated coordinator"
        )

        for vtc_entry in vtc_entries:
            result = self.process_single_vtc_entry(vtc_entry, parameters)
            if result:
                if result.get("parameters") and result["parameters"] != {}:
                    all_results.append(result)
                else:
                    self.logger.info(
                        f"[APP_ERRORS] Skipping VTC {vtc_entry.get('_id')} with empty parameters"
                    )

        self.logger.info(
            f"Processed {len(all_results)}/{len(vtc_entries)} VTC entries for app_errors (with data)"
        )
        return all_results

    def process_single_vtc_entry(
        self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Process a single VTC entry through the app_error pipeline."""
        set_vtc_context(vtc_entry)
        try:
            parameters = parameters or {}
            vtc_id = str(
                vtc_entry.get("vtc_id")
                or vtc_entry.get("_id")
                or vtc_entry.get("id")
                or "unknown"
            )
            run_id = str(vtc_entry.get("run_id") or vtc_id)

            apply_gate_wise_override(vtc_entry)

            comparison_type = vtc_entry.get("comparison_type", "Date Wise Comparison")
            release_type = vtc_entry.get("release_type", "post")

            strategy = ComparisonStrategyFactory.get_strategy(comparison_type)
            strategy_prepared = strategy.prepare_vtc_entry(vtc_entry)
            strategy_metadata = strategy.get_comparison_metadata(vtc_entry)
            strategy_windows = strategy.get_data_windows(
                release_type, self.pipeline_config
            )

            if strategy_prepared:
                self.logger.info(
                    "[STRATEGY] %s override applied for run_id=%s",
                    comparison_type,
                    run_id,
                )

            base_version = vtc_entry.get("base_version", "")
            compare_version = vtc_entry.get("compare_version", "")
            compare_date_value = vtc_entry.get("compare_date")
            partner = vtc_entry.get("partner") or parameters.get("partner")

            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)

            if not all([base_version, compare_version, compare_date_value, partner]):
                self.logger.warning(
                    "Missing required fields in VTC entry",
                    extra={"vtc_id": vtc_id},
                )
                return None

            filter_result = self._resolve_penetration_filters(
                vtc_entry, strategy_metadata=strategy_metadata
            )
            pen_context = filter_result.penetration_context
            metadata = dict(filter_result)
            raw_pen_context = dict(metadata.get("raw_context") or {})

            sanitized_filters = {
                "base_filters": metadata.get("base_filters", []),
                "compare_filters": metadata.get("compare_filters", []),
                "effective_base": metadata.get("effective_base"),
                "effective_compare": metadata.get("effective_compare"),
                "sub_type": metadata.get("sub_type_name"),
                "sub_type_active": metadata.get("sub_type_active"),
                "sub_type_token_count": metadata.get("sub_type_token_count", 0),
                "sub_type_tokens": metadata.get("sub_type_tokens", []),
                "sub_type_tokens_truncated": metadata.get(
                    "sub_type_tokens_truncated", False
                ),
                "tag_name": pen_context.tag_name,
                "tag_active": pen_context.tag_active,
            }

            compare_date_dt = (
                datetime.strptime(compare_date_value, "%Y-%m-%d")
                if isinstance(compare_date_value, str)
                else compare_date_value
            )

            base_date = resolved_dates.get("base_version_date")
            compare_version_date_obj = resolved_dates.get("compare_version_date")

            if isinstance(base_date, str):
                base_date = datetime.strptime(base_date, "%Y-%m-%d")
            if isinstance(compare_version_date_obj, str):
                compare_version_date_obj = datetime.strptime(
                    compare_version_date_obj, "%Y-%m-%d"
                )

            if base_date is None:
                base_date = compare_date_dt
            if compare_version_date_obj is None:
                compare_version_date_obj = compare_date_dt

            temporal_config = None
            base_date_str = self._to_date_string(base_date)
            compare_date_str = self._to_date_string(compare_version_date_obj)
            if base_date_str and compare_date_str:
                temporal_config = strategy.should_use_compare_historical(
                    base_date_str, compare_date_str
                )
                if temporal_config.get("use_compare_historical"):
                    self.logger.warning(
                        "[STRATEGY] Temporal asymmetry detected for run_id=%s: %s",
                        run_id,
                        temporal_config.get("warning", ""),
                    )

            time_windows = self._resolve_time_windows(
                release_type, parameters, strategy_windows
            )
            affected_window = time_windows.get("affected")
            if not affected_window or affected_window <= 0:
                affected_window = time_windows.get("time_window") or 1
            statistical_window = time_windows.get("statistical")
            if not statistical_window or statistical_window <= 0:
                statistical_window = 15
            time_window = time_windows.get("time_window")
            if not time_window or time_window <= 0:
                time_window = affected_window

            base_fetch_window = max(statistical_window, affected_window, time_window)
            compare_fetch_window = 1

            pipeline_parameters = self._build_pipeline_parameters(
                parameters,
                time_windows,
                vtc_entry,
                strategy_metadata,
                temporal_config,
                strategy_windows,
            )
            pipeline_parameters["penetration_filters"] = pen_context.pipeline_parameters
            pipeline_parameters["penetration_filters_payload"] = (
                pen_context.pipeline_parameters
            )
            pipeline_parameters["penetration_filters_metadata"] = sanitized_filters
            pipeline_parameters["penetration_filters_context"] = raw_pen_context
            pipeline_parameters["penetration_sub_type"] = sanitized_filters["sub_type"]
            pipeline_parameters["penetration_sub_type_active"] = sanitized_filters[
                "sub_type_active"
            ]
            pipeline_parameters["penetration_sub_type_token_count"] = sanitized_filters[
                "sub_type_token_count"
            ]
            pipeline_parameters[
                "penetration_sub_type_tokens_truncated"
            ] = sanitized_filters["sub_type_tokens_truncated"]
            pipeline_parameters["penetration_sub_type_tokens"] = sanitized_filters[
                "sub_type_tokens"
            ]
            pipeline_parameters["penetration_tag_type"] = pen_context.tag_name
            pipeline_parameters["penetration_tag_active"] = pen_context.tag_active
            pipeline_parameters["penetration_tag_type_v1"] = pen_context.tag_name
            pipeline_parameters["penetration_tag_active_v1"] = pen_context.tag_active
            pipeline_parameters["resolved_dates"] = resolved_dates
            pipeline_parameters["partner"] = partner

            base_records = self._fetch_app_errors_records(
                version=base_version,
                version_date=base_date,
                partner=partner,
                window_days=base_fetch_window,
                vtc_entry=vtc_entry,
                filters=pen_context.base_fetch_filters,
                components=pen_context.base_components,
                sub_type=pen_context.sub_type_name,
                tag_type=pen_context.tag_name if pen_context.tag_active else None,
                is_base=True,
                is_combined=pen_context.is_base_combined,
                run_id=run_id,
                vtc_id=vtc_id,
            )

            compare_records = self._fetch_app_errors_records(
                version=compare_version,
                version_date=compare_version_date_obj,
                partner=partner,
                window_days=compare_fetch_window,
                vtc_entry=vtc_entry,
                filters=pen_context.compare_fetch_filters,
                components=pen_context.compare_components,
                sub_type=pen_context.sub_type_name,
                tag_type=pen_context.tag_name if pen_context.tag_active else None,
                is_base=False,
                is_combined=pen_context.is_compare_combined,
                run_id=run_id,
                vtc_id=vtc_id,
            )

            compare_records = self._filter_records_by_date_range(
                records=compare_records,
                start_date=compare_version_date_obj,
                end_date=compare_version_date_obj,
                label="compare",
                run_id=run_id,
                vtc_id=vtc_id,
            )

            base_raw_data = self._add_data_source_identifiers(base_records, "base")
            compare_raw_data = self._add_data_source_identifiers(
                compare_records, "compare"
            )

            if not self._validate_data_separation(base_raw_data, compare_raw_data):
                self.logger.error(
                    "Data separation validation failed", extra={"vtc_id": vtc_id}
                )
                return None

            self.logger.info(
                "Data fetched and validated",
                extra={
                    "vtc_id": vtc_id,
                    "run_id": run_id,
                    "base_version": base_version,
                    "base_rows": len(base_raw_data),
                    "compare_version": compare_version,
                    "compare_rows": len(compare_raw_data),
                    "sub_type": sanitized_filters["sub_type"],
                    "window_days": base_fetch_window,
                },
            )

            pipeline_context = {
                "raw_data": None,
                "base_raw_data": base_raw_data,
                "compare_raw_data": compare_raw_data,
                "base_version": base_version,
                "compare_version": compare_version,
                "compare_date": compare_date_value,
                "base_version_date": base_date,
                "compare_version_date": compare_version_date_obj,
                "partner": partner,
                "vtc_entry": vtc_entry,
                "pipeline_parameters": pipeline_parameters,
                "resolved_dates": resolved_dates,
                "feature": self.feature_name,
            }

            result = self._execute_app_errors_pipeline(pipeline_context, vtc_entry)
            if not result:
                self.logger.info(
                    f"[APP_ERRORS] No result generated for VTC {vtc_id}"
                , extra={})
            return result

        except Exception as exc:
            self.logger.error(
                "Error processing VTC %s: %s",
                vtc_entry.get("_id", "unknown"),
                exc,
            )
            return None
        finally:
            clear_vtc_context()

    def _fetch_app_errors_records(
        self,
        *,
        version: str,
        version_date: Optional[Union[str, datetime]],
        partner: Optional[str],
        window_days: int,
        vtc_entry: Dict[str, Any],
        filters: Optional[List[str]],
        components: Optional[List[str]],
        sub_type: Optional[str],
        tag_type: Optional[str],
        is_base: bool,
        is_combined: bool,
        run_id: str,
        vtc_id: str,
    ) -> List[Dict[str, Any]]:
        if version_date is None:
            self.logger.warning(
                "No version date provided for %s dataset",
                "base" if is_base else "compare",
            )
            return []

        if isinstance(version_date, str):
            version_date = datetime.strptime(version_date, "%Y-%m-%d")

        version_hint = "base" if is_base else "compare"
        data_source_prefix = "app_errors_base" if is_base else "app_errors_compare"

        def _fetch_component(component_filters: List[str], component_label: str) -> pd.DataFrame:
            df = self._fetch_version_dataframe(
                version=version,
                version_date=version_date,
                window_days=window_days,
                partner=partner,
                filters=component_filters,
                vtc_entry=vtc_entry,
                data_source=f"{data_source_prefix}_component_{component_label}",
                version_hint=version_hint,
                run_id=run_id,
            )
            if df.empty:
                return df
            if "xconf_group" not in df.columns:
                df["xconf_group"] = component_label
            if "xconf_group_normalized" not in df.columns:
                df["xconf_group_normalized"] = df["xconf_group"].apply(
                    lambda value: "" if pd.isna(value) else normalize_xconf_value(value)
                )
            return df

        if is_combined and components:
            component_frames = self.penetration_orchestrator.iterate_penetration_components(
                components=list(components),
                sub_type=sub_type,
                fetch_callback=_fetch_component,
                run_id=run_id,
                vtc_id=vtc_id,
                context="base" if is_base else "compare",
                tag_type=tag_type,
            )

            if component_frames:
                aggregated_df = aggregate_penetration_metrics(
                    component_dataframes=component_frames,
                    vtc_total_devices=vtc_entry.get(
                        "base_total_device_count"
                        if is_base
                        else "compare_total_device_count",
                        0,
                    ),
                    feature_name="app_errors",
                )

                if not aggregated_df.empty:
                    aggregated_df["_data_source"] = version_hint
                    aggregated_df["_requested_window_days"] = window_days
                    if filters:
                        normalized_filters = tuple(filters)
                        aggregated_df["_requested_penetration_filters"] = [normalized_filters] * len(aggregated_df.index)
                    if "xconf_group" in aggregated_df.columns and "xconf_group_normalized" not in aggregated_df.columns:
                        aggregated_df["xconf_group_normalized"] = aggregated_df["xconf_group"].apply(
                            lambda value: "" if pd.isna(value) else normalize_xconf_value(value)
                        )
                    aggregated_df["_original_penetration"] = (
                        vtc_entry.get("base_penetration")
                        if is_base
                        else vtc_entry.get("current_penetration")
                    )
                    return aggregated_df.to_dict("records")
            return []

        df = self._fetch_version_dataframe(
            version=version,
            version_date=version_date,
            window_days=window_days,
            partner=partner,
            filters=filters,
            vtc_entry=vtc_entry,
            data_source=data_source_prefix,
            version_hint=version_hint,
            run_id=run_id,
        )

        if df.empty:
            return []

        df["_original_penetration"] = (
            vtc_entry.get("base_penetration")
            if is_base
            else vtc_entry.get("current_penetration")
        )
        return df.to_dict("records")

    def _fetch_version_dataframe(
        self,
        *,
        version: str,
        version_date: datetime,
        window_days: int,
        partner: Optional[str],
        filters: Optional[List[str]],
        vtc_entry: Optional[Dict[str, Any]],
        data_source: str,
        version_hint: Optional[str],
        run_id: Optional[str],
    ) -> pd.DataFrame:
        if window_days <= 0:
            self.logger.warning(
                "Invalid window_days=%s for version '%s'", window_days, version
            )
            return pd.DataFrame()

        end_date = version_date
        start_date = version_date - timedelta(days=max(window_days - 1, 0))

        self.logger.debug(
            "Fetching app_errors data",
            extra={
                "version": version,
                "start_date": start_date.strftime("%Y-%m-%d"),
                "end_date": end_date.strftime("%Y-%m-%d"),
                "filters": filters or [],
                "run_id": run_id,
            },
        )

        dataset = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
            versions=[version],
            start_date=start_date,
            end_date=end_date,
            feature="app_errors",
            partner=partner,
            platform=None,
            penetration=filters,
            run_id=run_id,
        )

        if dataset is None:
            return pd.DataFrame()

        if isinstance(dataset, pd.DataFrame):
            df = dataset.copy()
        elif isinstance(dataset, list):
            df = pd.DataFrame(dataset)
        else:
            df = pd.DataFrame(dataset)

        if df.empty:
            return df

        tagged = tag_dataframe_with_version_info(
            df,
            vtc_entry,
            data_source=data_source,
            version_hint=version_hint,
            run_id=run_id,
        )

        if tagged.empty:
            return tagged

        if "xconf_group" in tagged.columns and "xconf_group_normalized" not in tagged.columns:
            tagged["xconf_group_normalized"] = tagged["xconf_group"].apply(
                lambda value: "" if pd.isna(value) else normalize_xconf_value(value)
            )

        tagged["_requested_window_days"] = window_days
        if filters:
            normalized_filters = tuple(filters)
            tagged["_requested_penetration_filters"] = [normalized_filters] * len(tagged.index)

        return tagged

    def _normalize_penetration_for_query(
        self, penetration: str
    ) -> Union[str, List[str], None]:
        """Normalize penetration for database queries."""
        if not penetration:
            return None

        if is_combined_penetration(penetration):
            components = split_penetration(penetration)
            return normalize_penetration_components(components)
        else:
            return normalize_penetration(penetration)

    @staticmethod
    def _to_date_string(value: Optional[Union[str, datetime]]) -> Optional[str]:
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, str):
            return value.split("T")[0]
        return None

    def _resolve_time_windows(
        self,
        release_type: str,
        parameters: Dict[str, Any],
        strategy_windows: Optional[Dict[str, int]] = None,
    ) -> Dict[str, int]:
        if strategy_windows:
            affected = strategy_windows.get("affected")
            statistical = strategy_windows.get("statistical")
            if affected is not None and statistical is not None:
                return {"affected": affected, "statistical": statistical}

        decision_modes = self.pipeline_config.get("decision_modes", {})
        if release_type in decision_modes:
            mode_config = decision_modes[release_type]
        else:
            mode_config = decision_modes.get("default", decision_modes.get("post", {}))

        return {
            "affected": mode_config.get(
                "affected_device_count_window", mode_config.get("time_window", 1)
            ),
            "statistical": mode_config.get(
                "statistical_analysis_window", mode_config.get("time_window", 15)
            ),
            "time_window": mode_config.get("time_window"),
        }

    def _build_pipeline_parameters(
        self,
        parameters: Dict[str, Any],
        time_windows: Dict[str, int],
        vtc_entry: Dict[str, Any],
        strategy_metadata: Dict[str, Any],
        temporal_config: Optional[Dict[str, Any]],
        strategy_windows: Optional[Dict[str, int]],
    ) -> Dict[str, Any]:
        config_parameters = self.pipeline_config.get("parameters", {})
        decision_modes = self.pipeline_config.get("decision_modes", {})

        pipeline_parameters = {
            "parameters": config_parameters,
            "decision_modes": decision_modes,
            "decision_mode_field": self.pipeline_config.get(
                "decision_mode_field", "release_type"
            ),
            "affected_device_count_window": time_windows.get("affected"),
            "statistical_analysis_window": time_windows.get("statistical"),
            "comparison_strategy_metadata": strategy_metadata,
            "comparison_temporal_config": temporal_config,
            "comparison_windows": strategy_windows,
            "comparison_type": vtc_entry.get("comparison_type", "Date Wise Comparison"),
            "release_type": vtc_entry.get("release_type", "post"),
            "vtc_entry": vtc_entry,
            "feature": "app_errors",
        }

        if time_windows.get("time_window") is not None:
            pipeline_parameters["time_window"] = time_windows["time_window"]
        elif time_windows.get("affected") is not None:
            pipeline_parameters["time_window"] = time_windows["affected"]

        if "_cached_time_window_resolutions" in parameters:
            pipeline_parameters["_cached_time_window_resolutions"] = parameters[
                "_cached_time_window_resolutions"
            ]

        pipeline_parameters["user_parameters"] = parameters

        return pipeline_parameters

    def _resolve_penetration_filters(
        self,
        vtc_entry: Dict[str, Any],
        strategy_metadata: Optional[Dict[str, Any]] = None,
    ) -> PenetrationFilterResult:
        pen_context = self.penetration_orchestrator.prepare_penetration_context(
            vtc_entry,
            strategy_metadata=strategy_metadata,
        )

        raw_context: Dict[str, Any] = dict(pen_context.raw_context or {})

        def _normalize_tokens(values: Optional[Iterable[Any]]) -> List[str]:
            return [str(token).lower() for token in values or [] if token]

        base_filters = _normalize_tokens(pen_context.base_filters)
        compare_filters = _normalize_tokens(
            pen_context.compare_filters or pen_context.base_filters
        )
        sub_type_name = (
            str(pen_context.sub_type_name).lower() if pen_context.sub_type_name else None
        )
        sub_type_active = raw_context.get("sub_type_active", bool(sub_type_name))
        sub_type_tokens = _normalize_tokens(raw_context.get("sub_type_tokens"))
        sub_type_token_count = raw_context.get(
            "sub_type_token_count", len(sub_type_tokens)
        )
        sub_type_tokens_truncated = raw_context.get("sub_type_tokens_truncated", False)

        if not sub_type_active:
            sub_type_name = None
            sub_type_tokens = []
            sub_type_token_count = 0

        log_operation(
            "penetration_context_resolved",
            details={
                "feature": self.feature_name,
                "sub_type": sub_type_name,
                "sub_type_active": sub_type_active,
                "base_filters": base_filters,
                "compare_filters": compare_filters,
                "effective_base": raw_context.get("effective_base_penetration")
                or pen_context.base_penetration,
                "effective_compare": raw_context.get("effective_compare_penetration")
                or pen_context.compare_penetration,
                "subtype_strict_mode": is_subtype_strict(),
                "sub_type_token_count": sub_type_token_count,
                "sub_type_tokens_truncated": sub_type_tokens_truncated,
                "sub_type_tokens": sub_type_tokens,
            },
            status="info",
        )

        try:
            log_operation(
                "penetration_filters_built",
                details={
                    "feature": self.feature_name,
                    "sub_type": sub_type_name,
                    "base_filters": base_filters,
                    "compare_filters": compare_filters,
                    "subtype_strict_mode": is_subtype_strict(),
                    "sub_type_active": sub_type_active,
                    "sub_type_token_count": sub_type_token_count,
                    "sub_type_tokens_truncated": sub_type_tokens_truncated,
                    "sub_type_tokens": sub_type_tokens,
                },
                status="info",
            )
        except Exception as exc:
            self.logger.debug(
                f"[app_errors.penetration_filters_built] logging failed: {exc}"
            , extra={})

        metadata = {
            "effective_base": raw_context.get("effective_base_penetration")
            or pen_context.base_penetration,
            "effective_compare": raw_context.get("effective_compare_penetration")
            or pen_context.compare_penetration,
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "base_component_filters": raw_context.get("base_component_filters", [])
            or pen_context.component_filters("base"),
            "compare_component_filters": raw_context.get(
                "compare_component_filters", []
            )
            or pen_context.component_filters("compare"),
            "base_components": pen_context.base_components,
            "compare_components": pen_context.compare_components,
            "sub_type_name": sub_type_name,
            "sub_type_active": sub_type_active,
            "sub_type_token_count": sub_type_token_count,
            "sub_type_tokens_truncated": sub_type_tokens_truncated,
            "sub_type_tokens": sub_type_tokens,
            "pipeline_payload": pen_context.pipeline_parameters,
            "pipeline_metadata": pen_context.to_pipeline_metadata(),
            "raw_context": raw_context,
        }

        return PenetrationFilterResult(pen_context, metadata)

    def _add_data_source_identifiers(
        self, data: List[Dict], source_type: str
    ) -> List[Dict]:
        """
        Add unique identifiers to track data source and prevent contamination.
        Matches all_issues_error_compare pattern but works with List[Dict] instead of DataFrame.

        Args:
            data: List of documents
            source_type: 'base' or 'compare' to identify the source

        Returns:
            List with added identifiers
        """
        if not data:
            return data

        # DEBUG: Log data before adding identifiers
        self.logger.info(
            f"[APP_ERRORS_DEBUG] _add_data_source_identifiers for {source_type}:"
        , extra={})
        self.logger.info(f"[APP_ERRORS_DEBUG] Input data length: {len(data)}")
        if data and len(data) > 0:
            self.logger.info(
                f"[APP_ERRORS_DEBUG] First doc keys before: {list(data[0].keys())}"
            )
            if "parameters" in data[0]:
                params = data[0]["parameters"]
                if isinstance(params, dict) and params:
                    self.logger.info(
                        f"[APP_ERRORS_DEBUG] Has parameters with keys: {list(params.keys())[:3]}"
                    )

        # Add source identifier to each document
        for doc in data:
            doc["_data_source"] = source_type
            doc["_doc_id"] = f"{source_type}_{uuid.uuid4().hex[:8]}"

        self.logger.debug(f"Added identifiers to {len(data)} {source_type} documents")

        # DEBUG: Verify data after adding identifiers
        if data and len(data) > 0:
            self.logger.info(
                f"[APP_ERRORS_DEBUG] First doc keys after: {list(data[0].keys())}"
            )

        return data

    @staticmethod
    def _coerce_datetime(value: Optional[Union[str, datetime]]) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        if isinstance(value, str):
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                try:
                    dt = datetime.strptime(value.split(".")[0], "%Y-%m-%dT%H:%M:%S")
                except Exception:
                    try:
                        dt = datetime.strptime(value, "%Y-%m-%d")
                    except Exception:
                        return None
            return dt.replace(tzinfo=None)
        return None

    def _filter_records_by_date_range(
        self,
        *,
        records: List[Dict[str, Any]],
        start_date: Optional[Union[str, datetime]],
        end_date: Optional[Union[str, datetime]],
        label: str,
        run_id: str,
        vtc_id: str,
    ) -> List[Dict[str, Any]]:
        if not records:
            return []

        start_dt = self._coerce_datetime(start_date)
        end_dt = self._coerce_datetime(end_date)
        if start_dt is None or end_dt is None:
            return records

        filtered: List[Dict[str, Any]] = []
        dropped = 0

        for doc in records:
            metrics_date = doc.get("metrics_date") or doc.get("metricsDate")
            doc_dt = self._coerce_datetime(metrics_date)
            if doc_dt is None:
                filtered.append(doc)
                continue
            if start_dt <= doc_dt <= end_dt:
                filtered.append(doc)
            else:
                dropped += 1

        if dropped:
            self.logger.info(
                "[APP_ERRORS] Date filter trimmed %s records from %s dataset",
                dropped,
                label,
                extra={
                    "vtc_id": vtc_id,
                    "run_id": run_id,
                    "label": label,
                    "start_date": start_dt.strftime("%Y-%m-%d"),
                    "end_date": end_dt.strftime("%Y-%m-%d"),
                },
            )

        return filtered

    def _validate_data_separation(
        self, base_data: List[Dict], compare_data: List[Dict]
    ) -> bool:
        """
        Validate that base and compare data are completely separated.
        Matches all_issues_error_compare pattern but works with List[Dict] instead of DataFrame.

        Args:
            base_data: Base version documents
            compare_data: Compare version documents

        Returns:
            True if data is properly separated, False otherwise
        """
        if not base_data or not compare_data:
            return True  # Empty data is considered valid

        # Check for _data_source fields
        base_sources = set(
            doc.get("_data_source") for doc in base_data if "_data_source" in doc
        )
        if base_sources and base_sources != {"base"}:
            self.logger.error(f"Base data contains unexpected sources: {base_sources}", extra={})
            return False

        compare_sources = set(
            doc.get("_data_source") for doc in compare_data if "_data_source" in doc
        )
        if compare_sources and compare_sources != {"compare"}:
            self.logger.error(
                f"Compare data contains unexpected sources: {compare_sources}"
            , extra={})
            return False

        # Check for overlapping doc_ids
        base_ids = set(doc.get("_doc_id") for doc in base_data if "_doc_id" in doc)
        compare_ids = set(
            doc.get("_doc_id") for doc in compare_data if "_doc_id" in doc
        )

        overlap = base_ids & compare_ids
        if overlap:
            self.logger.error(
                f"Found {len(overlap)} overlapping document IDs between base and compare data"
            )
            return False

        self.logger.debug("Data separation validation passed", extra={})
        return True

    def _fetch_version_data(
        self,
        compare_date: str,
        partner: str,
        version: str,
        xconf_groups: Union[str, List[str]],
        is_base: bool = False,
    ) -> List[Dict]:
        """
        Fetch data for a specific version with xconf_group filtering.

        CRITICAL: This ensures complete data separation by version.
        """
        try:
            # Determine time window based on whether this is base or compare
            if is_base:
                window_days = (
                    self.pipeline_config.get("decision_modes", {})
                    .get("post", {})
                    .get("statistical_analysis_window", 15)
                )
            else:
                window_days = 1  # Compare version only needs current day

            # Log partner conversion for debugging
            self.logger.info(
                f"[APP_ERROR_PARTNER_CONVERSION] Converting partner for query: "
                f"Original='{partner}' → Lowercase='{partner.lower() if partner else partner}'"
            )

            # Build query for this specific version
            # Convert partner to lowercase to match daily_metrics format
            query = {
                "feature": "app_errors",
                "partner": partner.lower() if partner else partner,
                "attributes.imageName": version,
            }

            # Log the query being built
            self.logger.info(
                f"[APP_ERROR_QUERY_DEBUG] Building query with: "
                f"feature='app_errors', partner='{partner.lower() if partner else partner}', "
                f"version='{version}', xconf_groups={xconf_groups}, is_base={is_base}"
            )

            # Add xconf_group filter if provided
            if xconf_groups:
                if isinstance(xconf_groups, list):
                    query["xconf_group"] = {"$in": xconf_groups}
                else:
                    query["xconf_group"] = xconf_groups

            # Calculate date range - convert to datetime if needed
            if isinstance(compare_date, str):
                end_date = datetime.strptime(compare_date, "%Y-%m-%d")
            else:
                end_date = compare_date
            start_date = end_date - timedelta(days=window_days)

            # Fetch data with time window - pass datetime objects, not strings!
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                feature="app_errors",
                versions=[version],
                start_date=start_date,  # Pass datetime object
                end_date=end_date,  # Pass datetime object
                partner=partner.lower()
                if partner
                else partner,  # Convert to lowercase to match daily_metrics
                penetration=xconf_groups,  # Use penetration parameter instead of xconf_groups
            )

            # Log the fetch result for debugging
            result_count = 0
            if isinstance(data, pd.DataFrame):
                result_count = len(data) if not data.empty else 0
            elif isinstance(data, list):
                result_count = len(data)

            self.logger.info(
                f"[APP_ERROR_FETCH_RESULT] Query for partner='{partner.lower() if partner else partner}', "
                f"version='{version}' returned {result_count} documents. "
                f"Is DataFrame: {isinstance(data, pd.DataFrame)}, "
                f"Is List: {isinstance(data, list)}, "
                f"Window: {window_days} days, Is Base: {is_base}"
            )

            # Add source identifier for traceability
            # Handle both DataFrame and list returns from fetch_daily_metrics_bulk_enhanced
            if isinstance(data, pd.DataFrame):
                if not data.empty:
                    # Convert DataFrame to list of dicts for consistency
                    data_list = data.to_dict("records")
                    for record in data_list:
                        record["_data_source"] = "base" if is_base else "compare"
                        record["_version"] = version
                    return data_list
                else:
                    return []
            elif isinstance(data, list) and data:
                # DEBUG: Log hierarchical data structure before modification
                self.logger.info(
                    f"[APP_ERRORS_DEBUG] List data received, count: {len(data)}"
                )
                if data:
                    first_doc = data[0]
                    self.logger.info(
                        f"[APP_ERRORS_DEBUG] First doc keys: {list(first_doc.keys())}"
                    )
                    if "parameters" in first_doc:
                        params = first_doc.get("parameters", {})
                        if params:
                            self.logger.info(
                                f"[APP_ERRORS_DEBUG] Parameters type: {type(params)}, keys: {list(params.keys())[:3] if isinstance(params, dict) else 'not dict'}"
                            )
                            # Check for hierarchical structure
                            for param_name, param_val in (
                                params.items() if isinstance(params, dict) else []
                            ):
                                if isinstance(param_val, dict):
                                    self.logger.info(
                                        f"[APP_ERRORS_DEBUG] Parameter '{param_name}' has keys: {list(param_val.keys())[:5]}"
                                    )
                                    break

                # Add source identifiers without modifying the structure
                for record in data:
                    record["_data_source"] = "base" if is_base else "compare"
                    record["_version"] = version
                return data
            else:
                return []

        except Exception as e:
            self.logger.error(f"Error fetching data for version {version}: {e}", extra={})
            return []

    def _has_hierarchical_structure(self, data: Any) -> bool:
        """Check if data has hierarchical structure."""
        if isinstance(data, list) and data:
            first_item = data[0] if data else {}
            # Check for hierarchical indicators
            if isinstance(first_item, dict):
                params = first_item.get("parameters", {})
                if isinstance(params, dict):
                    # Check if any parameter has nested levels
                    for param_data in params.values():
                        if isinstance(param_data, dict):
                            # Check for levelone, leveltwo, etc. as direct keys in parameter
                            if any(
                                key.startswith("level") for key in param_data.keys()
                            ):
                                return True
                            # Also check inside metrics for backward compatibility
                            metrics = param_data.get("metrics", {})
                            if isinstance(metrics, dict):
                                if any(
                                    key.startswith("level") for key in metrics.keys()
                                ):
                                    return True
        return False

    def _execute_app_errors_pipeline(
        self, context: Dict[str, Any], vtc_entry: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        pipeline_steps = self.pipeline_config.get("pipeline", [])
        pipeline_params = context.get("pipeline_parameters", {})
        pipeline_params["vtc_entry"] = vtc_entry
        pipeline_params["resolved_dates"] = context.get("resolved_dates", {})

        for step in pipeline_steps:
            step_name = step.get("step_name")
            self.logger.info(f"[APP_ERRORS] Executing pipeline step: {step_name}", extra={})

            module_name = step.get("module")
            class_name = step.get("class")
            method_name = step.get("method")

            try:
                module = importlib.import_module(module_name)
                cls = getattr(module, class_name)

                dependencies = {}
                for dep in step.get("dependencies", []):
                    if dep == "logger":
                        dependencies[dep] = self.logger
                    else:
                        dependencies[dep] = self.service_registry.get_service(dep)

                instance = cls(**dependencies)

                inputs = {}
                for input_key in step.get("inputs", []):
                    if input_key == "pipeline_parameters":
                        inputs[input_key] = pipeline_params
                    elif input_key in context:
                        inputs[input_key] = context[input_key]

                method = getattr(instance, method_name)
                result = method(**inputs)

                if step_name == "calculate_metrics":
                    if isinstance(result, dict):
                        status = result.get("status")
                        if status == "error":
                            self.logger.error(
                                f"Metrics calculation failed: {result.get('message')}"
                            )
                            return None
                        if status == "no_data":
                            self.logger.warning(
                                f"No data available for VTC {vtc_entry.get('_id', 'unknown')}"
                            )
                            return None
                        context["metrics_result"] = result
                    else:
                        context["metrics_result"] = result

                outputs = step.get("outputs", [])
                if outputs and result is not None:
                    if len(outputs) == 1:
                        context[outputs[0]] = result
                    else:
                        for idx, output in enumerate(outputs):
                            if isinstance(result, (list, tuple)) and idx < len(result):
                                context[output] = result[idx]

            except Exception as exc:
                self.logger.error(
                    f"Pipeline step {step_name} failed: {exc}", exc_info=True
                )
                return None

        final_results = context.get("final_analysis_results")
        if not final_results:
            self.logger.warning("App errors pipeline produced no final results", extra={})
            return None

        if self._needs_hierarchical_reconstruction(final_results):
            final_results = self._apply_hierarchical_reconstruction(
                final_results, vtc_entry
            )

        return self._build_ata_result(final_results, vtc_entry)

    def _needs_hierarchical_reconstruction(self, analysis_results: Any) -> bool:
        params = analysis_results.get("parameters") if isinstance(analysis_results, dict) else None
        if isinstance(params, dict):
            app_params = params.get("app_errors", params)
            if isinstance(app_params, dict) and "marker_decisions" in app_params:
                marker_decisions = app_params.get("marker_decisions", [])
                if isinstance(marker_decisions, list) and marker_decisions:
                    sample = marker_decisions[0]
                    return (
                        isinstance(sample, dict)
                        and (
                            "metric_path" in sample
                            or "hierarchy_level" in sample
                            or "levelone" in sample
                        )
                    )
        elif isinstance(params, list) and params:
            sample = params[0]
            return isinstance(sample, dict) and (
                "metric_path" in sample or "hierarchy_level" in sample
            )
        return False

    def _apply_hierarchical_reconstruction(
        self, analysis_results: Dict[str, Any], vtc_entry: Dict[str, Any]
    ) -> Dict[str, Any]:
        updated_results = dict(analysis_results)
        params = updated_results.get("parameters", {})
        marker_source: Any = []

        if isinstance(params, dict):
            app_params = params.get("app_errors") or params
            if isinstance(app_params, dict):
                marker_source = app_params.get("marker_decisions", [])
            elif isinstance(app_params, list):
                marker_source = app_params
        elif isinstance(params, list):
            marker_source = params

        if not isinstance(marker_source, list):
            marker_source = []

        hierarchical_params = self.reconstructor.reconstruct_from_flat_parameters(
            marker_source
        )

        if hierarchical_params:
            updated_results["hierarchical_parameters"] = hierarchical_params
            if not isinstance(updated_results.get("parameters"), dict):
                updated_results["parameters"] = {"app_errors": {}}

            app_errors_params = updated_results["parameters"].setdefault(
                "app_errors", {}
            )
            app_errors_params["hierarchical_structure"] = hierarchical_params

        return updated_results

    def _build_ata_result(
        self, decision_result: Dict[str, Any], vtc_entry: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Build properly formatted ATA result document."""
        try:
            # Determine xconf_group with Gate Wise awareness
            xconf_group = resolve_xconf_group_from_vtc(vtc_entry)

            # Get device counts from VTC entry
            base_total_count = vtc_entry.get("base_total_device_count", 0)
            compare_total_count = vtc_entry.get("compare_total_device_count", 0)

            # Build attributes
            attributes = ATAResultSchema.build_attributes(
                vtc_entry=vtc_entry,
                base_total_count=base_total_count,
                compare_total_count=compare_total_count,
            )

            # Prepare parameters for schema building
            # Check if we have hierarchical parameters to use
            if "hierarchical_parameters" in decision_result:
                # Use the reconstructed hierarchical parameters directly
                parameters_obj = decision_result["hierarchical_parameters"]
            elif "parameters" in decision_result:
                # Build parameters from decision result with proper feature name
                if (
                    isinstance(decision_result["parameters"], dict)
                    and "app_errors" in decision_result["parameters"]
                ):
                    # Extract marker decisions for parameter building
                    app_error_params = decision_result["parameters"]["app_errors"]
                    marker_decisions = app_error_params.get("marker_decisions", [])
                    # Build parameters with feature name for proper schema handling
                    parameters_obj = ATAResultSchema.build_parameters(
                        marker_decisions, feature_name="app_errors"
                    )
                else:
                    # Use parameters directly if already formatted
                    parameters_obj = ATAResultSchema.build_parameters(
                        decision_result["parameters"], feature_name="app_errors"
                    )
            else:
                # Fallback to empty parameters
                parameters_obj = {}

            # Create sample daily metrics doc for schema
            sample_doc = {
                "attributes": {
                    "imageName": vtc_entry.get("base_version"),
                    "partner": vtc_entry.get("partner"),
                },
                "feature": "app_errors",
                "xconf_group": xconf_group,
                "metrics_date": vtc_entry.get("compare_date"),
            }

            # Convert dates to datetime objects
            compare_date = vtc_entry.get("compare_date")
            if isinstance(compare_date, str):
                compare_date = datetime.strptime(compare_date, "%Y-%m-%d")

            # Create ATA result document
            ata_result = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc=sample_doc,
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=parameters_obj,
                analysis_date=vtc_entry.get("compare_date"),
            )

            if ata_result is None:
                self.logger.info(
                    "[APP_ERRORS] Skipping result document because schema filtering removed all parameters",
                    extra={
                        "vtc_id": str(vtc_entry.get("_id", "unknown")),
                        "run_id": vtc_entry.get("run_id"),
                    },
                )
                return None

            return ata_result

        except Exception as e:
            self.logger.error(f"Error building ATA result: {e}", extra={})
            import traceback

            self.logger.error(f"Traceback: {traceback.format_exc()}")
            return decision_result  # Return raw decision as fallback

    def _filter_bulk_data_for_version(
        self,
        bulk_data: List[Dict],
        version: str,
        xconf_groups: Union[str, List[str]],
        partner: str,
    ) -> List[Dict]:
        """
        Filter pre-fetched bulk data for a specific version.

        CRITICAL: Partner names in VTCs are Capitalized (Cox, Comcast)
        but in daily_metrics they are lowercase (cox, comcast, xglobal)

        Args:
            bulk_data: Pre-fetched bulk daily metrics data
            version: Version to filter for
            xconf_groups: Xconf groups to filter
            partner: Partner to filter (from VTC - Capitalized)

        Returns:
            Filtered data for the specified version
        """
        filtered_data = []

        # Debug: Log first few documents' structure
        if bulk_data and len(bulk_data) > 0:
            self.logger.info(
                f"[APP_ERRORS DEBUG] Total bulk documents: {len(bulk_data)}"
            )
            self.logger.info(
                f"[APP_ERRORS DEBUG] Looking for version: '{version}', partner: '{partner}', xconf: {xconf_groups}"
            )

            # Sample first 3 documents
            for i, sample_doc in enumerate(bulk_data[:3]):
                if i == 0:  # Only log first doc structure
                    self.logger.info(f"[APP_ERRORS DEBUG] Document {i} structure:", extra={})
                    self.logger.info(f"  - Top-level keys: {list(sample_doc.keys())}")
                    self.logger.info(
                        f"  - xconf_group: '{sample_doc.get('xconf_group', 'N/A')}'"
                    )

                    if "attributes" in sample_doc:
                        attrs = sample_doc["attributes"]
                        self.logger.info(
                            f"  - attributes.imageName: '{attrs.get('imageName', 'N/A')}'"
                        )
                        self.logger.info(
                            f"  - attributes.partner: '{attrs.get('partner', 'N/A')}'"
                        )

                    # Check if this has app_errors data
                    if "parameters" in sample_doc:
                        params = sample_doc.get("parameters", {})
                        # Check for actual app_errors content (could be under different keys)
                        if isinstance(params, dict):
                            param_keys = list(params.keys())
                            self.logger.info(
                                f"  - Parameters keys: {param_keys[:5]}"
                            )  # Show first 5 keys

        version_matches = 0
        partner_matches = 0
        xconf_matches = 0
        final_matches = 0

        for doc in bulk_data:
            # Check version match
            doc_version = doc.get("attributes", {}).get("imageName", "")
            if doc_version != version:
                continue
            version_matches += 1

            # Check partner match - CRITICAL: Case-insensitive comparison
            # VTC has "Cox"/"Comcast", daily_metrics has "cox"/"comcast"
            if partner:
                doc_partner = doc.get("attributes", {}).get("partner", "")
                if doc_partner.lower() != partner.lower():
                    continue
            partner_matches += 1

            # Log parameter structure for first matching document
            if partner_matches == 1 and "parameters" in doc:
                params_keys = (
                    list(doc["parameters"].keys())
                    if isinstance(doc.get("parameters"), dict)
                    else []
                )
                self.logger.info(
                    f"[APP_ERRORS_DATA_STRUCTURE] First matching doc has parameters: {params_keys[:5]}"
                , extra={})
                # Check if we have app-specific parameters instead of 'app_errors'
                if params_keys and "app_errors" not in params_keys:
                    self.logger.warning(
                        f"[APP_ERRORS_DATA_STRUCTURE] No 'app_errors' key found. "
                        f"Data appears to be stored under application-specific keys: {params_keys[:3]}"
                    , extra={})

            # Check xconf_group match if specified
            if xconf_groups:
                doc_xconf = doc.get("xconf_group", "")
                if isinstance(xconf_groups, list):
                    if doc_xconf not in xconf_groups:
                        continue
                else:
                    if doc_xconf != xconf_groups:
                        continue
            xconf_matches += 1

            # All filters passed
            final_matches += 1
            filtered_data.append(doc)

        self.logger.info(
            f"[APP_ERRORS] Filter stats: version_matches={version_matches}, "
            f"partner_matches={partner_matches}, xconf_matches={xconf_matches}, "
            f"final_filtered={final_matches}"
        )

        return filtered_data
