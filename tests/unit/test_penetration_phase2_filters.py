import sys
from pathlib import Path

import pandas as pd
from datetime import datetime
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.business_logic.performance_metrics.metrics_calculator import (  # noqa: E402
    PerformanceMetricsCalculator,
)
from shared.ATA.business_logic.cpu_info_video.metrics_calculator import (  # noqa: E402
    CpuInfoVideoMetricsCalculator,
)
from shared.ATA.business_logic.cir.metrics_calculator import (  # noqa: E402
    CirMetricsCalculator,
)
from shared.ATA.business_logic.web_config.metrics_calculator import (  # noqa: E402
    WebConfigMetricsCalculator,
)
from shared.ATA.business_logic.pod_offline.metrics_calculator import (  # noqa: E402
    PodOfflineMetricsCalculator,
)
from shared.ATA.business_logic.aamp_error.metrics_calculator import (  # noqa: E402
    AAMPErrorMetricsCalculator,
)
from shared.ATA.orchestration.coordinators.crashes_workflow_coordinator import (  # noqa: E402
    CrashesWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.app_errors_workflow_coordinator import (  # noqa: E402
    AppErrorsWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.subprocess_workflow_coordinator import (  # noqa: E402
    SubprocessWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.unscheduled_reboots_workflow_coordinator import (  # noqa: E402
    UnscheduledRebootsWorkflowCoordinator,
)
from shared.ATA.data_layer.data_fetcher import DataFetcher  # noqa: E402
from shared.ATA.orchestration.coordinators.tune_metrics_success_rate_workflow_coordinator import (  # noqa: E402
    TuneMetricsSuccessRateWorkflowCoordinator,
)
from shared.ATA.business_logic.tune_metrics_success_rate.metrics_calculator import (  # noqa: E402
    TuneMetricsSuccessRateMetricsCalculator,
)
from shared.ATA.orchestration.coordinators.post_tune_success_rate_workflow_coordinator import (  # noqa: E402
    PostTuneSuccessRateWorkflowCoordinator,
)
from shared.ATA.business_logic.post_tune_success_rate.metrics_calculator import (  # noqa: E402
    PostTuneSuccessRateMetricsCalculator,
)
from shared.ATA.orchestration.coordinators.xfinitywifi_tonnage_workflow_coordinator import (  # noqa: E402
    XfinityWifiTonnageWorkflowCoordinator,
)
from shared.ATA.business_logic.XfinityWifi_Tonnage.metrics_calculator import (  # noqa: E402
    XfinityWifiTonnageMetricsCalculator,
)
from shared.ATA.orchestration.coordinators.speed_test_workflow_coordinator import (  # noqa: E402
    SpeedTestWorkflowCoordinator,
)
from shared.ATA.business_logic.speed_test.metrics_calculator import (  # noqa: E402
    SpeedTestMetricsCalculator,
)
from shared.ATA.orchestration.coordinators.storm_ready_workflow_coordinator import (  # noqa: E402
    StormReadyWorkflowCoordinator,
)
from shared.ATA.business_logic.storm_ready.metrics_calculator import (  # noqa: E402
    StormReadyMetricsCalculator,
)
from shared.ATA.orchestration.coordinators.reflex_workflow_coordinator import (  # noqa: E402
    ReflexWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.pod_offline_workflow_coordinator import (  # noqa: E402
    PodOfflineWorkflowCoordinator,
)
from shared.ATA.orchestration.coordinators.aamp_error_workflow_coordinator import (  # noqa: E402
    AAMPErrorWorkflowCoordinator,
)
from shared.ATA.business_logic.reflex.metrics_calculator import (  # noqa: E402
    ReflexMetricsCalculator,
)


class _SilentLogger:
    def info(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


def test_performance_metrics_filters_using_normalized_column():
    calculator = PerformanceMetricsCalculator(logger=_SilentLogger())
    df = pd.DataFrame(
        [
            {
                "all_fields": "v1",
                "code": "ERR",
                "count": 10,
                "metrics_date": pd.Timestamp("2025-10-21"),
                "xconf_group_normalized": "general_population_pod",
            },
            {
                "all_fields": "v1",
                "code": "ERR",
                "count": 75,
                "metrics_date": pd.Timestamp("2025-10-21"),
                "xconf_group_normalized": "general_population",
            },
        ]
    )

    result = calculator._calculate_affected_counts(
        df,
        version="v1",
        penetration=["general_population_POD"],
    )

    assert result == {"ERR": {"count": 10, "percentage": None}}


def test_cpu_info_video_filters_using_normalized_column():
    calculator = CpuInfoVideoMetricsCalculator(logger=_SilentLogger())
    df = pd.DataFrame(
        [
            {
                "all_fields": "v1",
                "code": "ERR",
                "count": 5,
                "metrics_date": pd.Timestamp("2025-10-21"),
                "xconf_group_normalized": "general_population_pod",
            },
            {
                "all_fields": "v1",
                "code": "ERR",
                "count": 50,
                "metrics_date": pd.Timestamp("2025-10-21"),
                "xconf_group_normalized": "general_population",
            },
        ]
    )

    result = calculator._calculate_affected_counts(
        df,
        version="v1",
        penetration=["general_population_POD"],
    )

    assert result == {"ERR": {"count": 5, "percentage": None}}


def test_crashes_bulk_filter_uses_normalized_penetrations():
    coordinator = object.__new__(CrashesWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    data = pd.DataFrame(
        [
            {
                "attributes.imageName": "v1",
                "attributes.partner": "comcast",
                "xconf_group_normalized": "general_population_pod",
            },
            {
                "attributes.imageName": "v1",
                "attributes.partner": "comcast",
                "xconf_group_normalized": "general_population",
            },
        ]
    )

    filtered = coordinator._filter_bulk_data_for_version(
        data,
        version="v1",
        partner="Comcast",
        penetration=["general_population_POD", "general_population_pod"],
    )

    assert len(filtered) == 1
    assert (
        filtered.iloc[0]["xconf_group_normalized"] == "general_population_pod"
    )


def test_app_errors_penetration_filter_records_use_normalized_value():
    coordinator = object.__new__(AppErrorsWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    records = [
        {"xconf_group": "general_population_POD"},
        {"xconf_group": "general_population"},
    ]

    filtered = coordinator._apply_penetration_filter_to_records(
        records,
        ["general_population_POD", "general_population_pod"],
        dataset_label="base",
    )

    assert len(filtered) == 1
    assert filtered[0]["xconf_group_normalized"] == "general_population_pod"


def test_subprocess_bulk_filter_respects_normalized_groups():
    coordinator = object.__new__(SubprocessWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    flattened = pd.DataFrame(
        [
            {
                "version": "base_v",
                "partner": "comcast",
                "xconf_group": "general_population",
            },
            {
                "version": "compare_v",
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
            },
        ]
    )

    filtered = coordinator._filter_bulk_data_for_vtc(
        flattened,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="general_population_pod",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "general_population_pod",
            "comparison_type": "Date Wise Comparison",
        },
    )

    assert len(filtered) == 2
    assert set(filtered["version"].unique()) == {"base_v", "compare_v"}
    base_row = filtered[filtered["version"] == "base_v"].iloc[0]
    compare_row = filtered[filtered["version"] == "compare_v"].iloc[0]
    assert base_row["xconf_group_normalized"] == "general_population"
    assert compare_row["xconf_group_normalized"] == "general_population_pod"

    # Nested attributes scenario
    nested = pd.DataFrame(
        [
            {
                "attributes": {
                    "imageName": "base_v",
                    "partner": "comcast",
                },
                "xconf_group": "general_population",
            },
            {
                "attributes": {
                    "imageName": "compare_v",
                    "partner": "comcast",
                },
                "xconf_group": "PP1",
            },
        ]
    )

    nested_base = coordinator._filter_bulk_data_for_vtc(
        nested,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="general_population",
    )

    nested_compare = coordinator._filter_bulk_data_for_vtc(
        nested,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="PP1",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "PP1",
            "comparison_type": "Date Wise Comparison",
        },
    )

    assert nested_base.shape[0] == 1
    assert nested_compare.shape[0] == 2


def test_subprocess_bulk_combined_penetration_aggregates_components():
    coordinator = object.__new__(SubprocessWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    frame = pd.DataFrame(
        [
            {
                "version": "base_v",
                "partner": "comcast",
                "xconf_group": "general_population",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 25,
            },
            {
                "version": "compare_v",
                "partner": "comcast",
                "xconf_group": "i1",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 8,
            },
            {
                "version": "compare_v",
                "partner": "comcast",
                "xconf_group": "i2",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 12,
            },
        ]
    )

    filtered = coordinator._filter_bulk_data_for_vtc(
        frame,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="I1_I2",
        vtc_entry={
            "base_total_device_count": 100,
            "compare_total_device_count": 120,
            "base_penetration": "LKG",
            "comparison_type": "Date Wise Comparison",
            "current_penetration": "I1_I2",
        },
    )

    assert isinstance(filtered, pd.DataFrame)
    assert not filtered.empty
    assert set(filtered["version"].unique()) == {"base_v", "compare_v"}
    base_rows = filtered[filtered["version"] == "base_v"]
    compare_rows = filtered[filtered["version"] == "compare_v"]

    assert len(base_rows) == 1
    assert base_rows.iloc[0]["xconf_group_normalized"] == "general_population"
    base_flag = base_rows["_is_aggregated"].iloc[0]
    assert pd.isna(base_flag) or base_flag is False

    assert len(compare_rows) == 1
    compare_row = compare_rows.iloc[0]
    assert compare_row["_is_aggregated"] is True
    assert compare_row["xconf_group"] == "i1_i2"
    assert compare_row["device_reported"] == 20
    assert sorted(compare_row["_component_groups"]) == ["i1", "i2"]


def test_subprocess_bulk_combined_penetration_handles_normalized_only_column():
    coordinator = object.__new__(SubprocessWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    frame = pd.DataFrame(
        [
            {
                "version": "base_v",
                "partner": "comcast",
                "xconf_group_normalized": "general_population",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 5,
            },
            {
                "version": "compare_v",
                "partner": "comcast",
                "xconf_group_normalized": "i2",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 7,
            },
        ]
    )

    result = coordinator._filter_bulk_data_for_vtc(
        frame,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="I1_I2",
        vtc_entry={
            "base_total_device_count": 50,
            "compare_total_device_count": 70,
            "base_penetration": "LKG",
            "comparison_type": "Date Wise Comparison",
            "current_penetration": "I1_I2",
        },
    )

    assert isinstance(result, pd.DataFrame)
    assert not result.empty
    base_rows = result[result["version"] == "base_v"]
    compare_rows = result[result["version"] == "compare_v"]

    assert base_rows.iloc[0]["xconf_group"] == "general_population"
    assert compare_rows.iloc[0]["xconf_group"] == "i1_i2"


def test_subprocess_list_filter_preserves_base_penetration_components():
    coordinator = object.__new__(SubprocessWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    documents = [
        {
            "version": "base_v",
            "attributes": {"imageName": "base_v", "partner": "comcast"},
            "xconf_group": "general_population",
        },
        {
            "version": "compare_v",
            "attributes": {"imageName": "compare_v", "partner": "comcast"},
            "xconf_group": "i1",
        },
        {
            "version": "compare_v",
            "attributes": {"imageName": "compare_v", "partner": "comcast"},
            "xconf_group": "i2",
        },
    ]

    filtered = coordinator._filter_bulk_data_for_vtc(
        documents,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="I1_I2",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "I1_I2",
            "comparison_type": "Date Wise Comparison",
        },
    )

    assert len(filtered) == 3
    base_docs = [doc for doc in filtered if doc.get("version") == "base_v"]
    assert len(base_docs) == 1
    assert base_docs[0].get("xconf_group") == "general_population"


def test_subprocess_bulk_combined_penetration_ignores_penetration_filters_kwarg():
    coordinator = object.__new__(SubprocessWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    frame = pd.DataFrame(
        [
            {
                "version": "base_v",
                "partner": "comcast",
                "xconf_group": "i1",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 9,
            },
            {
                "version": "compare_v",
                "partner": "comcast",
                "xconf_group": "i2",
                "metric_path": "marker/one",
                "metrics_date": pd.Timestamp("2025-01-01"),
                "device_reported": 4,
            },
        ]
    )

    result = coordinator._filter_bulk_data_for_vtc(
        frame,
        base_version="base_v",
        compare_version="compare_v",
        partner="Comcast",
        penetration="I1_I2",
        vtc_entry={
            "base_total_device_count": 50,
            "compare_total_device_count": 70,
        },
        penetration_filters={"base": ["i1"], "compare": ["i2"]},
        as_dict=False,
    )

    assert isinstance(result, pd.DataFrame)
    assert not result.empty
    assert result["device_reported"].sum() == 13


class _FetcherStub:
    def __init__(self, frame: pd.DataFrame):
        self.frame = frame
        self.last_kwargs = {}

    def fetch_daily_metrics_bulk_enhanced(
        self,
        *,
        versions,
        start_date,
        end_date,
        feature,
        partner,
        platform,
        penetration,
        group=None,
        run_id=None,
    ):
        self.last_kwargs = {
            "versions": versions,
            "penetration": penetration,
            "feature": feature,
            "partner": partner,
            "platform": platform,
            "start_date": start_date,
            "end_date": end_date,
        }
        return self.frame.copy()


class _WorkflowStub:
    def __init__(self):
        self.last_parameters = None
        self.last_vtc_entry = None

    def _process_single_vtc_entry(self, vtc_entry: Dict[str, Any], parameters: Dict[str, Any]):
        self.last_vtc_entry = vtc_entry
        self.last_parameters = parameters
        return {"status": "success", "parameters": {}}


class _ConditionalFetcherStub:
    def __init__(self, primary_frame: pd.DataFrame, fallback_frame: pd.DataFrame):
        self.primary_frame = primary_frame
        self.fallback_frame = fallback_frame
        self.calls: List[Dict[str, Any]] = []

    def fetch_daily_metrics_bulk_enhanced(self, **kwargs):
        self.calls.append(kwargs)
        frame = (
            self.fallback_frame
            if kwargs.get("penetration") is None
            else self.primary_frame
        )
        return frame.copy()


class _FakeCursor:
    def __init__(self, documents: List[Dict[str, Any]]):
        self._documents = documents

    def __iter__(self):
        return iter(self._documents)

    def close(self) -> None:
        pass


class _FakeCollection:
    def __init__(self, documents: List[Dict[str, Any]]):
        self._documents = documents
        self.last_query: Dict[str, Any] | None = None
        self.database = type("_FakeDatabase", (), {"name": "test_db"})()
        self.name = "daily_metrics"

    def find(self, query: Dict[str, Any]) -> _FakeCursor:
        self.last_query = query

        def _matches(doc: Dict[str, Any]) -> bool:
            version_filters = query.get("attributes.imageName", {}).get("$in", [])
            if doc.get("attributes", {}).get("imageName") not in version_filters:
                return False

            partner_filter = query.get("attributes.partner")
            if partner_filter and doc.get("attributes", {}).get("partner") != partner_filter:
                return False

            metrics_filter = query.get("metrics_date") or {}
            allowed_dates = metrics_filter.get("$in", [])
            if doc.get("metrics_date") not in allowed_dates:
                return False

            return True

        matched = [doc for doc in self._documents if _matches(doc)]
        return _FakeCursor(matched)


class _FakeConnectionManager:
    def __init__(self, documents: List[Dict[str, Any]]):
        self.collection = _FakeCollection(documents)
        self.is_production = False

    def get_daily_metrics_collection(self) -> _FakeCollection:
        return self.collection


class _FailingFetcherStub:
    def __init__(self):
        self.called = False

    def fetch_daily_metrics_bulk_enhanced(self, **kwargs):  # pragma: no cover - should not be invoked
        self.called = True
        raise AssertionError("fetch_daily_metrics_bulk_enhanced was unexpectedly called")


def test_unscheduled_reboots_fetch_uses_normalized_columns():
    frame = pd.DataFrame(
        [
            {
                "xconf_group": "general_population_POD",
                "partner": "comcast",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "count": 5,
            }
        ]
    )

    coordinator = object.__new__(UnscheduledRebootsWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.data_fetcher = _FetcherStub(frame)
    coordinator.pipeline_config = {"parameters": {}}

    vtc_entry = {
        "base_version": "base_v",
        "compare_version": "compare_v",
        "base_total_device_count": 100,
    }

    result = coordinator._fetch_version_data(
        version="base_v",
        version_date="2025-10-21",
        partner="Comcast",
        platform="rdkb",
        window_days=1,
        is_base=True,
        vtc_entry=vtc_entry,
        penetration_filters=["GENERAL_POPULATION_POD"],
        component_sequence=[],
        penetration_context={},
    )

    assert len(result) == 1
    assert result.iloc[0]["_data_source"] == "base"
    assert result.iloc[0]["xconf_group_normalized"] == "general_population_pod"
    assert coordinator.data_fetcher.last_kwargs["penetration"] == [
        "GENERAL_POPULATION_POD"
    ]


def test_tune_metrics_fetch_base_normalizes_groups():
    frame = pd.DataFrame(
        [
            {
                "xconf_group": "GENERAL_POPULATION_POD",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "all_fields": "base_v",
            }
        ]
    )

    coordinator = object.__new__(TuneMetricsSuccessRateWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.data_fetcher = _FetcherStub(frame)

    vtc_entry = {
        "base_penetration": "LKG",
        "base_total_device_count": 100,
        "release_type": "post",
    }

    result = coordinator._fetch_base_data(
        base_version="base_v",
        resolved_dates={"base_version_date": "2025-10-21"},
        feature="tune_metrics_success_rate",
        platform="rdkv",
        partner="Comcast",
        pipeline_parameters={},
        vtc_entry=vtc_entry,
        penetration_filters=["general_population_pod"],
        bulk_data=None,
        penetration_context={"effective_base_penetration": "general_population_pod"},
        component_sequence=[],
    )

    assert len(result) == 1
    assert result.iloc[0]["_data_source"] == "base"
    assert result.iloc[0]["xconf_group_normalized"] == "general_population_pod"


def test_reflex_coordinator_propagates_penetration_filters():
    coordinator = object.__new__(ReflexWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator._workflow = _WorkflowStub()
    coordinator._service_registry = None
    coordinator._data_fetcher = _FetcherStub(
        pd.DataFrame(
            [
                {
                    "metrics_date": pd.Timestamp("2025-10-21"),
                    "all_fields": "base_v",
                    "xconf_group": "general_population_pod",
                    "count": 1,
                }
            ]
        )
    )

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "sub_type_name": "POD",
        "comparison_type": "Date Wise Comparison",
        "base_version": "base_v",
        "compare_version": "compare_v",
        "compare_date": "2025-10-21",
    }

    event = {
        "feature": "reflex",
        "platform": "rdkb",
        "partner": "Comcast",
        "compare_date": "2025-10-21",
    }

    coordinator.execute_workflow(event, vtc_entry, pipeline_params={})

    captured = coordinator._workflow.last_parameters
    assert captured is not None
    filters = captured.get("pipeline_parameters", {}).get("penetration_filters", {})
    assert filters
    assert "general_population_pod" in [value.lower() for value in filters.get("base", [])]
    assert "context" in filters
    context_data = filters["context"]
    assert context_data.get("effective_base_penetration") == "LKG"
    assert "general_population_pod" in [value.lower() for value in context_data.get("base_filters", [])]


def test_reflex_execute_workflow_fetches_bulk_data_when_missing():
    frame = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-10-20"),
                "all_fields": "CGM4331COM_8.1p8s2_PROD_sey",
                "xconf_group": "general_population_pod",
                "count": 5,
            }
        ]
    )

    fetcher = _FetcherStub(frame)
    coordinator = object.__new__(ReflexWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator._workflow = _WorkflowStub()
    coordinator._service_registry = None
    coordinator._data_fetcher = fetcher

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "sub_type_name": "POD",
        "comparison_type": "Date Wise Comparison",
        "base_version": "CGM4331COM_8.1p8s2_PROD_sey",
        "compare_version": "CGM4331COM_8.1p11s1_PROD_sey",
        "compare_date": "2025-10-21",
        "base_version_date": "2025-10-21",
        "compare_version_date": "2025-10-21",
        "release_type": "post",
    }

    event = {
        "feature": "reflex",
        "platform": "rdkb",
        "partner": "Comcast",
        "compare_date": "2025-10-21",
    }

    coordinator.execute_workflow(event, vtc_entry, pipeline_params={}, bulk_data=None)

    captured = coordinator._workflow.last_parameters
    assert captured is not None
    bulk_dataset = captured.get("bulk_daily_metrics")
    assert isinstance(bulk_dataset, pd.DataFrame)
    assert not bulk_dataset.empty
    assert set(fetcher.last_kwargs["versions"]) == {
        "CGM4331COM_8.1p8s2_PROD_sey",
        "CGM4331COM_8.1p11s1_PROD_sey",
    }
    assert fetcher.last_kwargs["feature"] == "reflex"


def test_reflex_execute_workflow_uses_supplied_bulk_data():
    frame = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-10-21"),
                "all_fields": "CGM4331COM_8.1p8s2_PROD_sey",
                "xconf_group": "general_population",
                "count": 1,
            }
        ]
    )

    failing_fetcher = _FailingFetcherStub()
    coordinator = object.__new__(ReflexWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator._workflow = _WorkflowStub()
    coordinator._service_registry = None
    coordinator._data_fetcher = failing_fetcher

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "base_version": "CGM4331COM_8.1p8s2_PROD_sey",
        "compare_version": "CGM4331COM_8.1p11s1_PROD_sey",
        "compare_date": "2025-10-21",
    }

    event = {
        "feature": "reflex",
        "platform": "rdkb",
        "partner": "Comcast",
        "compare_date": "2025-10-21",
        "bulk_daily_metrics": frame,
    }

    coordinator.execute_workflow(event, vtc_entry, pipeline_params={}, bulk_data=frame)

    assert not failing_fetcher.called
    captured = coordinator._workflow.last_parameters
    assert captured.get("bulk_daily_metrics") is frame


def test_reflex_execute_workflow_retries_without_penetration():
    empty_primary = pd.DataFrame(
        columns=["metrics_date", "all_fields", "xconf_group", "count"]
    )
    fallback_frame = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2025-10-20"),
                "all_fields": "CGM4331COM_8.1p11s1_PROD_sey",
                "xconf_group": "general_population",
                "count": 2,
            }
        ]
    )

    fetcher = _ConditionalFetcherStub(empty_primary, fallback_frame)
    coordinator = object.__new__(ReflexWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator._workflow = _WorkflowStub()
    coordinator._service_registry = None
    coordinator._data_fetcher = fetcher

    vtc_entry = {
        "base_penetration": "PI30",
        "current_penetration": "PI30",
        "base_version": "CGM4331COM_8.1p8s2_PROD_sey",
        "compare_version": "CGM4331COM_8.1p11s1_PROD_sey",
        "compare_date": "2025-10-21",
    }

    event = {
        "feature": "reflex",
        "platform": "rdkb",
        "partner": "Comcast",
        "compare_date": "2025-10-21",
    }

    coordinator.execute_workflow(event, vtc_entry, pipeline_params={}, bulk_data=None)

    assert len(fetcher.calls) == 2
    assert fetcher.calls[0]["penetration"] is not None
    assert fetcher.calls[1]["penetration"] is None
    assert coordinator._workflow.last_parameters["bulk_daily_metrics"].equals(
        fallback_frame
    )


def test_reflex_execute_workflow_returns_none_when_no_data_available():
    empty_frame = pd.DataFrame(
        columns=["metrics_date", "all_fields", "xconf_group", "count"]
    )

    fetcher = _ConditionalFetcherStub(empty_frame, empty_frame)
    coordinator = object.__new__(ReflexWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator._workflow = _WorkflowStub()
    coordinator._service_registry = None
    coordinator._data_fetcher = fetcher

    vtc_entry = {
        "base_penetration": "PI30",
        "current_penetration": "PI30",
        "base_version": "CGM4331COM_8.1p8s2_PROD_sey",
        "compare_version": "CGM4331COM_8.1p11s1_PROD_sey",
        "compare_date": "2025-10-21",
    }

    event = {
        "feature": "reflex",
        "platform": "rdkb",
        "partner": "Comcast",
        "compare_date": "2025-10-21",
    }

    result = coordinator.execute_workflow(event, vtc_entry, pipeline_params={}, bulk_data=None)

    assert result is None
    assert coordinator._workflow.last_parameters is None


def test_tune_metrics_resolve_filters_use_match_values():
    calculator = TuneMetricsSuccessRateMetricsCalculator(logger=_SilentLogger())

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "comparison_type": "Date Wise Comparison",
        "_resolved_base_penetrations": ["general_population_pod"],
        "_resolved_compare_penetrations": ["GENERAL_POPULATION_POD"],
        "sub_type_name": "POD",
    }

    context = calculator._resolve_penetration_filters(vtc_entry, {})

    assert "general_population_pod" in [value.lower() for value in context["base_filters"]]
    assert "general_population_pod" in [value.lower() for value in context["compare_filters"]]


def test_pod_offline_resolve_filters_use_match_values():
    coordinator = object.__new__(PodOfflineWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.pipeline_config = {"decision_modes": {}, "decision_mode_field": "release_type"}

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "comparison_type": "Date Wise Comparison",
        "_resolved_base_penetrations": ["general_population_pod"],
        "_resolved_compare_penetrations": ["GENERAL_POPULATION_POD"],
        "sub_type_name": "POD",
    }

    context = coordinator._resolve_penetration_filters(vtc_entry, {})

    assert "general_population_pod" in [value.lower() for value in context["base"]]
    assert "general_population_pod" in [value.lower() for value in context["compare"]]
    assert context["context"].get("effective_base_penetration") == "LKG"


def test_fetcher_matches_string_metrics_dates():
    sample_doc = {
        "attributes": {
            "imageName": "SCHC2_6.9p2s1_PRODsd",
            "partner": "comcast",
        },
        "metrics_date": "2025-10-15T00:00:00",
        "feature": "reflex",
    }

    connection_manager = _FakeConnectionManager([sample_doc])
    fetcher = DataFetcher(connection_manager)

    documents = fetcher.fetch_daily_metrics_bulk_raw(
        versions=["SCHC2_6.9p2s1_PRODsd"],
        start_date=datetime(2025, 10, 15),
        end_date=datetime(2025, 10, 15),
        feature="reflex",
        partner="Comcast",
        platform="rdkc",
        penetration=["general_population"],
    )

    assert documents == [sample_doc]
    metrics_filter = (
        connection_manager.collection.last_query.get("metrics_date", {})
    )
    assert "2025-10-15T00:00:00" in metrics_filter.get("$in", [])


def test_pod_offline_metrics_emits_slice_diagnostics():
    calculator = PodOfflineMetricsCalculator(logger=_SilentLogger())

    df = pd.DataFrame(
        [
            {
                "all_fields": "base_v",
                "metrics_date": pd.Timestamp("2025-10-20"),
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
                "code": "ERR",
                "total_devices": 100,
                "count": 5,
            },
            {
                "all_fields": "compare_v",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
                "code": "ERR",
                "total_devices": 120,
                "count": 10,
            },
        ]
    )

    pipeline_parameters = {
        "penetration_filters": {
            "base": ["general_population_pod"],
            "compare": ["general_population_pod"],
        },
        "comparison_type": "Date Wise Comparison",
        "affected_device_count_window": 1,
        "statistical_analysis_window": 15,
    }

    result = calculator.calculate_metrics(
        raw_data=df,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2025-10-20"),
        compare_version_date=pd.Timestamp("2025-10-21"),
        compare_date=pd.Timestamp("2025-10-21"),
        partner="Comcast",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "LKG",
            "release_type": "post",
            "sub_type_name": "POD",
        },
        pipeline_parameters=pipeline_parameters,
    )

    metadata = result.get("metadata", {})
    diagnostics = metadata.get("slice_diagnostics", [])

    assert diagnostics, "Expected slice diagnostics to be captured"
    assert any(item["dataset"] == "base_day" for item in diagnostics)
    assert metadata.get("slice_context", {}).get("base_rows") == 1


def test_aamp_error_resolve_filters_use_match_values():
    coordinator = object.__new__(AAMPErrorWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    vtc_entry = {
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "comparison_type": "Gate Wise Comparison",
        "_resolved_base_penetrations": ["general_population_pod"],
        "_resolved_compare_penetrations": ["general_population_pod"],
        "sub_type_name": "POD",
    }

    context = coordinator._resolve_penetration_filters(vtc_entry)

    assert "general_population_pod" in [value.lower() for value in context["base"]]
    assert context["context"].get("effective_base_penetration") == "LKG"


def test_aamp_error_metrics_filters_with_pipeline_filters():
    calculator = AAMPErrorMetricsCalculator(logger=_SilentLogger())

    raw = pd.DataFrame(
        [
            {
                "_data_source": "base",
                "metrics_date": pd.Timestamp("2025-10-20"),
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
                "metrics_average": 0.12,
                "marker": "ERR_A",
                "all_fields": "base_v",
            },
            {
                "_data_source": "base",
                "metrics_date": pd.Timestamp("2025-10-19"),
                "partner": "comcast",
                "xconf_group": "general_population",
                "metrics_average": 0.45,
                "marker": "ERR_A",
                "all_fields": "base_v",
            },
            {
                "_data_source": "compare",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
                "metrics_average": 0.2,
                "marker": "ERR_A",
                "all_fields": "compare_v",
            },
            {
                "_data_source": "compare",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "general_population",
                "metrics_average": 0.05,
                "marker": "ERR_A",
                "all_fields": "compare_v",
            },
        ]
    )

    pipeline_parameters = {
        "penetration_filters": {
            "base": ["general_population_pod"],
            "compare": ["general_population_pod"],
        },
        "affected_device_count_window": 1,
        "statistical_analysis_window": 15,
        "comparison_type": "Gate Wise Comparison",
    }

    result = calculator.calculate_metrics(
        raw_data=raw,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2025-10-20"),
        compare_version_date=pd.Timestamp("2025-10-21"),
        compare_date=pd.Timestamp("2025-10-21"),
        partner="Comcast",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "LKG",
            "release_type": "post",
            "sub_type_name": "POD",
        },
        pipeline_parameters=pipeline_parameters,
    )

    metadata = result.get("metadata", {})
    diagnostics = metadata.get("slice_diagnostics", [])

    assert diagnostics, "Expected slice diagnostics from aamp_error metrics"
    assert all(entry["output_rows"] >= 0 for entry in diagnostics)
    assert metadata.get("penetration_filters", {}).get("base") == ["general_population_pod"]


def test_reflex_metrics_apply_penetration_filters_from_pipeline():
    calculator = ReflexMetricsCalculator(logger=_SilentLogger())

    raw_data = pd.DataFrame(
        [
            {
                "all_fields": "compare_v",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
                "marker": "ERR_CODE",
                "code": "ERR_CODE",
                "count": 12,
            },
            {
                "all_fields": "compare_v",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "general_population",
                "marker": "ERR_CODE",
                "code": "ERR_CODE",
                "count": 50,
            },
            {
                "all_fields": "base_v",
                "metrics_date": pd.Timestamp("2025-10-20"),
                "partner": "comcast",
                "xconf_group": "general_population_pod",
                "marker": "ERR_CODE",
                "code": "ERR_CODE",
                "count": 8,
            },
            {
                "all_fields": "base_v",
                "metrics_date": pd.Timestamp("2025-10-20"),
                "partner": "comcast",
                "xconf_group": "general_population",
                "marker": "ERR_CODE",
                "code": "ERR_CODE",
                "count": 30,
            },
        ]
    )

    vtc_entry = {
        "base_version": "base_v",
        "compare_version": "compare_v",
        "base_version_date": pd.Timestamp("2025-10-20"),
        "compare_version_date": pd.Timestamp("2025-10-21"),
        "base_total_device_count": 100,
        "compare_total_device_count": 120,
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "sub_type_name": "POD",
    }

    pipeline_parameters = {
        "penetration_filters": {
            "base": ["general_population_pod"],
            "compare": ["GENERAL_POPULATION_POD"],
        }
    }

    result = calculator.calculate_metrics(
        raw_data=raw_data,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2025-10-20"),
        compare_version_date=pd.Timestamp("2025-10-21"),
        compare_date=pd.Timestamp("2025-10-21"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
    )

    assert result.get("status") == "success"
    filters_metadata = result.get("metadata", {}).get("penetration_filters", {})
    assert "general_population_pod" in [value.lower() for value in filters_metadata.get("base", [])]
    assert all(
        detail.get("compare_total_devices") == result.get("compare_total_device_count")
        for detail in result.get("raw_details", [])
    )
    assert all(
        detail.get("base_total_device_count") == result.get("base_total_device_count")
        for detail in result.get("raw_details", [])
    )


def test_cir_metrics_apply_penetration_filters_from_pipeline():
    calculator = CirMetricsCalculator(logger=_SilentLogger())

    base_df = pd.DataFrame(
        [
            {
                "all_fields": "base_v",
                "metrics_date": pd.Timestamp("2025-10-20"),
                "partner": "comcast",
                "xconf_group": "general_population_pod",
                "code": "CIR_CODE",
                "count": 5,
                "total_device_count": 100,
            },
            {
                "all_fields": "base_v",
                "metrics_date": pd.Timestamp("2025-10-20"),
                "partner": "comcast",
                "xconf_group": "general_population",
                "code": "CIR_CODE",
                "count": 25,
                "total_device_count": 100,
            },
        ]
    )

    compare_df = pd.DataFrame(
        [
            {
                "all_fields": "compare_v",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
                "code": "CIR_CODE",
                "count": 8,
                "total_device_count": 120,
            },
            {
                "all_fields": "compare_v",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
                "xconf_group": "general_population",
                "code": "CIR_CODE",
                "count": 40,
                "total_device_count": 120,
            },
        ]
    )

    stat_df = pd.DataFrame(
        [
            {
                "all_fields": "base_v",
                "metrics_date": pd.Timestamp("2025-10-15"),
                "partner": "comcast",
                "xconf_group": "general_population_pod",
                "code": "CIR_CODE",
                "count": 6,
                "total_device_count": 100,
            }
        ]
    )

    vtc_entry = {
        "base_version": "base_v",
        "compare_version": "compare_v",
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "base_total_device_count": 100,
        "compare_total_device_count": 120,
        "comparison_type": "Date Wise Comparison",
        "sub_type_name": "POD",
    }

    pipeline_parameters = {
        "release_type": "post",
        "comparison_type": "Date Wise Comparison",
        "penetration_filters": {
            "base": ["general_population_pod"],
            "compare": ["general_population_pod"],
        },
    }

    result = calculator.calculate_metrics_separated(
        base_raw_data=base_df,
        compare_raw_data=compare_df,
        base_statistical_data=stat_df,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2025-10-20"),
        compare_version_date=pd.Timestamp("2025-10-21"),
        compare_date=pd.Timestamp("2025-10-21"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
        affected_window_days=1,
        statistical_window_days=15,
    )

    assert result.get("status") == "success"
    filters_metadata = result.get("metadata", {}).get("penetration_filters", {})
    assert "general_population_pod" in [value.lower() for value in filters_metadata.get("base", [])]
    assert result.get("base_total_device_count") == 100
    assert result.get("compare_total_device_count") == 120


def test_web_config_metrics_apply_penetration_filters_from_pipeline():
    calculator = WebConfigMetricsCalculator(
        data_fetcher=None,
        connection_manager=None,
        logger=_SilentLogger(),
    )

    base_records = [
        {
            "feature": "web_config",
            "metrics_date": pd.Timestamp("2025-10-20"),
            "attributes": {"imageName": "base_v", "partner": "comcast"},
            "parameters": {
                "marker/path": {
                    "metrics": {
                        "device_reported": 5,
                        "total_reported": 100,
                    }
                }
            },
            "xconf_group": "general_population_pod",
        },
    ]

    compare_records = [
        {
            "feature": "web_config",
            "metrics_date": pd.Timestamp("2025-10-21"),
            "attributes": {"imageName": "compare_v", "partner": "comcast"},
            "parameters": {
                "marker/path": {
                    "metrics": {
                        "device_reported": 7,
                        "total_reported": 120,
                    }
                }
            },
            "xconf_group": "GENERAL_POPULATION_POD",
        },
    ]

    pipeline_parameters = {
        "penetration_filters": {
            "base": ["general_population_pod"],
            "compare": ["general_population_pod"],
        },
        "comparison_type": "Date Wise Comparison",
    }

    vtc_entry = {
        "base_version": "base_v",
        "compare_version": "compare_v",
        "base_penetration": "LKG",
        "current_penetration": "LKG",
        "release_type": "post",
    }

    result = calculator.calculate_metrics(
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2025-10-20"),
        compare_version_date=pd.Timestamp("2025-10-21"),
        compare_date=pd.Timestamp("2025-10-21"),
        partner="Comcast",
        vtc_entry=vtc_entry,
        pipeline_parameters=pipeline_parameters,
        base_raw_data=base_records,
        compare_raw_data=compare_records,
    )

    assert result.get("status") in {"success", "no_data"}
    metadata = result.get("metadata", {})
    filters = metadata.get("penetration_filters", {})
    assert "general_population_pod" in [value.lower() for value in filters.get("base", [])]
    diagnostics = metadata.get("slice_diagnostics", [])
    assert diagnostics, "Expected slice diagnostics to be populated"


def test_post_tune_fetch_base_normalizes_groups():
    frame = pd.DataFrame(
        [
            {
                "xconf_group": "GENERAL_POPULATION_POD",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "all_fields": "base_v",
            }
        ]
    )

    coordinator = object.__new__(PostTuneSuccessRateWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.data_fetcher = _FetcherStub(frame)

    vtc_entry = {
        "base_penetration": "LKG",
        "base_total_device_count": 100,
        "release_type": "post",
    }

    result = coordinator._fetch_base_data(
        base_version="base_v",
        resolved_dates={"base_version_date": "2025-10-21"},
        feature="post_tune_success_rate",
        platform="rdkb",
        partner="Comcast",
        pipeline_parameters={},
        vtc_entry=vtc_entry,
        penetration_filters=["general_population_pod"],
        bulk_data=None,
        penetration_context={"effective_base_penetration": "general_population_pod"},
        component_sequence=[],
    )

    assert len(result) == 1
    assert result.iloc[0]["_data_source"] == "base"
    assert result.iloc[0]["xconf_group_normalized"] == "general_population_pod"


def test_post_tune_metrics_apply_penetration_filters():
    calculator = PostTuneSuccessRateMetricsCalculator(logger=_SilentLogger())

    base_df = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2024-12-01"),
                "xconf_group": "GENERAL_POPULATION_POD",
                "all_fields": "base_v",
                "code": "marker",
                "count": 10,
                "total_count": 100,
            },
            {
                "metrics_date": pd.Timestamp("2024-12-01"),
                "xconf_group": "general_population",
                "all_fields": "base_v",
                "code": "marker",
                "count": 90,
                "total_count": 100,
            },
        ]
    )

    compare_df = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2024-12-01"),
                "xconf_group": "general_population_pod",
                "all_fields": "compare_v",
                "code": "marker",
                "count": 5,
                "total_count": 100,
            }
        ]
    )

    result = calculator.calculate_metrics_separated(
        base_data=base_df,
        compare_data=compare_df,
        base_version="base_v",
        compare_version="compare_v",
        compare_date=pd.Timestamp("2024-12-02"),
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "LKG",
            "release_type": "post",
            "_resolved_base_penetrations": ["general_population_pod"],
            "_resolved_compare_penetrations": ["general_population_pod"],
        },
        pipeline_parameters={
            "resolved_dates": {
                "base_version_date": pd.Timestamp("2024-12-01"),
                "compare_version_date": pd.Timestamp("2024-12-01"),
            },
            "penetration_filters": {
                "base": ["general_population_pod"],
                "compare": ["general_population_pod"],
            },
        },
        platform="rdkb",
        partner="Comcast",
    )

    assert result["status"] == "success"
    assert result["metadata"]["penetration_filters"]["base"]
    assert result["metadata"]["penetration_filters"]["compare"]


def test_xfinitywifi_fetch_version_data_normalizes_groups():
    frame = pd.DataFrame(
        [
            {
                "xconf_group": "GENERAL_POPULATION_POD",
                "metrics_date": pd.Timestamp("2024-12-01"),
                "all_fields": "base_v",
            }
        ]
    )

    coordinator = object.__new__(XfinityWifiTonnageWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.data_fetcher = _FetcherStub(frame)

    vtc_entry = {
        "base_total_device_count": 100,
        "compare_total_device_count": 80,
    }

    result = coordinator._fetch_version_data(
        version="base_v",
        version_date=pd.Timestamp("2024-12-01"),
        window_days=1,
        feature="XfinityWifi_Tonnage",
        partner="comcast",
        platform="rdkb",
        data_source="base",
        penetration_filters=["general_population_pod"],
        component_sequence=[],
        vtc_entry=vtc_entry,
    )

    assert isinstance(result, pd.DataFrame)
    assert not result.empty
    assert set(result["xconf_group_normalized"].unique()) == {"general_population_pod"}
    assert coordinator.data_fetcher.last_kwargs["penetration"] == [
        "general_population_pod"
    ]


def test_xfinitywifi_metrics_apply_penetration_filters():
    calculator = XfinityWifiTonnageMetricsCalculator(logger=_SilentLogger())

    base_df = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2024-12-01"),
                "xconf_group": "GENERAL_POPULATION_POD",
                "all_fields": "base_v",
                "code": "marker",
                "count": 10,
                "total_count": 100,
            },
            {
                "metrics_date": pd.Timestamp("2024-12-01"),
                "xconf_group": "general_population",
                "all_fields": "base_v",
                "code": "marker",
                "count": 90,
                "total_count": 100,
            },
        ]
    )

    compare_df = pd.DataFrame(
        [
            {
                "metrics_date": pd.Timestamp("2024-12-01"),
                "xconf_group": "general_population_pod",
                "all_fields": "compare_v",
                "code": "marker",
                "count": 5,
                "total_count": 100,
            }
        ]
    )

    result = calculator.calculate_metrics_separated(
        base_data=base_df,
        compare_data=compare_df,
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2024-12-01"),
        compare_version_date=pd.Timestamp("2024-12-01"),
        compare_date=pd.Timestamp("2024-12-02"),
        partner="Comcast",
        platform="rdkb",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "LKG",
            "release_type": "post",
            "_resolved_base_penetrations": ["general_population_pod"],
            "_resolved_compare_penetrations": ["general_population_pod"],
        },
        pipeline_parameters={
            "resolved_dates": {
                "base_version_date": pd.Timestamp("2024-12-01"),
                "compare_version_date": pd.Timestamp("2024-12-01"),
            },
            "penetration_filters": {
                "base": ["general_population_pod"],
                "compare": ["general_population_pod"],
            },
        },
    )

    assert result["status"] == "success"
    assert result["metadata"]["penetration_filters"]["base"]
    assert result["metadata"]["penetration_filters"]["compare"]


def test_speed_test_bulk_filter_normalizes_groups():
    df = pd.DataFrame(
        [
            {
                "attributes.imageName": "base_v",
                "attributes.partner": "comcast",
                "xconf_group": "GENERAL_POPULATION_POD",
            },
            {
                "attributes.imageName": "base_v",
                "attributes.partner": "comcast",
                "xconf_group": "general_population",
            },
        ]
    )

    coordinator = object.__new__(SpeedTestWorkflowCoordinator)
    coordinator.logger = _SilentLogger()

    filtered = coordinator._filter_bulk_data_for_version(
        df,
        version="base_v",
        partner="Comcast",
        penetration_filters=["general_population_pod"],
    )

    assert isinstance(filtered, pd.DataFrame)
    assert not filtered.empty
    assert set(filtered["xconf_group_normalized"].unique()) == {
        "general_population_pod"
    }


def test_speed_test_metrics_apply_penetration_filters():
    calculator = SpeedTestMetricsCalculator(
        data_fetcher=None,
        connection_manager=None,
        logger=_SilentLogger(),
    )

    base_raw = [
        {
            "parameter": "ipv4_download|E6K|<20",
            "metrics_date": pd.Timestamp("2024-12-01"),
            "xconf_group": "GENERAL_POPULATION_POD",
            "device_count": 10,
            "total_reported": 100,
            "metrics_average": 10,
        },
        {
            "parameter": "ipv4_download|E6K|<20",
            "metrics_date": pd.Timestamp("2024-12-01"),
            "xconf_group": "general_population",
            "device_count": 90,
            "total_reported": 100,
            "metrics_average": 90,
        },
    ]

    compare_raw = [
        {
            "parameter": "ipv4_download|E6K|<20",
            "metrics_date": pd.Timestamp("2024-12-01"),
            "xconf_group": "general_population_pod",
            "device_count": 5,
            "total_reported": 100,
            "metrics_average": 5,
        }
    ]

    result = calculator.calculate_metrics(
        base_version="base_v",
        compare_version="compare_v",
        base_version_date=pd.Timestamp("2024-12-01"),
        compare_version_date=pd.Timestamp("2024-12-01"),
        compare_date=pd.Timestamp("2024-12-02"),
        partner="Comcast",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "LKG",
            "release_type": "post",
            "base_total_device_count": 100,
            "compare_total_device_count": 80,
            "_resolved_base_penetrations": ["general_population_pod"],
            "_resolved_compare_penetrations": ["general_population_pod"],
        },
        pipeline_parameters={
            "affected_device_count_window": 1,
            "statistical_analysis_window": 15,
            "penetration_filters": {
                "base": ["general_population_pod"],
                "compare": ["general_population_pod"],
            },
        },
        base_raw_data=base_raw,
        compare_raw_data=compare_raw,
    )

    assert result["status"] == "success"
    assert result["data"]
    assert result["data"][0]["base_affected_count"] == 10


def test_storm_ready_fetch_version_data_normalizes_groups():
    frame = pd.DataFrame(
        [
            {
                "xconf_group": "GENERAL_POPULATION_POD",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
            },
            {
                "xconf_group": "general_population",
                "metrics_date": pd.Timestamp("2025-10-21"),
                "partner": "comcast",
            },
        ]
    )

    coordinator = object.__new__(StormReadyWorkflowCoordinator)
    coordinator.logger = _SilentLogger()
    coordinator.data_fetcher = _FetcherStub(frame)

    vtc_entry = {
        "base_version": "base_v",
        "compare_version": "compare_v",
        "base_total_device_count": 100,
        "compare_total_device_count": 80,
    }

    result = coordinator._fetch_version_data(
        version="base_v",
        feature="storm_ready",
        partner="Comcast",
        platform="rdkb",
        reference_date=pd.Timestamp("2025-10-21"),
        window_days=1,
        data_source="base",
        penetration="LKG",
        vtc_entry=vtc_entry,
        penetration_filters=["general_population_pod"],
        component_sequence=[],
    )

    assert not result.empty
    assert set(result["xconf_group_normalized"].unique()) == {"general_population_pod"}
    assert coordinator.data_fetcher.last_kwargs["penetration"] == [
        "general_population_pod"
    ]


def test_storm_ready_metrics_apply_penetration_filters():
    calculator = StormReadyMetricsCalculator(logger=_SilentLogger())

    def build_row(group: str, device: int, total: int, source: str) -> Dict[str, Any]:
        return {
            "metrics_date": pd.Timestamp("2025-10-21"),
            "partner": "comcast",
            "xconf_group": group,
            "_data_source": source,
            "_doc_id": f"{source}_{group}",
            "parameters": {
                "Gateway Failover": {
                    "metrics": {
                        "device_reported": device,
                        "total_reported": total,
                        "metrics_average": (device / total) * 100 if total else 0,
                    }
                }
            },
        }

    base_rows = [
        build_row("GENERAL_POPULATION_POD", 10, 100, "base"),
        build_row("general_population", 90, 100, "base"),
    ]
    compare_rows = [build_row("general_population_pod", 5, 100, "compare")]

    result = calculator.calculate_metrics_separated(
        base_data=pd.DataFrame(base_rows),
        compare_data=pd.DataFrame(compare_rows),
        base_total_device_count=100,
        compare_total_device_count=100,
        release_type="post",
        affected_window_days=1,
        statistical_window_days=15,
        compare_date=pd.Timestamp("2025-10-22"),
        base_version_date=pd.Timestamp("2025-10-21"),
        compare_version_date=pd.Timestamp("2025-10-21"),
        pipeline_parameters={
            "penetration_filters": {
                "base": ["general_population_pod"],
                "compare": ["general_population_pod"],
            }
        },
        partner="Comcast",
        vtc_entry={
            "base_penetration": "LKG",
            "current_penetration": "LKG",
        },
    )

    assert result
    assert calculator.get_latest_status() == "success"
    metrics_entry = result[0]
    assert metrics_entry["base_affected_count"] == 10
    assert metrics_entry["compare_affected_count"] == 5
    assert calculator.get_latest_metadata().get("penetration_filters", {}).get("base") == [
        "general_population_pod"
    ]
