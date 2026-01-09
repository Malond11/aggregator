"""
Penetration aggregator for handling combined penetration groups.

This module provides functions to aggregate results from multiple penetration
components when processing combined penetration strings (e.g., "I1_I2_PP1_PP2").
It aggregates metrics by:
- Summing device_reported counts across all components that provided data
- Averaging percentage-based metrics (metrics_average) by contributing component groups
- Tracking which component groups contributed to the aggregated result
"""

import copy
import logging
import pandas as pd
import numpy as np
from typing import Dict, List, Any, Optional, Set, Iterable

# Setup logger
logger = logging.getLogger(__name__)


SUM_METRIC_KEYS: Set[str] = {
    "device_reported",
    "total_reported",
    "metrics_sum",
    "total_device_count",
    "count",
    "reported_count",
    "device_count",
}

AVG_METRIC_KEYS: Set[str] = {
    "metrics_average",
    "metrics_percentage",
    "percentage",
    "affected_percentage",
    "metrics_25_percentile",
    "metrics_50_percentile",
    "metrics_75_percentile",
    "metrics_90_percentile",
    "metrics_95_percentile",
    "metrics_99_percentile",
}

LEVEL_KEYS: List[str] = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]


def _extract_level_key(entry: Dict[str, Any]) -> str:
    for candidate in ("parameter", "metric_path", "marker", "code", "id"):
        if candidate in entry and entry[candidate] is not None:
            return str(entry[candidate])
    return str(entry)


def _create_accumulator(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "template": copy.deepcopy(entry),
        "sum_metrics": {},
        "avg_metrics": {},
        "component_groups": set(),
        "nested": {},
    }


def _merge_sum_metric(
    accumulator: Dict[str, Any], key: str, value: Optional[float]
) -> None:
    if value is None:
        return
    accumulator["sum_metrics"][key] = accumulator["sum_metrics"].get(key, 0) + value


def _merge_avg_metric(
    accumulator: Dict[str, Any], key: str, value: Optional[float]
) -> None:
    if value is None:
        return
    accumulator.setdefault("avg_metrics", {}).setdefault(key, []).append(value)


def _accumulate_entry(
    accumulator: Dict[str, Any], entry: Dict[str, Any], group_identifier: str
) -> None:
    metrics = entry.get("metrics", {}) or {}

    for key in SUM_METRIC_KEYS:
        if key in metrics:
            _merge_sum_metric(accumulator, key, metrics.get(key))

    for key in AVG_METRIC_KEYS:
        if key in metrics:
            _merge_avg_metric(accumulator, key, metrics.get(key))

    template_metrics = accumulator["template"].setdefault("metrics", {})
    for key, value in metrics.items():
        if key not in SUM_METRIC_KEYS and key not in AVG_METRIC_KEYS:
            template_metrics.setdefault(key, value)

    if group_identifier:
        accumulator["component_groups"].add(group_identifier)

    for level_name in LEVEL_KEYS:
        level_entries = entry.get(level_name)
        if not level_entries:
            continue

        nested_store = accumulator["nested"].setdefault(level_name, {})
        for nested_entry in level_entries:
            nested_key = _extract_level_key(nested_entry)
            nested_acc = nested_store.setdefault(
                nested_key, _create_accumulator(nested_entry)
            )
            _accumulate_entry(nested_acc, nested_entry, group_identifier)


def _finalize_accumulator(accumulator: Dict[str, Any]) -> Dict[str, Any]:
    template = copy.deepcopy(accumulator.get("template", {}))
    metrics = template.setdefault("metrics", {})

    for key, total in accumulator.get("sum_metrics", {}).items():
        metrics[key] = total

    for key, values in accumulator.get("avg_metrics", {}).items():
        if not values:
            continue
        metrics[key] = sum(values) / len(values)

    component_groups: Set[str] = accumulator.get("component_groups", set())
    if component_groups:
        sorted_groups = sorted(component_groups)
        template["_component_groups"] = sorted_groups
        template["_component_hits"] = len(sorted_groups)
        metrics["_component_groups"] = sorted_groups
        metrics["_component_hits"] = len(sorted_groups)

    for level_name, nested_store in accumulator.get("nested", {}).items():
        finalized_entries = [
            _finalize_accumulator(nested_acc) for nested_acc in nested_store.values()
        ]
        template[level_name] = finalized_entries

    return template


def aggregate_penetration_results(
    results: List[Dict[str, Any]],
    *,
    feature_name: Optional[str] = None,
    vtc_total_devices: Optional[int] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Aggregate metrics from multiple penetration component results.

    This function takes a list of daily_metrics results (one for each penetration
    component) and aggregates them by:
    - Summing device_reported counts for each error code across all components
    - Averaging metrics_average values by contributing component groups

    Args:
        results (List[Dict]): List of daily_metrics documents, each containing
                             parameters with error codes and their metrics

    Args:
        results: Daily-metrics style documents (one per component) to aggregate.
        feature_name: Optional feature label for logging context.
        vtc_total_devices: Optional total device count (unused for document aggregation,
            retained for API parity with aggregate_penetration_metrics).

    Returns:
        Dict[str, Dict]: Aggregated result with summed device counts and
                        averaged percentage values per error code

    Example:
        Input: [
            {"parameters": {"ERROR1": {"metrics": {"device_reported": 50, "metrics_average": 50}}}},
            {"parameters": {"ERROR1": {"metrics": {"device_reported": 100, "metrics_average": 100}}}}
        ]
        Output: {"ERROR1": {"metrics": {"device_reported": 150, "metrics_average": 75}}}
    """
    feature_log = f"[{feature_name}] " if feature_name else ""

    if not results:
        # Commented out - too verbose, enable for debugging if needed
        # logger.debug(f"{feature_log}No results to aggregate")
        return {}

    error_accumulators: Dict[str, Dict[str, Any]] = {}

    for idx, result in enumerate(results):
        if not result:
            # Commented out - too verbose, enable for debugging if needed
            # logger.debug(f"{feature_log}Skipping empty result at index {idx}")
            continue

        # Extract parameters section which contains error codes
        parameters = result.get("parameters", {})

        if not parameters:
            # Commented out - too verbose, enable for debugging if needed
            # logger.debug(f"{feature_log}No parameters found in result at index {idx}")
            continue

        # Process each error code in the parameters
        group_identifier = result.get("xconf_group")
        if not group_identifier:
            attributes = result.get("attributes") or {}
            group_identifier = attributes.get("penetration") or f"component_{idx}"

        group_identifier = str(group_identifier)

        for error_code, error_data in parameters.items():
            accumulator = error_accumulators.setdefault(
                error_code, _create_accumulator(error_data)
            )
            _accumulate_entry(accumulator, error_data, group_identifier)

    aggregated: Dict[str, Dict[str, Any]] = {}
    total_devices = 0

    for error_code, accumulator in error_accumulators.items():
        aggregated_entry = _finalize_accumulator(accumulator)
        aggregated[error_code] = aggregated_entry
        metrics = aggregated_entry.get("metrics", {})
        total_devices += metrics.get("device_reported", 0)

    logger.info(
        f"{feature_log}Aggregation complete: {len(aggregated)} error codes, "
        f"{total_devices} total affected devices across {len(results)} components"
    )

    return aggregated


def aggregate_penetration_metrics(
    component_dataframes: List[pd.DataFrame],
    vtc_total_devices: int,
    marker_col: str = None,
    feature_name: str = None,
) -> pd.DataFrame:
    """
    Aggregate metrics from multiple penetration components with correct percentage calculation.

    This function is the centralized solution for handling combined penetrations across
    all ATA features. It ensures correct percentage calculation for combined groups.

    Args:
        component_dataframes: List of DataFrames, one per penetration component
        vtc_total_devices: Total device count from VTC for percentage calculation
        marker_col: Column name containing markers (auto-detect if None)
        feature_name: Name of the feature for logging (optional)

    Returns:
        DataFrame with aggregated metrics. device_reported is summed across contributing
        component groups, while percentage/average fields are averaged using the same groups.

    Example:
        For "EMP2_I2_PP2":
        - EMP2 data: 50 devices, 5.0% metrics_average
        - I2 data: 100 devices, 10.0% metrics_average
        - PP2 data: 30 devices, 3.0% metrics_average
        Result: device_reported=180 (summed), metrics_average=6.0% (averaged)
    """
    if not component_dataframes:
        logger.warning("No component dataframes provided for aggregation")
        return pd.DataFrame()

    if vtc_total_devices <= 0:
        logger.error(f"Invalid vtc_total_devices: {vtc_total_devices}")
        return pd.DataFrame()

    feature_log = f"[{feature_name}] " if feature_name else ""
    logger.info(
        f"{feature_log}Aggregating {len(component_dataframes)} component DataFrames"
    )

    processed_frames: List[pd.DataFrame] = []

    for idx, df in enumerate(component_dataframes):
        if df is None or df.empty:
            continue
        frame = df.copy()
        if "xconf_group" in frame.columns:
            frame.loc[:, "__component_group"] = frame["xconf_group"].fillna(
                f"component_{idx}"
            )
        else:
            frame.loc[:, "__component_group"] = f"component_{idx}"
        processed_frames.append(frame)

    if not processed_frames:
        logger.warning("No non-empty component dataframes provided for aggregation")
        return pd.DataFrame()

    # Concatenate all component DataFrames
    aggregated_df = pd.concat(processed_frames, ignore_index=True)

    # Auto-detect marker column if not provided
    if not marker_col:
        for col in ["metric_path", "parameter", "marker", "code"]:
            if col in aggregated_df.columns:
                marker_col = col
                # Commented out - too verbose, enable for debugging if needed
                # logger.debug(f"{feature_log}Auto-detected marker column: {marker_col}")
                break

    if not marker_col:
        logger.error(f"{feature_log}Could not find marker column in DataFrame")
        return aggregated_df

    # Find device count column
    count_col = None
    for col in ["device_reported", "count", "reported_count", "device_count"]:
        if col in aggregated_df.columns:
            count_col = col
            # Commented out - too verbose, enable for debugging if needed
            # logger.debug(f"{feature_log}Using count column: {count_col}")
            break

    if not count_col:
        logger.warning(
            f"{feature_log}No device count column found, returning concatenated data"
        )
        return aggregated_df

    # Determine additional grouping columns (preserve temporal granularity)
    temporal_columns: List[str] = []
    for candidate in ["metrics_date", "insert_day", "metrics_day"]:
        if candidate in aggregated_df.columns:
            temporal_columns.append(candidate)

    # Preserve version-identifying columns so base/compare data stay separate
    identity_columns: List[str] = []
    for candidate in [
        "version",
        "all_fields",
        "attributes.imageName",
        "attributes.version",
    ]:
        if candidate in aggregated_df.columns:
            identity_columns.append(candidate)

    # Group by marker, temporal columns, and any additional unique identifiers that should not be averaged
    result_rows: List[pd.Series] = []
    unique_markers: Set[str] = set()

    group_columns: List[str] = [marker_col]
    for column in temporal_columns + identity_columns:
        if column not in group_columns:
            group_columns.append(column)

    grouped = aggregated_df.groupby(group_columns, dropna=False, sort=False)

    for group_keys, marker_data in grouped:
        marker_name = marker_data.iloc[0][marker_col]

        component_groups = (
            [str(value) for value in marker_data["__component_group"].unique()]
            if "__component_group" in marker_data.columns
            else []
        )
        group_hits = len(component_groups)
        if group_hits == 0:
            # Commented out - too verbose, enable for debugging if needed
            # logger.debug(
            #     f"{feature_log}Marker '{marker_name}' group {group_keys} has no component groups, skipping aggregation"
            # )
            continue

        total_device_sum = marker_data[count_col].sum()

        aggregated_row = marker_data.iloc[0].copy()
        aggregated_row[count_col] = total_device_sum

        if "all_fields" in marker_data.columns:
            all_fields_values = marker_data["all_fields"].value_counts()
            if not all_fields_values.empty:
                aggregated_row["all_fields"] = all_fields_values.index[0]

        percentage_columns = [
            "metrics_average",
            "metrics_percentage",
            "percentage",
            "affected_percentage",
        ]
        for perc_col in percentage_columns:
            if perc_col in marker_data.columns and perc_col in aggregated_row.index:
                values = marker_data[perc_col].dropna()
                aggregated_row[perc_col] = (
                    values.sum() / group_hits if not values.empty else np.nan
                )

        percentile_columns = [
            "metrics_25_percentile",
            "metrics_50_percentile",
            "metrics_75_percentile",
            "metrics_90_percentile",
            "metrics_95_percentile",
            "metrics_99_percentile",
        ]
        for pct_col in percentile_columns:
            if pct_col in marker_data.columns and pct_col in aggregated_row.index:
                pct_values = marker_data[pct_col].dropna()
                aggregated_row[pct_col] = (
                    pct_values.sum() / group_hits if not pct_values.empty else np.nan
                )

        for sum_candidate in ["total_reported", "reported_count", "device_count", "count"]:
            if (
                sum_candidate in marker_data.columns
                and sum_candidate in aggregated_row.index
            ):
                aggregated_row[sum_candidate] = marker_data[sum_candidate].sum()

        aggregated_row["_component_hits"] = group_hits
        aggregated_row["_component_groups"] = sorted(component_groups)

        if "xconf_group" in aggregated_row.index:
            aggregated_row["xconf_group"] = (
                "_".join(sorted(set(component_groups)))
                if component_groups
                else aggregated_row["xconf_group"]
            )

        if "__component_group" in aggregated_row.index:
            aggregated_row = aggregated_row.drop(labels="__component_group")

        aggregated_row["_is_aggregated"] = True
        aggregated_row["_component_count"] = len(marker_data)

        result_rows.append(aggregated_row)
        unique_markers.add(str(marker_name))

        logger.info(
            f"{feature_log}Marker '{marker_name}': summed {total_device_sum:.4f} devices across "
            f"{group_hits} component groups"
        )

    # Create result DataFrame
    if result_rows:
        result_df = pd.DataFrame(result_rows)

        # Legacy processing expects 'all_fields' column
        if "all_fields" not in result_df.columns and "version" in result_df.columns:
            result_df.loc[:, "all_fields"] = result_df["version"]
            # Commented out - too verbose, enable for debugging if needed
            # logger.debug(
            #     f"{feature_log}Added all_fields column from version for compatibility"
            # )

        logger.info(
            f"{feature_log}Aggregation complete: {len(unique_markers)} unique markers, "
            f"{result_df[count_col].sum()} total affected devices"
        )
    else:
        result_df = pd.DataFrame()
        logger.warning(f"{feature_log}No data to aggregate")

    return result_df


def validate_aggregation_input(results: List[Dict[str, Any]]) -> bool:
    """
    Validate that the input to aggregation is properly formatted.

    Args:
        results: List of results to validate

    Returns:
        bool: True if input is valid, False otherwise
    """
    if not isinstance(results, list):
        logger.error(f"Expected list, got {type(results)}")
        return False

    for idx, result in enumerate(results):
        if not isinstance(result, dict):
            logger.error(f"Result at index {idx} is not a dict: {type(result)}")
            return False

        if "parameters" not in result:
            logger.warning(f"Result at index {idx} missing 'parameters' key")
            # This is a warning, not an error - empty results are valid

    return True
