"""
Data fetcher with query optimization and monitoring
Key features:
- Optimized batch queries
- Date-based query optimization for DocumentDB
- Automatic data transformation to pandas DataFrames
- Query result caching (optional)
"""

import hashlib
import json
import logging
import os
from typing import Any, Dict, List, Optional, Sequence, Set, Union

import pandas as pd

from src.utils.logger import is_debug_enabled, log_operation, logger

from ..observability.performance_profiler import profile_operation
from ..orchestration.penetration_utils import (
    is_sub_type_sequence,
    is_sub_type_token,
    is_subtype_strict,
    is_tag_qualified_token,
    normalize_penetration,
    normalize_penetration_components,
    normalize_penetration_values,
)


class PenetrationFilterResolutionError(ValueError):
    """Raised when penetration filters cannot be resolved into xconf query tokens."""


class DataFetcher:
    """Enhanced data fetcher with monitoring, error handling, and optional caching"""

    def __init__(self, connection_manager: Any, enable_cache: bool = False) -> None:
        self.connection_manager = connection_manager
        self.logger = logger  # Use PowerTools logger
        self.query_counter = 0  # For observability
        self.query_duration_sum = 0.0  # For observability
        self.enable_cache = enable_cache
        self._cache = {}  # Simple in-memory cache
        self._last_fetch_summary = {}  # Store last fetch summary for workflow aggregation

    @staticmethod
    def _expand_penetration_query_values(
        penetrations: Optional[Union[str, Sequence[Any]]],
    ) -> List[str]:
        """Return normalized penetration tokens suitable for query construction."""
        if penetrations is None:
            return []

        if isinstance(penetrations, (list, tuple, set)):
            candidates = penetrations
        else:
            candidates = [penetrations]

        expanded: List[str] = []
        seen: Set[str] = set()

        for candidate in candidates:
            for token in normalize_penetration_values(candidate):
                if token in seen:
                    continue
                seen.add(token)
                expanded.append(token)

        return expanded

    @staticmethod
    def _collect_tag_tokens(values: Optional[Union[str, Sequence[Any]]]) -> List[str]:
        """Return unique tag-qualified tokens while preserving original case."""

        if values is None:
            return []

        if isinstance(values, (list, tuple, set)):
            candidates = values
        else:
            candidates = [values]

        collected: List[str] = []
        seen: Set[str] = set()

        for candidate in candidates:
            if candidate is None:
                continue
            token_str = str(candidate).strip()
            if not token_str:
                continue
            if is_tag_qualified_token(token_str) and token_str not in seen:
                seen.add(token_str)
                collected.append(token_str)

        return collected

    def _inject_penetration_filter(
        self,
        base_query: Dict[str, Any],
        effective_penetration: Optional[Union[str, Sequence[Any]]],
        *,
        context: str,
        run_id: Optional[Union[str, Sequence[Any]]] = None,
    ) -> bool:
        """Attach xconf_group filter to a query or raise when tokens cannot be resolved."""

        if effective_penetration is None:
            return False

        tag_tokens = self._collect_tag_tokens(effective_penetration)
        subtype_strict_mode = is_subtype_strict()
        tokens: List[str] = []

        if tag_tokens:
            tokens = tag_tokens
        elif isinstance(effective_penetration, (list, tuple, set)):
            cleaned = [
                str(token).strip()
                for token in effective_penetration
                if token is not None and str(token).strip()
            ]
            if cleaned:
                if subtype_strict_mode and is_sub_type_sequence(cleaned):
                    seen: List[str] = []
                    seen_set: Set[str] = set()
                    for token in cleaned:
                        if token not in seen_set:
                            seen.append(token)
                            seen_set.add(token)
                    tokens = seen
                else:
                    tokens = normalize_penetration_components(cleaned)
        else:
            token_str = str(effective_penetration).strip()
            if token_str:
                if subtype_strict_mode and is_sub_type_token(token_str):
                    tokens = [token_str]
                else:
                    normalized = normalize_penetration(token_str)
                    if normalized:
                        tokens = [normalized]

        tokens = [token for token in tokens if token]

        if not tokens:
            details = self._enrich_details_with_run_id(
                {
                    "context": context,
                    "penetration_input": effective_penetration,
                    "message": "Penetration filters resolved to zero tokens",
                },
                run_id,
            )
            log_operation(
                "PENETRATION_FILTER_RESOLUTION_FAILED",
                details=details,
                status="warning",
            )
            raise PenetrationFilterResolutionError(
                f"Penetration filters unresolved for {context}"
            )

        if len(tokens) == 1:
            base_query["xconf_group"] = tokens[0]
        else:
            base_query["xconf_group"] = {"$in": tokens}

        return True

    def get_last_fetch_summary(self) -> Dict[str, Any]:
        """Retrieve the last fetch operation summary for workflow aggregation."""
        return self._last_fetch_summary.copy()

    def _log_query_context(
        self,
        operation: str,
        input_params: dict,
        processed_query: dict,
        collection_info: dict,
        date_transformations: dict = None,
        execution_results: dict = None,
        status: str = "info",
        is_summary: bool = False,
        run_id: Optional[Union[str, Sequence[Any]]] = None,
    ) -> None:
        """
        Unified query logging function to provide comprehensive context for MongoDB operations

        Args:
            is_summary: If True, always log at INFO level. If False, only log at DEBUG level.
        """
        import json as debug_json

        from src.utils.logger import log_operation, logger

        # Only log summaries at INFO level, individual operations at DEBUG
        if not is_summary and not is_debug_enabled():
            return

        log_entry = {
            "operation": operation,
            "database_context": collection_info,
            "input_parameters": input_params,
            "processed_query": processed_query,
        }

        if date_transformations:
            log_entry["date_transformations"] = date_transformations

        if execution_results:
            log_entry["execution_results"] = execution_results

        log_entry = self._enrich_details_with_run_id(log_entry, run_id)

        # Use INFO for summaries, DEBUG for individual operations
        log_status = status if is_summary else "debug"

        log_operation(
            f"🔍 MONGODB {operation.upper()}", details=log_entry, status=log_status
        )

    def _make_cache_key(self, **kwargs: Any) -> str:
        # Create a hashable key from query parameters
        key_str = json.dumps(kwargs, sort_keys=True, default=str)
        return hashlib.sha256(key_str.encode()).hexdigest()

    def _format_run_id_for_logging(
        self, run_id: Optional[Union[str, Sequence[Any]]]
    ) -> Optional[Union[str, List[str]]]:
        """Normalize run_id values for structured logging."""
        if run_id is None:
            return None
        if isinstance(run_id, str):
            token = run_id.strip()
            return token or None
        if isinstance(run_id, Sequence):
            formatted: List[str] = []
            for value in run_id:
                if value is None:
                    continue
                token = str(value).strip()
                if token:
                    formatted.append(token)
            if not formatted:
                return None
            return formatted
        token = str(run_id).strip()
        return token or None

    def _enrich_details_with_run_id(
        self, details: Dict[str, Any], run_id: Optional[Union[str, Sequence[Any]]]
    ) -> Dict[str, Any]:
        """Attach run_id information to structured log details when available."""
        formatted = self._format_run_id_for_logging(run_id)
        if formatted is None:
            return details
        enriched = details.copy()
        enriched["run_id"] = formatted
        return enriched

    def _run_id_for_extra(
        self, run_id: Optional[Union[str, Sequence[Any]]]
    ) -> Optional[str]:
        """Return a string-friendly run_id for logger.extra usage."""
        formatted = self._format_run_id_for_logging(run_id)
        if formatted is None:
            return None
        if isinstance(formatted, list):
            return ",".join(formatted)
        return formatted

    @profile_operation("daily_metrics_fetch", metadata={"component": "data_fetcher"})
    def fetch_daily_metrics_data(
        self,
        feature: str,
        start_date: str,
        end_date: str,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        base_version: Optional[str] = None,
        penetration: Optional[
            Union[str, List[str]]
        ] = None,  # NEW: Accept single string or list
        group: Optional[str] = None,  # DEPRECATED: Keep for backward compatibility
        compare_version: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Fetch buffered data from DocumentDB daily_metrics collection (refactored path).
        Migrated from legacy logic in ProductionATAAnalyzer.
        """
        from datetime import datetime, timedelta

        import pandas as pd

        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import log_operation, logger

        cache_key = None
        if self.enable_cache:
            cache_key = self._make_cache_key(
                feature=feature,
                start_date=start_date,
                end_date=end_date,
                platform=platform,
                partner=partner,
                base_version=base_version,
                group=group,
                compare_version=compare_version,
            )
            if cache_key in self._cache:
                return self._cache[cache_key]

        # Handle backward compatibility for group parameter
        from src.utils.logger import log_operation, logger

        effective_penetration = penetration
        if effective_penetration is None and group is not None:
            log_operation(
                "DEPRECATED_GROUP_PARAMETER",
                details={
                    "message": "Using deprecated 'group' parameter. Please use 'penetration' instead.",
                    "group_value": group,
                    "caller": "fetch_daily_metrics_data",
                },
                status="warning",
            )
            effective_penetration = group

        date_candidates = []
        current_date = start_date
        while current_date <= end_date:
            date_candidates.append(current_date.strftime("%Y-%m-%d 00:00:00"))
            current_date += timedelta(days=1)

        # Log input parameters for this fetch operation
        input_params = {
            "feature": feature,
            "start_date": str(start_date),
            "end_date": str(end_date),
            "platform": platform,
            "partner": partner,
            "base_version": base_version,
            "compare_version": compare_version,
            "group": group,
            "date_range_days": len(date_candidates),
        }

        base_query = {}
        if feature is not None:
            base_query["feature"] = feature
        # Platform and partner transformations
        platform_transformation = {}
        partner_transformation = {}

        # REMOVED: rdk_type filter not needed - causes query failures
        # Platform filtering removed to allow documents with any rdk_type value
        # This fixes CIR and other features that were returning 0 documents
        platform_transformation = {
            "input": platform,
            "output": "filter_removed",
            "field": "rdk_type",
            "reason": "unnecessary_filter_causing_failures",
        }

        if partner is not None and partner.strip():
            # All features including XfinityWifi_Tonnage use attributes.partner
            base_query["attributes.partner"] = partner.lower()
            partner_transformation = {
                "input": partner,
                "output": partner.lower(),
                "field": "attributes.partner",
            }
        else:
            partner_transformation = {
                "input": partner,
                "output": "no_filter",
                "field": "attributes.partner",
            }
        # Include both base and compare versions in the query to enable complete analysis
        # Handle compound versions by splitting on " + " separator
        all_versions = []

        # Split base_version if it contains compound versions
        if base_version is not None:
            if " + " in base_version:
                base_versions = [v.strip() for v in base_version.split(" + ")]
                all_versions.extend(base_versions)
            else:
                all_versions.append(base_version)

        # Split compare_version if it contains compound versions
        if compare_version is not None:
            if " + " in compare_version:
                compare_versions = [v.strip() for v in compare_version.split(" + ")]
                # Only add versions not already in the list
                for v in compare_versions:
                    if v not in all_versions:
                        all_versions.append(v)
            else:
                if compare_version not in all_versions:
                    all_versions.append(compare_version)

        # Remove empty strings and duplicates while preserving order
        all_versions = [v for v in all_versions if v]

        if all_versions:
            if len(all_versions) == 1:
                base_query["attributes.imageName"] = all_versions[0]
            else:
                base_query["attributes.imageName"] = {"$in": all_versions}
        if effective_penetration is not None:
            try:
                self._inject_penetration_filter(
                    base_query,
                    effective_penetration,
                    context="fetch_daily_metrics_data",
                )
            except PenetrationFilterResolutionError:
                return pd.DataFrame()

        # Use connection manager to get the proper database
        collection = self.connection_manager.get_daily_metrics_collection()

        # Get database context for logging
        db_name = os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
        collection_name = "daily_metrics"
        connection_type = (
            "documentdb_production"
            if self.connection_manager.is_production
            else "mongodb_local"
        )

        collection_info = {
            "database": db_name,
            "collection": collection_name,
            "connection_type": connection_type,
        }

        # Note: Removed BASE QUERY TEMPLATE logging - this info is included in batch summary

        # Initialize batch tracking variables
        all_documents = []
        successful_dates = []
        failed_dates = []
        query_count = 0
        total_duration = 0
        daily_results = []
        empty_dates = []
        docs_per_date = {}

        # Start batch operation
        batch_start_time = datetime.now()

        for i, date_str in enumerate(date_candidates, 1):
            exact_query = base_query.copy()
            original_date = date_str
            exact_query["metrics_date"] = date_str
            query_count += 1

            # Process date fields to match working version behavior
            processed_query = process_date_fields_in_query(exact_query)

            try:
                query_start_time = datetime.now()
                cursor = collection.find(processed_query)
                try:
                    documents = list(cursor)
                finally:
                    cursor.close()  # Release connection back to pool
                query_duration = (datetime.now() - query_start_time).total_seconds()
                self.query_counter += 1
                self.query_duration_sum += query_duration
                total_duration += query_duration

                # Track daily results for summary
                date_only = date_str.split(" ")[0]
                daily_results.append(
                    {
                        "date": date_only,
                        "docs": len(documents),
                        "time_ms": round(query_duration * 1000, 1),
                    }
                )

                docs_per_date[date_only] = len(documents)

                if documents:
                    all_documents.extend(documents)
                    successful_dates.append(date_str)
                else:
                    empty_dates.append(date_only)

            except Exception as e:
                date_only = date_str.split(" ")[0]
                failed_dates.append({"date": date_only, "error": str(e)})

                # Log individual errors at WARNING level for visibility
                self.logger.warning(
                    f"Failed to fetch daily metrics for {date_only}",
                    extra={"date": date_only, "error": str(e), "feature": feature},
                )
                continue

        # Calculate data availability metrics
        full_data_days = len([r for r in daily_results if r["docs"] >= 2])
        partial_data_days = len([r for r in daily_results if 0 < r["docs"] < 2])
        no_data_days = len([r for r in daily_results if r["docs"] == 0])

        # Enhanced batch summary with consolidated statistics
        version_info = base_version or "unknown"
        if compare_version and compare_version != base_version:
            version_info = f"{base_version} + {compare_version}"

        # Calculate actual days between start and end date for accurate logging
        actual_days = (end_date - start_date).days + 1
        if actual_days == 1:
            window_str = f"{start_date.strftime('%Y-%m-%d')} (1 day)"
        else:
            window_str = f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')} ({actual_days} days)"

        # Calculate document distribution statistics
        if docs_per_date:
            doc_counts = list(docs_per_date.values())
            avg_docs = sum(doc_counts) / len(doc_counts) if doc_counts else 0
            max_docs = max(doc_counts) if doc_counts else 0
            min_docs = min(doc_counts) if doc_counts else 0
        else:
            avg_docs = max_docs = min_docs = 0

        batch_summary = {
            "operation": "daily_metrics_batch_fetch",
            "feature": feature or "all_features",
            "version": version_info,
            "partner": partner or "all_partners",
            "date_range": window_str,
            "results": {
                "total_documents": len(all_documents),
                "days_with_data": len(successful_dates),
                "days_without_data": len(empty_dates),
                "days_failed": len(failed_dates),
                "total_days_queried": actual_days,
            },
            "performance": {
                "total_queries": query_count,
                "total_duration_s": round(total_duration, 2),
                "avg_query_ms": round((total_duration / query_count * 1000), 1)
                if query_count > 0
                else 0,
            },
            "data_distribution": {
                "avg_docs_per_day": round(avg_docs, 1),
                "max_docs_per_day": max_docs,
                "min_docs_per_day": min_docs,
                "full_data_days": full_data_days,
                "partial_data_days": partial_data_days,
                "no_data_days": no_data_days,
            },
        }

        # Add failure details if any (keep concise)
        if failed_dates:
            batch_summary["failures"] = {
                "count": len(failed_dates),
                "dates": [
                    f["date"] for f in failed_dates[:5]
                ],  # Show first 5 failed dates
            }
            if len(failed_dates) > 5:
                batch_summary["failures"]["more"] = (
                    f"...and {len(failed_dates) - 5} more"
                )

        # Store batch summary for workflow summary aggregation
        self._last_fetch_summary = batch_summary

        # Single consolidated log for the entire batch operation
        log_operation(
            "Daily Metrics Batch Fetch Complete",
            details=batch_summary,
            status="success" if not failed_dates else "warning",
        )

        data_rows = []
        for doc_index, doc in enumerate(all_documents):
            attributes = doc.get("attributes", {})
            parameters = doc.get("parameters", {})
            metrics_date_str = doc.get("metrics_date", "")
            if isinstance(metrics_date_str, str):
                if "T" in metrics_date_str:
                    insert_day = pd.to_datetime(metrics_date_str.split("T")[0])
                else:
                    insert_day = pd.to_datetime(metrics_date_str.split(" ")[0])
            else:
                insert_day = pd.to_datetime(metrics_date_str)
            all_fields = attributes.get("imageName", attributes.get("version", ""))
            for param_name, param_data in parameters.items():
                metrics = param_data.get("metrics", {})
                device_reported = metrics.get("device_reported", 0)
                total_reported = metrics.get("total_reported", 0)
                # Extract metrics_average for tune features
                metrics_average = metrics.get("metrics_average", None)
                data_rows.append(
                    {
                        "created_date": doc["created_date"],
                        "timestamp": doc["timestamp"],
                        "rdk_type": doc["rdk_type"],
                        "xconf_group": doc["xconf_group"],
                        "tenant_id": doc["tenant_id"],
                        "feature": doc["feature"],
                        "metrics_date": doc["metrics_date"],
                        "model": attributes["model"],
                        "base_version": attributes["version"],
                        "image_name": attributes["imageName"],
                        "cmts_type": attributes.get("cmts_type", "unknown"),
                        "partner": attributes.get("partner", "unknown"),
                        "region": attributes.get("region", "unknown"),
                        "division": attributes.get("division", "unknown"),
                        "tenure": attributes.get("tenure", "unknown"),
                        "insert_day": insert_day,
                        "all_fields": all_fields,
                        "code": param_name,
                        "count": device_reported,
                        # NOTE: total_reported from daily_metrics is used for percentage calculations
                        # The actual total device count from VTC will override this when needed
                        "total_devices": total_reported,  # Needed for percentage calculations in all_issues_error_compare
                        "total_count": total_reported,  # Also set total_count for consistency
                        "metrics_average": metrics_average,  # Add metrics_average field
                        "platform": attributes.get("model", ""),
                        "version": all_fields,
                    }
                )
        df = pd.DataFrame(data_rows)

        if self.enable_cache and cache_key is not None:
            self._cache[cache_key] = df
        return df

    @profile_operation(
        "daily_metrics_bulk_fetch", metadata={"component": "data_fetcher"}
    )
    def fetch_daily_metrics_bulk(
        self,
        versions: List[str],
        start_date: Any,  # Can be datetime or string
        end_date: Any,  # Can be datetime or string
        feature: str,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        penetration: Optional[
            Union[str, List[str]]
        ] = None,  # NEW: Accept single string or list
        group: Optional[str] = None,  # DEPRECATED: Keep for backward compatibility
    ) -> pd.DataFrame:
        """
        Fetch all daily metrics data for multiple versions in a single optimized query.
        This eliminates the N+1 query pattern by fetching all data upfront.

        ⚠️  LEGACY METHOD: This method only supports flat processing.
        ⚠️  For hierarchical schema support, use fetch_daily_metrics_bulk_enhanced().

        Args:
            versions: List of all versions to fetch (already expanded from compound versions)
            start_date: Start date for the range
            end_date: End date for the range
            feature: Feature name for filtering
            platform: Optional platform filter
            partner: Optional partner filter
            penetration: Optional penetration value(s) for xconf_group filtering.
                        Can be a single string or a list of strings for combined penetrations.
            group: Optional xconf group filter (DEPRECATED - use penetration instead)

        Returns:
            DataFrame with all daily metrics data that can be filtered per VTC
        """
        from datetime import datetime, timedelta

        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import log_operation, logger

        # ⚠️  Legacy method usage warning
        self.logger.warning(
            f"📊 LEGACY FETCH METHOD: Using fetch_daily_metrics_bulk() instead of enhanced version. "
            f"This method only supports FLAT processing and cannot detect hierarchical schemas. "
            f"Feature: {feature}, Versions: {versions}"
        )

        # Convert dates to datetime objects if needed
        if isinstance(start_date, str):
            start_dt = (
                datetime.strptime(start_date, "%Y-%m-%d")
                if len(start_date) == 10
                else datetime.strptime(start_date.split()[0], "%Y-%m-%d")
            )
        else:
            start_dt = start_date

        if isinstance(end_date, str):
            end_dt = (
                datetime.strptime(end_date, "%Y-%m-%d")
                if len(end_date) == 10
                else datetime.strptime(end_date.split()[0], "%Y-%m-%d")
            )
        else:
            end_dt = end_date

        # Generate all date candidates as datetime objects for MongoDB
        date_candidates = []
        current_date = start_dt
        while current_date <= end_dt:
            # Use datetime objects, not strings, for daily_metrics collection
            date_candidates.append(current_date)
            current_date += timedelta(days=1)

        # Debug logging for date range
        log_operation(
            "BULK FETCH DATE RANGE DEBUG",
            details={
                "start_date_input": str(start_date),
                "end_date_input": str(end_date),
                "start_dt_parsed": start_dt.strftime("%Y-%m-%d"),
                "end_dt_parsed": end_dt.strftime("%Y-%m-%d"),
                "total_days": len(date_candidates),
                "first_date": date_candidates[0].strftime("%Y-%m-%d %H:%M:%S")
                if date_candidates
                else None,
                "last_date": date_candidates[-1].strftime("%Y-%m-%d %H:%M:%S")
                if date_candidates
                else None,
                "sample_dates": [
                    d.strftime("%Y-%m-%d %H:%M:%S") for d in date_candidates[:3]
                ]
                + ["..."]
                + [d.strftime("%Y-%m-%d %H:%M:%S") for d in date_candidates[-3:]]
                if len(date_candidates) > 6
                else [d.strftime("%Y-%m-%d %H:%M:%S") for d in date_candidates],
            },
            status="info",
        )

        # Handle backward compatibility for group parameter
        from src.utils.logger import log_operation, logger

        effective_penetration = penetration
        if effective_penetration is None and group is not None:
            log_operation(
                "DEPRECATED_GROUP_PARAMETER",
                details={
                    "message": "Using deprecated 'group' parameter. Please use 'penetration' instead.",
                    "group_value": group,
                    "caller": "fetch_daily_metrics_bulk",
                },
                status="warning",
            )
            effective_penetration = group

        # Build base query with all versions
        # FIXED: XfinityWifi_Tonnage data actually uses standard modern schema
        # The sample data shows: {"attributes": {"imageName": "CGM4331COM_5.8P10S4_PROD_SEY", ...}}
        base_query = {
            "attributes.imageName": {"$in": versions},
            "metrics_date": {"$in": date_candidates},
        }

        if feature is not None:
            base_query["feature"] = feature

        if partner is not None and partner.strip():
            # All features including XfinityWifi_Tonnage use attributes.partner
            base_query["attributes.partner"] = partner.lower()

        if effective_penetration is not None:
            try:
                self._inject_penetration_filter(
                    base_query,
                    effective_penetration,
                    context="fetch_daily_metrics_bulk",
                )
            except PenetrationFilterResolutionError:
                return pd.DataFrame()

        # Get collection
        collection = self.connection_manager.get_daily_metrics_collection()

        # Log the bulk operation
        log_operation(
            "BULK DAILY METRICS FETCH START",
            details={
                "versions_count": len(versions),
                "date_range": f"{start_dt.strftime('%Y-%m-%d')} to {end_dt.strftime('%Y-%m-%d')}",
                "days": len(date_candidates),
                "feature": feature,
                "partner": partner,
                "expected_queries": 1,  # Single bulk query instead of N queries
            },
            status="info",
        )

        try:
            # Process query for DocumentDB compatibility
            processed_query = process_date_fields_in_query(base_query)

            # Execute single bulk query
            query_start_time = datetime.now()
            cursor = collection.find(processed_query)
            try:
                documents = list(cursor)
            finally:
                cursor.close()  # Release connection back to pool
            query_duration = (datetime.now() - query_start_time).total_seconds()

            self.query_counter += 1
            self.query_duration_sum += query_duration

            # Convert to DataFrame
            data_rows = []
            for doc in documents:
                attributes = doc.get("attributes", {})
                parameters = doc.get("parameters", {})
                metrics_date_str = doc.get("metrics_date", "")

                if isinstance(metrics_date_str, str):
                    if "T" in metrics_date_str:
                        insert_day = pd.to_datetime(metrics_date_str.split("T")[0])
                    else:
                        insert_day = pd.to_datetime(metrics_date_str.split(" ")[0])
                else:
                    insert_day = pd.to_datetime(metrics_date_str)

                all_fields = attributes.get("imageName", attributes.get("version", ""))

                for param_name, param_data in parameters.items():
                    metrics = param_data.get("metrics", {})
                    device_reported = metrics.get("device_reported", 0)
                    total_reported = metrics.get("total_reported", 0)
                    # Extract metrics_average for tune features
                    metrics_average = metrics.get("metrics_average", None)

                    data_rows.append(
                        {
                            "created_date": doc.get("created_date"),
                            "timestamp": doc.get("timestamp"),
                            "rdk_type": doc.get("rdk_type"),
                            "xconf_group": doc.get("xconf_group"),
                            "tenant_id": doc.get("tenant_id"),
                            "feature": doc.get("feature"),
                            "metrics_date": doc.get("metrics_date"),
                            "model": attributes.get("model"),
                            "base_version": attributes.get("version"),
                            "image_name": attributes.get("imageName"),
                            # Also add with attributes prefix for tune features compatibility
                            "attributes.imageName": attributes.get("imageName"),
                            "attributes.partner": attributes.get("partner", "unknown"),
                            "cmts_type": attributes.get("cmts_type", "unknown"),
                            "partner": attributes.get("partner", "unknown"),
                            "region": attributes.get("region", "unknown"),
                            "division": attributes.get("division", "unknown"),
                            "tenure": attributes.get("tenure", "unknown"),
                            "insert_day": insert_day,
                            "all_fields": all_fields,
                            "code": param_name,
                            "count": device_reported,
                            # NOTE: total_reported from daily_metrics is used for percentage calculations
                            # The actual total device count from VTC will override this when needed
                            "total_devices": total_reported,  # Needed for percentage calculations in all_issues_error_compare
                            "total_count": total_reported,  # Also set total_count for consistency
                            "metrics_average": metrics_average,  # Add metrics_average field
                            "platform": attributes.get("model", ""),
                            "version": all_fields,
                        }
                    )

            df = pd.DataFrame(data_rows)

            # Calculate data distribution for logging
            version_distribution = (
                df["all_fields"].value_counts().to_dict() if not df.empty else {}
            )
            date_distribution = (
                df["insert_day"].dt.date.value_counts().to_dict()
                if not df.empty
                else {}
            )

            # Debug logging for actual data retrieved
            if not df.empty:
                actual_date_range = {
                    "min_date": df["insert_day"].min().strftime("%Y-%m-%d"),
                    "max_date": df["insert_day"].max().strftime("%Y-%m-%d"),
                    "unique_dates": sorted(
                        [
                            d.strftime("%Y-%m-%d")
                            for d in df["insert_day"].dt.date.unique()
                        ]
                    ),
                    "total_unique_dates": len(df["insert_day"].dt.date.unique()),
                    "expected_days": len(date_candidates),
                    "missing_days": len(date_candidates)
                    - len(df["insert_day"].dt.date.unique()),
                }
            else:
                actual_date_range = {
                    "min_date": "No data",
                    "max_date": "No data",
                    "unique_dates": [],
                    "total_unique_dates": 0,
                    "expected_days": len(date_candidates),
                    "missing_days": len(date_candidates),
                }

            log_operation(
                "BULK FETCH ACTUAL DATA RANGE",
                details={
                    "requested_range": f"{start_dt.strftime('%Y-%m-%d')} to {end_dt.strftime('%Y-%m-%d')}",
                    "actual_range": f"{actual_date_range['min_date']} to {actual_date_range['max_date']}",
                    "total_rows": len(df),
                    "unique_dates_found": actual_date_range["total_unique_dates"],
                    "expected_dates": actual_date_range["expected_days"],
                    "missing_dates": actual_date_range["missing_days"],
                    "date_coverage": f"{(actual_date_range['total_unique_dates'] / actual_date_range['expected_days'] * 100) if actual_date_range['expected_days'] > 0 else 0:.1f}%",
                },
                status="info" if actual_date_range["missing_days"] == 0 else "warning",
            )

            # Log successful bulk fetch
            log_operation(
                "BULK DAILY METRICS FETCH COMPLETE",
                details={
                    "documents_fetched": len(documents),
                    "rows_created": len(data_rows),
                    "query_duration_seconds": round(query_duration, 3),
                    "versions_with_data": len(version_distribution),
                    "dates_with_data": len(date_distribution),
                    "memory_usage_mb": round(df.memory_usage().sum() / 1024 / 1024, 2)
                    if not df.empty
                    else 0,
                    "optimization_factor": f"{len(versions) * len(date_candidates)}x",  # How many queries we avoided
                },
                status="success",
            )

            return df

        except Exception as e:
            log_operation(
                "BULK DAILY METRICS FETCH ERROR",
                details={
                    "error": str(e),
                    "versions_count": len(versions),
                    "date_range_days": len(date_candidates),
                },
                status="error",
            )
            # Return empty DataFrame on error
            return pd.DataFrame()

    @profile_operation(
        "daily_metrics_bulk_fetch_raw", metadata={"component": "data_fetcher"}
    )
    def fetch_daily_metrics_bulk_raw(
        self,
        versions: List[str],
        start_date: Any,  # Can be datetime or string
        end_date: Any,  # Can be datetime or string
        feature: str,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        penetration: Optional[Union[str, List[str]]] = None,
        group: Optional[str] = None,  # DEPRECATED: Keep for backward compatibility
        run_id: Optional[Union[str, Sequence[Any]]] = None,
        projection: Optional[Dict[str, Any]] = None,
    ) -> List[dict]:
        """
        Fetch raw daily metrics documents preserving nested structure.

        CRITICAL: Returns list of documents, not DataFrame, to preserve bulk optimization
        while supporting hierarchical schema processing.

        This method is designed for hierarchical schema processing where the nested
        structure needs to be preserved for the SchemaTransformer.

        Args:
            versions: List of all versions to fetch (already expanded from compound versions)
            start_date: Start date for the range
            end_date: End date for the range
            feature: Feature name for filtering
            platform: Optional platform filter
            partner: Optional partner filter
            penetration: Optional penetration value(s) for xconf_group filtering.
                        Can be a single string or a list of strings for combined penetrations.
            group: Optional xconf group filter (DEPRECATED - use penetration instead)
            run_id: Optional run_id for logging correlation
            projection: Optional dictionary specifying fields to include/exclude in the query result.

        Returns:
            List[dict]: Raw daily metrics documents with preserved nested structure
        """
        from datetime import datetime, timedelta

        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import log_operation, logger

        # Convert dates to datetime objects if needed
        if isinstance(start_date, str):
            start_dt = (
                datetime.strptime(start_date, "%Y-%m-%d")
                if len(start_date) == 10
                else datetime.strptime(start_date.split()[0], "%Y-%m-%d")
            )
        else:
            start_dt = start_date

        if isinstance(end_date, str):
            end_dt = (
                datetime.strptime(end_date, "%Y-%m-%d")
                if len(end_date) == 10
                else datetime.strptime(end_date.split()[0], "%Y-%m-%d")
            )
        else:
            end_dt = end_date

        # Generate all date candidates as datetime objects for MongoDB
        date_candidates = []
        current_date = start_dt
        while current_date <= end_dt:
            # Use datetime objects, not strings, for daily_metrics collection
            date_candidates.append(current_date)
            current_date += timedelta(days=1)

        # Handle backward compatibility for group parameter
        effective_penetration = penetration
        if effective_penetration is None and group is not None:
            log_operation(
                "DEPRECATED_GROUP_PARAMETER",
                details=self._enrich_details_with_run_id(
                    {
                        "message": "Using deprecated 'group' parameter. Please use 'penetration' instead.",
                        "group_value": group,
                        "caller": "fetch_daily_metrics_bulk_raw",
                    },
                    run_id,
                ),
                status="warning",
            )
            effective_penetration = group

        # Build base query with all versions
        # FIXED: XfinityWifi_Tonnage data actually uses standard modern schema
        # The sample data shows: {"attributes": {"imageName": "CGM4331COM_5.8P10S4_PROD_SEY", ...}}
        base_query = {
            "attributes.imageName": {"$in": versions},
            "metrics_date": {"$in": date_candidates},
        }

        if feature is not None:
            base_query["feature"] = feature

        if partner is not None and partner.strip():
            # All features including XfinityWifi_Tonnage use attributes.partner
            base_query["attributes.partner"] = partner.lower()

        if effective_penetration is not None:
            try:
                self._inject_penetration_filter(
                    base_query,
                    effective_penetration,
                    context="fetch_daily_metrics_bulk_raw",
                    run_id=run_id,
                )
            except PenetrationFilterResolutionError:
                return []

        # Get collection
        collection = self.connection_manager.get_daily_metrics_collection()

        # Log the bulk operation (DEBUG level for start, keep complete at INFO)
        if is_debug_enabled():
            log_operation(
                "BULK DAILY METRICS RAW FETCH START",
                details=self._enrich_details_with_run_id(
                    {
                        "versions_count": len(versions),
                        "date_range": f"{start_dt.strftime('%Y-%m-%d')} to {end_dt.strftime('%Y-%m-%d')}",
                        "days": len(date_candidates),
                        "feature": feature,
                        "partner": partner,
                        "expected_queries": 1,  # Single bulk query instead of N queries
                        "return_format": "raw_documents",  # Distinguish from DataFrame return
                    },
                    run_id,
                ),
                status="debug",
            )

        # DEBUG: Log the exact query for reflex feature
        if feature == "reflex":
            extra_run_id = self._run_id_for_extra(run_id)
            logger.info(
                f"[REFLEX DEBUG] MongoDB Query Details",
                extra={
                    "versions": versions,
                    "date_range": f"{start_dt.strftime('%Y-%m-%d')} to {end_dt.strftime('%Y-%m-%d')}",
                    "feature": feature,
                    "partner": partner,
                    "penetration_raw": effective_penetration,
                    "base_query": str(base_query),
                    "collection": f"{collection.database.name}.{collection.name}",
                    "run_id": extra_run_id,
                },
            )

        try:
            # Process query for DocumentDB compatibility
            processed_query = process_date_fields_in_query(base_query)

            # Log database and collection information (DEBUG level to reduce log volume)
            if is_debug_enabled():
                log_operation(
                    "DATABASE QUERY DEBUG",
                    details=self._enrich_details_with_run_id(
                        {
                            "database_name": collection.database.name,
                            "collection_name": collection.name,
                            "base_query": base_query,
                            "processed_query": processed_query,
                            "versions_sample": versions[:5]
                            if len(versions) > 5
                            else versions,
                            "date_candidates_sample": date_candidates[:3]
                            if len(date_candidates) > 3
                            else date_candidates,
                            "total_versions": len(versions),
                            "total_dates": len(date_candidates),
                            "feature": feature,
                            "partner": partner,
                        },
                        run_id,
                    ),
                    status="debug",
                )

            # Execute single bulk query
            query_start_time = datetime.now()
            cursor = collection.find(processed_query, projection)
            try:
                documents = list(cursor)
            finally:
                cursor.close()  # Release connection back to pool
            query_duration = (datetime.now() - query_start_time).total_seconds()

            self.query_counter += 1
            self.query_duration_sum += query_duration

            # Simplified logging when no documents found (removed verbose diagnostic to reduce log noise)
            if len(documents) == 0:
                self.logger.debug(
                    f"No documents found for query with {len(versions)} versions and {len(date_candidates)} dates"
                )
                # REFLEX DEBUG: Log why no documents found
                if feature == "reflex":
                    extra_run_id = self._run_id_for_extra(run_id)
                    logger.warning(
                        f"[REFLEX DEBUG] No documents returned from MongoDB",
                        extra={
                            "versions": versions,
                            "penetration": effective_penetration,
                            "xconf_group_query": base_query.get("xconf_group"),
                            "partner": partner,
                            "dates_queried": len(date_candidates),
                            "run_id": extra_run_id,
                        },
                    )

            # REFLEX DEBUG: Log successful fetch details
            if feature == "reflex" and len(documents) > 0:
                # Sample first document to see structure
                sample_doc = documents[0] if documents else {}
                extra_run_id = self._run_id_for_extra(run_id)
                logger.info(
                    f"[REFLEX DEBUG] Documents fetched successfully",
                    extra={
                        "doc_count": len(documents),
                        "versions": versions,
                        "penetration": effective_penetration,
                        "xconf_group_in_sample": sample_doc.get("xconf_group")
                        if sample_doc
                        else None,
                        "version_in_sample": sample_doc.get("attributes", {}).get(
                            "imageName"
                        )
                        if sample_doc
                        else None,
                        "partner_in_sample": sample_doc.get("attributes", {}).get(
                            "partner"
                        )
                        if sample_doc
                        else None,
                        "has_parameters": bool(sample_doc.get("parameters"))
                        if sample_doc
                        else False,
                        "run_id": extra_run_id,
                    },
                )

            # Log successful bulk fetch with comprehensive statistics
            log_operation(
                "Database Bulk Fetch Complete",
                details=self._enrich_details_with_run_id(
                    {
                        "documents_fetched": len(documents),
                        "versions_queried": len(versions),
                        "date_range_days": len(date_candidates),
                        "query_duration_ms": round(query_duration * 1000, 1),
                        "optimization_factor": f"{len(versions) * len(date_candidates)}x",  # How many queries we avoided
                        "avg_docs_per_version": round(len(documents) / len(versions), 1)
                        if versions
                        else 0,
                        "feature": feature,
                        "partner": partner,
                    },
                    run_id,
                ),
                status="info",
            )

            return documents

        except Exception as e:
            log_operation(
                "BULK DAILY METRICS RAW FETCH ERROR",
                details=self._enrich_details_with_run_id(
                    {
                        "error": str(e),
                        "versions_count": len(versions),
                        "date_range_days": len(date_candidates),
                    },
                    run_id,
                ),
                status="error",
            )
            # Return empty list on error
            return []

    def fetch_daily_metrics_bulk_enhanced(
        self,
        versions: List[str],
        start_date: Any,  # Can be datetime or string
        end_date: Any,  # Can be datetime or string
        feature: str,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        penetration: Optional[Union[str, List[str]]] = None,
        group: Optional[str] = None,  # DEPRECATED: Keep for backward compatibility
        run_id: Optional[Union[str, Sequence[Any]]] = None,
        projection: Optional[Dict[str, Any]] = None,
    ) -> Union[pd.DataFrame, List[dict]]:
        """
        Enhanced bulk fetch method that automatically detects schema type and returns
        appropriate format: DataFrame for flat schema, raw documents for hierarchical.

        This method provides backward compatibility while supporting hierarchical processing.

        Args:
            versions: List of all versions to fetch
            start_date: Start date for the range
            end_date: End date for the range
            feature: Feature name for filtering
            platform: Optional platform filter
            partner: Optional partner filter
            penetration: Optional penetration value(s) for filtering
            group: Optional group filter (DEPRECATED)
            run_id: Optional run_id for logging correlation
            projection: Optional dictionary specifying fields to include/exclude.

        Returns:
            Union[pd.DataFrame, List[dict]]: DataFrame for flat schema, raw documents for hierarchical
        """
        from src.utils.logger import log_operation, logger

        from ..ata_result_schema import SchemaTransformer

        # OPTIMIZATION: Skip schema detection for known flat-schema features
        KNOWN_FLAT_SCHEMA_FEATURES = {
            "all_issues_error_compare",
            "cir",
            "truckroll",
            "tickets",
            "reflex",
            "app_launch_failure",
            "data_load_average",
            "data_receiver_cpu_and_mem",
            "unscheduled_reboots",
            "tune_latency_time",
            "tune_metrics_success_rate",
            "thumbnail_upload",
            "smart_thumbnail_upload",
            "relay",
            "post_tune_success_rate",
            "peering_success",
            "pa_events",
            "wifi_blaster",
            "performance_metrics",
        }

        # Fetch raw documents first
        raw_docs = self.fetch_daily_metrics_bulk_raw(
            versions,
            start_date,
            end_date,
            feature,
            platform,
            partner,
            penetration,
            group,
            run_id,
            projection,
        )

        if not raw_docs:
            return pd.DataFrame()

        # Get sample parameters for logging (needed regardless of detection path)
        sample_doc = raw_docs[0]
        parameters = sample_doc.get("parameters", {})

        # Check if we can bypass schema detection
        if feature in KNOWN_FLAT_SCHEMA_FEATURES:
            schema_type = "flat"
            detection_method = "known_flat"
        elif feature == "web_config":
            # Force hierarchical processing for web_config feature
            schema_type = "hierarchical"
            detection_method = "forced_hierarchical"
        else:
            # Perform schema detection only for unknown features
            # Create transformer for schema detection
            transformer = SchemaTransformer()

            # Use direct detection method that works with dict instead of JSON string
            schema_type = transformer._detect_schema_type_direct(parameters)
            detection_method = "auto_detected"

        # Single consolidated schema detection log
        return_format = "dataframe" if schema_type == "flat" else "raw_documents"
        processing_path = "flat" if schema_type == "flat" else "hierarchical"

        self.logger.info(
            f"Schema detection: {schema_type} → {processing_path} processing",
            extra={
                "feature": feature,
                "schema_type": schema_type,
                "detection_method": detection_method,
                "return_format": return_format,
                "documents": len(raw_docs),
                "sample_params": list(parameters.keys())[:5]
                if is_debug_enabled()
                else None,
                "run_id": self._run_id_for_extra(run_id),
            },
        )

        if schema_type == "flat":
            # For flat schema, convert to DataFrame using existing logic
            # DEBUG: For evo_success, log raw document structure
            if feature == "evo_success" and raw_docs and is_debug_enabled():
                self.logger.debug("EVO_SUCCESS RAW DOCS DEBUG:")
                for i, doc in enumerate(raw_docs[:2]):  # Log first 2 docs
                    attrs = doc.get("attributes", {})
                    params = doc.get("parameters", {})
                    self.logger.debug(
                        f"  Doc {i}: version={attrs.get('imageName')}, date={doc.get('metrics_date')}"
                    )
                    for param_name, param_data in params.items():
                        metrics = param_data.get("metrics", {})
                        self.logger.debug(
                            f"    Param '{param_name}': metrics_average={metrics.get('metrics_average')}"
                        )

            data_rows = []
            for doc in raw_docs:
                attributes = doc.get("attributes", {})
                parameters = doc.get("parameters", {})
                metrics_date_str = doc.get("metrics_date", "")
                raw_penetration = doc.get("xconf_group")
                normalized_penetration = None
                if raw_penetration:
                    try:
                        normalized_penetration = normalize_penetration(raw_penetration)
                    except Exception:
                        normalized_penetration = raw_penetration
                normalized_penetration_lower = (
                    normalized_penetration.lower()
                    if isinstance(normalized_penetration, str)
                    else None
                )

                if isinstance(metrics_date_str, str):
                    if "T" in metrics_date_str:
                        insert_day = pd.to_datetime(metrics_date_str.split("T")[0])
                    else:
                        insert_day = pd.to_datetime(metrics_date_str.split(" ")[0])
                else:
                    insert_day = pd.to_datetime(metrics_date_str)

                all_fields = attributes.get("imageName", attributes.get("version", ""))

                for param_name, param_data in parameters.items():
                    metrics = param_data.get("metrics", {})
                    device_reported = metrics.get("device_reported", 0)
                    total_reported = metrics.get("total_reported", 0)
                    # Extract metrics_average for tune features
                    metrics_average = metrics.get("metrics_average", None)

                    # CRITICAL DEBUG: Log extraction for reflex feature
                    if feature == "reflex":
                        self.logger.info(
                            f"[REFLEX] FLATTENING: version={all_fields}, param={param_name}, device_reported={device_reported}, metrics_average={metrics_average}"
                        )

                    # CRITICAL DEBUG: Log metrics_average extraction for evo_success
                    if feature == "evo_success" and metrics_average is not None:
                        self.logger.info(
                            f"EVO_SUCCESS EXTRACTION: version={all_fields}, param={param_name}, metrics_average={metrics_average}"
                        )

                    row_data = {
                        "created_date": doc.get("created_date"),
                        "timestamp": doc.get("timestamp"),
                        "rdk_type": doc.get("rdk_type"),
                        "xconf_group": raw_penetration,
                        "xconf_group_original": raw_penetration,
                        "xconf_group_normalized": normalized_penetration_lower,
                        "tenant_id": doc.get("tenant_id"),
                        "feature": doc.get("feature"),
                        "metrics_date": doc.get("metrics_date"),
                        "model": attributes.get("model"),
                        "base_version": attributes.get("version"),
                        "image_name": attributes.get("imageName"),
                        "cmts_type": attributes.get("cmts_type", "unknown"),
                        "partner": attributes.get("partner", "unknown"),
                        "region": attributes.get("region", "unknown"),
                        "division": attributes.get("division", "unknown"),
                        "tenure": attributes.get("tenure", "unknown"),
                        "insert_day": insert_day,
                        "all_fields": all_fields,
                        "code": param_name,
                        "count": device_reported,
                        # NOTE: total_reported from daily_metrics is used for percentage calculations
                        # The actual total device count from VTC will override this when needed
                        "total_devices": total_reported,  # Needed for percentage calculations in all_issues_error_compare
                        "total_count": total_reported,  # Also set total_count for consistency
                        "metrics_average": metrics_average,  # Add metrics_average field
                        "platform": attributes.get("model", ""),
                        "version": all_fields,
                    }

                    # Capture metrics_25_percentile when present for occurrence-based logic
                    if "metrics_25_percentile" in metrics:
                        row_data["metrics_25_percentile"] = metrics.get(
                            "metrics_25_percentile"
                        )

                    # CRITICAL FIX FOR BOOTUP_TIME, UNSCHEDULED_REBOOTS, PERFORMANCE_METRICS, RSS CPU/MEMORY/TONNAGE/CPU_INFO_VIDEO: Preserve percentile fields
                    # For bootup_time, percentile fields contain boot times in seconds
                    # For unscheduled_reboots, metrics_25_percentile maps to total_marker_count and metrics_50_percentile maps to markers_perc
                    # For performance_metrics, rss_cpu, and rss_memory we must surface percentile slices in the ATA results payload
                    if feature in [
                        "bootup_time",
                        "unscheduled_reboots",
                        "performance_metrics",
                        "rss_cpu",
                        "rss_memory",
                        "XfinityWifi_Tonnage",
                        "cpu_info_video",
                    ]:
                        # Add all percentile fields from metrics
                        percentile_fields = [
                            "metrics_25_percentile",
                            "metrics_50_percentile",
                            "metrics_75_percentile",
                            "metrics_90_percentile",
                            "metrics_95_percentile",
                            "metrics_99_percentile",
                        ]
                        for field in percentile_fields:
                            if field in metrics:
                                row_data[field] = metrics[field]

                    data_rows.append(row_data)

            # Convert to DataFrame
            df = pd.DataFrame(data_rows)

            # DEBUG: For reflex, log DataFrame structure
            if feature == "reflex":
                self.logger.info(
                    f"[REFLEX] DataFrame created: shape={df.shape}, columns={list(df.columns)[:10]}"
                )
                if not df.empty:
                    self.logger.info(
                        f"[REFLEX] Sample row: code={df['code'].iloc[0] if 'code' in df.columns else 'NO CODE'}, count={df['count'].iloc[0] if 'count' in df.columns else 'NO COUNT'}"
                    )
                    self.logger.info(
                        f"[REFLEX] Unique codes: {df['code'].unique() if 'code' in df.columns else 'NO CODE COLUMN'}"
                    )

            # DEBUG: For evo_success, log DataFrame metrics_average values
            if (
                feature == "evo_success"
                and "metrics_average" in df.columns
                and is_debug_enabled()
            ):
                self.logger.debug("EVO_SUCCESS DATAFRAME DEBUG:")
                for version in df["all_fields"].unique()[:2]:  # Check first 2 versions
                    version_data = df[df["all_fields"] == version]
                    if not version_data.empty:
                        avg_values = version_data["metrics_average"].dropna().unique()
                        self.logger.debug(
                            f"  Version {version}: metrics_average values = {avg_values}"
                        )

            return df
        else:
            # For subprocess schema, convert to DataFrame for flat processing
            if schema_type == "subprocess":
                # Convert subprocess documents to flat DataFrame format
                # This ensures subprocess goes through flat processing, not hierarchical
                data_rows = []
                for doc in raw_docs:
                    attributes = doc.get("attributes", {})
                    parameters = doc.get("parameters", {})
                    metrics_date_str = doc.get("metrics_date", "")
                    raw_penetration = doc.get("xconf_group")
                    normalized_penetration = None
                    if raw_penetration:
                        try:
                            normalized_penetration = normalize_penetration(
                                raw_penetration
                            )
                        except Exception:
                            normalized_penetration = raw_penetration
                    normalized_penetration_lower = (
                        normalized_penetration.lower()
                        if isinstance(normalized_penetration, str)
                        else None
                    )

                    # Convert metrics_date to datetime
                    if isinstance(metrics_date_str, str):
                        if "T" in metrics_date_str:
                            insert_day = pd.to_datetime(metrics_date_str.split("T")[0])
                        else:
                            insert_day = pd.to_datetime(metrics_date_str.split(" ")[0])
                    else:
                        insert_day = pd.to_datetime(metrics_date_str)

                    # Extract version from attributes
                    version = attributes.get(
                        "imageName", attributes.get("version", "unknown")
                    )

                    # Process each parameter
                    for param_name, param_data in parameters.items():
                        if isinstance(param_data, dict):
                            metrics = param_data.get("metrics", {})
                            if isinstance(metrics, dict):
                                # Create row with expected columns for subprocess
                                row = {
                                    # Use metric_path for hierarchical schema compatibility
                                    "metric_path": param_name,
                                    "code": param_name,  # Also add code for legacy compatibility
                                    "version": version,
                                    "all_fields": version,  # Legacy compatibility
                                    "xconf_group": raw_penetration,
                                    "xconf_group_original": raw_penetration,
                                    "xconf_group_normalized": normalized_penetration_lower,
                                    "device_reported": metrics.get(
                                        "device_reported", 0
                                    ),
                                    "count": metrics.get(
                                        "device_reported", 0
                                    ),  # Legacy compatibility
                                    "total_reported": metrics.get("total_reported", 0),
                                    "metrics_average": metrics.get("metrics_average"),
                                    "metrics_percentage": metrics.get(
                                        "metrics_percentage", 0.0
                                    ),
                                    "metrics_date": insert_day,
                                    "partner": attributes.get("partner", "unknown"),
                                    "region": attributes.get("region", "n/a"),
                                    "model": attributes.get("model", "unknown"),
                                }
                                data_rows.append(row)

                                # CRITICAL: Also process marker array if present
                                # Marker array contains the range breakdowns
                                if "marker" in param_data and isinstance(
                                    param_data["marker"], list
                                ):
                                    for marker_item in param_data["marker"]:
                                        if (
                                            isinstance(marker_item, dict)
                                            and "parameter" in marker_item
                                            and "metrics" in marker_item
                                        ):
                                            marker_name = marker_item["parameter"]
                                            marker_metrics = marker_item["metrics"]

                                            # Create row for each marker with path separator
                                            marker_row = {
                                                # Use path separator for hierarchical reconstruction
                                                "metric_path": f"{param_name}/{marker_name}",
                                                "code": f"{param_name}/{marker_name}",  # Legacy compatibility
                                                "version": version,
                                                "all_fields": version,  # Legacy compatibility
                                                "xconf_group": raw_penetration,
                                                "xconf_group_original": raw_penetration,
                                                "xconf_group_normalized": normalized_penetration_lower,
                                                "device_reported": marker_metrics.get(
                                                    "device_reported", 0
                                                ),
                                                "count": marker_metrics.get(
                                                    "device_reported", 0
                                                ),  # Legacy compatibility
                                                "total_reported": marker_metrics.get(
                                                    "total_reported", 0
                                                ),
                                                "metrics_average": marker_metrics.get(
                                                    "metrics_average"
                                                ),
                                                "metrics_percentage": marker_metrics.get(
                                                    "metrics_percentage", 0.0
                                                ),
                                                "metrics_date": insert_day,
                                                "partner": attributes.get(
                                                    "partner", "unknown"
                                                ),
                                                "region": attributes.get(
                                                    "region", "n/a"
                                                ),
                                                "model": attributes.get(
                                                    "model", "unknown"
                                                ),
                                            }
                                            data_rows.append(marker_row)

                        else:
                            # Handle non-dict parameters (shouldn't happen but be safe)
                            self.logger.warning(
                                f"Subprocess parameter '{param_name}' is not a dict: {type(param_data)}"
                            )

                # Return DataFrame to trigger flat processing
                df = pd.DataFrame(data_rows)
                if not df.empty and is_debug_enabled():
                    self.logger.debug(
                        f"Subprocess DataFrame columns: {list(df.columns)}"
                    )
                    self.logger.debug(f"Subprocess DataFrame shape: {df.shape}")
                return df

            # For hierarchical or unknown schema, return raw documents
            return raw_docs

    @profile_operation("device_count_fetch", metadata={"component": "data_fetcher"})
    def fetch_device_counts_batch(
        self,
        versions: List[str],
        partner: str,
        compare_date: str,
        platform: Optional[str] = None,
        feature: Optional[str] = None,
        penetration: Optional[Union[str, List[str]]] = None,
        group: Optional[str] = None,
    ) -> Dict[str, int]:
        """
        Fetch device counts from DocumentDB with optimized batch queries.
        Returns: Dict[str, int] mapping version to device count (max total_reported per version)
        """
        from datetime import datetime

        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import log_operation, logger

        # Handle backward compatibility for group parameter
        effective_penetration = penetration
        if effective_penetration is None and group is not None:
            log_operation(
                "DEPRECATED_GROUP_PARAMETER",
                details={
                    "message": "Using deprecated 'group' parameter. Please use 'penetration' instead.",
                    "group_value": group,
                    "caller": "fetch_device_counts_batch",
                },
                status="warning",
            )
            effective_penetration = group

        # Handle compound versions by expanding them into individual version strings
        expanded_versions = []
        version_mapping = {}  # Maps individual versions back to original compound versions

        for original_version in versions:
            if " + " in original_version:
                # Split compound version into individual versions
                individual_versions = [v.strip() for v in original_version.split(" + ")]
                expanded_versions.extend(individual_versions)
                # Map each individual version back to the original compound version
                for individual_version in individual_versions:
                    version_mapping[individual_version] = original_version
            else:
                expanded_versions.append(original_version)
                version_mapping[original_version] = original_version

        # Remove duplicates while preserving order
        unique_expanded_versions = []
        seen = set()
        for version in expanded_versions:
            if version not in seen and version:  # Skip empty strings
                unique_expanded_versions.append(version)
                seen.add(version)

        # Build batch query for all expanded versions
        query = {
            "attributes.imageName": {"$in": unique_expanded_versions},
            "metrics_date": f"{compare_date} 00:00:00",
        }

        # Only add partner filter if partner is not None or empty
        # For rdkc platform, preserve original case; for others, convert to lowercase
        if partner and partner.strip():
            if platform == "rdkc":
                query["attributes.partner"] = partner
            else:
                query["attributes.partner"] = partner.lower()

        # Add penetration filtering for device count mapping accuracy
        # This ensures device counts are specific to the population group
        if effective_penetration is not None:
            try:
                self._inject_penetration_filter(
                    query,
                    effective_penetration,
                    context="fetch_device_counts_batch",
                )
            except PenetrationFilterResolutionError:
                return {version: 0 for version in versions}

        # rdk_type filter not needed - versions + partner are sufficient for device count extraction
        # CRITICAL FIX: Remove feature filter from daily_metrics queries
        # Affected device counts should depend ONLY on versions, not features
        # This fixes the bug where "usr" feature returned zero affected counts

        # Process date fields to match working version behavior
        processed_query = process_date_fields_in_query(query)

        # Prepare input parameters for logging
        input_params = {
            "versions": versions,
            "partner": partner,
            "compare_date": compare_date,
            "platform": platform,
            "feature": feature,
            "group": group,
            "expanded_versions": unique_expanded_versions,
        }

        # Device count fetch details logged in comprehensive summary
        # Use connection manager to get the proper database
        collection = self.connection_manager.get_daily_metrics_collection()

        # Get database context for logging
        db_name = os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
        collection_name = "daily_metrics"
        connection_type = (
            "documentdb_production"
            if self.connection_manager.is_production
            else "mongodb_local"
        )

        collection_info = {
            "database": db_name,
            "collection": collection_name,
            "connection_type": connection_type,
        }

        # Track date transformations
        date_transformations = {
            "original_date_string": f"{compare_date} 00:00:00",
            "processed_date_value": str(
                processed_query.get("metrics_date", f"{compare_date} 00:00:00")
            ),
        }

        try:
            query_start_time = datetime.now()
            # CRITICAL FIX: Use processed_query instead of query
            cursor = collection.find(processed_query)
            try:
                documents = list(cursor)
            finally:
                cursor.close()  # Release connection back to pool
            query_duration = (datetime.now() - query_start_time).total_seconds()
            self.query_counter += 1
            self.query_duration_sum += query_duration

            # Group documents by individual version for analysis
            individual_version_documents = {v: [] for v in unique_expanded_versions}
            for doc in documents:
                version = doc.get("attributes", {}).get("imageName", "")
                if version in individual_version_documents:
                    individual_version_documents[version].append(doc)

            # Log successful query
            execution_results = {
                "documents_found": len(documents),
                "query_duration_ms": round(query_duration * 1000, 1),
                "success": True,
                "versions_with_data": [
                    v for v, docs in individual_version_documents.items() if docs
                ],
            }

            self._log_query_context(
                operation="device_count_query",
                input_params=input_params,
                processed_query=processed_query,
                collection_info=collection_info,
                date_transformations=date_transformations,
                execution_results=execution_results,
                status="success" if documents else "warning",
            )

        except Exception as e:
            # Log error with unified function
            execution_results = {
                "documents_found": 0,
                "query_duration_ms": 0,
                "success": False,
                "error": str(e),
            }

            self._log_query_context(
                operation="device_count_query",
                input_params=input_params,
                processed_query=processed_query,
                collection_info=collection_info,
                date_transformations=date_transformations,
                execution_results=execution_results,
                status="error",
            )
            return {v: 0 for v in versions}

        # Extract device counts from grouped documents and map back to original versions
        device_count_map = {}

        # Process each individual version to get device counts
        individual_device_counts = {}
        for individual_version in unique_expanded_versions:
            docs = individual_version_documents.get(individual_version, [])
            total_devices_values = []
            for doc in docs:
                parameters = doc.get("parameters", {})
                for param_data in parameters.values():
                    metrics = param_data.get("metrics", {})
                    total_reported = metrics.get("total_reported", 0)
                    if total_reported > 0:
                        total_devices_values.append(total_reported)
            individual_device_counts[individual_version] = (
                max(total_devices_values) if total_devices_values else 0
            )

        # Map individual version counts back to original compound versions
        for original_version in versions:
            if " + " in original_version:
                # For compound versions, sum the device counts of individual versions
                individual_versions = [v.strip() for v in original_version.split(" + ")]
                total_count = sum(
                    individual_device_counts.get(v, 0) for v in individual_versions
                )
                device_count_map[original_version] = total_count
            else:
                # For simple versions, use the individual count directly
                device_count_map[original_version] = individual_device_counts.get(
                    original_version, 0
                )

        # Device extraction results logging (DEBUG level only)
        if is_debug_enabled():
            log_operation(
                "DEVICE COUNT EXTRACTION RESULTS",
                details={
                    "device_count_map": device_count_map,
                    "successful_extractions": len(
                        [v for v, count in device_count_map.items() if count > 0]
                    ),
                    "zero_count_versions": [
                        v for v, count in device_count_map.items() if count == 0
                    ],
                    "total_devices_found": sum(device_count_map.values()),
                    "extraction_summary": {
                        v: {"device_count": count, "has_data": count > 0}
                        for v, count in device_count_map.items()
                    },
                },
                status="debug",
            )

        return device_count_map

    @profile_operation("vtc_fetch", metadata={"component": "data_fetcher"})
    def fetch_vtc_entries(
        self,
        platform: Optional[str] = None,
        partner: Optional[str] = None,
        feature: Optional[str] = None,
        compare_date: Optional[str] = None,
        penetration: Optional[Union[str, List[str]]] = None,
        group: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fetch VTC entries from the VTC collection using filters. Returns a list of VTC entry dicts.
        """
        from datetime import datetime, timedelta

        from src.utils.logger import log_operation, logger

        collection = self.connection_manager.get_vtc_collection()

        # Handle backward compatibility for group parameter
        effective_penetration = penetration
        if effective_penetration is None and group is not None:
            log_operation(
                "DEPRECATED_GROUP_PARAMETER",
                details={
                    "message": "Using deprecated 'group' parameter. Please use 'penetration' instead.",
                    "group_value": group,
                    "caller": "fetch_vtc_entries",
                },
                status="warning",
            )
            effective_penetration = group

        # Get database context for logging
        db_name = os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
        collection_name = "vtc"
        connection_type = (
            "documentdb_production"
            if self.connection_manager.is_production
            else "mongodb_local"
        )

        collection_info = {
            "database": db_name,
            "collection": collection_name,
            "connection_type": connection_type,
        }

        query = {}
        if platform:
            query["platform"] = platform
        if partner:
            query["partner"] = partner
        if compare_date:
            # Environment-aware date handling:
            # - Production DocumentDB: Uses string dates → keep as string
            # - Local MongoDB: Uses datetime objects → convert string to datetime
            # - Unless VTC_USE_STRING_DATES is set (for test environments with string dates)
            if isinstance(compare_date, str):
                from datetime import datetime

                # Check if we should force string dates for VTC (test environment)
                if os.environ.get("VTC_USE_STRING_DATES", "").lower() == "true":
                    # Force string dates for VTC (test environment)
                    query["compare_date"] = compare_date
                elif not self.connection_manager.is_production:
                    # Local MongoDB: convert string to datetime object
                    try:
                        query["compare_date"] = datetime.strptime(
                            compare_date, "%Y-%m-%d"
                        )
                    except ValueError:
                        # If parsing fails, use as-is
                        query["compare_date"] = compare_date
                else:
                    # Production DocumentDB: use string as-is (original behavior)
                    query["compare_date"] = compare_date
            else:
                query["compare_date"] = compare_date
        # Note: VTC collection does not have a 'feature' field, so we do not filter on feature here
        if effective_penetration:
            tag_tokens = self._collect_tag_tokens(effective_penetration)
            subtype_strict_mode = is_subtype_strict()

            if tag_tokens:
                if len(tag_tokens) == 1:
                    query["xconf_group"] = tag_tokens[0]
                else:
                    query["xconf_group"] = {"$in": tag_tokens}
            elif isinstance(effective_penetration, list):
                if subtype_strict_mode and is_sub_type_sequence(effective_penetration):
                    tokens = [
                        str(token).strip()
                        for token in effective_penetration
                        if token is not None and str(token).strip()
                    ]
                    canonical_tokens = list(dict.fromkeys(tokens))
                    query["xconf_group"] = {"$in": canonical_tokens}

                    log_operation(
                        "COMBINED_PENETRATION_SUBTYPE",
                        details={
                            "tokens": canonical_tokens,
                            "token_count": len(canonical_tokens),
                            "query_type": "vtc_query",
                            "caller": "fetch_vtc_entries",
                            "subtype_strict_mode": subtype_strict_mode,
                        },
                        status="info",
                    )
                else:
                    normalized_penetrations = normalize_penetration_components(
                        effective_penetration
                    )
                    query["xconf_group"] = {"$in": normalized_penetrations}
            else:
                token_str = str(effective_penetration).strip()
                if not token_str:
                    query.pop("xconf_group", None)
                elif subtype_strict_mode and is_sub_type_token(token_str):
                    query["xconf_group"] = token_str

                    log_operation(
                        "PENETRATION_SUBTYPE_TOKEN",
                        details={
                            "token": token_str,
                            "token_count": 1,
                            "query_type": "vtc_query",
                            "caller": "fetch_vtc_entries",
                            "subtype_strict_mode": subtype_strict_mode,
                        },
                        status="info",
                    )
                else:
                    normalized_penetration = normalize_penetration(token_str)
                    query["xconf_group"] = normalized_penetration

        input_params = {
            "platform": platform,
            "partner": partner,
            "feature": feature,
            "compare_date": compare_date,
            "penetration": penetration,
            "group": group,  # Keep for backward compatibility logging
        }

        cursor = collection.find(query)
        try:
            vtc_entries = list(cursor)
        finally:
            cursor.close()  # Release connection back to pool

        execution_results = {"documents_found": len(vtc_entries), "success": True}

        run_ids: List[str] = []
        for entry in vtc_entries:
            if not isinstance(entry, dict):
                continue
            candidate = entry.get("run_id")
            if candidate:
                run_ids.append(str(candidate))
            else:
                fallback = entry.get("_id")
                if fallback is not None:
                    run_ids.append(str(fallback))

        # Log with unified function
        self._log_query_context(
            operation="vtc_query",
            input_params=input_params,
            processed_query=query,
            collection_info=collection_info,
            execution_results=execution_results,
            status="success" if vtc_entries else "warning",
            run_id=run_ids or None,
        )
        # Enrich with start_date/end_date for downstream logic (15-day window, as in legacy)
        # FIXED: Match legacy behavior - 15 days ENDING on compare_date (not centered)
        for entry in vtc_entries:
            compare_date_str = entry.get("compare_date")
            if compare_date_str:
                try:
                    compare_date_dt = datetime.strptime(compare_date_str, "%Y-%m-%d")
                    # Legacy behavior: 15 days before compare_date TO compare_date (inclusive)
                    entry["start_date"] = compare_date_dt - timedelta(days=15)
                    entry["end_date"] = compare_date_dt
                except Exception:
                    entry["start_date"] = entry["end_date"] = None
        return vtc_entries

    def find_documents(
        self, collection_name, query=None, limit=None, database_name=None
    ):
        """
        Generic document finder for any collection.

        Args:
            collection_name: Name of the collection to query
            query: MongoDB query dict (default: {} for all documents)
            limit: Maximum number of documents to return
            database_name: Database name (default: uses connection manager default)

        Returns:
            List of documents matching the query
        """
        from datetime import datetime

        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import log_operation, logger

        if query is None:
            query = {}

        # Get database context for logging
        actual_db_name = database_name or os.environ.get(
            "RELEASE_HOUND_DB_NAME", "release_hound_2_0"
        )
        connection_type = (
            "documentdb_production"
            if self.connection_manager.is_production
            else "mongodb_local"
        )

        collection_info = {
            "database": actual_db_name,
            "collection": collection_name,
            "connection_type": connection_type,
        }

        input_params = {
            "collection_name": collection_name,
            "database_name": database_name,
            "query": query,
            "limit": limit,
        }

        try:
            # Get collection through connection manager
            if database_name:
                collection = self.connection_manager.get_collection(
                    database_name, collection_name
                )
            else:
                # Use default database
                db_name = os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
                collection = self.connection_manager.get_collection(
                    db_name, collection_name
                )

            # Process date fields to match working version behavior
            processed_query = process_date_fields_in_query(query)

            query_start_time = datetime.now()

            # Execute query
            cursor = collection.find(processed_query)
            if limit:
                cursor = cursor.limit(limit)

            try:
                documents = list(cursor)
            finally:
                cursor.close()  # Always close cursor to release connection back to pool

            query_duration = (datetime.now() - query_start_time).total_seconds()
            self.query_counter += 1
            self.query_duration_sum += query_duration

            # Log with unified function
            execution_results = {
                "documents_found": len(documents),
                "query_duration_ms": round(query_duration * 1000, 1),
                "success": True,
            }

            self._log_query_context(
                operation="generic_document_query",
                input_params=input_params,
                processed_query=processed_query,
                collection_info=collection_info,
                execution_results=execution_results,
                status="success",
            )

            return documents

        except Exception as e:
            # Log error with unified function
            execution_results = {
                "documents_found": 0,
                "query_duration_ms": 0,
                "success": False,
                "error": str(e),
            }

            self._log_query_context(
                operation="generic_document_query",
                input_params=input_params,
                processed_query=query,
                collection_info=collection_info,
                execution_results=execution_results,
                status="error",
            )
            return []

    def find_documents_by_date_range(
        self,
        collection_name,
        date_field,
        start_date,
        end_date,
        additional_filters=None,
        database_name=None,
    ):
        """
        Query documents by date range for any collection.

        Args:
            collection_name: Name of the collection to query
            date_field: Name of the date field to filter on
            start_date: Start date (datetime or string)
            end_date: End date (datetime or string)
            additional_filters: Additional query filters (dict)
            database_name: Database name (default: uses connection manager default)

        Returns:
            List of documents within the date range
        """
        import os
        from datetime import datetime, timedelta

        from src.utils.date_utils import process_date_fields_in_query
        from src.utils.logger import log_operation, logger

        try:
            # Get collection through connection manager
            if database_name:
                collection = self.connection_manager.get_collection(
                    database_name, collection_name
                )
            else:
                # Use default database
                db_name = os.environ.get("RELEASE_HOUND_DB_NAME", "release_hound_2_0")
                collection = self.connection_manager.get_collection(
                    db_name, collection_name
                )

            # Parse dates if they're strings
            if isinstance(start_date, str):
                if "T" in start_date:
                    start_dt = datetime.fromisoformat(start_date.replace("Z", "+00:00"))
                else:
                    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
            else:
                start_dt = start_date

            if isinstance(end_date, str):
                if "T" in end_date:
                    end_dt = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
                else:
                    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
            else:
                end_dt = end_date

            # Generate date candidates for exact matching (DocumentDB optimization)
            date_candidates = []
            current_date = start_dt
            while current_date <= end_dt:
                # Use space separator format to match working version
                date_candidates.append(current_date.strftime("%Y-%m-%d 00:00:00"))
                current_date += timedelta(days=1)

            all_documents = []
            successful_queries = 0
            failed_queries = 0
            empty_queries = 0
            total_duration = 0
            docs_per_date = {}

            for date_str in date_candidates:
                try:
                    # Build query for this specific date
                    query = {date_field: date_str}

                    # Add additional filters if provided
                    if additional_filters:
                        query.update(additional_filters)

                    # Process date fields to match working version behavior
                    processed_query = process_date_fields_in_query(query)

                    query_start_time = datetime.now()

                    # Execute query for this date - no limit applied
                    cursor = collection.find(processed_query)
                    try:
                        documents = list(cursor)
                    finally:
                        cursor.close()  # Release connection back to pool
                    query_duration = (datetime.now() - query_start_time).total_seconds()

                    date_only = date_str.split(" ")[0]
                    docs_per_date[date_only] = len(documents)

                    if documents:
                        all_documents.extend(documents)
                        successful_queries += 1
                    else:
                        empty_queries += 1

                    total_duration += query_duration
                    self.query_counter += 1
                    self.query_duration_sum += query_duration

                except Exception as e:
                    failed_queries += 1
                    # Only log individual errors at DEBUG level
                    if is_debug_enabled():
                        self.logger.debug(
                            f"Failed to query {collection_name} for date {date_str}",
                            extra={"date": date_str, "error": str(e)},
                        )
                    continue

            # Calculate statistics
            if docs_per_date:
                doc_counts = list(docs_per_date.values())
                avg_docs = sum(doc_counts) / len(doc_counts) if doc_counts else 0
                max_docs = max(doc_counts) if doc_counts else 0
                min_docs = min(doc_counts) if doc_counts else 0
            else:
                avg_docs = max_docs = min_docs = 0

            # Single consolidated summary log
            log_operation(
                "Date Range Document Fetch Complete",
                details={
                    "collection": collection_name,
                    "date_field": date_field,
                    "date_range": f"{start_dt.strftime('%Y-%m-%d')} to {end_dt.strftime('%Y-%m-%d')}",
                    "results": {
                        "total_documents": len(all_documents),
                        "days_with_data": successful_queries,
                        "days_without_data": empty_queries,
                        "days_failed": failed_queries,
                        "total_days_queried": len(date_candidates),
                    },
                    "performance": {
                        "total_duration_s": round(total_duration, 2),
                        "avg_query_ms": round(
                            (total_duration / len(date_candidates) * 1000), 1
                        )
                        if date_candidates
                        else 0,
                    },
                    "data_distribution": {
                        "avg_docs_per_day": round(avg_docs, 1),
                        "max_docs_per_day": max_docs,
                        "min_docs_per_day": min_docs,
                    },
                },
                status="success" if failed_queries == 0 else "warning",
            )

            return all_documents

        except Exception as e:
            log_operation(
                "DATE RANGE DOCUMENT FETCH ERROR",
                details={
                    "collection": collection_name,
                    "date_field": date_field,
                    "error": str(e),
                },
                status="error",
            )
            return []

    def fetch_daily_metrics_for_hierarchical(
        self,
        versions: List[str],
        start_date: Any,
        end_date: Any,
        feature: str,
        **filters,
    ) -> Union[List[Dict], pd.DataFrame]:
        """
        Intelligent fetch that returns appropriate format based on feature config.

        Args:
            versions: List of version strings to fetch
            start_date: Start date for the query
            end_date: End date for the query
            feature: Feature name to check for hierarchical settings
            **filters: Additional query filters

        Returns:
            Raw documents list if hierarchical enabled, DataFrame otherwise
        """
        # Check if feature has hierarchical processing enabled
        try:
            # Import here to avoid circular dependency
            from shared.ATA.orchestration.workflow_coordinator import (
                WorkflowCoordinator,
            )

            # Get feature config
            temp_coordinator = WorkflowCoordinator(self.connection_manager, self.logger)
            feature_config = temp_coordinator._load_pipeline_configuration(feature)
            hierarchical_settings = feature_config.get("hierarchical_settings", {})

            if hierarchical_settings.get("enabled", False):
                # Return raw documents for hierarchical processing
                self.logger.info(
                    f"Feature {feature} has hierarchical processing enabled, returning raw documents"
                )
                return self.fetch_daily_metrics_bulk_raw(
                    versions, start_date, end_date, feature, **filters
                )
            else:
                # Return DataFrame for flat processing
                self.logger.info(
                    f"Feature {feature} uses flat processing, returning DataFrame"
                )
                return self.fetch_daily_metrics_bulk(
                    versions, start_date, end_date, feature, **filters
                )
        except Exception as e:
            self.logger.warning(
                f"Failed to determine hierarchical settings for {feature}: {e}, using DataFrame"
            )
            # Default to DataFrame
            return self.fetch_daily_metrics_bulk(
                versions, start_date, end_date, feature, **filters
            )

    def _get_sample_document_safe(self, collection):
        """
        Safely get a sample document from collection with proper cursor management.
        """
        try:
            if collection.count_documents({}) > 0:
                cursor = collection.find({}).limit(1)
                try:
                    docs = list(cursor)
                    return docs[0] if docs else None
                finally:
                    cursor.close()  # Release connection back to pool
            return None
        except Exception:
            return None

    def get_query_statistics(self, emit_otel: bool = True) -> Dict[str, Any]:
        """
        Get database query statistics for the current session.

        Args:
            emit_otel: If True, emit statistics as OTEL attributes for ES/Grafana

        Returns:
            Dict containing:
            - total_queries: Total number of database queries executed
            - total_duration_seconds: Total time spent on queries
            - average_query_ms: Average query time in milliseconds
            - queries_per_second: Query throughput if duration > 0
        """
        avg_query_ms = 0
        queries_per_second = 0

        if self.query_counter > 0:
            avg_query_ms = (self.query_duration_sum / self.query_counter) * 1000

        if self.query_duration_sum > 0:
            queries_per_second = self.query_counter / self.query_duration_sum

        stats = {
            "total_queries": self.query_counter,
            "total_duration_seconds": round(self.query_duration_sum, 3),
            "average_query_ms": round(avg_query_ms, 2),
            "queries_per_second": round(queries_per_second, 2),
        }

        # Emit query statistics as top-level OTEL attributes for ES/Grafana queries
        if emit_otel and self.query_counter > 0:
            log_operation(
                "Database Query Statistics",
                details={
                    "average_query_ms": stats["average_query_ms"],
                    "queries_per_second": stats["queries_per_second"]
                },
                status="info",
                # Top-level attributes for ES/Grafana queries
                query_count=self.query_counter,
                fetch_duration_seconds=round(self.query_duration_sum, 3)
            )

        return stats

    @profile_operation("crashes_simple_fetch", metadata={"component": "data_fetcher"})
    def fetch_crashes_simple(
        self,
        target_date: Any,
        versions: List[str],
        partner: str,
        penetration: Optional[Union[str, List[str]]] = None,
        start_date: Optional[Any] = None,
        end_date: Optional[Any] = None,
        run_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Simple fetch for crashes data - returns raw documents without aggregation.

        This is the FAST path: ~150ms per query vs 170-700s for aggregation pipeline.
        Processing is done by vectorized pandas in metrics_calculator.py.

        Args:
            target_date: Target date for the query
            versions: List of firmware versions
            partner: Partner name
            penetration: Optional penetration filter(s)
            start_date: Start of date range
            end_date: End of date range
            run_id: Optional VTC run_id for Elasticsearch correlation

        Returns:
            List of raw daily_metrics documents for crashes
        """
        from datetime import datetime

        def _normalize_date(value: Any) -> datetime:
            if isinstance(value, datetime):
                return value
            if isinstance(value, str):
                try:
                    return datetime.strptime(value[:10], "%Y-%m-%d")
                except ValueError:
                    return datetime.fromisoformat(value.replace("Z", "+00:00"))
            return value

        target_date_obj = _normalize_date(target_date)
        start_date_obj = _normalize_date(start_date) if start_date is not None else target_date_obj
        end_date_obj = _normalize_date(end_date) if end_date is not None else target_date_obj

        # Build simple match query
        query = {
            "feature": "crashes",
            "metrics_date": {"$gte": start_date_obj, "$lte": end_date_obj},
            "attributes.imageName": {"$in": versions},
        }

        if partner:
            query["attributes.partner"] = partner.lower()

        if penetration:
            if isinstance(penetration, list):
                query["xconf_group"] = {"$in": penetration}
            else:
                query["xconf_group"] = penetration

        # Minimal projection - only fields needed for processing
        projection = {
            "attributes.imageName": 1,
            "attributes.partner": 1,
            "xconf_group": 1,
            "metrics_date": 1,
            "parameters": 1,
            "_id": 0,
        }

        collection = self.connection_manager.get_daily_metrics_collection()

        # ============ STRUCTURED OTEL QUERY LOG ============
        # Log query with run_id correlation - run_id already provides full context
        # (feature, partner, versions, penetration, dates from VTC entry)

        self.logger.info(
            f"[MONGODB_QUERY] {collection.name}.find() for feature=crashes, "
            f"versions={versions}, date_range={start_date_obj.strftime('%Y-%m-%d')} to {end_date_obj.strftime('%Y-%m-%d')}, "
            f"partner={partner}, penetration={penetration}",
            extra={"run_id": run_id} if run_id else {}
        )

        self._log_query_context(
            operation="crashes_simple_fetch",
            input_params={
                "target_date": str(target_date_obj),
                "start_date": str(start_date_obj),
                "end_date": str(end_date_obj),
                "versions": versions,
                "partner": partner,
                "penetration": penetration,
            },
            processed_query={"query": query},
            collection_info={"collection": collection.name},
            status="info",
        )

        import time
        fetch_start = time.time()
        results = list(collection.find(query, projection))
        fetch_elapsed = time.time() - fetch_start

        # Log query result with OTEL attributes - correlated via run_id
        self.logger.info(
            f"[QUERY_RESULT] Retrieved {len(results)} documents in {fetch_elapsed:.3f}s",
            extra={
                "db_query_result_count": len(results),
                "db_query_duration_seconds": round(fetch_elapsed, 3),
                **({"run_id": run_id} if run_id else {})
            }
        )
        return results
