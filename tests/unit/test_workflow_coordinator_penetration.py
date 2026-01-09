import os
import sys
from pathlib import Path
from typing import Any, Dict

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.orchestration.workflow_coordinator import WorkflowCoordinator
from shared.ATA.orchestration.penetration_orchestrator import PenetrationContext


class _StubConnectionManager:
    def get_collection(self, *args, **kwargs):  # pragma: no cover - not used in tests
        raise AssertionError("get_collection should not be invoked during this test")


class _StubFetcher:
    @staticmethod
    def _expand_penetration_query_values(penetrations):
        from shared.ATA.orchestration.penetration_utils import normalize_penetration_values

        return normalize_penetration_values(penetrations)


class _StubServiceRegistry:
    def __init__(self, services: Dict[str, Any]):
        self._services = dict(services)

    def has_service(self, name: str) -> bool:
        return name in self._services

    def register_service(self, name: str, service: Any) -> None:
        self._services[name] = service

    def get_service(self, name: str) -> Any:
        if name not in self._services:
            raise KeyError(name)
        return self._services[name]


def _build_coordinator():
    os.environ.setdefault('ATA_COLLECTION_NAME', 'ata_unit_test_collection')
    connection_manager = _StubConnectionManager()
    registry = _StubServiceRegistry(
        {
            'connection_manager': connection_manager,
            'data_fetcher': _StubFetcher(),
            'data_validator': object(),
        }
    )
    return WorkflowCoordinator(connection_manager=connection_manager, service_registry=registry)


def test_prepare_initial_context_injects_subtype_metadata():
    coordinator = _build_coordinator()

    vtc_entry = {
        '_id': 'vtc-1',
        'base_version': 'BASE_VER',
        'compare_version': 'CMP_VER',
        'base_version_date': '2025-10-23',
        'compare_version_date': '2025-10-24',
        'compare_date': '2025-10-24',
        'base_penetration': 'general_population',
        'current_penetration': 'general_population',
        'sub_type_name': 'POD',
        'partner': 'cox',
        'platform': 'rdk',
        'release_type': 'post',
        'base_total_device_count': 100,
        'compare_total_device_count': 90,
    }

    bulk_df = pd.DataFrame(
        [
            {
                'attributes': {'imageName': 'BASE_VER', 'partner': 'cox'},
                'metrics_date': pd.Timestamp('2025-10-24'),
                'feature': 'bootup_time',
                'xconf_group': 'general_population_POD',
                'all_fields': 'BASE_VER',
            },
            {
                'attributes': {'imageName': 'CMP_VER', 'partner': 'cox'},
                'metrics_date': pd.Timestamp('2025-10-24'),
                'feature': 'bootup_time',
                'xconf_group': 'general_population_POD',
                'all_fields': 'CMP_VER',
            },
        ]
    )

    parameters = {
        'feature': 'bootup_time',
        'platform': 'rdk',
        'partner': 'cox',
        'compare_date': '2025-10-24',
        'bulk_daily_metrics': bulk_df,
    }

    pipeline_config = {'time_window': 1, 'decision_modes': {'post': {'affected_device_count_window': 1, 'statistical_analysis_window': 1}}}

    context = coordinator._prepare_initial_context(dict(vtc_entry), parameters.copy(), pipeline_config)

    assert context['penetration_sub_type_active'] is True
    assert context['penetration_context']['sub_type_name'] == 'POD'

    base_filters = context['penetration_filters_payload']['base']
    assert any(token.lower() == 'general_population_pod' for token in base_filters)

    assert context['group'].lower() == 'general_population_pod'
    assert 'xconf_group_normalized' in context['raw_data'].columns


def test_combined_penetration_aggregation_uses_normalized_filters():
    coordinator = _build_coordinator()
    raw_df = pd.DataFrame(
        [
            {
                'metric_path': 'metric',
                'device_reported': 10,
                'metrics_average': 5.0,
                'all_fields': 'BASE_A',
                'xconf_group': 'I1_MAPT',
                'metrics_date': pd.Timestamp('2025-10-24'),
            },
            {
                'metric_path': 'metric',
                'device_reported': 12,
                'metrics_average': 7.0,
                'all_fields': 'BASE_A',
                'xconf_group': 'I2_MAPT',
                'metrics_date': pd.Timestamp('2025-10-24'),
            },
        ]
    )

    pen_context = PenetrationContext(
        base_filters=['I1_MAPT', 'I2_MAPT'],
        compare_filters=['I1_MAPT', 'I2_MAPT'],
        sub_type_name='MAPT',
        is_base_combined=True,
        is_compare_combined=True,
        base_components=['I1', 'I2'],
        compare_components=['I1', 'I2'],
        pipeline_parameters={'base': ['I1_MAPT', 'I2_MAPT'], 'compare': ['I1_MAPT', 'I2_MAPT'], 'context': {}},
        raw_context={'effective_base_penetration': 'I1_I2', 'effective_compare_penetration': 'I1_I2', 'sub_type_name': 'MAPT'},
        base_penetration='I1_I2',
        compare_penetration='I1_I2',
    )

    vtc_entry = {
        'base_version': 'BASE_A',
        'compare_version': 'CMP_B',
        'base_total_device_count': 100,
        'compare_total_device_count': 90,
    }

    aggregated = coordinator._apply_combined_penetration_aggregation(
        raw_data=raw_df,
        vtc_entry=vtc_entry,
        feature='bootup_time',
        pen_context=pen_context,
        role='base',
    )

    assert 'xconf_group_normalized' in aggregated.columns
    assert aggregated['all_fields'].unique().tolist() == ['BASE_A']
    assert aggregated['xconf_group_normalized'].unique().tolist() == ['i1_mapt']
    assert float(aggregated['device_reported'].iloc[0]) == 22.0
