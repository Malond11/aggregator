"""Dedicated workflow coordinator for the data_load_average feature.

Follows the all_issues_error_compare pattern exactly:
- Fetches base and compare data SEPARATELY
- Filters by date window in COORDINATOR
- Passes SEPARATE DataFrames to metrics calculator
- NO concatenation of base + compare data
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Union

import pandas as pd

from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.business_logic.data_load_average.decision_engine import (
    DataLoadAverageDecisionEngine,
)
from shared.ATA.business_logic.data_load_average.metrics_calculator import (
    DataLoadAverageMetricsCalculator,
)
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_orchestrator import PenetrationContext, PenetrationOrchestrator
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    determine_version_type,
    tag_dataframe_with_version_info,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from src.utils.logger import logger


class DataLoadAverageWorkflowCoordinator:
    """Data Load Average coordinator with all_issues-style data separation."""

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        self.logger = logger or powertools_logger
        self.data_fetcher = service_registry.get_service("data_fetcher")
        self.pipeline_config = self._load_pipeline_config()
        self.metrics_calculator = DataLoadAverageMetricsCalculator(
            logger=self.logger,
            connection_manager=connection_manager,
            data_fetcher=self.data_fetcher,
        )
        self.decision_engine = DataLoadAverageDecisionEngine(self.logger)
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        stats = {"successful": 0, "failed": 0, "total_markers": 0}

        shared_parameters = dict(parameters or {})
        shared_parameters.pop("bulk_daily_metrics", None)

        for vtc_entry in vtc_entries:
            try:
                result = self.process_single_vtc_entry(vtc_entry, dict(shared_parameters))
                if result:
                    results.append(result)
                    stats["successful"] += 1
                    stats["total_markers"] += len(result.get("parameters", {}))
                else:
                    stats["failed"] += 1
            except Exception as exc:
                stats["failed"] += 1
                self.logger.error(
                    "Data Load Average coordinator failed for VTC %s: %s",
                    vtc_entry.get("_id", "unknown"),
                    exc,
                    exc_info=True,
                )

        self.logger.info(
            "DataLoadAverage Processing Summary",
            extra={
                "vtc_total": len(vtc_entries),
                "successful": stats["successful"],
                "failed": stats["failed"],
                "total_markers": stats["total_markers"],
            },
        )
        return results

    # ------------------------------------------------------------------
    # Core execution - follows all_issues_error_compare pattern exactly
    # ------------------------------------------------------------------
    def process_single_vtc_entry(
        self,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        vtc_id = str(vtc_entry.get("_id", "unknown"))
        run_id = vtc_entry.get("run_id", vtc_id)
        apply_gate_wise_override(vtc_entry)

        self.logger.info(
            "Processing VTC with data separation",
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        base_version = vtc_entry.get("base_version")
        compare_version = vtc_entry.get("compare_version")
        compare_date = self._coerce_date(vtc_entry.get("compare_date") or parameters.get("compare_date"))
        partner = vtc_entry.get("partner") or parameters.get("partner")
        platform = vtc_entry.get("platform") or parameters.get("platform")
        release_type = vtc_entry.get("release_type", parameters.get("release_type", "post"))

        if not all([base_version, compare_version, compare_date, partner]):
            self.logger.warning(
                "Missing required VTC fields for data_load_average",
                extra={"vtc_id": vtc_id, "run_id": run_id},
            )
            return None

        # Resolve version-specific dates (same as all_issues)
        resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
        base_version_date = resolved_dates["base_version_date"]
        compare_version_date = resolved_dates["compare_version_date"]

        # Prepare penetration context
        pen_context = self.penetration_orchestrator.prepare_penetration_context(vtc_entry)

        # Get time windows from configuration
        decision_modes = self.pipeline_config.get("decision_modes", {})
        mode_config = decision_modes.get(release_type, decision_modes.get("post", {}))
        statistical_window = mode_config.get("statistical_analysis_window", 15)
        affected_window = mode_config.get("affected_device_count_window", 1 if release_type == "post" else 60)

        # Calculate fetch windows - must fetch enough data for BOTH affected and statistical windows
        base_combined_fetch_window = 1 if release_type == "post" else affected_window
        base_single_fetch_window = max(statistical_window, affected_window)  # PRE: 60, POST: 15
        compare_window = 1 if release_type == "post" else affected_window

        base_fetch_filters = pen_context.base_fetch_filters
        compare_fetch_filters = pen_context.compare_fetch_filters

        # --- FETCH BASE DATA ---
        self.logger.info(
            f"[BASE] Fetching data for version '{base_version}' "
            f"date={base_version_date} window={base_single_fetch_window}days",
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )
        if pen_context.is_base_combined:
            self.logger.info(
                f"Processing combined base penetration: {pen_context.base_penetration}",
                extra={"run_id": run_id, "vtc_id": vtc_id},
            )

            def _fetch_base_component(filters: List[str], component_label: str) -> pd.DataFrame:
                component_data = self._fetch_data_load_average_data(
                    base_version_date,
                    partner,
                    platform,
                    base_version,
                    filters,
                    base_combined_fetch_window,
                    run_id=run_id,
                )
                if component_data is None or component_data.empty:
                    return pd.DataFrame()
                version_hint = determine_version_type(base_version, vtc_entry)
                return tag_dataframe_with_version_info(
                    component_data,
                    vtc_entry,
                    data_source=f"dla_component_{component_label}",
                    version_hint=version_hint,
                )

            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=pen_context.base_components,
                sub_type=pen_context.sub_type_name,
                fetch_callback=_fetch_base_component,
                run_id=run_id,
                vtc_id=vtc_id,
                context="base",
                tag_type=pen_context.tag_name if pen_context.tag_active else None,
            )

            if component_results:
                base_raw_df = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=vtc_entry.get("base_total_device_count", 0),
                    feature_name="data_load_average",
                )
                base_raw_df["_original_penetration"] = pen_context.base_penetration
            else:
                base_raw_df = pd.DataFrame()
        else:
            self.logger.debug(
                "Processing single base penetration",
                extra={"run_id": run_id, "vtc_id": vtc_id, "penetration": pen_context.base_penetration},
            )
            base_raw_df = self._fetch_data_load_average_data(
                base_version_date,
                partner,
                platform,
                base_version,
                base_fetch_filters,
                base_single_fetch_window,
                run_id=run_id,
            )

        self.logger.info(
            f"[BASE] Fetched {len(base_raw_df)} rows for version '{base_version}'",
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        # --- FETCH COMPARE DATA ---
        self.logger.info(
            f"[COMPARE] Fetching data for version '{compare_version}' "
            f"date={compare_version_date} window={compare_window}days",
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )
        if pen_context.is_compare_combined:
            self.logger.debug(
                f"Processing combined compare penetration: {pen_context.compare_penetration}",
                extra={"run_id": run_id, "vtc_id": vtc_id},
            )

            def _fetch_compare_component(filters: List[str], component_label: str) -> pd.DataFrame:
                component_data = self._fetch_data_load_average_data(
                    compare_version_date,
                    partner,
                    platform,
                    compare_version,
                    filters,
                    compare_window,
                    run_id=run_id,
                )
                if component_data is None or component_data.empty:
                    return pd.DataFrame()
                version_hint = determine_version_type(compare_version, vtc_entry)
                return tag_dataframe_with_version_info(
                    component_data,
                    vtc_entry,
                    data_source=f"dla_component_{component_label}",
                    version_hint=version_hint,
                )

            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=pen_context.compare_components,
                sub_type=pen_context.sub_type_name,
                fetch_callback=_fetch_compare_component,
                run_id=run_id,
                vtc_id=vtc_id,
                context="compare",
                tag_type=pen_context.tag_name if pen_context.tag_active else None,
            )

            if component_results:
                compare_raw_df = aggregate_penetration_metrics(
                    component_dataframes=component_results,
                    vtc_total_devices=vtc_entry.get("compare_total_device_count", 0),
                    feature_name="data_load_average",
                )
                compare_raw_df["_original_penetration"] = pen_context.compare_penetration
            else:
                compare_raw_df = pd.DataFrame()
        else:
            compare_raw_df = self._fetch_data_load_average_data(
                compare_version_date,
                partner,
                platform,
                compare_version,
                compare_fetch_filters,
                compare_window,
                run_id=run_id,
            )

        self.logger.info(
            f"[COMPARE] Fetched {len(compare_raw_df)} rows for version '{compare_version}'",
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        # Add data source identifiers
        base_raw_df = self._add_data_source_identifiers(base_raw_df, "base")
        compare_raw_df = self._add_data_source_identifiers(compare_raw_df, "compare")

        # Validate data separation
        if not self._validate_data_separation(base_raw_df, compare_raw_df):
            self.logger.error(
                "Data separation validation failed",
                extra={"run_id": run_id, "vtc_id": vtc_id},
            )
            return None

        # Log data fetching summary
        self.logger.info(
            "Data fetched and validated",
            extra={
                "run_id": run_id,
                "vtc_id": vtc_id,
                "base_version": base_version,
                "base_rows": len(base_raw_df),
                "base_penetration": pen_context.base_penetration,
                "compare_version": compare_version,
                "compare_rows": len(compare_raw_df),
                "compare_penetration": pen_context.compare_penetration,
                "base_filters": pen_context.base_filters,
                "compare_filters": pen_context.compare_filters,
                "window_days": statistical_window,
                "data_separation_valid": True,
            },
        )

        # --- FILTER BY DATE WINDOW IN COORDINATOR (like all_issues) ---
        if release_type == "pre":
            base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, affected_window)
            compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, affected_window)
        else:
            base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, 1)
            compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, 1)

        base_statistical_df = self._filter_by_date_window(base_raw_df, base_version_date, statistical_window)

        self.logger.debug(
            "Pipeline data filtered",
            extra={
                "release_type": release_type,
                "affected_window": affected_window,
                "statistical_window": statistical_window,
                "base_affected_rows": len(base_affected_df),
                "base_statistical_rows": len(base_statistical_df),
                "compare_affected_rows": len(compare_affected_df),
            },
        )

        # Execute pipeline with SEPARATED DataFrames
        return self._execute_data_load_average_pipeline(
            base_affected_df,
            compare_affected_df,
            base_statistical_df,
            vtc_entry,
            parameters,
            pen_context,
            base_version_date,
            compare_version_date,
            compare_date,
            release_type,
            affected_window,
            statistical_window,
        )

    # ------------------------------------------------------------------
    # Date window filtering (copied from all_issues)
    # ------------------------------------------------------------------
    def _filter_by_date_window(
        self, df: pd.DataFrame, reference_date: Any, window_days: int
    ) -> pd.DataFrame:
        """Filter DataFrame to specific date window for affected count calculations."""
        if df.empty or window_days <= 0:
            return df

        if isinstance(reference_date, str):
            reference_date_obj = pd.to_datetime(reference_date)
        else:
            reference_date_obj = pd.to_datetime(reference_date)

        start_date = reference_date_obj - timedelta(days=window_days - 1)

        if "metrics_date" not in df.columns:
            self.logger.warning("No metrics_date column found for date filtering", extra={})
            return df

        df_copy = df.copy()
        df_copy["metrics_date"] = pd.to_datetime(df_copy["metrics_date"], errors="coerce")

        filtered = df_copy[
            (df_copy["metrics_date"] >= start_date)
            & (df_copy["metrics_date"] <= reference_date_obj)
        ]

        self.logger.debug(
            f"Date window filter: {start_date.date()} to {reference_date_obj.date()}, "
            f"before={len(df_copy)}, after={len(filtered)}"
        )

        return filtered

    # ------------------------------------------------------------------
    # Data fetching
    # ------------------------------------------------------------------
    def _fetch_data_load_average_data(
        self,
        version_date: Any,
        partner: Optional[str],
        platform: Optional[str],
        version: str,
        penetration: Union[str, List[str], None],
        time_window: int,
        run_id: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch data_load_average data for a SINGLE version only."""
        try:
            if isinstance(version_date, str):
                version_date_obj = datetime.strptime(version_date, "%Y-%m-%d")
            else:
                version_date_obj = version_date

            start_date = version_date_obj - timedelta(days=time_window - 1)

            self.logger.debug(
                "Fetching data_load_average data for version",
                extra={
                    "run_id": run_id,
                    "version": version,
                    "start_date": start_date.strftime("%Y-%m-%d"),
                    "end_date": version_date_obj.strftime("%Y-%m-%d"),
                    "window_days": time_window,
                    "penetration": penetration,
                },
            )

            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],
                start_date=start_date,
                end_date=version_date_obj,
                feature="data_load_average",
                partner=partner.lower() if isinstance(partner, str) else partner,
                platform=platform,
                penetration=penetration,
                run_id=run_id,
            )

            if data is None:
                self.logger.warning(
                    f"No data returned for version '{version}'",
                    extra={"run_id": run_id},
                )
                return pd.DataFrame()
            elif isinstance(data, pd.DataFrame):
                self.logger.debug(
                    f"Fetched {data.shape[0]} rows for version '{version}'",
                    extra={"run_id": run_id},
                )
                return data
            elif isinstance(data, list):
                self.logger.debug(
                    f"Fetched {len(data)} documents for version '{version}'",
                    extra={"run_id": run_id},
                )
                return pd.DataFrame(data) if data else pd.DataFrame()
            return pd.DataFrame()

        except Exception as exc:
            self.logger.error(
                "Error fetching data_load_average rows: %s",
                exc,
                extra={"run_id": run_id},
            )
            return pd.DataFrame()

    def _add_data_source_identifiers(self, df: pd.DataFrame, source_type: str) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame() if df is None else df
        enriched = df.copy()
        enriched["_data_source"] = source_type
        enriched["_doc_id"] = [f"{source_type}_{uuid.uuid4().hex[:8]}" for _ in range(len(enriched))]
        return enriched

    def _validate_data_separation(self, base_df: pd.DataFrame, compare_df: pd.DataFrame) -> bool:
        if base_df.empty or compare_df.empty:
            return True
        if "_data_source" in base_df.columns and set(base_df["_data_source"].unique()) != {"base"}:
            return False
        if "_data_source" in compare_df.columns and set(compare_df["_data_source"].unique()) != {"compare"}:
            return False
        if "_doc_id" in base_df.columns and "_doc_id" in compare_df.columns:
            overlap = set(base_df["_doc_id"].unique()) & set(compare_df["_doc_id"].unique())
            if overlap:
                return False
        return True

    # ------------------------------------------------------------------
    # Pipeline execution with SEPARATED data (like all_issues)
    # ------------------------------------------------------------------
    def _execute_data_load_average_pipeline(
        self,
        base_affected_df: pd.DataFrame,
        compare_affected_df: pd.DataFrame,
        base_statistical_df: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        pen_context: PenetrationContext,
        base_version_date: Any,
        compare_version_date: Any,
        compare_date: Any,
        release_type: str,
        affected_window: int,
        statistical_window: int,
    ) -> Optional[Dict[str, Any]]:
        """Execute pipeline with separated DataFrames (like all_issues)."""

        if base_affected_df.empty and compare_affected_df.empty:
            self.logger.info(
                "No data for VTC",
                extra={"vtc_id": vtc_entry.get("_id"), "run_id": vtc_entry.get("run_id")},
            )
            return None

        base_version = vtc_entry.get("base_version")
        compare_version = vtc_entry.get("compare_version")
        partner = vtc_entry.get("partner")

        pipeline_parameters = self._build_pipeline_parameters(
            vtc_entry,
            {"affected": affected_window, "statistical": statistical_window},
            release_type,
            compare_date,
            pen_context,
        )

        # Call metrics calculator with SEPARATED DataFrames (like all_issues)
        calc_params = {
            "base_raw_data": base_affected_df,
            "compare_raw_data": compare_affected_df,
            "base_statistical_data": base_statistical_df,
            "base_version": base_version,
            "compare_version": compare_version,
            "base_version_date": base_version_date,
            "compare_version_date": compare_version_date,
            "compare_date": compare_date,
            "partner": partner,
            "vtc_entry": vtc_entry,
            "pipeline_parameters": pipeline_parameters,
            "release_type": release_type,
            "affected_window_days": affected_window,
            "statistical_window_days": statistical_window,
        }

        metrics_result = self.metrics_calculator.calculate_metrics_separated(**calc_params)

        if not metrics_result or metrics_result.get("status") != "success":
            self.logger.warning(
                "Metrics calculator returned %s for VTC %s",
                metrics_result.get("status") if metrics_result else "None",
                vtc_entry.get("_id", "unknown"),
            )
            return None

        decision_result = self.decision_engine.calculate_decision_for_all_markers(
            metrics_result,
            pipeline_parameters,
        )

        return self._build_ata_result(
            decision_result,
            vtc_entry,
            compare_date,
            pen_context,
            metrics_result,
        )

    # ------------------------------------------------------------------
    # Pipeline parameter helpers
    # ------------------------------------------------------------------
    def _build_pipeline_parameters(
        self,
        vtc_entry: Dict[str, Any],
        windows: Dict[str, int],
        release_type: str,
        compare_date: Optional[datetime],
        pen_context: PenetrationContext,
    ) -> Dict[str, Any]:
        config_params = self.pipeline_config.get("parameters", {})
        decision_modes = self.pipeline_config.get("decision_modes", {})

        payload = pen_context.to_pipeline_metadata()
        context_payload = dict(pen_context.raw_context)

        return {
            "parameters": config_params,
            "decision_modes": decision_modes,
            "affected_device_count_window": windows["affected"],
            "statistical_analysis_window": windows["statistical"],
            "release_type": release_type,
            "comparison_windows": windows,
            "vtc_entry": vtc_entry,
            "penetration_context": context_payload,
            "penetration_filters_payload": payload,
            "penetration_filters": payload,
            "compare_date": compare_date,
        }

    # ------------------------------------------------------------------
    # Result construction
    # ------------------------------------------------------------------
    def _build_ata_result(
        self,
        decision_result: Dict[str, Any],
        vtc_entry: Dict[str, Any],
        compare_date: Optional[datetime],
        pen_context: PenetrationContext,
        metrics_result: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        parameters_list = decision_result.get("parameters") or []
        if not parameters_list:
            return None

        parameters: Dict[str, Dict[str, Any]] = {}
        for index, marker_entry in enumerate(parameters_list):
            marker = marker_entry.get("marker") or f"load_range_{index}"
            metrics_payload = dict(marker_entry.get("metrics") or {})
            for key in (
                "base_device_count",
                "compare_device_count",
                "base_percentage",
                "compare_percentage",
                "percentage_diff",
                "moving_average",
                "standard_deviation",
                "decision",
            ):
                if key not in metrics_payload and key in marker_entry:
                    metrics_payload[key] = marker_entry[key]
            metrics_payload.setdefault("decision", marker_entry.get("decision"))
            parameters[marker] = {"metrics": metrics_payload}

        attributes = ATAResultSchema.build_attributes(
            vtc_entry=vtc_entry,
            base_total_count=vtc_entry.get("base_total_device_count", 0),
            compare_total_count=vtc_entry.get("compare_total_device_count", 0),
        )

        base_filter_candidates = (
            vtc_entry.get("_resolved_base_penetrations")
            or list(pen_context.base_filters or [])
        )
        if not base_filter_candidates and vtc_entry.get("base_penetration"):
            base_filter_candidates = [vtc_entry["base_penetration"]]

        if not base_filter_candidates:
            run_id = vtc_entry.get("run_id") or vtc_entry.get("_id") or "unknown"
            self.logger.error(
                "Data Load Average ATA result missing base penetration context",
                extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
            )
            raise ValueError(
                "DataLoadAverageWorkflowCoordinator requires base penetration filters to build ATA result"
            )

        xconf_group = base_filter_candidates[0]

        sample_doc = {
            "feature": "data_load_average",
            "metrics_date": compare_date or datetime.utcnow(),
            "xconf_group": xconf_group or "unknown",
            "rdk_type": vtc_entry.get("platform", "rdkb"),
            "tenant_id": "comcast",
        }

        analysis_date = (compare_date or datetime.utcnow()).strftime("%Y-%m-%d")
        result = ATAResultSchema.create_ata_result_document(
            sample_daily_metrics_doc=sample_doc,
            vtc_entry=vtc_entry,
            attributes=attributes,
            parameters=parameters,
            analysis_date=analysis_date,
        )

        return result

    # ------------------------------------------------------------------
    # Utility helpers
    # ------------------------------------------------------------------
    def _load_pipeline_config(self) -> Dict[str, Any]:
        config_path = "shared/ATA/configuration/pipelines/data_load_average.json"
        try:
            with open(config_path, "r") as handle:
                return json.load(handle)
        except Exception as exc:
            self.logger.error("Failed to load data_load_average config: %s", exc)
            return {
                "parameters": {},
                "decision_modes": {
                    "pre": {"affected_device_count_window": 60, "statistical_analysis_window": 15},
                    "post": {"affected_device_count_window": 1, "statistical_analysis_window": 15},
                },
            }

    @staticmethod
    def _coerce_date(value: Optional[Any]) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.strptime(str(value).split("T")[0], "%Y-%m-%d")
        except ValueError:
            return None
