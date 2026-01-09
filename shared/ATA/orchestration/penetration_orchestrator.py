"""High-level penetration orchestration helpers for workflow coordinators."""

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

from .penetration_utils import (
    build_penetration_filter_sets,
    build_tag_qualified_tokens,
    is_combined_penetration,
    normalize_penetration,
    normalize_with_sub_type,
    split_penetration,
)


@dataclass
class PenetrationContext:
    """Encapsulate resolved penetration configuration for a VTC entry."""

    base_filters: List[str]
    compare_filters: List[str]
    sub_type_name: Optional[str]
    is_base_combined: bool
    is_compare_combined: bool
    base_components: List[str]
    compare_components: List[str]
    pipeline_parameters: Dict[str, Any]
    raw_context: Dict[str, Any]
    base_penetration: Optional[str]
    compare_penetration: Optional[str]
    sub_type_active: bool = False
    sub_type_token_count: int = 0
    sub_type_tokens_truncated: bool = False
    sub_type_tokens: List[str] = field(default_factory=list)
    tag_name: Optional[str] = None
    tag_active: bool = False
    base_component_filters: List[Dict[str, Any]] = field(default_factory=list)
    compare_component_filters: List[Dict[str, Any]] = field(default_factory=list)
    context_payload: Dict[str, Any] = field(default_factory=dict)

    @property
    def base_fetch_filters(self) -> Optional[List[str]]:
        """Return filters to use for base-data fetch operations."""

        if self.base_filters:
            return list(self.base_filters)
        if self.base_penetration:
            return [self.base_penetration]
        return None

    @property
    def compare_fetch_filters(self) -> Optional[List[str]]:
        """Return filters to use for compare-data fetch operations."""

        if self.compare_filters:
            return list(self.compare_filters)
        if self.compare_penetration:
            return [self.compare_penetration]
        return None

    def component_filters(self, source: str = "base") -> List[Dict[str, Any]]:
        """Return component filter metadata for the requested source."""

        source_normalized = str(source).strip().lower()
        if source_normalized == "compare":
            filters = self.compare_component_filters or self.base_component_filters
        else:
            filters = self.base_component_filters

        return [dict(item) for item in filters] if filters else []

    def to_pipeline_metadata(self) -> Dict[str, Any]:
        """Return a sanitized metadata payload for pipeline consumers."""

        return {
            "base": list(self.base_filters),
            "compare": list(self.compare_filters or self.base_filters),
            "base_component_filters": self.component_filters("base"),
            "compare_component_filters": self.component_filters("compare"),
            "sub_type_name": self.sub_type_name,
            "sub_type_active": self.sub_type_active,
            "sub_type_token_count": self.sub_type_token_count,
            "sub_type_tokens_truncated": self.sub_type_tokens_truncated,
            "sub_type_tokens": list(self.sub_type_tokens),
            "tag_name": self.tag_name,
            "tag_active": self.tag_active,
            "context": dict(self.context_payload or {}),
        }


class PenetrationOrchestrator:
    """Provide reusable penetration handling patterns for coordinators."""

    def __init__(self, logger):
        self.logger = logger

    def prepare_penetration_context(
        self,
        vtc_entry: Dict[str, Any],
        strategy_metadata: Optional[Dict[str, Any]] = None,
    ) -> PenetrationContext:
        """Build a complete penetration context for the given VTC entry."""

        vtc_entry = vtc_entry or {}

        base_penetration = vtc_entry.get("base_penetration")
        compare_penetration = vtc_entry.get("current_penetration")

        context_data = build_penetration_filter_sets(vtc_entry, strategy_metadata) or {}

        base_filters = list(context_data.get("base_filters") or [])
        compare_filters = list(context_data.get("compare_filters") or base_filters)
        sub_type = context_data.get("sub_type_name") or vtc_entry.get("sub_type_name")
        sub_type_active = bool(context_data.get("sub_type_active"))
        sub_type_token_count = int(context_data.get("sub_type_token_count") or 0)
        sub_type_tokens_truncated = bool(context_data.get("sub_type_tokens_truncated"))
        sub_type_tokens = list(context_data.get("sub_type_tokens") or [])
        tag_name = context_data.get("tag_name") or vtc_entry.get("tag_name")
        tag_active = bool(context_data.get("tag_active"))

        is_base_combined = bool(base_penetration and is_combined_penetration(base_penetration))
        is_compare_combined = bool(compare_penetration and is_combined_penetration(compare_penetration))

        base_component_filters = list(context_data.get("base_component_filters") or [])
        compare_component_filters = list(context_data.get("compare_component_filters") or [])

        if base_component_filters and is_base_combined:
            base_components = [item.get("raw") for item in base_component_filters if item.get("raw")]
        else:
            base_components = list(split_penetration(base_penetration)) if is_base_combined else []

        if compare_component_filters and is_compare_combined:
            compare_components = [item.get("raw") for item in compare_component_filters if item.get("raw")]
        else:
            compare_components = list(split_penetration(compare_penetration)) if is_compare_combined else []

        context_payload = {
            "base_filters": base_filters,
            "compare_filters": compare_filters,
            "effective_base_penetration": context_data.get("effective_base_penetration"),
            "effective_compare_penetration": context_data.get("effective_compare_penetration"),
            "sub_type_name": sub_type,
            "sub_type_active": sub_type_active,
            "sub_type_token_count": sub_type_token_count,
            "sub_type_tokens_truncated": sub_type_tokens_truncated,
            "sub_type_tokens": sub_type_tokens,
            "tag_name": tag_name,
            "tag_active": tag_active,
        }

        pipeline_parameters = {
            "base": base_filters,
            "compare": compare_filters,
            "base_component_filters": base_component_filters,
            "compare_component_filters": compare_component_filters,
            "context": context_payload,
            "sub_type_name": sub_type,
            "sub_type_active": sub_type_active,
            "sub_type_token_count": sub_type_token_count,
            "sub_type_tokens_truncated": sub_type_tokens_truncated,
            "sub_type_tokens": sub_type_tokens,
            "penetration_tag_type": tag_name,
            "penetration_tag_active": tag_active,
            "penetration_tag_type_v1": tag_name,
            "penetration_tag_active_v1": tag_active,
        }

        # Ensure compatibility with consumers expecting resolved values on the VTC entry
        vtc_entry["_resolved_base_penetrations"] = list(base_filters)
        vtc_entry["_resolved_compare_penetrations"] = list(compare_filters)

        return PenetrationContext(
            base_filters=base_filters,
            compare_filters=compare_filters,
            sub_type_name=sub_type,
            is_base_combined=is_base_combined,
            is_compare_combined=is_compare_combined,
            base_components=base_components,
            compare_components=compare_components,
            pipeline_parameters=pipeline_parameters,
            raw_context=context_data,
            base_penetration=base_penetration,
            compare_penetration=compare_penetration,
            sub_type_active=sub_type_active,
            sub_type_token_count=sub_type_token_count,
            sub_type_tokens_truncated=sub_type_tokens_truncated,
            sub_type_tokens=sub_type_tokens,
            tag_name=tag_name,
            tag_active=tag_active,
            base_component_filters=base_component_filters,
            compare_component_filters=compare_component_filters,
            context_payload=context_payload,
        )

    def iterate_penetration_components(
        self,
        components: List[str],
        sub_type: Optional[str],
        fetch_callback: Callable[[List[str], str], pd.DataFrame],
        run_id: Optional[str],
        vtc_id: str,
        context: str = "base",
        tag_type: Optional[str] = None,
    ) -> List[pd.DataFrame]:
        """Iterate through penetration components applying subtype-aware filters."""

        if not components:
            return []

        component_results: List[pd.DataFrame] = []

        for index, component in enumerate(components, start=1):
            normalized_component = normalize_penetration(component)

            if tag_type:
                component_filters = build_tag_qualified_tokens(
                    [normalized_component] if normalized_component else [component],
                    tag_type,
                )
                if not component_filters:
                    component_filters = [normalized_component or component]
            elif sub_type:
                component_filters = normalize_with_sub_type(component, sub_type)
            else:
                component_filters = [normalized_component or component]

            component_label = (
                component_filters[0]
                if isinstance(component_filters, list) and component_filters
                else component
            )

            self.logger.debug(
                f"Fetching {context} penetration component",
                extra={
                    "run_id": run_id,
                    "vtc_id": vtc_id,
                    "context": context,
                    "component_index": index,
                    "component_total": len(components),
                    "component_label": component_label,
                    "component_filters": component_filters,
                    "sub_type": sub_type,
                    "tag_type": tag_type,
                },
            )

            component_data = fetch_callback(component_filters, component_label)

            if component_data is None:
                continue

            if not isinstance(component_data, pd.DataFrame):
                component_data = pd.DataFrame(component_data)

            if not component_data.empty:
                component_results.append(component_data)

        return component_results


class PenetrationFilterResult(dict):
    """Compatibility wrapper that behaves like both dict and tuple unpack."""

    def __init__(self, pen_context: PenetrationContext, metadata: Dict[str, Any]):
        super().__init__(metadata or {})
        self.penetration_context = pen_context

    def __iter__(self):
        """Allow tuple-unpacking compatibility (context, metadata)."""

        yield self.penetration_context
        yield self
