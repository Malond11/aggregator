import sys
from types import SimpleNamespace

import pytest

from shared.ATA.orchestration.storage_manager import StorageManager


@pytest.fixture(autouse=True)
def ata_collection_env(monkeypatch):
    monkeypatch.setenv("ATA_COLLECTION_NAME", "test_ata_collection")


@pytest.fixture(autouse=True)
def stub_boto3(monkeypatch):
    class _DummyS3Client:
        def put_object(self, *_, **__):
            raise RuntimeError("Unexpected boto3.put_object call in tests")

    class _DummyBoto3:
        def client(self, *_, **__):
            return _DummyS3Client()

    class _DummyClientError(Exception):
        def __init__(self, error_response=None, operation_name=None):
            self.response = error_response or {"Error": {"Code": "Test", "Message": "Test error"}}
            self.operation_name = operation_name or "test_operation"

    class _DummyNoCredentialsError(Exception):
        pass

    exceptions_module = SimpleNamespace(ClientError=_DummyClientError, NoCredentialsError=_DummyNoCredentialsError)
    botocore_module = SimpleNamespace(exceptions=exceptions_module)

    monkeypatch.setitem(sys.modules, "boto3", _DummyBoto3())
    monkeypatch.setitem(sys.modules, "botocore", botocore_module)
    monkeypatch.setitem(sys.modules, "botocore.exceptions", exceptions_module)


def _build_sample_result_with_parameters():
    return {
        "feature": "example_feature",
        "run_id": "run-123",
        "metrics_date": "2025-11-19",
        "xconf_group": "general_population",
        "attributes": {"base_total_count": 100, "compare_total_count": 80},
        "parameters": {
            "markerA": {
                "metrics": {
                    "base_device_count": 10,
                    "compare_device_count": 5,
                    "metrics_percentage": 12.5,
                    "decision": "Go",
                }
            }
        },
    }


def _build_sample_result_without_parameters():
    base = _build_sample_result_with_parameters()
    base["parameters"] = {}
    return base


def _create_storage_manager():
    # Connection manager is unused for export_to_s3 in these tests; provide stub.
    connection_manager = SimpleNamespace()
    return StorageManager(connection_manager=connection_manager)


def test_export_to_s3_uploads_csv_companion(monkeypatch):
    manager = _create_storage_manager()

    fake_json_response = {
        "status": "success",
        "s3_uri": "s3://bucket/example_feature/11-19-2025/results.json",
        "file_size": 1024,
        "key": "example_feature/11-19-2025/results.json",
        "bucket": "bucket",
    }

    # Patch JSON exporter to avoid real S3 usage
    monkeypatch.setattr(
        "src.utils.s3_ata_exporter.export_ata_results_to_s3",
        lambda results, metadata: fake_json_response,
    )

    captured_uploads = {}

    class FakeExporter:
        def upload_csv_content(self, csv_content, key, metadata=None):
            captured_uploads["csv_content"] = csv_content
            captured_uploads["key"] = key
            captured_uploads["metadata"] = metadata
            return {
                "status": "success",
                "s3_uri": f"s3://bucket/{key}",
                "bucket": "bucket",
                "key": key,
                "file_size": len(csv_content),
            }

    monkeypatch.setattr(
        "src.utils.s3_ata_exporter.create_s3_ata_exporter",
        lambda *args, **kwargs: FakeExporter(),
    )

    parameters = {"feature": "example_feature", "compare_date": "2025-11-19"}
    export_summary = manager.export_to_s3([
        _build_sample_result_with_parameters()
    ], parameters=parameters)

    assert export_summary["status"] == "success"
    assert export_summary["csv_export"]["status"] == "success"
    assert captured_uploads["key"].endswith("results.csv")
    assert "parameter_path" in captured_uploads["csv_content"]
    # CSV metadata should propagate feature information
    assert captured_uploads["metadata"]["analysis-feature"] == "example_feature"


def test_export_to_s3_skips_csv_when_no_parameters(monkeypatch):
    manager = _create_storage_manager()

    fake_json_response = {
        "status": "success",
        "s3_uri": "s3://bucket/example_feature/11-19-2025/results.json",
        "file_size": 1024,
        "key": "example_feature/11-19-2025/results.json",
        "bucket": "bucket",
    }

    monkeypatch.setattr(
        "src.utils.s3_ata_exporter.export_ata_results_to_s3",
        lambda results, metadata: fake_json_response,
    )

    class FailingExporter:
        def upload_csv_content(self, *args, **kwargs):
            pytest.fail("CSV upload should not be invoked when there are no parameter rows")

    monkeypatch.setattr(
        "src.utils.s3_ata_exporter.create_s3_ata_exporter",
        lambda *args, **kwargs: FailingExporter(),
    )

    summary = manager.export_to_s3([
        _build_sample_result_without_parameters()
    ], parameters={"feature": "example_feature"})

    assert summary["status"] == "success"
    assert summary["csv_export"]["status"] == "skipped"
    assert summary["csv_export"]["reason"] == "No parameter rows available"
