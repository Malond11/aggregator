import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.orchestration.penetration_orchestrator import (  # noqa: E402
    PenetrationContext,
    PenetrationOrchestrator,
)


class _SilentLogger:
    def debug(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


def test_prepare_penetration_context_populates_pipeline_filters():
    orchestrator = PenetrationOrchestrator(logger=_SilentLogger())
    vtc_entry = {
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "sub_type_name": "pod",
    }

    context: PenetrationContext = orchestrator.prepare_penetration_context(vtc_entry)

    assert context.sub_type_name == "POD"
    assert context.base_filters == ["general_population_POD"]
    assert context.compare_filters == ["general_population_POD"]
    assert context.pipeline_parameters["base"] == ["general_population_POD"]
    assert vtc_entry["_resolved_base_penetrations"] == ["general_population_POD"]


def test_iterate_penetration_components_invokes_callback_with_suffix():
    orchestrator = PenetrationOrchestrator(logger=_SilentLogger())
    received = []

    def _callback(filters, label):
        received.append((filters, label))
        return pd.DataFrame({"label": [label]})

    results = orchestrator.iterate_penetration_components(
        components=["general_population"],
        sub_type="POD",
        fetch_callback=_callback,
        run_id="run-123",
        vtc_id="vtc-456",
        context="base",
    )

    assert len(received) == 1
    filters, label = received[0]
    assert filters == ["general_population_POD"]
    assert label == "general_population_POD"
    assert not results[0].empty


def test_prepare_penetration_context_with_tag_suffix():
    orchestrator = PenetrationOrchestrator(logger=_SilentLogger())
    vtc_entry = {
        "base_penetration": "general_population",
        "current_penetration": "general_population",
        "tag_name": "gpon",
    }

    context = orchestrator.prepare_penetration_context(vtc_entry)

    assert context.tag_name == "GPON"
    assert context.tag_active is True
    assert context.base_filters == ["general_population_GPON"]
    assert context.compare_filters == ["general_population_GPON"]
    assert context.pipeline_parameters["penetration_tag_type"] == "GPON"
    assert context.pipeline_parameters["penetration_tag_active"] is True


def test_iterate_penetration_components_applies_tag_suffix():
    orchestrator = PenetrationOrchestrator(logger=_SilentLogger())
    received = []

    def _callback(filters, label):
        received.append((filters, label))
        return pd.DataFrame({"label": [label]})

    orchestrator.iterate_penetration_components(
        components=["general_population"],
        sub_type=None,
        fetch_callback=_callback,
        run_id="run-456",
        vtc_id="vtc-789",
        context="base",
        tag_type="GPON",
    )

    assert len(received) == 1
    filters, label = received[0]
    assert filters == ["general_population_GPON"]
    assert label == "general_population_GPON"


def test_prepare_context_tracks_combined_components():
    orchestrator = PenetrationOrchestrator(logger=_SilentLogger())
    vtc_entry = {
        "base_penetration": "I1_I2",
        "current_penetration": "PP1",
    }

    context = orchestrator.prepare_penetration_context(vtc_entry)

    assert context.is_base_combined is True
    assert context.base_components == ["I1", "I2"]
    assert context.is_compare_combined is False
    assert context.compare_components == []


def test_prepare_context_handles_pre_suffixed_combined_penetration():
    orchestrator = PenetrationOrchestrator(logger=_SilentLogger())
    vtc_entry = {
        "base_penetration": "I1_POD_I2_POD",
        "current_penetration": "I1_POD_I2_POD",
        "sub_type_name": "POD",
    }

    context = orchestrator.prepare_penetration_context(vtc_entry)

    assert context.is_base_combined is True
    assert context.is_compare_combined is True
    assert context.base_components == ["I1", "I2"]
    assert context.compare_components == ["I1", "I2"]
    assert context.base_filters == ["I1_POD", "I2_POD"]
    assert context.compare_filters == ["I1_POD", "I2_POD"]
