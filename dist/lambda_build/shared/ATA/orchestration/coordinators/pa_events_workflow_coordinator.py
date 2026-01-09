"""Dedicated workflow coordinator for the pa_events feature.

This coordinator provides strict penetration filtering at the database query level
and proper PRE release handling to prevent general_population fallback issues.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Union

import pandas as pd

from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.business_logic.pa_events.decision_engine import PaEventsDecisionEngine
from shared.ATA.business_logic.pa_events.metrics_calculator import PaEventsMetricsCalculator
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_orchestrator import PenetrationContext, PenetrationOrchestrator
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    determine_version_type,
    tag_dataframe_with_version_info,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver
from src.utils.logger import logger


class PaEventsWorkflowCoordinator:
    """PA Events coordinator with strict penetration filtering and PRE release support.
    
    Key features:
    - DB-level penetration filtering (no in-memory fallbacks)
    - Separate base/compare data fetching
    - PRE release 60-day averaging with strict penetration scope
    - No fallback to general_population
    """

    def __init__(self, connection_manager: Any, service_registry: Any) -> None:
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        self.logger = logger or powertools_logger
        self.data_fetcher = service_registry.get_service("data_fetcher")
        self.pipeline_config = self._load_pipeline_config()
        self.metrics_calculator = PaEventsMetricsCalculator(
            logger=self.logger,
            time_window=self.pipeline_config.get("decision_modes", {}).get("post", {}).get("statistical_analysis_window", 15),
        )
        self.decision_engine = PaEventsDecisionEngine(self.logger)
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Process all VTC entries for pa_events analysis."""
        results: List[Dict[str, Any]] = []
        stats = {
            "successful": 0,
            "failed": 0,
            "no_data": 0,
            "total_markers": 0,
        }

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
                    stats["no_data"] += 1
            except Exception as exc:
                stats["failed"] += 1
                self.logger.error(
                    "PA Events coordinator failed for VTC %s: %s",
                    vtc_entry.get("_id", "unknown"),
                    exc,
                    exc_info=True,
                )

        self.logger.info(
            "PaEvents Processing Summary",
            extra={
                "vtc_total": len(vtc_entries),
                "successful": stats["successful"],
                "no_data": stats["no_data"],
                "failed": stats["failed"],
                "total_markers": stats["total_markers"],
            },
        )
        return results

    # ------------------------------------------------------------------
    # Core execution
    # ------------------------------------------------------------------
    def process_single_vtc_entry(
        self,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Process a single VTC entry with strict penetration filtering."""
        run_id = vtc_entry.get("run_id") or str(vtc_entry.get("_id", "unknown"))
        apply_gate_wise_override(vtc_entry)

        base_version = vtc_entry.get("base_version")
        compare_version = vtc_entry.get("compare_version")
        compare_date = self._coerce_date(vtc_entry.get("compare_date") or parameters.get("compare_date"))
        partner = vtc_entry.get("partner") or parameters.get("partner")
        platform = vtc_entry.get("platform") or parameters.get("platform")
        release_type = vtc_entry.get("release_type", parameters.get("release_type", "post"))

        if not all([base_version, compare_version, compare_date, partner]):
            self.logger.warning(
                "Missing required VTC fields for pa_events",
                extra={"vtc_id": vtc_entry.get("_id"), "run_id": run_id},
            )
            return None

        # Prepare penetration context - this resolves ILKG -> internals_lkg
        pen_context = self.penetration_orchestrator.prepare_penetration_context(vtc_entry)
        
        # Log the resolved penetration filters for debugging
        self.logger.info(
            "PA Events: Penetration context resolved",
            extra={
                "run_id": run_id,
                "base_penetration_raw": vtc_entry.get("base_penetration"),
                "base_filters": list(pen_context.base_filters or []),
                "compare_filters": list(pen_context.compare_filters or []),
                "is_base_combined": pen_context.is_base_combined,
                "release_type": release_type,
            },
        )

        resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
        base_version_date = self._coerce_date(resolved_dates.get("base_version_date") or compare_date)
        compare_version_date = self._coerce_date(resolved_dates.get("compare_version_date") or compare_date)

        # Resolve time windows based on release type
        decision_modes = self.pipeline_config.get("decision_modes", {})
        mode_config = decision_modes.get(release_type, decision_modes.get("post", {}))
        statistical_window = mode_config.get("statistical_analysis_window", 15)
        affected_window = mode_config.get("affected_device_count_window", 1 if release_type == "post" else 60)

        # For PRE releases, base needs 60-day window for averaging
        # For POST releases, base needs statistical window (15 days) for moving average
        base_fetch_window = max(statistical_window, affected_window)
        compare_window = 1

        self.logger.info(
            "PA Events: Time windows resolved",
            extra={
                "run_id": run_id,
                "release_type": release_type,
                "base_fetch_window": base_fetch_window,
                "compare_window": compare_window,
                "statistical_window": statistical_window,
                "affected_window": affected_window,
            },
        )

        # --- FETCH BASE DATA ---
        self.logger.info(
            f"[BASE] Fetching data for version '{base_version}' "
            f"date={base_version_date} window={base_fetch_window}days",
            extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
        )
        base_raw_df = self._resolve_version_dataframe(
            version=base_version,
            version_date=base_version_date,
            partner=partner,
            platform=platform,
            window_days=base_fetch_window,
            pen_context=pen_context,
            role="base",
            run_id=run_id,
            vtc_entry=vtc_entry,
        )
        self.logger.info(
            f"[BASE] Fetched {len(base_raw_df)} rows for version '{base_version}'",
            extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
        )

        # --- FETCH COMPARE DATA ---
        self.logger.info(
            f"[COMPARE] Fetching data for version '{compare_version}' "
            f"date={compare_version_date} window={compare_window}days",
            extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
        )
        compare_raw_df = self._resolve_version_dataframe(
            version=compare_version,
            version_date=compare_version_date,
            partner=partner,
            platform=platform,
            window_days=compare_window,
            pen_context=pen_context,
            role="compare",
            run_id=run_id,
            vtc_entry=vtc_entry,
        )
        self.logger.info(
            f"[COMPARE] Fetched {len(compare_raw_df)} rows for version '{compare_version}'",
            extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
        )

        # Add data source identifiers to prevent mixing
        base_raw_df = self._add_data_source_identifiers(base_raw_df, "base")
        compare_raw_df = self._add_data_source_identifiers(compare_raw_df, "compare")

        # Validate data separation
        if not self._validate_data_separation(base_raw_df, compare_raw_df):
            self.logger.error(
                "Data separation validation failed",
                extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
            )
            return None

        # Log data fetching summary
        self.logger.info(
            "Data fetched and validated",
            extra={
                "run_id": run_id,
                "vtc_id": vtc_entry.get("_id"),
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
        return self._execute_pa_events_pipeline(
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
    # Data fetching helpers
    # ------------------------------------------------------------------
    def _resolve_version_dataframe(
        self,
        *,
        version: Optional[str],
        version_date: Optional[datetime],
        partner: Optional[str],
        platform: Optional[str],
        window_days: int,
        pen_context: PenetrationContext,
        role: str,
        run_id: str,
        vtc_entry: Dict[str, Any],
    ) -> pd.DataFrame:
        """Fetch data for a specific version with strict penetration filtering."""
        if not version or not version_date:
            return pd.DataFrame()

        total_devices = (
            vtc_entry.get("base_total_device_count", 0)
            if role == "base"
            else vtc_entry.get("compare_total_device_count", 0)
        )

        # Handle combined penetrations (e.g., I1_I2)
        is_combined = (
            pen_context.is_base_combined if role == "base" else pen_context.is_compare_combined
        )

        if is_combined:
            components = (
                pen_context.base_components if role == "base" else pen_context.compare_components
            )

            def _fetch_component(filters: List[str], component_label: str) -> pd.DataFrame:
                df = self._fetch_pa_events_data(
                    version_date=version_date,
                    partner=partner,
                    platform=platform,
                    version=version,
                    penetration=filters,
                    time_window=window_days,
                    run_id=run_id,
                )
                if df is None or df.empty:
                    return pd.DataFrame()
                version_hint = determine_version_type(version, vtc_entry)
                return tag_dataframe_with_version_info(
                    df,
                    vtc_entry,
                    data_source=f"pa_events_component_{component_label}",
                    version_hint=version_hint,
                )

            component_results = self.penetration_orchestrator.iterate_penetration_components(
                components=components,
                sub_type=pen_context.sub_type_name,
                fetch_callback=_fetch_component,
                run_id=run_id,
                vtc_id=str(vtc_entry.get("_id", "unknown")),
                context=role,
                tag_type=pen_context.tag_name if pen_context.tag_active else None,
            )

            if component_results:
                aggregated = aggregate_penetration_metrics(
                    component_results,
                    vtc_total_devices=total_devices,
                    feature_name="pa_events",
                )
                if aggregated is not None and not aggregated.empty:
                    aggregated["_original_penetration"] = (
                        pen_context.base_penetration if role == "base" else pen_context.compare_penetration
                    )
                    return aggregated
            return pd.DataFrame()

        # Single penetration - fetch directly with filters
        fetch_filters = (
            pen_context.base_fetch_filters if role == "base" else pen_context.compare_fetch_filters
        )
        
        df = self._fetch_pa_events_data(
            version_date=version_date,
            partner=partner,
            platform=platform,
            version=version,
            penetration=fetch_filters,
            time_window=window_days,
            run_id=run_id,
        )
        return df if isinstance(df, pd.DataFrame) else pd.DataFrame()

    def _fetch_pa_events_data(
        self,
        version_date: datetime,
        partner: Optional[str],
        platform: Optional[str],
        version: str,
        penetration: Union[str, List[str], None],
        time_window: int,
        run_id: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch pa_events data with penetration filter applied at DB level.
        
        CRITICAL: This method passes penetration filters directly to the data fetcher,
        ensuring filtering happens at the database query level, not in-memory.
        """
        try:
            version_date_obj = (
                version_date
                if isinstance(version_date, datetime)
                else datetime.strptime(str(version_date), "%Y-%m-%d")
            )
            start_date = version_date_obj - timedelta(days=max(time_window, 1) - 1)

            self.logger.debug(
                "Fetching PA Events rows with strict penetration filter",
                extra={
                    "run_id": run_id,
                    "version": version,
                    "start_date": start_date.strftime("%Y-%m-%d"),
                    "end_date": version_date_obj.strftime("%Y-%m-%d"),
                    "window_days": time_window,
                    "penetration": penetration,
                },
            )

            # CRITICAL: Pass penetration to data_fetcher for DB-level filtering
            data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
                versions=[version],
                start_date=start_date,
                end_date=version_date_obj,
                feature="pa_events",
                partner=partner.lower() if isinstance(partner, str) else partner,
                platform=platform,
                penetration=penetration,  # This ensures xconf_group filter in DB query
                run_id=run_id,
            )

            if data is None:
                self.logger.debug(
                    "PA Events: No data returned from fetcher",
                    extra={"run_id": run_id, "version": version, "penetration": penetration},
                )
                return pd.DataFrame()
            if isinstance(data, list):
                return pd.DataFrame(data) if data else pd.DataFrame()
            return data

        except Exception as exc:
            self.logger.error(
                "Error fetching pa_events rows: %s",
                exc,
                extra={"run_id": run_id},
            )
            return pd.DataFrame()

    def _add_data_source_identifiers(self, df: pd.DataFrame, source_type: str) -> pd.DataFrame:
        """Add identifiers to track data source and prevent mixing."""
        if df is None or df.empty:
            return pd.DataFrame() if df is None else df
        enriched = df.copy()
        enriched["_data_source"] = source_type
        enriched["_doc_id"] = [f"{source_type}_{uuid.uuid4().hex[:8]}" for _ in range(len(enriched))]
        return enriched

    def _validate_data_separation(self, base_df: pd.DataFrame, compare_df: pd.DataFrame) -> bool:
        """Validate that base and compare data are properly separated."""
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
    # Date window filtering (follows all_issues pattern)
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
    # Pipeline execution with SEPARATED data (like all_issues)
    # ------------------------------------------------------------------
    def _execute_pa_events_pipeline(
        self,
        base_affected_df: pd.DataFrame,
        compare_affected_df: pd.DataFrame,
        base_statistical_df: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        pen_context: PenetrationContext,
        base_version_date: Optional[datetime],
        compare_version_date: Optional[datetime],
        compare_date: Optional[datetime],
        release_type: str,
        affected_window: int,
        statistical_window: int,
    ) -> Optional[Dict[str, Any]]:
        """Execute the pa_events metrics and decision pipeline with SEPARATED data."""
        if base_affected_df.empty and compare_affected_df.empty:
            self.logger.info(
                "PA Events: No data for VTC after penetration filtering",
                extra={
                    "vtc_id": vtc_entry.get("_id"),
                    "run_id": vtc_entry.get("run_id"),
                    "base_penetration": vtc_entry.get("base_penetration"),
                    "resolved_filters": list(pen_context.base_filters or []),
                },
            )
            return None

        windows = {"affected": affected_window, "statistical": statistical_window}
        pipeline_parameters = self._build_pipeline_parameters(
            vtc_entry,
            windows,
            release_type,
            compare_date,
            pen_context,
        )

        base_version = vtc_entry.get("base_version")
        compare_version = vtc_entry.get("compare_version")
        partner = vtc_entry.get("partner")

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
                "PA Events metrics calculator returned %s for VTC %s",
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
        """Build pipeline parameters with penetration context."""
        config_params = self.pipeline_config.get("parameters", {})
        decision_modes = self.pipeline_config.get("decision_modes", {})

        payload = pen_context.to_pipeline_metadata()
        context_payload = dict(pen_context.raw_context)
        context_payload["pa_events_penetration_prefiltered"] = True
        payload["pa_events_penetration_prefiltered"] = True

        # Mark VTC entry as pre-filtered to prevent re-filtering
        vtc_entry["_pa_events_penetration_prefiltered"] = True
        vtc_entry["_pa_events_base_filters"] = list(pen_context.base_filters or [])
        vtc_entry["_pa_events_compare_filters"] = list(pen_context.compare_filters or pen_context.base_filters or [])

        return {
            "parameters": config_params,
            "decision_modes": decision_modes,
            "affected_device_count_window": windows["affected"],
            "statistical_analysis_window": windows["statistical"],
            "comparison_strategy_metadata": {},
            "release_type": release_type,
            "comparison_windows": windows,
            "comparison_temporal_config": None,
            "vtc_entry": vtc_entry,
            "penetration_context": context_payload,
            "penetration_filters_payload": payload,
            "penetration_filters": payload,
            "compare_date": compare_date,
        }

    def _resolve_time_windows(self, release_type: str) -> Dict[str, int]:
        """Resolve time windows based on release type from config."""
        decision_modes = self.pipeline_config.get("decision_modes", {})
        mode_config = decision_modes.get(release_type, decision_modes.get("default", {}))
        return {
            "affected": mode_config.get("affected_device_count_window", 1 if release_type == "post" else 60),
            "statistical": mode_config.get("statistical_analysis_window", 15),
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
        """Build ATA result document with correct xconf_group from penetration context."""
        parameters_payload = decision_result.get("parameters") or {}
        if not parameters_payload:
            return None

        if isinstance(parameters_payload, dict):
            parameters = parameters_payload
        else:
            parameters = {}
            for index, marker_entry in enumerate(parameters_payload):
                marker = marker_entry.get("marker") or f"pa_event_{index}"
                metrics_payload = dict(marker_entry.get("metrics") or {})

                for key in (
                    "base_device_count",
                    "compare_device_count",
                    "base_percentage",
                    "compare_percentage",
                    "metrics_percentage",
                    "difference",
                    "moving_average",
                    "std_dev",
                    "base_moving_average",
                    "base_standard_deviation",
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

        # CRITICAL: Use resolved penetration from context, not from raw data
        base_filter_candidates = (
            vtc_entry.get("_resolved_base_penetrations")
            or list(pen_context.base_filters or [])
        )
        if not base_filter_candidates and vtc_entry.get("base_penetration"):
            base_filter_candidates = [vtc_entry["base_penetration"]]

        if not base_filter_candidates:
            run_id = vtc_entry.get("run_id") or vtc_entry.get("_id") or "unknown"
            self.logger.error(
                "PA Events ATA result missing base penetration context",
                extra={"run_id": run_id, "vtc_id": vtc_entry.get("_id")},
            )
            raise ValueError(
                "PaEventsWorkflowCoordinator requires base penetration filters to build ATA result"
            )

        # Use the resolved penetration for xconf_group
        xconf_group = base_filter_candidates[0]

        sample_doc = {
            "feature": "pa_events",
            "metrics_date": compare_date or datetime.utcnow(),
            "xconf_group": xconf_group or "unknown",
            "rdk_type": vtc_entry.get("platform", "rdkv"),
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
        """Load pa_events pipeline configuration."""
        config_path = "shared/ATA/configuration/pipelines/pa_events.json"
        try:
            with open(config_path, "r") as handle:
                return json.load(handle)
        except Exception as exc:
            self.logger.error("Failed to load pa_events config: %s", exc)
            return {
                "parameters": {
                    "ultra_low_threshold": 0.00021,
                    "date_wise_min_threshold": 0.05,
                    "percentage_diff_threshold": 100,
                    "sigma_multiplier": 3,
                    "CONFIG_ATA_STD_MULTIPLIER": 3.0,
                },
                "decision_modes": {
                    "pre": {"affected_device_count_window": 60, "statistical_analysis_window": 15, "algorithm": "simplified"},
                    "post": {"affected_device_count_window": 1, "statistical_analysis_window": 15, "algorithm": "3sigma"},
                    "default": {"affected_device_count_window": 1, "statistical_analysis_window": 15, "algorithm": "3sigma"},
                },
            }

    @staticmethod
    def _coerce_date(value: Optional[Any]) -> Optional[datetime]:
        """Coerce value to datetime."""
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.strptime(str(value).split("T")[0], "%Y-%m-%d")
        except ValueError:
            return None
