import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from shared.ATA.business_logic.crashes.metrics_calculator import CrashesMetricsCalculator  # noqa: E402


class _SilentLogger:
    def debug(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


def _build_calculator() -> CrashesMetricsCalculator:
    return CrashesMetricsCalculator(data_fetcher=None, connection_manager=None, logger=_SilentLogger())


def test_calculate_direct_percentage_uses_device_totals():
    calculator = _build_calculator()

    result = calculator._calculate_direct_percentage(affected_count=180, total_devices=10_000)

    assert result == 1.8


def test_resolve_total_devices_prefers_vtc_total():
    calculator = _build_calculator()

    preferred = calculator._resolve_total_devices(row_total=4000, vtc_total=12_345)
    fallback = calculator._resolve_total_devices(row_total=4000, vtc_total=0)

    assert preferred == 12_345
    assert fallback == 4000


def test_vtc_total_device_extraction_handles_multiple_keys():
    calculator = _build_calculator()

    base_total = calculator._get_vtc_total_devices(
        {
            "base_total_count": 5000,
            "compare_total_device_count": 200,
        },
        side="base",
    )

    compare_total = calculator._get_vtc_total_devices(
        {
            "compare_total_count": 150,
            "compare_device_count": 99,
        },
        side="compare",
    )

    assert base_total == 5000
    assert compare_total == 150


def test_percentage_difference_handles_zero_base():
    calculator = _build_calculator()

    increase = calculator._calculate_percentage_difference(0.0, 2.5)
    no_change = calculator._calculate_percentage_difference(3.0, 3.0)

    assert increase == 100.0
    assert no_change == 0.0
