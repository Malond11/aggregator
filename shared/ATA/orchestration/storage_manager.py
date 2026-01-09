"""
Manages storage operations for ATA analysis results
Handles both DocumentDB storage and S3 exports

Key responsibilities:
- Store analysis results in DocumentDB
- Export results to S3 (JSON + CSV companions)
- Handle storage failures gracefully
- Provide storage statistics
"""

import csv
import io
import json
import os
import time
import logging  # Still needed to control third-party module log levels
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
# Use Powertools logger instead of standard logging
from src.utils.logger import logger, log_operation

class StorageManager:
    """Manages storage operations for ATA analysis results, with statistics and optional monitoring hooks"""
    def __init__(self, connection_manager, metrics_hook=None, collection_name=None):
        self.connection_manager = connection_manager
        # Use StructuredLogger for consistent logging
        self.logger = logger
        self.metrics_hook = metrics_hook  # Optional callback for monitoring/metrics
        
        # Read collection name from environment variable if not provided
        if collection_name is None:
            collection_name = os.environ.get('ATA_COLLECTION_NAME')
        
        # Validate that collection name is set
        if not collection_name:
            raise ValueError(
                "ATA_COLLECTION_NAME environment variable is required but not set. "
                "Please set ATA_COLLECTION_NAME in your Lambda environment variables."
            )
        
        self.collection_name = collection_name  # Configurable collection name

    def store_ata_results(self, results: List[Dict]) -> Dict[str, Any]:
        """
        Store ATA analysis results in DocumentDB using delete-and-insert strategy.
        Deletes all existing documents for the feature+date, then inserts new ones.
        Returns a dict with statistics: attempted, stored, deleted, failed, errors.
        Calls metrics_hook if provided.
        """
        from datetime import datetime
        from pymongo import InsertOne
        from pymongo.errors import BulkWriteError
        
        start_time = time.time()  # Track total execution time
        
        stats = {
            'attempted': len(results),
            'stored': 0,
            'deleted': 0,
            'failed': 0,
            'errors': [],
            'prev_count': 0,
            'validation_errors': []
        }
        
        try:
            if not results:
                self.logger.warning("DocumentDB Storage: No results provided - skipping storage")
                return stats

            # SMART HIERARCHY FIX: Apply intelligent content fixing before storage
            fixed_results = []

            # Import the smart fixer
            from shared.ATA.schema.smart_hierarchy_fixer import SmartHierarchyFixer
            fixer = SmartHierarchyFixer(logger=self.logger)

            self.logger.info(f"🔄 SMART FIX: Checking {len(results)} results for misplaced content")

            for result in results:
                if 'parameters' in result and isinstance(result['parameters'], dict):
                    # Apply universal hierarchy fix (works for any feature)
                    try:
                        fixed_params = fixer.detect_and_fix(result['parameters'])
                        if fixed_params != result['parameters']:
                            # Parameters were fixed
                            fixed_result = result.copy()
                            fixed_result['parameters'] = fixed_params
                            fixed_results.append(fixed_result)
                        else:
                            # No fixes needed
                            fixed_results.append(result)
                    except Exception as e:
                        self.logger.error(f"🔄 UNIVERSAL FIX: Failed to fix hierarchy: {e}")
                        # If fixing fails, use original
                        fixed_results.append(result)
                else:
                    # No parameters or not a dict, use as-is
                    fixed_results.append(result)

            # Use the fixed results for the rest of the processing
            results = fixed_results

            collection = self.connection_manager.get_collection("release_hound_2_0", self.collection_name)

            # STEP 1: VALIDATION - Extract and validate uniform feature/date
            first_doc = results[0]
            reference_feature = first_doc.get('feature')
            reference_date = first_doc.get('metrics_date')
            
            if not reference_feature or not reference_date:
                stats['failed'] = len(results)
                stats['errors'].append('First document missing feature or metrics_date')
                self.logger.error(f"Invalid first document: feature={reference_feature}, date={reference_date}")
                return stats
            
            # Validate ALL documents have matching feature/date and required fields
            valid_results = []
            for i, doc in enumerate(results):
                run_id = doc.get('run_id')
                feature = doc.get('feature')
                metrics_date = doc.get('metrics_date')
                
                # Check required fields
                if not run_id or not feature or not metrics_date:
                    stats['validation_errors'].append({
                        'index': i,
                        'error': 'Missing required fields'
                    })
                    stats['failed'] += 1
                    continue
                
                # Check uniformity
                if feature != reference_feature or metrics_date != reference_date:
                    stats['validation_errors'].append({
                        'index': i,
                        'error': f'Feature/date mismatch: expected {reference_feature}/{reference_date}, got {feature}/{metrics_date}'
                    })
                    stats['failed'] += 1
                    continue
                
                valid_results.append(doc)
            
            if not valid_results:
                self.logger.error(f"No valid documents after validation. Errors: {stats['validation_errors'][:5]}")
                return stats
            
            storage_msg = f"DocumentDB Storage: Storing {len(valid_results)} results for {reference_feature}/{reference_date}"
            self.logger.info(storage_msg)
            
            # STEP 2: COUNT EXISTING (for logging/safety)
            delete_filter = {
                'feature': reference_feature,
                'metrics_date': reference_date
            }
            prev_count = collection.count_documents(delete_filter)
            stats['prev_count'] = prev_count
            
            if prev_count > 0:
                self.logger.info(f"DocumentDB Storage: Found {prev_count} existing documents to replace")
            
            # STEP 3: SAFETY CHECK - Abort if empty results but data exists
            if len(valid_results) == 0 and prev_count > 0:
                stats['errors'].append(f"Safety: Refusing to delete {prev_count} documents with empty replacement")
                self.logger.error(f"SAFETY: Blocked deletion of {prev_count} documents with empty replacement")
                return stats
            
            # STEP 4: DELETE EXISTING DOCUMENTS
            if prev_count > 0:
                try:
                    delete_result = collection.delete_many(delete_filter)
                    stats['deleted'] = delete_result.deleted_count
                    self.logger.info(f"Deleted {delete_result.deleted_count} existing documents for feature '{feature}' on {metrics_date}")
                except Exception as e:
                    stats['errors'].append(f"Delete failed: {str(e)}")
                    self.logger.error(f"Failed to delete existing documents: {e}")
                    return stats
            
            # STEP 5: INSERT NEW DOCUMENTS IN BATCHES (keeping same batch logic for visibility)
            batch_size = 25
            total_batches = (len(valid_results) + batch_size - 1) // batch_size
            self.logger.info(f"DocumentDB Storage: Processing {len(valid_results)} documents in {total_batches} batches of {batch_size}")
            
            for batch_num, batch_start in enumerate(range(0, len(valid_results), batch_size), 1):
                batch_end = min(batch_start + batch_size, len(valid_results))
                batch = valid_results[batch_start:batch_end]
                batch_start_time = time.time()
                
                try:
                    # Use insert_many for this batch (no upsert needed since we deleted)
                    insert_result = collection.insert_many(
                        batch,
                        ordered=False,
                        bypass_document_validation=True
                    )
                    
                    stats['stored'] += len(insert_result.inserted_ids)
                    
                    # Calculate batch execution time
                    batch_time = time.time() - batch_start_time
                    
                    # Log progress for EACH batch for better visibility (same format as before)
                    self.logger.info(
                        f"DocumentDB Batch {batch_num}/{total_batches}: "
                        f"Processed documents {batch_start + 1}-{batch_end} "
                        f"({batch_end - batch_start} docs) in {batch_time:.2f}s"
                    )
                    
                except BulkWriteError as bwe:
                    # Handle partial insert failure
                    inserted = bwe.details.get('nInserted', 0)
                    stats['stored'] += inserted
                    write_errors = bwe.details.get('writeErrors', [])
                    stats['failed'] += len(write_errors)
                    
                    for error in write_errors[:5]:
                        stats['errors'].append({
                            'index': batch_start + error.get('index'),
                            'error': error.get('errmsg')
                        })
                    
                    self.logger.warning(
                        f"Batch {batch_num} partial failure: {inserted}/{len(batch)} inserted"
                    )
                    
                except Exception as e:
                    stats['failed'] += len(batch)
                    stats['errors'].append(f"Batch {batch_num} insert failed: {str(e)}")
                    self.logger.error(f"Failed to insert batch {batch_num}: {e}")
            
            # Calculate summary metrics
            elapsed_time = time.time() - start_time
            total_new = stats['stored']  # All are new since we deleted first
            total_updated = 0  # No updates in delete-and-insert approach
            unchanged = 0  # No unchanged in this approach
            
            # Log summary with timing
            if stats['failed'] == 0:
                success_msg = f"DocumentDB Storage completed: New: {total_new}, Updated: {total_updated}, Unchanged: {unchanged} documents in {elapsed_time:.2f}s (deleted {stats['deleted']} old)"
                self.logger.info(success_msg)
            else:
                warning_msg = f"DocumentDB Storage: {stats['stored']} stored, {stats['failed']} failed out of {stats['attempted']} in {elapsed_time:.2f}s"
                self.logger.warning(warning_msg)
            
            if self.metrics_hook:
                try:
                    self.metrics_hook('ata_storage', stats)
                except Exception as e:
                    self.logger.warning(f"Metrics hook failed: {e}")
            return stats
            
        except Exception as e:
            self.logger.error(f"DocumentDB Storage Error: {e}")
            stats['failed'] = stats['attempted']
            stats['errors'].append({'bulk': str(e)})
            if self.metrics_hook:
                try:
                    self.metrics_hook('ata_storage', stats)
                except Exception as e2:
                    self.logger.warning(f"Metrics hook failed: {e2}")
            return stats

    def get_results_by_run_id(self, run_id: str, feature: str, compare_date: str = None) -> List[Dict]:
        """
        Fetch all ATA results for a specific run_id.
        Used for aggregating distributed worker results (e.g., crashes feature).
        
        Args:
            run_id: Unique run identifier
            feature: Feature name (e.g., 'crashes')
            compare_date: Optional compare date for additional filtering
            
        Returns:
            List of result documents
        """
        try:
            collection = self.connection_manager.get_collection("release_hound_2_0", self.collection_name)
            
            # Build query
            query = {
                'run_id': run_id,
                'feature': feature
            }
            
            # Add compare_date if provided
            if compare_date:
                query['compare_date'] = compare_date
            
            self.logger.info(f"Fetching results for run_id={run_id}, feature={feature}, compare_date={compare_date}")
            
            # Execute query and convert to list
            results = list(collection.find(query))
            
            self.logger.info(f"Found {len(results)} results for run_id={run_id}")
            
            return results
            
        except Exception as e:
            self.logger.error(f"Error fetching results by run_id: {e}")
            return []
    
    def _apply_smart_hierarchy_fix(self, results: List[Dict], parameters: Optional[Dict[str, Any]] = None) -> List[Dict]:
        """
        Apply HierarchyConsolidator and SmartHierarchyFixer to hierarchical data before storage/export.
        This ensures both structural consolidation and semantic ordering are correct.

        Args:
            results: List of ATA analysis results
            parameters: Optional parameters containing feature information

        Returns:
            List of results with correctly structured and ordered hierarchical data
        """
        if not results or not parameters:
            return results

        feature = parameters.get('feature', '')

        # Only apply for hierarchical features
        if feature not in ['speed_test', 'crashes', 'web_config', 'app_errors']:
            return results

        # Crashes must retain every reconstructed slice exactly as produced by the coordinator.
        # Skip all consolidation/semantic adjustments to avoid merging or shuffling data.
        if feature == 'crashes':
            self.logger.info(
                "🔧 Hierarchical Processing: Skipped for crashes to preserve raw reconstructed slices"
            )
            return results

        try:
            from shared.ATA.schema.smart_hierarchy_fixer import SmartHierarchyFixer
            from shared.ATA.schema.hierarchy_consolidator import HierarchyConsolidator

            self.logger.info(f"🔧 Hierarchical Processing: {len(results)} {feature} results")

            # Initialize processors
            consolidator = HierarchyConsolidator(logger=self.logger)
            fixer = SmartHierarchyFixer(logger=self.logger)

            fixed_results = []
            consolidations_applied = 0
            fixes_applied = 0

            for result in results:
                if 'parameters' in result and isinstance(result['parameters'], dict):
                    original_params = result['parameters']

                    # Special handling for speed_test Download/Upload at top level
                    if 'Download' in original_params or 'Upload' in original_params:
                        self.logger.info(f"🚀 [SPEED_TEST] Skipping consolidation for Download/Upload parameters")
                        # Keep the structure as-is for speed_test parameters
                        fixed_result = result.copy()
                        fixed_results.append(fixed_result)
                        continue

                    # Debug: Log structure before consolidation
                    for param_name, param_data in original_params.items():
                        if isinstance(param_data, dict) and 'levelone' in param_data:
                            l1_count = len(param_data.get('levelone', []))
                            self.logger.debug(f"Before consolidation - {param_name}: {l1_count} levelone items")
                            # Check for duplicates at level2
                            for l1_item in param_data.get('levelone', []):
                                if isinstance(l1_item, dict) and 'leveltwo' in l1_item:
                                    l2_items = l1_item['leveltwo']
                                    l2_params = [item.get('parameter', '') for item in l2_items if isinstance(item, dict)]
                                    duplicates = [p for p in l2_params if l2_params.count(p) > 1]
                                    if duplicates:
                                        self.logger.warning(f"  Found duplicates in {param_name}/levelone/{l1_item.get('parameter', 'unknown')}/leveltwo: {set(duplicates)}")

                    # Step 1: Consolidate duplicate entries at same level
                    consolidated_params = consolidator.consolidate(original_params)

                    # Debug: Check if consolidation actually worked
                    consolidation_validation_failed = False
                    for param_name, param_data in consolidated_params.items():
                        if isinstance(param_data, dict) and 'levelone' in param_data:
                            for l1_item in param_data.get('levelone', []):
                                if isinstance(l1_item, dict) and 'leveltwo' in l1_item:
                                    l2_items = l1_item['leveltwo']
                                    l2_params = [item.get('parameter', '') for item in l2_items if isinstance(item, dict)]
                                    duplicates = [p for p in l2_params if l2_params.count(p) > 1]
                                    if duplicates:
                                        consolidation_validation_failed = True
                                        self.logger.error(f"  ❌ STILL has duplicates after consolidation: {param_name}/{l1_item.get('parameter', 'unknown')}: {set(duplicates)}")
                                        self.logger.error(f"     VTC: {result.get('base_version', 'unknown')} vs {result.get('compare_version', 'unknown')}")
                                        # Log the actual duplicate entries for debugging
                                        for dup_param in set(duplicates):
                                            dup_entries = [item for item in l2_items if item.get('parameter') == dup_param]
                                            self.logger.error(f"     Duplicate '{dup_param}' appears {len(dup_entries)} times")

                    if consolidation_validation_failed:
                        self.logger.error(f"⚠️  CRITICAL: Consolidation failed to remove all duplicates for {result.get('run_id', 'unknown')}")

                    if consolidated_params != original_params:
                        consolidations_applied += 1
                        self.logger.debug(f"📋 Consolidated duplicates for VTC: {result.get('vtc_spin', 'unknown')}")

                    # Step 2: Fix semantic ordering (percentages at wrong level)
                    fixed_params = fixer.detect_and_fix(consolidated_params)
                    if fixed_params != consolidated_params:
                        fixes_applied += 1
                        self.logger.debug(f"✅ Fixed semantic ordering for VTC: {result.get('vtc_spin', 'unknown')}")

                    # Create result with processed parameters
                    fixed_result = result.copy()
                    fixed_result['parameters'] = fixed_params
                    fixed_results.append(fixed_result)
                else:
                    # No parameters to fix, keep as is
                    fixed_results.append(result)

            # Log summary
            if consolidations_applied > 0 or fixes_applied > 0:
                self.logger.info(
                    f"✅ Hierarchical Processing Complete: "
                    f"Consolidated {consolidations_applied} duplicates, "
                    f"Fixed {fixes_applied} semantic issues"
                )
            else:
                self.logger.info(f"✅ Hierarchical Processing: No issues found in {feature} results")

            return fixed_results

        except Exception as e:
            self.logger.error(f"Hierarchical processing error: {e}")
            return results  # Return original if processing fails

    # ------------------------------------------------------------------
    # CSV companion export helpers
    # ------------------------------------------------------------------

    def _flatten_result_parameters_for_csv(self, result: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Flatten a single ATA result into CSV-ready metric rows."""

        parameters = result.get("parameters")
        if not isinstance(parameters, dict) or not parameters:
            return []

        feature = result.get("feature", "unknown")
        run_id = result.get("run_id") or result.get("id") or "unknown"
        metrics_date = self._format_csv_value(result.get("metrics_date"))
        xconf_group = result.get("xconf_group", "unknown")
        attributes = result.get("attributes") if isinstance(result.get("attributes"), dict) else {}
        base_total_count = attributes.get("base_total_count")
        compare_total_count = attributes.get("compare_total_count")

        rows: List[Dict[str, Any]] = []
        level_keys = ["levelone", "leveltwo", "levelthree", "levelfour", "levelfive"]

        def traverse(node: Dict[str, Any], path: List[str], level: int) -> None:
            metrics = node.get("metrics") if isinstance(node, dict) else None
            if isinstance(metrics, dict) and metrics:
                row: Dict[str, Any] = {
                    "feature": feature,
                    "run_id": run_id,
                    "metrics_date": metrics_date,
                    "xconf_group": xconf_group,
                    "base_total_count": base_total_count,
                    "compare_total_count": compare_total_count,
                    "parameter_path": "/".join(path),
                    "parameter": path[-1] if path else "",
                    "level": level,
                }

                for metric_key, metric_value in metrics.items():
                    row[metric_key] = self._format_csv_value(metric_value)

                rows.append(row)

            for idx, level_key in enumerate(level_keys, start=1):
                children = node.get(level_key) if isinstance(node, dict) else None
                if not isinstance(children, list):
                    continue
                for child in children:
                    if not isinstance(child, dict):
                        continue
                    child_parameter = child.get("parameter", f"level_{level + idx}")
                    traverse(child, path + [str(child_parameter)], level + 1)

        for marker, marker_node in parameters.items():
            if isinstance(marker_node, dict):
                traverse(marker_node, [str(marker)], 0)

        return rows

    def _format_csv_value(self, value: Any) -> Any:
        """Normalize values so they can be written safely to CSV."""
        if value is None:
            return ""

        if isinstance(value, (int, float, bool)):
            return value

        if isinstance(value, datetime):
            return value.isoformat()

        if hasattr(value, "isoformat"):
            try:
                return value.isoformat()
            except Exception:
                pass

        if isinstance(value, (list, dict)):
            try:
                return json.dumps(value, ensure_ascii=False)
            except Exception:
                return str(value)

        return str(value)

    def _build_csv_content(self, results: List[Dict[str, Any]]) -> Optional[str]:
        """Generate CSV content containing flattened rows for provided results."""
        all_rows: List[Dict[str, Any]] = []
        for result in results:
            all_rows.extend(self._flatten_result_parameters_for_csv(result))

        if not all_rows:
            return None

        base_columns = [
            "feature",
            "run_id",
            "metrics_date",
            "xconf_group",
            "base_total_count",
            "compare_total_count",
            "parameter_path",
            "parameter",
            "level",
        ]

        dynamic_columns = sorted({
            key for row in all_rows for key in row.keys() if key not in base_columns
        })

        fieldnames = base_columns + dynamic_columns

        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()

        for row in all_rows:
            serialized_row = {
                column: self._format_csv_value(row.get(column, "")) for column in fieldnames
            }
            writer.writerow(serialized_row)

        return buffer.getvalue()

    def _upload_csv_companion(
        self,
        export_result: Dict[str, Any],
        results: List[Dict[str, Any]],
        export_metadata: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Upload CSV companion file that mirrors the JSON payload."""

        csv_content = self._build_csv_content(results)
        if not csv_content:
            self.logger.info("CSV Export: Skipped - No parameter rows available after filtering")
            return {"status": "skipped", "reason": "No parameter rows available"}

        json_key = export_result.get("key")
        if not json_key:
            self.logger.warning("CSV Export: Skipped - JSON export key missing")
            return {"status": "skipped", "reason": "JSON export key missing"}

        csv_key = json_key[:-5] + ".csv" if json_key.endswith(".json") else f"{json_key}.csv"

        try:
            from src.utils.s3_ata_exporter import create_s3_ata_exporter

            exporter = create_s3_ata_exporter()
            metadata = {
                "export-timestamp": datetime.now(timezone.utc).isoformat(),
                "total-results": str(len(results)),
                "companion": "csv",
            }

            if isinstance(export_metadata, dict):
                for meta_field in ["feature", "partner", "platform", "compare_date"]:
                    if meta_field in export_metadata:
                        metadata[f"analysis-{meta_field}"] = str(export_metadata[meta_field])

            csv_upload = exporter.upload_csv_content(csv_content, csv_key, metadata)
            if csv_upload.get("status") == "success":
                self.logger.info(
                    f"CSV Export: SUCCESS - Uploaded companion file to {csv_upload.get('s3_uri', 'unknown')}"
                )
            else:
                self.logger.warning(
                    f"CSV Export: {csv_upload.get('status', 'failed').upper()} - {csv_upload.get('error', csv_upload.get('reason', 'Unknown issue'))}"
                )
            return csv_upload

        except ImportError as exc:
            error_msg = f"CSV exporter module not available: {exc}"
            self.logger.error(f"CSV Export: ERROR - {error_msg}")
            return {"status": "error", "error": error_msg, "type": "import_error"}
        except Exception as exc:  # pylint: disable=broad-except
            error_msg = str(exc)
            self.logger.error(f"CSV Export: ERROR - {error_msg}")
            return {"status": "error", "error": error_msg}

    def export_to_s3(self, results: List[Dict], parameters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Export ATA results to S3 using s3_ata_exporter utility.
        Provides clean, consolidated logging with summary at the end.
        Returns export result metadata with consistent status structure.
        """
        if not results:
            self.logger.warning("S3 Export: Skipped - No results to export")
            return {"status": "skipped", "reason": "No results provided"}
        
        # Build export metadata
        export_metadata = parameters or {}
        if not export_metadata:
            export_metadata = {"total_results": len(results)}
        
        try:
            self.logger.info(f"S3 Export: Starting export of {len(results)} results...")
            
            # Suppress S3 exporter verbose logging BEFORE importing (critical timing)
            s3_logger = logging.getLogger('s3_ata_exporter')
            original_level = s3_logger.level
            original_propagate = s3_logger.propagate
            s3_logger.setLevel(logging.ERROR)  # Only show errors
            s3_logger.propagate = False  # Prevent propagation to root logger
            
            try:
                from src.utils.s3_ata_exporter import export_ata_results_to_s3
                # Force the logger level again after import (S3 exporter resets it)
                s3_logger.setLevel(logging.ERROR)
                export_result = export_ata_results_to_s3(results, export_metadata)
            finally:
                # Restore original logging level and propagation
                s3_logger.setLevel(original_level)
                s3_logger.propagate = original_propagate
            
            if export_result and export_result.get('status') == 'success':
                s3_uri = export_result.get('s3_uri', 'Unknown')
                file_size_kb = round(export_result.get('file_size', 0) / 1024, 1)
                self.logger.info(f"S3 Export: SUCCESS - {len(results)} results exported to {s3_uri} ({file_size_kb} KB)")

                csv_export = self._upload_csv_companion(export_result, results, export_metadata)

                return {
                    "status": "success",
                    "details": export_result,
                    "exported_count": len(results),
                    "s3_uri": s3_uri,
                    "file_size_kb": file_size_kb,
                    "csv_export": csv_export,
                }
            elif export_result and export_result.get('status') == 'skipped':
                reason = export_result.get('reason', 'Unknown reason')
                self.logger.info(f"S3 Export: SKIPPED - {reason}")
                csv_status = {"status": "skipped", "reason": "JSON export skipped"}
                export_result.setdefault("csv_export", csv_status)
                return export_result
            else:
                self.logger.warning(f"S3 Export: FAILED - {export_result.get('error', 'Unknown error')}")
                return {
                    "status": "failed", 
                    "error": export_result.get('error', 'Empty result from S3 exporter'),
                    "attempted_count": len(results),
                    "csv_export": {"status": "skipped", "reason": "JSON export failed"},
                }
                
        except ImportError as e:
            error_msg = f"S3 exporter module not available: {e}"
            self.logger.error(f"S3 Export: ERROR - {error_msg}")
            return {
                "status": "error",
                "error": error_msg,
                "type": "import_error",
                "csv_export": {"status": "skipped", "reason": "CSV export unavailable without S3 exporter"},
            }
            
        except Exception as e:
            error_msg = str(e)
            self.logger.error(f"S3 Export: ERROR - {error_msg}")
            return {
                "status": "error",
                "error": error_msg,
                "attempted_count": len(results),
                "csv_export": {"status": "skipped", "reason": "CSV export aborted due to JSON export error"},
            }

    def store_and_export(self, results: List[Dict], parameters: Optional[Dict[str, Any]] = None, 
                        export_to_s3: bool = True) -> Dict[str, Any]:
        """
        Comprehensive storage method that handles both DocumentDB storage and S3 export.
        Provides consolidated logging and summary of all storage operations.
        
        Args:
            results: List of ATA analysis results to store
            parameters: Optional parameters for S3 export metadata
            export_to_s3: Whether to export to S3 (default: True)
            
        Returns:
            Dict with comprehensive storage statistics and status
        """
        if not results:
            self.logger.warning("Storage Operations: No results provided - skipping all storage")
            return {
                "status": "skipped",
                "reason": "No results provided",
                "documentdb": {"status": "skipped"},
                "s3_export": {"status": "skipped"}
            }
        
        # Use both logger and print to ensure visibility
        start_msg = f"Storage Operations: Starting storage of {len(results)} ATA results to collection '{self.collection_name}'..."
        self.logger.info(start_msg)
        
        # Calculate impact scores for all_issues_error_compare feature
        results = self._enrich_with_impact_scores(results, parameters)

        # Apply SmartHierarchyFixer BEFORE both storage and export
        # This ensures both DocumentDB and S3 get the correctly ordered data
        fixed_results = self._apply_smart_hierarchy_fix(results, parameters)

        # Store in DocumentDB (with fixed results)
        db_stats = self.store_ata_results(fixed_results)

        # Export to S3 if requested (with fixed results)
        s3_result = {"status": "skipped", "reason": "Not requested"}
        if export_to_s3:
            s3_result = self.export_to_s3(fixed_results, parameters)
        
        # Export to Elasticsearch via OTEL logging (unified ata-logs index)
        es_result = {"status": "skipped"}
        try:
            from shared.ATA.orchestration.marker_otel_exporter import export_results_via_otel
            es_result = export_results_via_otel(fixed_results)
        except ImportError:
            es_result = {"status": "skipped", "reason": "OTEL exporter not available"}
        except Exception as e:
            es_result = {"status": "error", "error": str(e)}
            self.logger.warning(f"OTEL export failed: {e}")
        
        # Determine overall status
        overall_status = "success"
        if db_stats['failed'] > 0:
            overall_status = "partial_failure" if db_stats['stored'] > 0 else "failed"
        if export_to_s3 and s3_result.get('status') not in ['success', 'skipped']:
            overall_status = "partial_failure" if overall_status == "success" else "failed"
        
        # Consolidated summary
        summary = {
            "status": overall_status,
            "total_results": len(results),
            "documentdb": {
                "status": "success" if db_stats['failed'] == 0 else "failed",
                "stored": db_stats['stored'],
                "failed": db_stats['failed'],
                "inserted": db_stats.get('inserted', 0),
                "updated": db_stats.get('updated', 0),
                "unchanged": db_stats.get('unchanged', 0)
            },
            "s3_export": s3_result,
            "elasticsearch": es_result
        }
        
        # Final consolidated log
        db_status = f"DocumentDB: {db_stats['stored']}/{len(results)} stored"
        if export_to_s3:
            s3_status = f"S3: {s3_result.get('status', 'unknown').upper()}"
            if s3_result.get('status') == 'success':
                s3_status += f" ({s3_result.get('exported_count', 0)} results)"
        else:
            s3_status = "S3: SKIPPED"
        
        # Elasticsearch status
        es_status = f"ES: {es_result.get('status', 'unknown').upper()}"
        if es_result.get('status') == 'success':
            es_status += f" ({es_result.get('indexed_count', 0)} markers)"
        
        # Use both logger and print to ensure visibility
        complete_msg = f"Storage Operations: COMPLETE - {db_status}, {s3_status}, {es_status}"
        self.logger.info(complete_msg)

        # Emit storage metrics as top-level OTEL attributes for ES/Grafana queries
        validation_errors_list = db_stats.get('validation_errors', [])
        validation_error_count = len(validation_errors_list)
        validation_status = "pass" if validation_error_count == 0 else "fail"

        log_operation(
            "ATA Storage Summary",
            details={
                "db_inserted": db_stats.get('inserted', 0),
                "db_updated": db_stats.get('updated', 0),
                "db_unchanged": db_stats.get('unchanged', 0),
                "db_failed": db_stats.get('failed', 0)
            },
            status="info",
            # Top-level attributes for ES/Grafana queries
            ata_status=overall_status,
            ata_total_results=len(results),
            ata_stored_results=db_stats.get('stored', 0),
            ata_s3_export_status=s3_result.get('status', 'unknown'),
            schema_validation=validation_status,
            schema_validation_errors=validation_error_count
        )

        # Add stats summary at the very end
        if db_stats.get('inserted', 0) > 0 or db_stats.get('updated', 0) > 0 or db_stats.get('unchanged', 0) > 0:
            stats_msg = f"Storage Stats: New: {db_stats.get('inserted', 0)}, Updated: {db_stats.get('updated', 0)}, Unchanged: {db_stats.get('unchanged', 0)}"
            self.logger.info(stats_msg)
        
        return summary

    def create_indexes_for_upsert(self):
        """
        Create unique compound index for optimal upsert performance.
        This should be called once during system initialization/deployment.
        
        Returns:
            Dict with index creation results
        """
        try:
            collection = self.connection_manager.get_collection("release_hound_2_0", self.collection_name)
            
            # Create unique compound index on run_id + feature + metrics_date
            result = collection.create_index(
                [
                    ("run_id", 1),
                    ("feature", 1),
                    ("metrics_date", 1)
                ],
                unique=True,
                name="ata_upsert_unique",
                background=True
            )
            
            self.logger.info(f"Created unique index for upsert: {result}")
            return {"status": "success", "index": result}
            
        except Exception as e:
            # Index might already exist, which is fine
            if "already exists" in str(e).lower() or "duplicate" in str(e).lower() or "index with name" in str(e).lower():
                self.logger.info("Upsert index already exists")
                return {"status": "exists", "message": "Index already exists"}
            else:
                self.logger.error(f"Failed to create index: {e}")
                return {"status": "failed", "error": str(e)}
    
    def _enrich_with_impact_scores(self, results: List[Dict], parameters: Optional[Dict[str, Any]] = None) -> List[Dict]:
        """
        Enrich ATA results with impact scores for all_issues_error_compare feature.
        For other features, ensures impact_score is set to 0.0.
        
        Args:
            results: List of ATA analysis results
            parameters: Optional parameters containing feature information
            
        Returns:
            List of results with impact_score field added
        """
        if not results:
            return results
        
        # Determine the feature from parameters or from the first result
        feature = None
        if parameters and 'feature' in parameters:
            feature = parameters['feature']
        elif results and 'feature' in results[0]:
            feature = results[0]['feature']
        
        # Only process impact scores for all_issues_error_compare feature
        if feature == 'all_issues_error_compare':
            try:
                # Import the impact score calculator
                from ..business_logic.all_issues_error_compare.impact_score_calculator import ImpactScoreCalculator
                
                self.logger.info(f"Calculating impact scores for {len(results)} all_issues_error_compare results")
                
                # Initialize the calculator with the current logger
                calculator = ImpactScoreCalculator(logger=self.logger)
                
                # Calculate impact scores for all results
                results = calculator.calculate_impact_scores(results)
                
                self.logger.info("Impact score calculation completed successfully")
                
            except ImportError as e:
                self.logger.warning(f"Impact score calculator not available: {e}. Using default values.")
                results = self._add_default_impact_scores(results)
            except Exception as e:
                self.logger.error(f"Error calculating impact scores: {e}. Using default values.")
                results = self._add_default_impact_scores(results)
        else:
            # For all other features, add default impact_score = 0.0
            self.logger.debug(f"Feature '{feature}' does not use impact scores. Setting default values.")
            results = self._add_default_impact_scores(results)
        
        return results
    
    def _add_default_impact_scores(self, results: List[Dict]) -> List[Dict]:
        """
        Add default impact_score of 0.0 to all markers in results.
        Handles both dict and list parameter formats for robustness.
        
        Args:
            results: List of ATA result dictionaries
            
        Returns:
            Results with impact_score=0.0 added to each marker
        """
        for result in results:
            parameters = result.get('parameters', {})
            
            # Handle both dict and list formats for robustness
            if isinstance(parameters, dict):
                # Normal case: parameters is a dict with marker names as keys
                for marker_name, marker_info in parameters.items():
                    metrics = marker_info.get('metrics', {})
                    
                    # Only add if not already present
                    if 'impact_score' not in metrics:
                        metrics['impact_score'] = 0.0
            elif isinstance(parameters, list):
                # Fallback case: parameters is a list of marker objects
                # This shouldn't happen after our fixes, but handle it gracefully
                self.logger.warning(
                    f"Found parameters as list instead of dict for feature={result.get('feature')}. "
                    "This format is deprecated and should be fixed."
                )
                for marker_data in parameters:
                    if isinstance(marker_data, dict):
                        metrics = marker_data.get('metrics', {})
                        if 'impact_score' not in metrics:
                            metrics['impact_score'] = 0.0
            else:
                # Log unexpected format but don't crash
                self.logger.warning(
                    f"Unexpected parameters format: {type(parameters)} for feature={result.get('feature')}"
                )
        
        return results
