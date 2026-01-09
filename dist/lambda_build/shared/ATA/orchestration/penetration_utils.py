"""
Penetration utilities for normalizing penetration group values.

This module provides functions to normalize penetration values using a centralized
configuration file. It handles case-insensitive mapping and provides fallback
behavior for unknown values.
"""

import json
import logging
import os
import re
from typing import Dict, Optional, List, Union, Any, Iterable, Set, Tuple

import pandas as pd

# Global variable to cache the penetration map
_PENETRATION_MAP: Optional[Dict[str, str]] = None
_SUB_TYPES: Optional[Set[str]] = None
_SUB_TYPE_CONFIG_AVAILABLE: Optional[bool] = None
_TAG_TYPES: Optional[Set[str]] = None
_TAG_TYPE_CONFIG_AVAILABLE: Optional[bool] = None

_SUBTYPE_MAX_TOKENS = 12
_UNRECOGNIZED_SUBTYPE_LOG: Set[str] = set()
_UNRECOGNIZED_TAGTYPE_LOG: Set[str] = set()
_MISSING_CONFIG_LOGGED = False

# Setup logger - Use PowerTools logger for OTEL integration
try:
    from src.utils.logger import logger
except ImportError:
    # Fallback for tests
    logger = logging.getLogger(__name__)

try:
    from src.utils.logger import log_operation
except Exception:  # pragma: no cover - fallback when logger unavailable during certain tests
    def log_operation(message: str, details: Optional[Dict[str, Any]] = None, status: str = "info") -> None:
        getattr(logger, status if status in {"debug", "info", "warning", "error"} else "info")(
            f"{message} | {details}" if details else message
        )


def load_penetration_map() -> Dict[str, str]:
    """
    Load penetration mapping configuration from JSON file.
    
    Returns:
        Dict[str, str]: Mapping of penetration values to normalized forms.
        Returns empty dict if file cannot be loaded.
    """
    global _PENETRATION_MAP, _SUB_TYPES, _SUB_TYPE_CONFIG_AVAILABLE, _TAG_TYPES, _TAG_TYPE_CONFIG_AVAILABLE, _MISSING_CONFIG_LOGGED
    
    if _PENETRATION_MAP is None or _SUB_TYPES is None or _TAG_TYPES is None:
        config_path = os.path.join(
            os.path.dirname(__file__), 
            '..', 'configuration', 'mappings', 'penetration_map.json'
        )
        
        try:
            # Commented out - too verbose, enable for debugging if needed
            # logger.debug(f"Loading penetration map from: {config_path}")
            with open(config_path, 'r') as f:
                config = json.load(f)
                penetration_map = config.get('penetration_map', {}) or {}
                sub_types = config.get('sub_types', []) or []
                tag_types = config.get('tag_types', []) or []

                _PENETRATION_MAP = penetration_map
                computed_sub_types = {
                    str(token).strip().upper()
                    for token in sub_types
                    if isinstance(token, str) and token.strip()
                }
                _SUB_TYPES = computed_sub_types
                _SUB_TYPE_CONFIG_AVAILABLE = bool(_SUB_TYPES)

                computed_tag_types = {
                    str(token).strip().upper()
                    for token in tag_types
                    if isinstance(token, str) and token.strip()
                }
                _TAG_TYPES = computed_tag_types
                _TAG_TYPE_CONFIG_AVAILABLE = bool(_TAG_TYPES)

            logger.info(
                "Loaded penetration map",
                extra={
                    "entries": len(_PENETRATION_MAP),
                    "sub_types": len(_SUB_TYPES or set()),
                    "tag_types": len(_TAG_TYPES or set()),
                },
            )
            
        except FileNotFoundError:
            logger.warning(f"Penetration map file not found at {config_path}. Using fallback.")
            _PENETRATION_MAP = {}
            _SUB_TYPES = set()
            _SUB_TYPE_CONFIG_AVAILABLE = False
            _TAG_TYPES = set()
            _TAG_TYPE_CONFIG_AVAILABLE = False
            if not _MISSING_CONFIG_LOGGED:
                log_operation(
                    "PENETRATION_SUBTYPE_CONFIG_MISSING",
                    details={"config_path": config_path},
                    status="warning",
                )
                _MISSING_CONFIG_LOGGED = True
            
        except KeyError as e:
            logger.error(f"Invalid penetration map structure: missing key {e}")
            _PENETRATION_MAP = {}
            _SUB_TYPES = set()
            _SUB_TYPE_CONFIG_AVAILABLE = False
            _TAG_TYPES = set()
            _TAG_TYPE_CONFIG_AVAILABLE = False
            
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in penetration map: {e}")
            _PENETRATION_MAP = {}
            _SUB_TYPES = set()
            _SUB_TYPE_CONFIG_AVAILABLE = False
            _TAG_TYPES = set()
            _TAG_TYPE_CONFIG_AVAILABLE = False
            
        except Exception as e:
            logger.error(f"Unexpected error loading penetration map: {e}")
            _PENETRATION_MAP = {}
            _SUB_TYPES = set()
            _SUB_TYPE_CONFIG_AVAILABLE = False
            _TAG_TYPES = set()
            _TAG_TYPE_CONFIG_AVAILABLE = False
    
    return _PENETRATION_MAP


def load_sub_types() -> Set[str]:
    """Return the configured penetration sub-type tokens as an uppercase set."""

    global _SUB_TYPES, _SUB_TYPE_CONFIG_AVAILABLE

    if _SUB_TYPES is None:
        load_penetration_map()

    if _SUB_TYPES:
        return _SUB_TYPES.copy()

    if _SUB_TYPE_CONFIG_AVAILABLE is None:
        load_penetration_map()

    return set()


def is_sub_type_config_available() -> bool:
    """Return True when configuration provides at least one subtype."""

    global _SUB_TYPE_CONFIG_AVAILABLE

    if _SUB_TYPE_CONFIG_AVAILABLE is None:
        load_penetration_map()

    return bool(_SUB_TYPE_CONFIG_AVAILABLE)


def is_subtype_strict() -> bool:
    """Alias used by coordinators to know if strict mode is active."""

    return True


def load_tag_types() -> Set[str]:
    """Return the configured penetration tag type tokens as an uppercase set."""

    global _TAG_TYPES, _TAG_TYPE_CONFIG_AVAILABLE

    if _TAG_TYPES is None:
        load_penetration_map()

    if _TAG_TYPES:
        return _TAG_TYPES.copy()

    if _TAG_TYPE_CONFIG_AVAILABLE is None:
        load_penetration_map()

    return set()


def is_tag_type_config_available() -> bool:
    """Return True when configuration provides at least one tag type."""

    global _TAG_TYPE_CONFIG_AVAILABLE

    if _TAG_TYPE_CONFIG_AVAILABLE is None:
        load_penetration_map()

    return bool(_TAG_TYPE_CONFIG_AVAILABLE)


def _strip_suffix_tokens(value: Optional[str], suffixes: Optional[Iterable[str]]) -> str:
    if not value:
        return ""

    token = str(value).strip()
    if not token or not suffixes:
        return token

    stripped = token
    for suffix in suffixes:
        if suffix is None:
            continue
        normalized_suffix = str(suffix).strip()
        if not normalized_suffix:
            continue
        pattern = re.compile(rf"(?:_{re.escape(normalized_suffix)})(?=_|$)", re.IGNORECASE)
        stripped = re.sub(pattern, "", stripped)

    return stripped


def _strip_sub_type_suffixes(value: Optional[str], subtype: Optional[str]) -> str:
    if value is None:
        return ""
    if not subtype:
        return str(value).strip()
    return _strip_suffix_tokens(value, [subtype])


def _strip_all_known_sub_type_suffixes(value: Optional[str]) -> str:
    return _strip_suffix_tokens(value, load_sub_types())


def _strip_all_known_tag_suffixes(value: Optional[str]) -> str:
    return _strip_suffix_tokens(value, load_tag_types())


def _dedupe_preserve_order(values: Iterable[str]) -> List[str]:
    seen: Set[str] = set()
    ordered: List[str] = []
    for value in values:
        if value is None:
            continue
        value_str = str(value)
        if value_str in seen:
            continue
        seen.add(value_str)
        ordered.append(value_str)
    return ordered


def normalize_sub_type(raw: Optional[str]) -> Optional[str]:
    """Normalize a raw subtype token; returns None when not recognized."""

    if raw is None:
        return None

    token = str(raw).strip()
    if not token:
        return None

    sub_types = load_sub_types()

    if not sub_types:
        global _MISSING_CONFIG_LOGGED
        if not _MISSING_CONFIG_LOGGED:
            log_operation(
                "PENETRATION_SUBTYPE_CONFIG_EMPTY",
                details={"provided": token},
                status="warning",
            )
            _MISSING_CONFIG_LOGGED = True
        return None

    token_upper = token.upper()

    if token_upper not in sub_types:
        if token_upper not in _UNRECOGNIZED_SUBTYPE_LOG:
            _UNRECOGNIZED_SUBTYPE_LOG.add(token_upper)
            log_operation(
                "PENETRATION_SUBTYPE_UNRECOGNIZED",
                details={"provided": token, "normalized": token_upper},
                status="info",
            )
        return None

    return token_upper


def normalize_tag_type(raw: Optional[str]) -> Optional[str]:
    """Normalize a raw tag type token; returns None when not recognized."""

    if raw is None:
        return None

    token = str(raw).strip()
    if not token:
        return None

    tag_types = load_tag_types()
    if not tag_types:
        return None

    token_upper = token.upper()

    if token_upper not in tag_types:
        if token_upper not in _UNRECOGNIZED_TAGTYPE_LOG:
            _UNRECOGNIZED_TAGTYPE_LOG.add(token_upper)
            log_operation(
                "PENETRATION_TAGTYPE_UNRECOGNIZED",
                details={
                    "provided": token,
                    "normalized": token_upper,
                    "allowed_values": sorted(tag_types),
                },
                status="info",
            )
        return None

    return token_upper


def is_tag_qualified_token(token: Optional[str]) -> bool:
    """Return True when token is suffixed with a known tag type."""

    if not token:
        return False

    token_str = str(token).strip()
    if "_" not in token_str:
        return False

    base, _, suffix = token_str.rpartition("_")
    if not base or not suffix:
        return False

    normalized_suffix = normalize_tag_type(suffix)
    return normalized_suffix is not None


def build_tag_qualified_tokens(components: Iterable[str], tag: str) -> List[str]:
    """Return tag-qualified tokens with uppercase suffix for each component."""

    tag_normalized = normalize_tag_type(tag)
    if not tag_normalized:
        return _dedupe_preserve_order(components)

    suffixed: List[str] = []
    for component in components or []:
        component_token = _ensure_component_token(component)
        if not component_token:
            continue
        canonical = f"{component_token}_{tag_normalized}"
        suffixed.append(canonical)

    return _dedupe_preserve_order(suffixed)


def _ensure_component_token(component: str) -> str:
    if component is None:
        return ""
    component_str = str(component).strip()
    return component_str


def _apply_subtype_token_limit(
    tokens: Optional[Iterable[str]],
    subtype: Optional[str],
    run_id: Optional[str],
    context_label: str,
) -> Tuple[List[str], bool, int]:
    """Cap subtype token lists to the configured maximum."""

    if not tokens:
        return [], False, 0

    token_list = _dedupe_preserve_order(tokens)
    original_count = len(token_list)

    if not subtype or original_count <= _SUBTYPE_MAX_TOKENS:
        return token_list, False, original_count

    truncated_tokens = token_list[:_SUBTYPE_MAX_TOKENS]
    log_operation(
        "PENETRATION_SUBTYPE_TOKEN_LIMIT",
        details={
            "run_id": run_id,
            "context": context_label,
            "sub_type": subtype,
            "original_count": original_count,
            "limit": _SUBTYPE_MAX_TOKENS,
            "truncated_tokens": truncated_tokens,
        },
        status="warning",
    )

    return truncated_tokens, True, original_count


def build_suffixed_tokens(components: Iterable[str], subtype: str) -> List[str]:
    """Return suffixed tokens for each normalized component using the given subtype."""

    subtype_normalized = normalize_sub_type(subtype)
    if not subtype_normalized:
        return _dedupe_preserve_order(components)

    suffixed: List[str] = []
    for component in components or []:
        component_token = _ensure_component_token(component)
        if not component_token:
            continue
        canonical = f"{component_token}_{subtype_normalized}"
        suffixed.append(canonical)

    return _dedupe_preserve_order(suffixed)


def _split_suffixed_token(token: str) -> Optional[tuple]:
    if not token or "_" not in token:
        return None

    base, _, suffix = token.rpartition("_")
    if not base or not suffix:
        return None

    normalized_suffix = normalize_sub_type(suffix)
    if not normalized_suffix:
        return None

    return base, normalized_suffix


def is_sub_type_token(token: Optional[str]) -> bool:
    """Return True when token is suffixed with a known subtype."""

    return _split_suffixed_token(str(token).strip()) is not None if token else False


def is_sub_type_sequence(values: Optional[Iterable[Any]]) -> bool:
    if not values:
        return False

    detected = False
    for value in values:
        if value is None:
            continue
        if not is_sub_type_token(str(value).strip()):
            return False
        detected = True
    return detected


def normalize_with_sub_type(
    penetration: Union[str, Iterable[str]],
    subtype: Optional[str],
) -> List[str]:
    """Normalize penetration(s) applying an optional subtype suffix."""

    normalized_sub_type = normalize_sub_type(subtype)
    if not penetration:
        return []

    if isinstance(penetration, (list, tuple, set)):
        raw_values = penetration
    else:
        raw_values = [penetration]

    resolved: List[str] = []

    for value in raw_values:
        if value is None:
            continue
        value_str = str(value).strip()
        if not value_str:
            continue

        if normalized_sub_type:
            cleaned_value = _strip_sub_type_suffixes(value_str, normalized_sub_type)
            cleaned_value = cleaned_value if cleaned_value else value_str

            if is_combined_penetration(cleaned_value):
                components = normalize_penetration_components(split_penetration(cleaned_value))
            else:
                components = [normalize_penetration(cleaned_value)]
            suffixed = build_suffixed_tokens(components, normalized_sub_type)
            resolved.extend(suffixed)
        else:
            resolved.extend(normalize_penetration_values(value_str))

    return _dedupe_preserve_order(resolved)


def _clean_penetration_value(penetration: str) -> str:
    """Trim whitespace and remove trailing percent sign."""

    penetration_clean = penetration.strip()
    if penetration_clean.endswith('%'):
        penetration_clean = penetration_clean[:-1].strip()
    return penetration_clean


def is_numeric_penetration(penetration: str) -> bool:
    """Return True when penetration represents an integer/float (including percentages)."""

    if not penetration:
        return False

    penetration_clean = _clean_penetration_value(penetration)

    try:
        float(penetration_clean)
        return True
    except ValueError:
        return False


def normalize_penetration(penetration: str) -> str:
    """
    Normalize a single penetration value using the configured mapping.
    
    Args:
        penetration (str): The penetration value to normalize
        
    Returns:
        str: The normalized penetration value. 
             - Integer values return 'general_population'
             - Otherwise uses case-insensitive lookup with fallback to lowercase.
    """
    # Handle empty/None values - DON'T default to general_population
    # Let it fail or return empty to expose backend issues
    if not penetration:
        logger.warning("Empty penetration value detected - this indicates a backend issue")
        return penetration  # Return as-is (empty/None)
    
    # Check if penetration is a numeric value (integer or decimal)
    # This handles cases like "10", "25", "100", "0.5", "1.0", "0.1", "50.0%", "100%" etc.
    penetration_clean = _clean_penetration_value(penetration)

    try:
        float(penetration_clean)
        # Commented out - too verbose, enable for debugging if needed
        # logger.debug(f"Numeric penetration value '{penetration}', mapping to 'general_population'")
        return 'general_population'
    except ValueError:
        # Not a numeric value, continue with string mapping
        pass

    suffixed = _split_suffixed_token(penetration)
    if suffixed:
        base, normalized_suffix = suffixed
        normalized_base = normalize_penetration(base)
        if normalized_base:
            return f"{normalized_base}_{normalized_suffix.lower()}"
    
    # Get the penetration map
    penetration_map = load_penetration_map()
    
    # Case-insensitive lookup with fallback to lowercase
    normalized = penetration_map.get(penetration.upper(), penetration.lower())
    
    # Commented out - too verbose, enable for debugging if needed
    # if normalized != penetration.lower():
    #     logger.debug(f"Normalized penetration: '{penetration}' -> '{normalized}'")
    
    return normalized


def normalize_xconf_value(raw_value: Any) -> str:
    """Normalize a value coming from daily_metrics.xconf_group for comparison.

    Returns a lowercase string with penetration mappings applied. Empty/None inputs
    yield an empty string so callers can filter safely without NaN issues.
    """

    if raw_value is None:
        return ""

    value_str = str(raw_value).strip()
    if not value_str:
        return ""

    normalized = normalize_penetration(value_str)
    return (normalized or value_str).strip().lower()


def is_valid_penetration(penetration: str) -> bool:
    """
    Check if a penetration value is known in the mapping.
    
    Args:
        penetration (str): The penetration value to check
        
    Returns:
        bool: True if the penetration is in the mapping or is valid as-is
    """
    if not penetration:
        return True  # Empty values are valid (defaults to general_population)
    
    penetration_map = load_penetration_map()
    return penetration.upper() in penetration_map


# Phase 2: Combined Penetration Support Functions

def is_combined_penetration(penetration: str) -> bool:
    """
    Check if the penetration string contains multiple sub-groups (combined penetration).

    Args:
        penetration (str): The penetration value to check

    Returns:
        bool: True if the penetration contains underscore character(s), False otherwise
    """
    if not penetration:
        return False

    normalized = str(penetration).strip()
    if not normalized:
        return False

    if normalized.lower() == "general_population":
        return False

    cleaned = _strip_all_known_sub_type_suffixes(normalized)
    cleaned = _strip_all_known_tag_suffixes(cleaned)

    if cleaned.lower() == "general_population":
        return False

    if "_" in cleaned:
        # Commented out - too verbose, enable for debugging if needed
        # logger.debug(f"Detected combined penetration: '{penetration}' -> '{cleaned}'")
        return True

    return False


def split_penetration(penetration: str) -> list:
    """
    Split a combined penetration string into a list of individual components.
    
    Handles edge cases like double underscores, leading/trailing underscores.
    
    Args:
        penetration (str): The penetration string to split
        
    Returns:
        list: List of penetration components. Empty list if input is None/empty.
    """
    if not penetration:
        # Commented out - too verbose, enable for debugging if needed
        # logger.debug("Empty penetration value provided to split_penetration")
        return []
    
    normalized = str(penetration).strip()
    if not normalized:
        return []

    cleaned = _strip_all_known_sub_type_suffixes(normalized)
    cleaned = _strip_all_known_tag_suffixes(cleaned)

    # Split by underscore and filter out empty strings
    components = [comp for comp in cleaned.split('_') if comp]
    
    # Commented out - too verbose, enable for debugging if needed
    # logger.debug(f"Split penetration '{penetration}' (cleaned='{cleaned}') into components: {components}")
    
    return components


def normalize_penetration_components(components: list) -> list:
    """
    Normalize a list of penetration components using the configured mapping.
    
    This function reuses the existing normalize_penetration function for each
    component to ensure consistency.
    
    Args:
        components (list): List of penetration component strings
        
    Returns:
        list: List of normalized penetration values
    """
    if not components:
        # Commented out - too verbose, enable for debugging if needed
        # logger.debug("Empty components list provided to normalize_penetration_components")
        return []
    
    # Normalize each component using the existing function
    normalized_components = [normalize_penetration(comp) for comp in components]
    
    # Commented out - too verbose, enable for debugging if needed
    # logger.debug(f"Normalized components: {components} -> {normalized_components}")
    
    return normalized_components


def normalize_penetration_values(penetration: Union[str, List[str], None]) -> List[str]:
    """Return a de-duplicated list of normalized penetrations for single or combined inputs.

    Args:
        penetration: Single penetration string, list of penetrations, or None.

    Returns:
        List of normalized penetration identifiers suitable for xconf_group filtering.
    """

    if not penetration:
        return []

    if isinstance(penetration, list):
        raw_values = penetration
    else:
        raw_values = [penetration]

    normalized: List[str] = []

    for value in raw_values:
        if value is None:
            continue

        value_str = value if isinstance(value, str) else str(value)
        value_str = value_str.strip()
        if not value_str:
            continue

        normalized_value = normalize_penetration(value_str)

        if normalized_value:
            normalized.append(normalized_value)

        if normalized_value != value_str and not is_numeric_penetration(value_str):
            normalized.append(value_str)

        if is_combined_penetration(value_str):
            components = split_penetration(value_str)
            normalized.extend(normalize_penetration_components(components))

    seen = set()
    unique_normalized: List[str] = []
    for item in normalized:
        if item in seen:
            continue
        seen.add(item)
        unique_normalized.append(item)

    return unique_normalized


def expand_penetration_filters(values: Optional[Iterable[Any]]) -> Set[str]:
    """Return a normalized set of allowed penetration identifiers.

    Each input value contributes its raw string form, normalized form, and any
    component values (for combined penetrations). Numeric penetrations are
    automatically mapped to ``general_population``.
    """

    if not values:
        return set()

    expanded: Set[str] = set()

    for value in values:
        if value is None:
            continue

        value_str = str(value).strip()
        if not value_str:
            continue

        normalized = normalize_penetration(value_str)
        expanded.add(value_str.lower())
        if normalized:
            expanded.add(str(normalized).strip().lower())

        if normalized != value_str and not is_numeric_penetration(value_str):
            expanded.add(value_str.lower())

        if is_combined_penetration(value_str):
            components = normalize_penetration_components(split_penetration(value_str))
            for component in components:
                if component:
                    expanded.add(str(component).strip().lower())

    return expanded


def build_penetration_filter_sets(
    vtc_entry: Optional[Dict[str, Any]],
    strategy_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[str]]:
    """Return penetration filter lists for base and compare contexts.

    The helper keeps all mappings defined in ``penetration_map.json`` by
    reusing the existing normalization routines. For Date Wise comparisons it
    builds a compare-specific filter list that preserves combined tokens (e.g.
    ``"I1_I2"``) alongside their normalized components, so downstream
    filtering can capture every intended cohort without introducing fallback
    behavior.
    """

    vtc_entry = vtc_entry or {}

    base_penetration = vtc_entry.get("base_penetration")
    current_penetration = vtc_entry.get("current_penetration")
    comparison_type = vtc_entry.get("comparison_type")

    normalized_sub_type = normalize_sub_type(vtc_entry.get("sub_type_name")) if isinstance(vtc_entry, dict) else None
    sub_type_active = bool(normalized_sub_type)
    if sub_type_active:
        vtc_entry["_normalized_sub_type"] = normalized_sub_type

    tag_name = normalize_tag_type(vtc_entry.get("tag_name")) if isinstance(vtc_entry, dict) else None
    tag_active = bool(tag_name)
    if tag_active:
        vtc_entry["_normalized_tag_type"] = tag_name

    effective_base = determine_effective_base_penetration(
        base_penetration,
        current_penetration,
        comparison_type,
    )

    base_filters_unsuffixed = normalize_penetration_values(effective_base) if effective_base else []
    if tag_active and effective_base:
        if is_combined_penetration(effective_base):
            base_components = normalize_penetration_components(split_penetration(effective_base))
        else:
            normalized_base = normalize_penetration(effective_base)
            base_components = [normalized_base] if normalized_base else []
        tag_filters = build_tag_qualified_tokens(base_components or base_filters_unsuffixed, tag_name)
        base_filters = tag_filters if tag_filters else base_filters_unsuffixed
    elif sub_type_active and effective_base:
        base_filters = normalize_with_sub_type(effective_base, normalized_sub_type)
    else:
        base_filters = base_filters_unsuffixed

    # If no base filters resolved, leave list empty so callers can detect and
    # choose how to proceed (matching legacy behavior).
    compare_filters = base_filters
    compare_filters_unsuffixed = base_filters_unsuffixed

    gate_wise_active = _is_gate_wise_context(comparison_type)

    if not gate_wise_active and strategy_metadata and isinstance(strategy_metadata, dict):
        strategy_type = strategy_metadata.get("comparison_type")
        if strategy_type and isinstance(strategy_type, str):
            gate_wise_active = _is_gate_wise_context(strategy_type)
        if not gate_wise_active:
            gate_wise_active = bool(strategy_metadata.get("gate_wise_override_applied"))

    if not gate_wise_active:
        effective_compare = current_penetration or effective_base
        if effective_compare:
            compare_filters_candidate_unsuff = normalize_penetration_values(effective_compare)
            if tag_active:
                if is_combined_penetration(effective_compare):
                    compare_components = normalize_penetration_components(split_penetration(effective_compare))
                else:
                    normalized_compare = normalize_penetration(effective_compare)
                    compare_components = [normalized_compare] if normalized_compare else []
                compare_filters_candidate = build_tag_qualified_tokens(
                    compare_components or compare_filters_candidate_unsuff,
                    tag_name,
                )
            else:
                compare_filters_candidate = (
                    normalize_with_sub_type(effective_compare, normalized_sub_type)
                    if sub_type_active
                    else compare_filters_candidate_unsuff
                )
            if compare_filters_candidate:
                compare_filters = compare_filters_candidate
                compare_filters_unsuffixed = compare_filters_candidate_unsuff
            else:
                compare_filters = [str(effective_compare).strip()]
                compare_filters_unsuffixed = compare_filters
        else:
            compare_filters = base_filters
            compare_filters_unsuffixed = base_filters_unsuffixed
    else:
        effective_compare = effective_base

    def _build_component_filters(raw_penetration: Optional[str]) -> List[Dict[str, Any]]:
        if not raw_penetration:
            return []

        cleaned_penetration = _strip_sub_type_suffixes(raw_penetration, normalized_sub_type)
        cleaned_penetration = _strip_all_known_tag_suffixes(cleaned_penetration)
        component_source = cleaned_penetration or raw_penetration

        if is_combined_penetration(component_source):
            raw_components = split_penetration(component_source)
        else:
            raw_components = [component_source]

        components: List[Dict[str, Any]] = []
        for raw_component in raw_components:
            raw_value = str(raw_component).strip()
            if not raw_value:
                continue
            normalized_value = normalize_penetration(raw_value)
            if tag_active:
                filters = build_tag_qualified_tokens([normalized_value], tag_name)
                if not filters:
                    filters = normalize_penetration_values(raw_value)
            elif sub_type_active:
                filters = build_suffixed_tokens([normalized_value], normalized_sub_type)
            else:
                filters = normalize_penetration_values(raw_value)
            components.append(
                {
                    "raw": raw_value,
                    "normalized": normalized_value,
                    "filters": filters,
                    "sub_type": normalized_sub_type,
                    "tag_type": tag_name,
                }
            )
        return components

    base_component_filters = _build_component_filters(effective_base)
    compare_component_filters = _build_component_filters(effective_compare)

    run_id = vtc_entry.get("run_id") if isinstance(vtc_entry, dict) else None

    limit_token = tag_name if tag_active else normalized_sub_type

    base_filters, base_truncated, base_original_count = _apply_subtype_token_limit(
        base_filters,
        limit_token,
        run_id,
        "base",
    )
    compare_filters, compare_truncated, compare_original_count = _apply_subtype_token_limit(
        compare_filters,
        limit_token,
        run_id,
        "compare",
    )

    if isinstance(vtc_entry, dict):
        vtc_entry["_resolved_base_penetrations"] = list(base_filters)
        vtc_entry["_resolved_compare_penetrations"] = list(compare_filters)
        vtc_entry["_penetration_sub_type_active"] = sub_type_active
        vtc_entry["_penetration_tag_active"] = tag_active
        if normalized_sub_type:
            vtc_entry["_penetration_sub_type"] = normalized_sub_type
        if tag_name:
            vtc_entry["_penetration_tag_type"] = tag_name

    subtype_token_union = _dedupe_preserve_order(list(base_filters) + list(compare_filters)) if (sub_type_active or tag_active) else []
    subtype_token_count = len(subtype_token_union)
    truncated = base_truncated or compare_truncated

    if tag_active:
        log_operation(
            "PENETRATION_TAG_QUALIFICATION",
            details={
                "run_id": run_id,
                "tag_name": tag_name,
                "tag_active": True,
                "base_penetration_raw": base_penetration,
                "current_penetration_raw": current_penetration,
                "effective_base": effective_base,
                "effective_compare": effective_compare,
                "base_filters": list(base_filters),
                "compare_filters": list(compare_filters),
                "token_count": subtype_token_count,
                "tokens_truncated": truncated,
                "tag_config_available": is_tag_type_config_available(),
            },
            status="info",
        )

    if sub_type_active:
        log_operation(
            "PENETRATION_SUBTYPE_RESOLUTION",
            details={
                "run_id": run_id,
                "base_penetration_raw": base_penetration,
                "current_penetration_raw": current_penetration,
                "effective_base": effective_base,
                "effective_compare": effective_compare,
                "sub_type": normalized_sub_type,
                "tokens": subtype_token_union,
                "token_count": subtype_token_count,
                "base_token_count": base_original_count,
                "compare_token_count": compare_original_count,
                "token_limit": _SUBTYPE_MAX_TOKENS,
                "tokens_truncated": truncated,
                "subtype_config_available": is_sub_type_config_available(),
            },
            status="info",
        )
        log_operation(
            "penetration_filters_built",
            details={
                "run_id": run_id,
                "sub_type": normalized_sub_type,
                "sub_type_active": True,
                "subtype_strict_mode": True,
                "base_filters": list(base_filters),
                "compare_filters": list(compare_filters),
                "token_count": subtype_token_count,
                "tokens_truncated": truncated,
            },
            status="info",
        )

    return {
        "base_filters": base_filters,
        "compare_filters": compare_filters,
        "effective_base_penetration": effective_base,
        "effective_compare_penetration": effective_compare,
        "sub_type_name": normalized_sub_type,
        "sub_type_active": sub_type_active,
        "tag_name": tag_name,
        "tag_active": tag_active,
        "sub_type_token_count": subtype_token_count,
        "sub_type_tokens": subtype_token_union,
        "sub_type_tokens_truncated": truncated,
        "base_filters_unsuffixed": base_filters_unsuffixed,
        "compare_filters_unsuffixed": compare_filters_unsuffixed,
        "base_component_filters": base_component_filters,
        "compare_component_filters": compare_component_filters,
    }


def get_component_filter_sequence(
    context: Optional[Dict[str, Any]],
    key: str,
    fallback_penetration: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return component filter metadata sequence, computing it when missing."""

    if not key:
        return []

    context = context or {}
    existing = context.get(key)
    if isinstance(existing, list) and existing:
        return existing

    raw_penetration = fallback_penetration or context.get("effective_base_penetration")
    if not raw_penetration:
        return []

    normalized_sub_type = normalize_sub_type(context.get("sub_type_name"))
    tag_name = normalize_tag_type(context.get("tag_name")) if isinstance(context, dict) else None

    cleaned_penetration = _strip_sub_type_suffixes(raw_penetration, normalized_sub_type)
    cleaned_penetration = _strip_all_known_tag_suffixes(cleaned_penetration)
    component_source = cleaned_penetration or raw_penetration

    if is_combined_penetration(component_source):
        raw_components = split_penetration(component_source)
    else:
        raw_components = [component_source]

    sequence: List[Dict[str, Any]] = []
    for raw_component in raw_components:
        raw_value = str(raw_component).strip()
        if not raw_value:
            continue
        normalized_value = normalize_penetration(raw_value)
        if tag_name:
            filters = build_tag_qualified_tokens([normalized_value], tag_name)
        else:
            filters = normalize_with_sub_type(raw_value, normalized_sub_type)
        label = next((f for f in filters if f and f.lower() == f), filters[0] if filters else normalized_value)
        sequence.append(
            {
                "raw": raw_value,
                "normalized": normalized_value,
                "label": label,
                "filters": filters,
                "sub_type": normalized_sub_type,
                "tag_type": tag_name,
            }
        )

    if isinstance(context, dict):
        context[key] = sequence

    return sequence


def get_penetration_match_values(
    vtc_entry: Optional[Dict[str, Any]],
    context: str = "base",
    fallback: Optional[Union[str, Iterable[str]]] = None,
) -> List[str]:
    """Return normalized penetration tokens for dataframe filtering."""

    resolved: List[str] = []
    context_lower = (context or "").strip().lower()

    if isinstance(vtc_entry, dict):
        if context_lower == "compare":
            resolved = list(vtc_entry.get("_resolved_compare_penetrations") or [])
            raw_value = vtc_entry.get("current_penetration")
        else:
            resolved = list(vtc_entry.get("_resolved_base_penetrations") or [])
            raw_value = vtc_entry.get("base_penetration")

        if not resolved and raw_value:
            resolved = normalize_with_sub_type(
                raw_value,
                normalize_sub_type(vtc_entry.get("sub_type_name")),
            )

    if not resolved and fallback is not None:
        resolved = normalize_with_sub_type(fallback, None)

    return expand_penetration_filters(resolved)


def filter_by_penetration(
    data: Optional[pd.DataFrame],
    allowed_groups: Optional[Iterable[Any]],
    partner_normalized: Optional[str] = None,
    column: str = "xconf_group",
) -> pd.DataFrame:
    """Return a DataFrame filtered by partner and allowed penetration groups.

    The function copies the input frame, normalizes the penetration column via
    ``normalize_xconf_value`` to ensure numeric values are mapped to
    ``general_population``, and filters against the expanded whitelist produced
    by :func:`expand_penetration_filters`.
    """

    if data is None or data.empty:
        return pd.DataFrame() if data is None else data.copy()

    filtered = data.copy()

    if partner_normalized and "partner" in filtered.columns:
        partner_series = filtered["partner"].astype(str).str.lower()
        filtered = filtered[partner_series == partner_normalized]

    expanded = expand_penetration_filters(allowed_groups)

    if expanded and column in filtered.columns:
        normalized_series = filtered[column].apply(normalize_xconf_value)
        mask = normalized_series.isin(expanded)
        filtered = filtered[mask]
        if filtered.empty:
            logger.warning(
                "Penetration filtering produced zero matches",
                extra={
                    "allowed_groups_count": len(expanded),
                    "column": column,
                    "allowed_groups": sorted(expanded),
                    "partner": partner_normalized,
                },
            )

    return filtered


def _is_gate_wise_context(comparison_type: Optional[str]) -> bool:
    return bool(comparison_type and comparison_type.strip().lower() == 'gate wise comparison')


def determine_effective_base_penetration(
    base_penetration: Optional[str],
    current_penetration: Optional[str],
    comparison_type: Optional[str]
) -> Optional[str]:
    """Return the raw base penetration respecting Gate Wise overrides."""

    if not base_penetration and not current_penetration:
        return base_penetration

    if _is_gate_wise_context(comparison_type) and current_penetration and not is_numeric_penetration(current_penetration):
        # Override when base is numeric or normalizes to general_population (e.g., LKG)
        if not base_penetration or is_numeric_penetration(base_penetration):
            return current_penetration

        normalized_base = normalize_penetration(base_penetration)
        if normalized_base == 'general_population':
            return current_penetration

    return base_penetration


def normalize_base_penetration(
    base_penetration: Optional[str],
    current_penetration: Optional[str] = None,
    comparison_type: Optional[str] = None
) -> str:
    """Normalize base penetration with Gate Wise override when appropriate."""

    effective_base = determine_effective_base_penetration(base_penetration, current_penetration, comparison_type)
    if not effective_base:
        return ''
    return normalize_penetration(effective_base)


def normalize_base_penetration_components(
    base_penetration: Optional[str],
    current_penetration: Optional[str] = None,
    comparison_type: Optional[str] = None
) -> List[str]:
    """Return normalized components for the effective base penetration."""

    effective_base = determine_effective_base_penetration(base_penetration, current_penetration, comparison_type)
    if not effective_base:
        return []

    if is_combined_penetration(effective_base):
        components = split_penetration(effective_base)
        return normalize_penetration_components(components)

    return [normalize_penetration(effective_base)]


def resolve_xconf_group_from_vtc(vtc_entry: Dict[str, Any]) -> str:
    """Return normalized xconf_group using VTC penetration context."""

    base_penetration = vtc_entry.get('base_penetration') if vtc_entry else None
    current_penetration = vtc_entry.get('current_penetration') if vtc_entry else None
    comparison_type = vtc_entry.get('comparison_type') if vtc_entry else None

    normalized = normalize_base_penetration(base_penetration, current_penetration, comparison_type)
    return normalized or 'unknown'


def apply_gate_wise_override(vtc_entry: Dict[str, Any]) -> bool:
    """Mutate VTC entry to apply Gate Wise override to base_penetration.

    Returns True when an override is applied so callers can track analytics/logging.
    """

    if not isinstance(vtc_entry, dict):
        return False

    base_penetration = vtc_entry.get('base_penetration')
    current_penetration = vtc_entry.get('current_penetration')
    comparison_type = vtc_entry.get('comparison_type')

    effective_base = determine_effective_base_penetration(base_penetration, current_penetration, comparison_type)

    if effective_base and effective_base != base_penetration:
        vtc_entry['_original_base_penetration'] = base_penetration
        vtc_entry['_gate_wise_override_applied'] = True
        vtc_entry['base_penetration'] = effective_base

        normalized_group = normalize_penetration(effective_base)
        logger.info(
            "[GATE_WISE] Override applied: base '%s' → '%s' (current='%s', comparison_type='%s', run_id='%s')",
            base_penetration,
            effective_base,
            current_penetration,
            comparison_type,
            vtc_entry.get('run_id', 'unknown')
        )
        logger.info(
            "[GATE_WISE] Effective penetration normalized to '%s' for run '%s'",
            normalized_group,
            vtc_entry.get('run_id', 'unknown')
        )
        return True

    # Clear flag if previously set but override not needed this time
    if '_gate_wise_override_applied' in vtc_entry:
        vtc_entry.pop('_gate_wise_override_applied', None)

    if _is_gate_wise_context(comparison_type):
        # Commented out - too verbose, enable for debugging if needed
        # logger.debug(
        #     "[GATE_WISE] No override needed for base '%s' (current='%s', run_id='%s')",
        #     base_penetration,
        #     current_penetration,
        #     vtc_entry.get('run_id', 'unknown')
        # )
        pass

    return False


def _normalize_version_token(value: Optional[Any]) -> Optional[str]:
    if value is None:
        return None
    token = str(value).strip()
    return token if token else None


def _collect_version_candidates(vtc_entry: Dict[str, Any], keys: Iterable[str]) -> Set[str]:
    candidates: Set[str] = set()
    for key in keys:
        raw_value = vtc_entry.get(key)
        normalized = _normalize_version_token(raw_value)
        if not normalized:
            continue
        candidates.add(normalized.lower())
        if " + " in normalized:
            parts = [part.strip() for part in normalized.split("+")]
            candidates.update(part.lower() for part in parts if part)
    return candidates


def determine_version_type(version: Optional[Any], vtc_entry: Optional[Dict[str, Any]]) -> str:
    """Infer whether a version token belongs to the base or compare side of a VTC."""

    token = _normalize_version_token(version)
    if not token or not isinstance(vtc_entry, dict):
        return "unknown"

    token_lower = token.lower()

    base_candidates = _collect_version_candidates(
        vtc_entry,
        (
            "base_version",
            "lkg_version",
            "lkg_version_name",
            "baseline_version",
            "base_version_name",
        ),
    )

    compare_candidates = _collect_version_candidates(
        vtc_entry,
        (
            "compare_version",
            "version_to_compare",
            "current_version",
            "compare_version_name",
        ),
    )

    if token_lower in base_candidates and token_lower not in compare_candidates:
        return "base"
    if token_lower in compare_candidates and token_lower not in base_candidates:
        return "compare"

    # When token exists in both sets (e.g., identical versions), respect explicit match priority
    if token_lower in base_candidates:
        return "base"
    if token_lower in compare_candidates:
        return "compare"

    return "unknown"


def _resolve_vtc_total_devices(vtc_entry: Optional[Dict[str, Any]], version_type: str) -> Optional[int]:
    if not isinstance(vtc_entry, dict):
        return None

    key_preferences = {
        "base": (
            "base_total_device_count",
            "base_total_devices",
            "base_total_count",
            "baseline_total_devices",
        ),
        "compare": (
            "compare_total_device_count",
            "compare_total_devices",
            "compare_total_count",
            "current_total_devices",
        ),
    }

    for key in key_preferences.get(version_type, ()):  # type: ignore[arg-type]
        value = vtc_entry.get(key)
        if value is None or value == "":
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue

    return None


def _extract_sample_version(df: pd.DataFrame) -> Optional[str]:
    if df.empty:
        return None

    column_candidates = (
        "all_fields",
        "version",
        "image_name",
        "attributes.imageName",
        "attributes.version",
    )

    for column in column_candidates:
        if column in df.columns and not df[column].empty:
            value = df[column].iloc[0]
            normalized = _normalize_version_token(value)
            if normalized:
                return normalized

        if column.startswith("attributes.") and "attributes" in df.columns:
            attr_key = column.split(".", 1)[1]
            for attrs in df["attributes"]:
                if isinstance(attrs, dict):
                    normalized = _normalize_version_token(attrs.get(attr_key))
                    if normalized:
                        return normalized

    return None


def tag_dataframe_with_version_info(
    dataframe: pd.DataFrame,
    vtc_entry: Optional[Dict[str, Any]],
    *,
    data_source: Optional[str] = None,
    version_hint: Optional[str] = None,
    run_id: Optional[str] = None,
) -> pd.DataFrame:
    """Attach version metadata to a DataFrame for downstream aggregation."""

    if dataframe is None or dataframe.empty:
        return dataframe if dataframe is None else dataframe.copy()

    tagged = dataframe.copy()

    resolved_version_type = (version_hint or "").strip().lower()
    if resolved_version_type not in {"base", "compare"}:
        sample_version = _extract_sample_version(tagged)
        inferred_type = determine_version_type(sample_version, vtc_entry)
        if inferred_type != "unknown":
            resolved_version_type = inferred_type

    if resolved_version_type not in {"base", "compare"}:
        resolved_version_type = "unknown"

    tagged["_version_type"] = resolved_version_type

    effective_run_id = run_id
    if not effective_run_id and isinstance(vtc_entry, dict):
        effective_run_id = _normalize_version_token(vtc_entry.get("run_id"))

    if effective_run_id and "run_id" not in tagged.columns:
        tagged["run_id"] = effective_run_id

    vtc_total = _resolve_vtc_total_devices(vtc_entry, resolved_version_type)
    if vtc_total is not None:
        tagged["_vtc_total_devices"] = vtc_total
        tagged["_vtc_total_devices_used"] = vtc_total

    effective_source = data_source or (
        resolved_version_type if resolved_version_type in {"base", "compare"} else None
    )
    tagged["_data_source"] = effective_source or "unknown"

    return tagged
