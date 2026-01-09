import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from shared.ATA.ata_result_schema import ATAResultSchema


def test_build_attributes_excludes_subtype_metadata_from_internal_keys():
    vtc_entry = {
        "base_version": "CGA4332COM_8.0p3s1_PROD_sey",
        "compare_version": "CGA4332COM_8.0p4s1_PROD_sey",
        "partner": "cox",
        "_penetration_sub_type_active": True,
        "_penetration_sub_type": "EWAN",
        "penetration_sub_type_token_count": 3,
        "penetration_sub_type_tokens_truncated": True,
        "_penetration_tag_type": "GPON",
        "_penetration_tag_active": True,
    }

    attrs = ATAResultSchema.build_attributes(vtc_entry, base_total_count=100, compare_total_count=95)

    assert "penetration_sub_type_active" not in attrs
    assert "penetration_sub_type" not in attrs
    assert "penetration_sub_type_token_count" not in attrs
    assert "penetration_sub_type_tokens_truncated" not in attrs
    assert "penetration_tag_type" not in attrs
    assert "penetration_tag_active" not in attrs


def test_build_attributes_ignores_external_subtype_metadata():
    vtc_entry = {
        "base_version": "CGA4332COM_8.0p3s1_PROD_sey",
        "compare_version": "CGA4332COM_8.0p4s1_PROD_sey",
        "penetration_sub_type_active": True,
        "penetration_sub_type": "MAPT",
        "penetration_sub_type_token_count": 2,
        "penetration_tag_type": "GPON",
        "penetration_tag_active": True,
    }

    attrs = ATAResultSchema.build_attributes(vtc_entry, base_total_count=50, compare_total_count=40)

    assert "penetration_sub_type_active" not in attrs
    assert "penetration_sub_type" not in attrs
    assert "penetration_sub_type_token_count" not in attrs
    assert "penetration_sub_type_tokens_truncated" not in attrs
    assert "penetration_tag_type" not in attrs
    assert "penetration_tag_active" not in attrs


def test_build_attributes_defaults_when_metadata_missing():
    vtc_entry = {
        "base_version": "CGA4332COM_8.0p3s1_PROD_sey",
        "compare_version": "CGA4332COM_8.0p4s1_PROD_sey",
    }

    attrs = ATAResultSchema.build_attributes(vtc_entry, base_total_count=0, compare_total_count=0)

    assert "penetration_sub_type_active" not in attrs
    assert "penetration_sub_type" not in attrs
    assert "penetration_sub_type_token_count" not in attrs
    assert "penetration_sub_type_tokens_truncated" not in attrs
    assert "penetration_tag_type" not in attrs
    assert "penetration_tag_active" not in attrs
