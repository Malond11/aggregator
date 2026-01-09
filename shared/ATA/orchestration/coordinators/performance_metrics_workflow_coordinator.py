"""Performance Metrics dedicated workflow coordinator.

Provides per-VTC, per-version data fetching following the AllIssuesErrorCompare
golden pattern with complete data separation between base and compare versions.

Key features:
- Separate base/compare data fetching to prevent contamination
- Coordinator-level date filtering
- PRE/POST release window handling
- Data source identifiers for traceability
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd

from src.utils.logger import logger
from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.orchestration.penetration_orchestrator import PenetrationOrchestrator
from shared.ATA.orchestration.penetration_aggregator import aggregate_penetration_metrics
from shared.ATA.orchestration.penetration_utils import (
    apply_gate_wise_override,
    resolve_xconf_group_from_vtc,
    tag_dataframe_with_version_info,
    determine_version_type,
)
from shared.ATA.orchestration.version_date_resolver import VersionDateResolver


class PerformanceMetricsWorkflowCoordinator:
    """Coordinator that performs per-VTC data fetching with complete data separation."""

    def __init__(
        self,
        connection_manager: Any,
        service_registry: Any,
        workflow_coordinator: Optional[Any] = None,
    ) -> None:
        self.connection_manager = connection_manager
        self.service_registry = service_registry
        self.logger = logger or powertools_logger

        self.data_fetcher = service_registry.get_service("data_fetcher")
        self.penetration_orchestrator = PenetrationOrchestrator(self.logger)
        self.pipeline_config = self._load_pipeline_config()
        self._initialize_business_logic()

    def _initialize_business_logic(self) -> None:
        """Initialize business logic modules for performance_metrics."""
        try:
            from shared.ATA.business_logic.performance_metrics.metrics_calculator import (
                PerformanceMetricsCalculator,
            )
            from shared.ATA.business_logic.performance_metrics.decision_engine import (
                PerformanceDecisionEngine,
            )

            self.metrics_calculator = PerformanceMetricsCalculator(logger=self.logger)
            self.decision_engine = PerformanceDecisionEngine(logger=self.logger)
            self.logger.info("PerformanceMetricsWorkflowCoordinator business logic initialized", extra={})
        except Exception as e:
            self.logger.error(f"Failed to initialize business logic modules: {e}", extra={})
            raise

    def process_vtc_entries(
        self,
        vtc_entries: List[Dict[str, Any]],
        parameters: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        shared_parameters = dict(parameters or {})
        shared_parameters.pop("bulk_daily_metrics", None)

        for vtc_entry in vtc_entries:
            try:
                result = self._process_single_vtc_entry(vtc_entry, shared_parameters)
                if result and not result.get("error"):
                    results.append(result)
            except Exception as exc:
                vtc_id = vtc_entry.get("_id", "unknown")
                self.logger.error(
                    "Performance Metrics coordinator failed for VTC %s: %s",
                    vtc_id,
                    exc,
                    exc_info=True,
                )
        return results

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _process_single_vtc_entry(
        self,
        vtc_entry: Dict[str, Any],
        base_parameters: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Process a single VTC entry with complete data separation (all_issues pattern)."""
        vtc_id = str(vtc_entry.get("_id", "unknown"))
        run_id = vtc_entry.get("run_id") or vtc_id
        apply_gate_wise_override(vtc_entry)

        partner = vtc_entry.get("partner") or base_parameters.get("partner")
        platform = vtc_entry.get("platform") or base_parameters.get("platform")
        base_version = vtc_entry.get("base_version", "")
        compare_version = vtc_entry.get("compare_version", "")
        compare_date = vtc_entry.get("compare_date", "")
        release_type = vtc_entry.get("release_type", "post")

        if not all([base_version, compare_version, compare_date]):
            self.logger.warning(
                "Missing required fields in VTC entry",
                extra={"run_id": run_id, "vtc_id": vtc_id},
            )
            return None

        resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
        base_version_date = self._coerce_date(
            resolved_dates.get("base_version_date") or resolved_dates.get("compare_date")
        )
        compare_version_date = self._coerce_date(
            resolved_dates.get("compare_version_date") or resolved_dates.get("compare_date")
        )

        pen_context = self.penetration_orchestrator.prepare_penetration_context(vtc_entry)
        windows = self._get_time_windows(release_type)
        affected_window = windows["affected"]
        statistical_window = windows["statistical"]

        # Calculate fetch windows
        base_fetch_window = max(statistical_window, affected_window)
        compare_fetch_window = 1  # Compare always uses single day regardless of release type

        # ------------------------------------------------------------------
        # FETCH BASE DATA (SEPARATELY)
        # ------------------------------------------------------------------
        self.logger.info(
            "[BASE] Fetching data for version '%s' date=%s window=%ddays",
            base_version,
            base_version_date.strftime("%Y-%m-%d") if base_version_date else "None",
            base_fetch_window,
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        if pen_context.is_base_combined:
            def _fetch_base_component(filters: List[str], component_label: str) -> pd.DataFrame:
                # For combined penetrations, use affected window (not statistical)
                window = 1 if release_type == "post" else affected_window
                component_data = self._fetch_version_data(
                    version=base_version,
                    version_date=base_version_date,
                    partner=partner,
                    platform=platform,
                    penetration_filters=filters,
                    window_days=window,
                    run_id=run_id,
                )
                if component_data.empty:
                    return pd.DataFrame()
                version_hint = determine_version_type(base_version, vtc_entry)
                return tag_dataframe_with_version_info(
                    component_data,
                    vtc_entry,
                    data_source=f"perf_component_{component_label}",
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
                    feature_name="performance_metrics",
                )
                base_raw_df["_original_penetration"] = pen_context.base_penetration
            else:
                base_raw_df = pd.DataFrame()
        else:
            base_raw_df = self._fetch_version_data(
                version=base_version,
                version_date=base_version_date,
                partner=partner,
                platform=platform,
                penetration_filters=pen_context.base_fetch_filters,
                window_days=base_fetch_window,
                run_id=run_id,
            )

        self.logger.info(
            "[BASE] Fetched %d rows for version '%s'",
            len(base_raw_df),
            base_version,
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        # ------------------------------------------------------------------
        # FETCH COMPARE DATA (SEPARATELY)
        # ------------------------------------------------------------------
        self.logger.info(
            "[COMPARE] Fetching data for version '%s' date=%s window=%ddays",
            compare_version,
            compare_version_date.strftime("%Y-%m-%d") if compare_version_date else "None",
            compare_fetch_window,
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        if pen_context.is_compare_combined:
            def _fetch_compare_component(filters: List[str], component_label: str) -> pd.DataFrame:
                window = 1  # Compare always uses single day
                component_data = self._fetch_version_data(
                    version=compare_version,
                    version_date=compare_version_date,
                    partner=partner,
                    platform=platform,
                    penetration_filters=filters,
                    window_days=window,
                    run_id=run_id,
                )
                if component_data.empty:
                    return pd.DataFrame()
                version_hint = determine_version_type(compare_version, vtc_entry)
                return tag_dataframe_with_version_info(
                    component_data,
                    vtc_entry,
                    data_source=f"perf_component_{component_label}",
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
                    feature_name="performance_metrics",
                )
                compare_raw_df["_original_penetration"] = pen_context.compare_penetration
            else:
                compare_raw_df = pd.DataFrame()
        else:
            compare_raw_df = self._fetch_version_data(
                version=compare_version,
                version_date=compare_version_date,
                partner=partner,
                platform=platform,
                penetration_filters=pen_context.compare_fetch_filters,
                window_days=compare_fetch_window,
                run_id=run_id,
            )

        self.logger.info(
            "[COMPARE] Fetched %d rows for version '%s'",
            len(compare_raw_df),
            compare_version,
            extra={"run_id": run_id, "vtc_id": vtc_id},
        )

        # ------------------------------------------------------------------
        # Add data source identifiers and validate separation
        # ------------------------------------------------------------------
        base_raw_df = self._add_data_source_identifiers(base_raw_df, "base")
        compare_raw_df = self._add_data_source_identifiers(compare_raw_df, "compare")

        if not self._validate_data_separation(base_raw_df, compare_raw_df):
            self.logger.error(
                "Data separation validation failed",
                extra={"run_id": run_id, "vtc_id": vtc_id},
            )
            return None

        # ------------------------------------------------------------------
        # Filter data by date window in COORDINATOR (not calculator)
        # ------------------------------------------------------------------
        if release_type == "pre":
            base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, affected_window)
        else:
            base_affected_df = self._filter_by_date_window(base_raw_df, base_version_date, 1)
        # Compare always uses single day regardless of release type
        compare_affected_df = self._filter_by_date_window(compare_raw_df, compare_version_date, 1)

        base_statistical_df = self._filter_by_date_window(base_raw_df, base_version_date, statistical_window)

        self.logger.info(
            "Data filtered - base_affected=%d, compare_affected=%d, base_statistical=%d",
            len(base_affected_df),
            len(compare_affected_df),
            len(base_statistical_df),
            extra={"run_id": run_id, "vtc_id": vtc_id, "release_type": release_type},
        )

        # ------------------------------------------------------------------
        # Execute pipeline with separated data
        # ------------------------------------------------------------------
        return self._execute_performance_metrics_pipeline(
            base_affected_df=base_affected_df,
            compare_affected_df=compare_affected_df,
            base_statistical_df=base_statistical_df,
            vtc_entry=vtc_entry,
            parameters=base_parameters,
            pen_context=pen_context,
            affected_window=affected_window,
            statistical_window=statistical_window,
        )

    def _add_data_source_identifiers(self, df: pd.DataFrame, source_type: str) -> pd.DataFrame:
        """Add unique identifiers to track data source and prevent contamination."""
        if df.empty:
            return df
        df = df.copy()
        df["_data_source"] = source_type
        df["_doc_id"] = [f"{source_type}_{uuid.uuid4().hex[:8]}" for _ in range(len(df))]
        return df

    def _validate_data_separation(self, base_df: pd.DataFrame, compare_df: pd.DataFrame) -> bool:
        """Validate that base and compare data are completely separated."""
        if base_df.empty or compare_df.empty:
            return True

        if "_data_source" in base_df.columns:
            base_sources = set(base_df["_data_source"].unique())
            if base_sources != {"base"}:
                self.logger.error(f"Base data contains unexpected sources: {base_sources}", extra={})
                return False

        if "_data_source" in compare_df.columns:
            compare_sources = set(compare_df["_data_source"].unique())
            if compare_sources != {"compare"}:
                self.logger.error(f"Compare data contains unexpected sources: {compare_sources}", extra={})
                return False

        if "_doc_id" in base_df.columns and "_doc_id" in compare_df.columns:
            base_ids = set(base_df["_doc_id"].unique())
            compare_ids = set(compare_df["_doc_id"].unique())
            overlap = base_ids & compare_ids
            if overlap:
                self.logger.error(f"Found {len(overlap)} overlapping document IDs")
                return False

        return True

    def _filter_by_date_window(
        self,
        df: pd.DataFrame,
        reference_date: Optional[datetime],
        window_days: int,
    ) -> pd.DataFrame:
        """Filter DataFrame to specific date window for affected count calculations."""
        if df.empty or window_days <= 0 or reference_date is None:
            return df

        if "metrics_date" not in df.columns:
            self.logger.warning("No metrics_date column found in DataFrame for date filtering", extra={})
            return df

        df = df.copy()
        df["metrics_date"] = pd.to_datetime(df["metrics_date"], errors="coerce")
        reference_date_ts = pd.to_datetime(reference_date)

        if window_days == 1:
            filtered = df[df["metrics_date"].dt.date == reference_date_ts.date()]
        else:
            start_date = reference_date_ts - timedelta(days=window_days - 1)
            filtered = df[
                (df["metrics_date"].dt.date >= start_date.date())
                & (df["metrics_date"].dt.date <= reference_date_ts.date())
            ]

        self.logger.debug(
            f"Filtered data from {len(df)} to {len(filtered)} rows for {window_days}-day window"
        )
        return filtered

    def _execute_performance_metrics_pipeline(
        self,
        base_affected_df: pd.DataFrame,
        compare_affected_df: pd.DataFrame,
        base_statistical_df: pd.DataFrame,
        vtc_entry: Dict[str, Any],
        parameters: Dict[str, Any],
        pen_context: Any,
        affected_window: int,
        statistical_window: int,
    ) -> Optional[Dict[str, Any]]:
        """Execute the performance_metrics pipeline with separated DataFrames."""
        try:
            base_version = vtc_entry.get("base_version", "")
            compare_version = vtc_entry.get("compare_version", "")
            compare_date = vtc_entry.get("compare_date", "")
            release_type = vtc_entry.get("release_type", "post")
            partner = vtc_entry.get("partner", "")

            resolved_dates = VersionDateResolver.resolve_dates(vtc_entry)
            base_version_date = resolved_dates.get("base_version_date")
            compare_version_date = resolved_dates.get("compare_version_date")

            # Prepare parameters for metrics calculator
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
                "pipeline_parameters": self.pipeline_config.get("parameters", {}),
                "release_type": release_type,
                "affected_window_days": affected_window,
                "statistical_window_days": statistical_window,
            }

            # Call metrics calculator with separated DataFrames
            metrics_result = self.metrics_calculator.calculate_metrics_separated(**calc_params)

            if not metrics_result or not metrics_result.get("raw_details"):
                self.logger.warning("No metrics calculated for VTC", extra={})
                return None

            # Apply decision rules
            pipeline_params = self.pipeline_config.copy()
            pipeline_params["vtc_entry"] = {
                "release_type": release_type,
                "_id": vtc_entry.get("_id"),
            }

            decision_result = self.decision_engine.calculate_decision_for_all_markers(
                metrics_result, pipeline_params
            )

            # Normalize DecisionEngine output parameters into schema-ready dict
            raw_params = decision_result.get("parameters", {})
            if isinstance(raw_params, list):
                parameters_obj = ATAResultSchema.build_parameters(
                    raw_params, feature_name="performance_metrics"
                )
            else:
                parameters_obj = raw_params or {}

            # Build result document
            if isinstance(compare_date, str):
                compare_date_obj = datetime.strptime(compare_date, "%Y-%m-%d")
            else:
                compare_date_obj = compare_date

            attributes = ATAResultSchema.build_attributes(
                vtc_entry=vtc_entry,
                base_total_count=vtc_entry.get("base_total_device_count", 0),
                compare_total_count=vtc_entry.get("compare_total_device_count", 0),
            )

            context_filters = (
                pen_context.base_filters
                if hasattr(pen_context, "base_filters")
                else vtc_entry.get("_resolved_base_penetrations", [])
            )
            xconf_group = (
                context_filters[0]
                if context_filters
                else resolve_xconf_group_from_vtc(vtc_entry)
            )

            result_document = ATAResultSchema.create_ata_result_document(
                sample_daily_metrics_doc={
                    "feature": "performance_metrics",
                    "metrics_date": compare_date_obj,
                    "xconf_group": xconf_group,
                    "rdk_type": vtc_entry.get("platform", "rdkb"),
                    "tenant_id": "comcast",
                    "timestamp": int(datetime.now().timestamp() * 1000),
                },
                vtc_entry=vtc_entry,
                attributes=attributes,
                parameters=parameters_obj,
                analysis_date=compare_date,
            )

            if result_document is None:
                self.logger.info(
                    "[PERF_METRICS] Skipping result - parameters empty after filtering"
                , extra={})
                return None

            return result_document

        except Exception as e:
            self.logger.error(f"Error executing performance_metrics pipeline: {e}", exc_info=True)
            return None

    def _fetch_version_data(
        self,
        *,
        version: str,
        version_date: datetime,
        partner: Optional[str],
        platform: Optional[str],
        penetration_filters: Optional[List[str]],
        window_days: int,
        run_id: str,
        component_label: Optional[str] = None,
    ) -> pd.DataFrame:
        if not version_date:
            return pd.DataFrame()

        end_date = version_date
        start_date = end_date - timedelta(days=max(window_days, 1) - 1)

        partner_normalized = partner.lower() if isinstance(partner, str) else partner

        data = self.data_fetcher.fetch_daily_metrics_bulk_enhanced(
            versions=[version],
            start_date=start_date,
            end_date=end_date,
            feature="performance_metrics",
            partner=partner_normalized,
            platform=platform,
            penetration=penetration_filters,
            run_id=run_id,
        )

        if data is None:
            return pd.DataFrame()
        if isinstance(data, list):
            data = pd.DataFrame(data)
        if not isinstance(data, pd.DataFrame):
            return pd.DataFrame()

        if "metrics_date" in data.columns:
            data.loc[:, "metrics_date"] = pd.to_datetime(data["metrics_date"], errors="coerce")

        if component_label and "xconf_group" in data.columns:
            data.loc[:, "_component_label"] = component_label

        return data

    def _coerce_date(self, value: Optional[Any]) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, str) and value:
            return datetime.strptime(value.split("T")[0], "%Y-%m-%d")
        return None

    def _get_time_windows(self, release_type: str) -> Dict[str, int]:
        decision_modes = self.pipeline_config.get("decision_modes", {})
        mode_config = decision_modes.get(release_type, decision_modes.get("post", {}))
        return {
            "affected": int(mode_config.get("affected_device_count_window", 1)),
            "statistical": int(mode_config.get("statistical_analysis_window", 15)),
        }

    def _load_pipeline_config(self) -> Dict[str, Any]:
        import json
        import os

        config_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            "configuration",
            "pipelines",
            "performance_metrics.json",
        )
        try:
            with open(config_path, "r", encoding="utf-8") as config_file:
                return json.load(config_file)
        except FileNotFoundError:
            self.logger.warning(
                "Performance metrics pipeline config missing at %s; using defaults",
                config_path,
            )
        except Exception as exc:  # pragma: no cover - config read errors
            self.logger.error(
                "Failed to load performance metrics pipeline config: %s",
                exc,
            )
        return {
            "decision_modes": {
                "post": {"affected_device_count_window": 1, "statistical_analysis_window": 15},
                "pre": {"affected_device_count_window": 60, "statistical_analysis_window": 15},
            }
        }
