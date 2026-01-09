"""
OTEL Attribute Registry - Central registry for OpenTelemetry attribute definitions.

This module provides a single source of truth for all OTEL attributes emitted by ATA.
It loads a YAML configuration file and provides methods to query attributes by feature,
target (log/marker), and generate Elasticsearch mappings.

Usage:
    from shared.ATA.observability.otel_attribute_registry import get_attribute_registry

    registry = get_attribute_registry()

    # Get all attributes for a feature
    attrs = registry.get_attributes_for_feature("crashes")

    # Get only marker-targeted attributes
    marker_attrs = registry.get_marker_attributes()

    # Generate ES mapping JSON
    mapping = registry.generate_es_mapping()

When the YAML registry changes, run:
    python -m shared.ATA.observability.es_mapping_generator

Or push to main - GitHub Actions will auto-sync the ES mapping.
"""

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Literal
from dataclasses import dataclass, field
import threading


# Path to the YAML attribute registry
_REGISTRY_PATH = Path(__file__).parent / "config" / "otel_attributes.yaml"


@dataclass
class AttributeDefinition:
    """Definition of a single OTEL attribute."""

    name: str
    type: Literal["keyword", "integer", "double", "long", "boolean", "date"]
    description: str
    target: List[Literal["log", "marker"]] = field(default_factory=lambda: ["log", "marker"])
    required: bool = False

    def get_es_mapping(self) -> Dict[str, Any]:
        """Get the Elasticsearch mapping for this attribute."""
        mapping: Dict[str, Any] = {"type": self.type}

        # Add ignore_above for keyword fields (Logz.io standard)
        if self.type == "keyword":
            mapping["ignore_above"] = 512

        return mapping

    def is_for_target(self, target: Literal["log", "marker"]) -> bool:
        """Check if this attribute applies to the given target."""
        return target in self.target


class AttributeRegistry:
    """
    Central registry for OTEL attribute definitions.

    Loads and validates the YAML configuration file at _REGISTRY_PATH.
    Provides methods to query attributes by feature and target.

    Thread-safe singleton pattern - use get_attribute_registry() to get the instance.
    """

    def __init__(self, registry_path: Optional[Path] = None):
        """
        Initialize the attribute registry.

        Args:
            registry_path: Path to the YAML registry file. Defaults to _REGISTRY_PATH.
        """
        self._path = registry_path or _REGISTRY_PATH
        self._lock = threading.RLock()
        self._attributes: Dict[str, AttributeDefinition] = {}
        self._attribute_groups: Dict[str, List[AttributeDefinition]] = {}
        self._loaded = False

    def _load_yaml(self) -> Dict[str, Any]:
        """Load and parse the YAML registry file."""
        try:
            import yaml
        except ImportError:
            raise ImportError(
                "PyYAML is required to load the OTEL attribute registry. "
                "Install it with: pip install pyyaml"
            )

        if not self._path.exists():
            raise FileNotFoundError(
                f"OTEL attribute registry not found at: {self._path}\n"
                f"Create the file or set the correct path."
            )

        with open(self._path, "r") as f:
            return yaml.safe_load(f)

    def _parse_attribute(self, attr_dict: Dict[str, Any]) -> AttributeDefinition:
        """Parse an attribute dictionary into an AttributeDefinition."""
        return AttributeDefinition(
            name=attr_dict["name"],
            type=attr_dict["type"],
            description=attr_dict.get("description", ""),
            target=attr_dict.get("target", ["log", "marker"]),
            required=attr_dict.get("required", False),
        )

    def load(self) -> None:
        """
        Load the YAML registry file and parse all attributes.

        Thread-safe. Can be called multiple times to reload the registry.
        """
        with self._lock:
            data = self._load_yaml()

            # Clear existing data
            self._attributes.clear()
            self._attribute_groups.clear()

            # Parse attribute groups
            for group_name, attr_list in data.get("attribute_groups", {}).items():
                self._attribute_groups[group_name] = []
                for attr_dict in attr_list:
                    attr_def = self._parse_attribute(attr_dict)
                    self._attributes[attr_def.name] = attr_def
                    self._attribute_groups[group_name].append(attr_def)

            self._loaded = True

    def _ensure_loaded(self) -> None:
        """Ensure the registry is loaded. Loads if not already loaded."""
        if not self._loaded:
            self.load()

    def get_attribute(self, name: str) -> Optional[AttributeDefinition]:
        """
        Get an attribute definition by name.

        Args:
            name: The attribute name to look up.

        Returns:
            The AttributeDefinition or None if not found.
        """
        self._ensure_loaded()
        return self._attributes.get(name)

    def get_attributes(self, names: Set[str]) -> List[AttributeDefinition]:
        """
        Get multiple attribute definitions by names.

        Args:
            names: Set of attribute names to look up.

        Returns:
            List of AttributeDefinitions for found names.
        """
        self._ensure_loaded()
        return [self._attributes[name] for name in names if name in self._attributes]

    def get_all_attributes(self) -> Dict[str, AttributeDefinition]:
        """Get all attribute definitions indexed by name."""
        self._ensure_loaded()
        return dict(self._attributes)

    def get_attribute_group(self, group_name: str) -> List[AttributeDefinition]:
        """
        Get all attributes in a specific group.

        Args:
            group_name: The group name (e.g., "correlation", "versions", "lambda_context").

        Returns:
            List of AttributeDefinitions in the group, or empty list if group not found.
        """
        self._ensure_loaded()
        return self._attribute_groups.get(group_name, []).copy()

    def get_correlation_attributes(self) -> List[AttributeDefinition]:
        """Get all core correlation attributes."""
        self._ensure_loaded()
        return self._attribute_groups.get("correlation", []).copy()

    def get_version_attributes(self) -> List[AttributeDefinition]:
        """Get all version correlation attributes."""
        self._ensure_loaded()
        return self._attribute_groups.get("versions", []).copy()

    def get_lambda_context_attributes(self) -> List[AttributeDefinition]:
        """Get all Lambda execution context attributes."""
        self._ensure_loaded()
        return self._attribute_groups.get("lambda_context", []).copy()

    def get_device_count_attributes(self) -> List[AttributeDefinition]:
        """Get all device count attributes."""
        self._ensure_loaded()
        return self._attribute_groups.get("device_counts", []).copy()

    def get_marker_metric_attributes(self) -> List[AttributeDefinition]:
        """Get all marker metric attributes."""
        self._ensure_loaded()
        return self._attribute_groups.get("marker_metrics", []).copy()

    def get_ecs_attributes(self) -> List[AttributeDefinition]:
        """Get all ECS standard attributes."""
        self._ensure_loaded()
        return self._attribute_groups.get("ecs", []).copy()

    def get_log_attributes(self) -> List[AttributeDefinition]:
        """Get all attributes that target logs."""
        self._ensure_loaded()
        return [attr for attr in self._attributes.values() if attr.is_for_target("log")]

    def get_marker_attributes(self) -> List[AttributeDefinition]:
        """Get all attributes that target markers."""
        self._ensure_loaded()
        return [attr for attr in self._attributes.values() if attr.is_for_target("marker")]

    def get_attributes_for_feature(
        self, feature_name: str, target: Optional[Literal["log", "marker"]] = None
    ) -> List[AttributeDefinition]:
        """
        Get all applicable attributes for a specific feature.

        Includes base attributes (correlation, versions, etc.).

        Args:
            feature_name: The feature name (e.g., "crashes", "speed_test").
            target: Optional filter for "log" or "marker" target.

        Returns:
            List of AttributeDefinitions applicable to the feature.
        """
        self._ensure_loaded()

        # Start with all attributes from base groups
        base_groups = ["correlation", "versions", "lambda_context", "device_counts", "ecs"]
        if target == "marker" or target is None:
            base_groups.extend(["marker_metrics"])

        attrs = []
        for group in base_groups:
            attrs.extend(self._attribute_groups.get(group, []))

        # Filter by target if specified
        if target:
            attrs = [attr for attr in attrs if attr.is_for_target(target)]

        return attrs

    def get_required_attributes(self, target: Optional[Literal["log", "marker"]] = None) -> List[AttributeDefinition]:
        """
        Get all required attributes.

        Args:
            target: Optional filter for "log" or "marker" target.

        Returns:
            List of required AttributeDefinitions.
        """
        self._ensure_loaded()
        attrs = [attr for attr in self._attributes.values() if attr.required]

        if target:
            attrs = [attr for attr in attrs if attr.is_for_target(target)]

        return attrs

    def generate_es_mapping(self, target: Literal["log", "marker", "both"] = "both") -> Dict[str, Any]:
        """
        Generate Elasticsearch mapping JSON from the attribute registry.

        This generates a mapping template compatible with Logz.io/Elasticsearch.

        Args:
            target: Which target to generate mapping for ("log", "marker", or "both").

        Returns:
            Dictionary with Elasticsearch mapping template.
        """
        self._ensure_loaded()

        # Standard ES mapping structure for Logz.io
        properties: Dict[str, Any] = {
            "@timestamp": {"type": "date"},
            "Body": {"type": "match_only_text"},
            "message": {"type": "match_only_text"},
            "sessionId": {"type": "keyword", "ignore_above": 512},
            "SeverityText": {"type": "keyword", "ignore_above": 512},
            "SeverityNumber": {"type": "integer"},
            "loggerClass": {"type": "keyword", "ignore_above": 512},
            "TraceId": {"type": "keyword", "ignore_above": 512},
            "SpanId": {"type": "keyword", "ignore_above": 512},
            "TraceFlags": {"type": "integer"},
        }

        # Add each attribute as an Attributes.* field
        for attr in self._attributes.values():
            # Filter by target if not "both"
            if target != "both":
                if target == "log" and not attr.is_for_target("log"):
                    continue
                if target == "marker" and not attr.is_for_target("marker"):
                    continue

            field_name = f"Attributes.{attr.name}"
            properties[field_name] = attr.get_es_mapping()

        # Wrap in template structure
        return {
            "template": {
                "mappings": {
                    "properties": properties
                }
            }
        }

    def validate_attributes(
        self, attributes: Dict[str, Any], feature_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Validate a set of attributes against the registry.

        Checks for:
        - Unknown attribute names (warns)
        - Missing required attributes (errors)
        - Type mismatches (warns)

        Args:
            attributes: Dictionary of attributes to validate.
            feature_name: Optional feature name for context.

        Returns:
            Dictionary with validation results.
        """
        self._ensure_loaded()

        result = {
            "valid": True,
            "errors": [],
            "warnings": [],
            "unknown_attributes": [],
            "missing_required": [],
            "type_mismatches": [],
        }

        # Get expected attributes
        if feature_name:
            expected = {attr.name for attr in self.get_attributes_for_feature(feature_name)}
        else:
            expected = set(self._attributes.keys())

        # Check for unknown attributes
        for name in attributes:
            if name not in self._attributes:
                result["unknown_attributes"].append(name)
                result["warnings"].append(f"Unknown attribute: {name}")

        # Check for missing required attributes
        for attr in self.get_required_attributes():
            if attr.name not in attributes:
                result["missing_required"].append(attr.name)
                result["errors"].append(f"Missing required attribute: {attr.name}")
                result["valid"] = False

        # Check type mismatches (for known attributes)
        for name, value in attributes.items():
            attr_def = self._attributes.get(name)
            if attr_def and value is not None:
                expected_type = attr_def.type
                actual_type = type(value).__name__

                # Map Python types to ES types
                type_mapping = {
                    "keyword": (str,),
                    "integer": (int,),
                    "double": (int, float),
                    "long": (int,),
                    "boolean": (bool,),
                }

                expected_python_types = type_mapping.get(expected_type, ())
                if not isinstance(value, expected_python_types):
                    result["type_mismatches"].append({
                        "name": name,
                        "expected": expected_type,
                        "actual": actual_type,
                    })
                    result["warnings"].append(
                        f"Type mismatch for {name}: expected {expected_type}, got {actual_type}"
                    )

        return result

    def get_attribute_names_by_target(self, target: Literal["log", "marker"]) -> Set[str]:
        """
        Get all attribute names for a specific target.

        Args:
            target: The target ("log" or "marker").

        Returns:
            Set of attribute names for the target.
        """
        self._ensure_loaded()
        return {
            attr.name for attr in self._attributes.values() if attr.is_for_target(target)
        }

    def get_attribute_documentation(self) -> str:
        """
        Generate a human-readable documentation string for all attributes.

        Returns:
            Markdown-formatted documentation.
        """
        self._ensure_loaded()

        lines = [
            "# OTEL Attribute Registry Documentation",
            "",
            "This document describes all OpenTelemetry attributes emitted by ATA.",
            "",
            "## Attribute Groups",
            "",
        ]

        for group_name, attrs in self._attribute_groups.items():
            lines.append(f"### {group_name.replace('_', ' ').title()}")
            lines.append("")

            for attr in attrs:
                targets = ", ".join(attr.target)
                required = " **(required)**" if attr.required else ""
                lines.append(f"- **{attr.name}** (`{attr.type}`){required}")
                lines.append(f"  - Description: {attr.description}")
                lines.append(f"  - Target: {targets}")
                lines.append("")

        return "\n".join(lines)


# Singleton instance
_registry_instance: Optional[AttributeRegistry] = None
_registry_lock = threading.Lock()


def get_attribute_registry() -> AttributeRegistry:
    """
    Get the singleton AttributeRegistry instance.

    The registry is lazily loaded on first call.

    Returns:
        The shared AttributeRegistry instance.
    """
    global _registry_instance

    if _registry_instance is None:
        with _registry_lock:
            # Double-check pattern
            if _registry_instance is None:
                _registry_instance = AttributeRegistry()
                _registry_instance.load()

    return _registry_instance


def reload_registry() -> AttributeRegistry:
    """
    Force reload the attribute registry from the YAML file.

    Use this after modifying the YAML file to pick up changes.

    Returns:
        The reloaded AttributeRegistry instance.
    """
    registry = get_attribute_registry()
    registry.load()
    return registry


# CLI for testing
if __name__ == "__main__":
    import sys

    registry = get_attribute_registry()

    # Print summary
    print(f"\n{'='*70}")
    print("OTEL ATTRIBUTE REGISTRY SUMMARY")
    print(f"{'='*70}")
    print(f"Total attributes: {len(registry._attributes)}")
    print(f"Attribute groups: {len(registry._attribute_groups)}")
    print()

    # Print groups
    print("Attribute Groups:")
    for group_name, attrs in registry._attribute_groups.items():
        print(f"  - {group_name}: {len(attrs)} attributes")
    print()

    # Generate ES mapping if requested
    if len(sys.argv) > 1 and sys.argv[1] == "--generate-mapping":
        mapping = registry.generate_es_mapping()
        import json
        print(json.dumps(mapping, indent=2))
