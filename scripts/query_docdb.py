import json
import os
import logging
from datetime import datetime, timedelta
import boto3
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, OperationFailure
from botocore.exceptions import ClientError

# Configure logging for AWS Lambda and CloudWatch
logger = logging.getLogger()
logger.setLevel(logging.INFO)

def json_serializer(obj):
    """Custom JSON serializer for datetime objects"""
    if isinstance(obj, datetime):
        # For dates, return simple YYYY-MM-DD format
        return obj.strftime("%Y-%m-%d")
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")

def process_xconf_group_in_query(query):
    """Process xconf_group fields in MongoDB query to handle integer/string conversions and regex patterns"""
    if not isinstance(query, dict):
        return query

    processed_query = query.copy()

    # Handle xconf_group field specifically
    if 'xconf_group' in processed_query:
        xconf_value = processed_query['xconf_group']

        # Handle special pattern keywords for discovery
        if isinstance(xconf_value, str) and xconf_value == "ANY_NUMERIC":
            # Convert to regex that matches any numeric string or integer
            processed_query['xconf_group'] = {"$regex": "^\\d+$"}
            logger.info("Converted xconf_group 'ANY_NUMERIC' to regex pattern for finding any numeric values")

        elif isinstance(xconf_value, str) and xconf_value == "ANY_VALUE":
            # Convert to exists query that matches any non-null xconf_group
            processed_query['xconf_group'] = {"$exists": True, "$ne": None}
            logger.info("Converted xconf_group 'ANY_VALUE' to existence query for finding any xconf_group values")

        elif isinstance(xconf_value, str) and xconf_value == "CONTAINS_NUMERIC":
            # Convert to regex that matches strings containing any numbers
            processed_query['xconf_group'] = {"$regex": ".*\\d.*"}
            logger.info("Converted xconf_group 'CONTAINS_NUMERIC' to regex pattern for strings containing numbers")

        # Create a list of possible values to match both integer and string formats
        elif isinstance(xconf_value, int):
            # If query has integer, also try string format
            candidates = [xconf_value, str(xconf_value)]
            processed_query['xconf_group'] = {"$in": candidates}
            logger.info(f"Converted xconf_group integer {xconf_value} to $in query with both int and string: {candidates}")

        elif isinstance(xconf_value, str) and xconf_value.isdigit():
            # If query has string that looks like integer, also try integer format
            int_value = int(xconf_value)
            candidates = [xconf_value, int_value]
            processed_query['xconf_group'] = {"$in": candidates}
            logger.info(f"Converted xconf_group string '{xconf_value}' to $in query with both string and int: {candidates}")

        elif isinstance(xconf_value, dict) and "$in" in xconf_value:
            # If already using $in operator, enhance it to include both formats
            existing_values = xconf_value["$in"]
            enhanced_values = set()

            for val in existing_values:
                enhanced_values.add(val)  # Keep original
                if isinstance(val, int):
                    enhanced_values.add(str(val))  # Add string version
                elif isinstance(val, str) and val.isdigit():
                    enhanced_values.add(int(val))  # Add integer version

            processed_query['xconf_group'] = {"$in": list(enhanced_values)}
            logger.info(f"Enhanced existing xconf_group $in query from {len(existing_values)} to {len(enhanced_values)} values")

        elif isinstance(xconf_value, dict) and "$regex" in xconf_value:
            # If already using $regex, leave as-is but log it
            logger.info(f"Keeping existing xconf_group regex query: {xconf_value}")

        # For non-numeric strings or other types, leave as-is
        elif not isinstance(xconf_value, (int, str)) or (isinstance(xconf_value, str) and not xconf_value.isdigit()):
            logger.info(f"Keeping xconf_group value as-is (non-numeric): {xconf_value}")

    return processed_query

def process_date_fields_in_query(query):
    """Process date fields in MongoDB query to handle different date formats"""
    if not isinstance(query, dict):
        return query

    processed_query = query.copy()

    # Handle metrics_date field specifically
    if 'metrics_date' in processed_query:
        date_value = processed_query['metrics_date']
        # If it's a simple string date, convert to datetime object
        if isinstance(date_value, str):
            try:
                if 'T' in date_value:
                    # ISO format with T separator
                    datetime_obj = datetime.fromisoformat(date_value.replace('Z', '+00:00'))
                elif ' ' in date_value and ':' in date_value:
                    # Already has time component (space-separated): "2025-05-11 00:00:00"
                    datetime_obj = datetime.strptime(date_value, '%Y-%m-%d %H:%M:%S')
                else:
                    # Simple date format - add time component: "2025-05-11"
                    datetime_obj = datetime.fromisoformat(f"{date_value}T00:00:00")
                processed_query['metrics_date'] = datetime_obj
                logger.info(f"Converted metrics_date '{date_value}' to datetime object: {datetime_obj}")
            except ValueError as e:
                # Keep original string if parsing fails
                logger.warning(f"Failed to parse date '{date_value}': {e}")
                pass

    # Handle created_date field if present
    if 'created_date' in processed_query:
        date_value = processed_query['created_date']
        if isinstance(date_value, str):
            try:
                if 'T' in date_value:
                    datetime_obj = datetime.fromisoformat(date_value.replace('Z', '+00:00'))
                elif ' ' in date_value and ':' in date_value:
                    datetime_obj = datetime.strptime(date_value, '%Y-%m-%d %H:%M:%S')
                else:
                    datetime_obj = datetime.fromisoformat(f"{date_value}T00:00:00")
                processed_query['created_date'] = datetime_obj
                logger.info(f"Converted created_date '{date_value}' to datetime object: {datetime_obj}")
            except ValueError as e:
                logger.warning(f"Failed to parse created_date '{date_value}': {e}")
                pass

    return processed_query

def process_query_fields(query):
    """Process all query fields (dates and xconf_group) to handle format conversions"""
    if not isinstance(query, dict):
        return query

    # First process xconf_group fields
    processed_query = process_xconf_group_in_query(query)

    # Then process date fields
    processed_query = process_date_fields_in_query(processed_query)

    return processed_query

def generate_date_candidates(start_date, end_date):
    """
    Generate date candidates for exact matching (DocumentDB optimization)
    Date Format Standardization: 'YYYY-MM-DD 00:00:00'
    """
    date_candidates = []

    # Parse start_date
    if isinstance(start_date, str):
        if 'T' in start_date:
            start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
        else:
            start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    else:
        start_dt = start_date

    # Parse end_date
    if isinstance(end_date, str):
        if 'T' in end_date:
            end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
        else:
            end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    else:
        end_dt = end_date

    # Generate date candidates for exact matching
    current_date = start_dt
    while current_date <= end_dt:
        # Standardize to format: 'YYYY-MM-DD 00:00:00'
        date_candidates.append(current_date.strftime('%Y-%m-%d 00:00:00'))
        current_date += timedelta(days=1)

    logger.info(f"Generated {len(date_candidates)} date candidates from {start_date} to {end_date}")
    return date_candidates

class DocumentDBConnection:
    def list_dates_for_feature(self, database_name, collection_name, feature, date_field="metrics_date"):
        """
        Return all unique dates for a given feature in a collection.
        Args:
            database_name (str): Name of the database.
            collection_name (str): Name of the collection.
            feature (str): Feature value to filter on.
            date_field (str): Date field to group by (default: "metrics_date").
        Returns:
            List of unique dates (sorted ascending).
        """
        self.connect()
        collection = self.client[database_name][collection_name]
        pipeline = [
            {"$match": {"feature": feature}},
            {"$group": {"_id": f"${date_field}"}},
            {"$sort": {"_id": 1}}
        ]
        results = list(collection.aggregate(pipeline))
        # Extract dates from aggregation results
        dates = [doc["_id"] for doc in results if doc["_id"] is not None]
        return dates
    """DocumentDB connection manager using DOCDB_URI"""

    def __init__(self):
        self.client = None

    def connect(self):
        """Connect to DocumentDB using DOCDB_URI environment variable"""
        try:
            # Get connection URI from environment variable
            docdb_uri = os.environ.get('DOCDB_URI')

            if not docdb_uri:
                raise ValueError("Missing required DOCDB_URI environment variable")

            # Connect to DocumentDB using the full URI
            self.client = MongoClient(docdb_uri)

            # Test connection
            self.client.admin.command('ping')
            logger.info("Successfully connected to DocumentDB using DOCDB_URI")

        except ConnectionFailure as e:
            logger.error(f"Failed to connect to DocumentDB: {e}")
            raise
        except Exception as e:
            logger.error(f"Error connecting to DocumentDB: {e}")
            raise

    def query_documents(self, database_name, collection_name, query=None, limit=None):
        """Query documents from a specific database and collection"""
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]
            query = query or {}

            # Process all query fields (dates and xconf_group)
            query = process_query_fields(query)

            # Execute query
            cursor = collection.find(query)
            if limit:
                cursor = cursor.limit(limit)

            # Convert to list and handle ObjectId and datetime serialization
            documents = []
            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO format strings
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                documents.append(doc)

            logger.info(f"Retrieved {len(documents)} documents from {database_name}.{collection_name}")
            return documents

        except OperationFailure as e:
            logger.error(f"Query operation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error querying documents: {e}")
            raise

    def query_documents_date_range(self, database_name, collection_name, query=None, start_date=None, end_date=None, limit=None):
        """
        Query documents with date range using exact matching candidates
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Build base query
            base_query = query or {}

            # Process all query fields (dates and xconf_group) first
            base_query = process_query_fields(base_query)

            # If date range provided, generate candidates for exact matching
            if start_date and end_date:
                date_candidates = generate_date_candidates(start_date, end_date)

                # Convert string candidates to datetime objects for matching
                datetime_candidates = []
                for date_str in date_candidates:
                    try:
                        dt_obj = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
                        datetime_candidates.append(dt_obj)
                    except ValueError:
                        pass

                # Add date filter using $in with datetime candidates
                base_query["metrics_date"] = {"$in": datetime_candidates}
                logger.info(f"Added date filter with {len(datetime_candidates)} datetime candidates")

            # Execute query with date candidates
            db = self.client[database_name]
            collection = db[collection_name]

            cursor = collection.find(base_query)
            if limit:
                cursor = cursor.limit(limit)

            # Convert to list and handle ObjectId and datetime serialization
            documents = []
            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO format strings
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                documents.append(doc)

            logger.info(f"Retrieved {len(documents)} documents from {database_name}.{collection_name} with date range")
            return documents

        except OperationFailure as e:
            logger.error(f"Date range query operation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error querying documents with date range: {e}")
            raise

    def query_documents_hybrid_date(self, database_name, collection_name, query=None, start_date=None, end_date=None, limit=None):
        """
        Hybrid approach: Process dates in query AND use date range candidates
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Build base query
            base_query = query or {}

            # Process all query fields (dates and xconf_group) first
            base_query = process_query_fields(base_query)

            # If date range provided and no metrics_date in query, add range filter
            if start_date and end_date and 'metrics_date' not in base_query:
                # Generate both string and datetime candidates for maximum compatibility
                date_candidates = generate_date_candidates(start_date, end_date)

                # Try both datetime objects and string formats
                datetime_candidates = []
                string_candidates = []

                for date_str in date_candidates:
                    try:
                        # Add datetime object
                        dt_obj = datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
                        datetime_candidates.append(dt_obj)

                        # Add string variants
                        string_candidates.extend([
                            date_str,  # "2025-05-24 00:00:00"
                            dt_obj.strftime('%Y-%m-%dT%H:%M:%S'),  # "2025-05-24T00:00:00"
                            dt_obj.strftime('%Y-%m-%dT%H:%M:%S.000Z')  # "2025-05-24T00:00:00.000Z"
                        ])
                    except ValueError:
                        pass

                # Combine all possible date formats
                all_candidates = datetime_candidates + string_candidates
                base_query["metrics_date"] = {"$in": all_candidates}
                logger.info(f"Added hybrid date filter with {len(all_candidates)} candidates ({len(datetime_candidates)} datetime, {len(string_candidates)} string)")

            # Execute query
            db = self.client[database_name]
            collection = db[collection_name]

            cursor = collection.find(base_query)
            if limit:
                cursor = cursor.limit(limit)

            # Convert to list and handle ObjectId and datetime serialization
            documents = []
            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO format strings
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                documents.append(doc)

            logger.info(f"Retrieved {len(documents)} documents from {database_name}.{collection_name} with hybrid date matching")
            return documents

        except OperationFailure as e:
            logger.error(f"Hybrid date query operation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error querying documents with hybrid date matching: {e}")
            raise

    def list_collections(self, database_name):
        """List all collections in a specified database"""
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database
            db = self.client[database_name]

            # Get collection names
            collection_names = db.list_collection_names()

            logger.info(f"Retrieved {len(collection_names)} collections from database '{database_name}'")
            return collection_names

        except OperationFailure as e:
            logger.error(f"Failed to list collections in database '{database_name}': {e}")
            raise
        except Exception as e:
            logger.error(f"Error listing collections: {e}")
            raise

    def export_by_rdk_type(self, database_name, collection_name, target_date, rdk_type, limit=None):
        """Export all documents for a specific date and rdk_type in raw format for data exploration"""
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Build query with date and rdk_type filters
            query = {
                "rdk_type": rdk_type
            }

            # Process date field using existing logic
            date_query = {"metrics_date": target_date}
            processed_date_query = process_date_fields_in_query(date_query)
            query.update(processed_date_query)

            logger.info(f"Export query: {query}")

            # Execute query with optional limit
            cursor = collection.find(query)
            if limit:
                cursor = cursor.limit(limit)
                logger.info(f"Applied limit: {limit}")

            # Convert cursor to list and process ObjectId
            documents = []
            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO strings for JSON serialization
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                documents.append(doc)

            logger.info(f"Exported {len(documents)} documents from {database_name}.{collection_name} for rdk_type='{rdk_type}', date='{target_date}'")
            return documents

        except OperationFailure as e:
            logger.error(f"Export operation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error exporting documents by rdk_type: {e}")
            raise

    def delete_documents_by_date(self, database_name, collection_name, target_date, confirm_deletion=False):
        """Delete all documents in a collection for a specific date"""
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            if not confirm_deletion:
                raise ValueError("confirm_deletion must be set to True to proceed with deletion")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Special handling for ata_summary collection (nested date structure)
            if collection_name == "ata_summary":
                # For ata_summary, date is stored in summary_data.compare_date
                ata_summary_filter = {"summary_data.compare_date": target_date}
                result = collection.delete_many(ata_summary_filter)
                total_deleted = result.deleted_count
                logger.info(f"Deleted {total_deleted} documents from ata_summary collection for date {target_date}")

            else:
                # Original logic for other collections
                # Build date query using existing date processing logic
                date_query = {"metrics_date": target_date}
                date_query = process_date_fields_in_query(date_query)

                # Also try created_date field if metrics_date doesn't exist
                created_date_query = {"created_date": target_date}
                created_date_query = process_date_fields_in_query(created_date_query)

                # Generate multiple date format candidates for comprehensive matching
                date_candidates = []
                if isinstance(target_date, str):
                    try:
                        if 'T' in target_date:
                            dt_obj = datetime.fromisoformat(target_date.replace('Z', '+00:00'))
                        else:
                            dt_obj = datetime.strptime(target_date, '%Y-%m-%d')

                        # Add various date format candidates
                        date_candidates.extend([
                            dt_obj,  # datetime object
                            target_date,  # original string
                            dt_obj.strftime('%Y-%m-%d 00:00:00'),  # "2025-05-24 00:00:00"
                            dt_obj.strftime('%Y-%m-%dT%H:%M:%S'),  # "2025-05-24T00:00:00"
                            dt_obj.strftime('%Y-%m-%dT%H:%M:%S.000Z')  # "2025-05-24T00:00:00.000Z"
                        ])
                    except ValueError:
                        date_candidates.append(target_date)
                else:
                    date_candidates.append(target_date)

                # Try deletion with multiple date field options
                total_deleted = 0

                # Try metrics_date field
                metrics_date_filter = {"metrics_date": {"$in": date_candidates}}
                result = collection.delete_many(metrics_date_filter)
                deleted_count = result.deleted_count
                total_deleted += deleted_count

                if deleted_count > 0:
                    logger.info(f"Deleted {deleted_count} documents with metrics_date matching '{target_date}'")

                # Try created_date field
                created_date_filter = {"created_date": {"$in": date_candidates}}
                result = collection.delete_many(created_date_filter)
                deleted_count = result.deleted_count
                total_deleted += deleted_count

                if deleted_count > 0:
                    logger.info(f"Deleted {deleted_count} documents with created_date matching '{target_date}'")

            logger.info(f"Total deleted: {total_deleted} documents from {database_name}.{collection_name} for date '{target_date}'")
            return total_deleted

        except OperationFailure as e:
            logger.error(f"Failed to delete documents: {e}")
            raise
        except Exception as e:
            logger.error(f"Error deleting documents: {e}")
            raise

    def delete_documents_by_feature_and_date(self, database_name, collection_name, target_date, feature, confirm_deletion=False):
        """Delete documents in a collection for a specific feature and date combination

        Args:
            database_name: Name of the database
            collection_name: Name of the collection
            target_date: Target date to delete (supports multiple formats)
            feature: Feature name to filter by
            confirm_deletion: Safety flag that must be True to proceed

        Returns:
            int: Number of documents deleted

        Raises:
            ValueError: If confirm_deletion is not True
            RuntimeError: If not connected to DocumentDB
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            if not confirm_deletion:
                raise ValueError("confirm_deletion must be set to True to proceed with deletion")

            # Validate that feature exists in the collection
            if not self.validate_feature_exists(database_name, collection_name, feature):
                logger.warning(f"Feature '{feature}' not found in {database_name}.{collection_name}")
                return 0

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Generate multiple date format candidates for comprehensive matching
            date_candidates = []
            if isinstance(target_date, str):
                try:
                    if 'T' in target_date:
                        dt_obj = datetime.fromisoformat(target_date.replace('Z', '+00:00'))
                    else:
                        dt_obj = datetime.strptime(target_date, '%Y-%m-%d')

                    # Add various date format candidates
                    date_candidates.extend([
                        dt_obj,  # datetime object
                        target_date,  # original string
                        dt_obj.strftime('%Y-%m-%d 00:00:00'),  # "2025-05-24 00:00:00"
                        dt_obj.strftime('%Y-%m-%dT%H:%M:%S'),  # "2025-05-24T00:00:00"
                        dt_obj.strftime('%Y-%m-%dT%H:%M:%S.000Z')  # "2025-05-24T00:00:00.000Z"
                    ])
                except ValueError:
                    date_candidates.append(target_date)
            else:
                date_candidates.append(target_date)

            # Build comprehensive filter combining feature and date criteria
            filter_query = {
                "feature": feature,
                "$or": [
                    {"metrics_date": {"$in": date_candidates}},
                    {"created_date": {"$in": date_candidates}}
                ]
            }

            # Log pre-deletion count for verification
            pre_count = collection.count_documents(filter_query)
            logger.info(f"Found {pre_count} documents matching feature '{feature}' and date '{target_date}' in {database_name}.{collection_name}")

            if pre_count == 0:
                logger.info(f"No documents found for feature '{feature}' and date '{target_date}' - nothing to delete")
                return 0

            # Perform deletion
            result = collection.delete_many(filter_query)
            deleted_count = result.deleted_count

            # Verify deletion
            post_count = collection.count_documents(filter_query)
            if post_count > 0:
                logger.warning(f"Deletion incomplete: {post_count} documents still remain after deletion attempt")

            logger.info(f"Successfully deleted {deleted_count} documents for feature '{feature}' and date '{target_date}' from {database_name}.{collection_name}")
            return deleted_count

        except Exception as e:
            logger.error(f"Error deleting documents by feature and date: {e}")
            raise

    def validate_feature_exists(self, database_name, collection_name, feature):
        """Validate that a feature exists in the specified collection

        Args:
            database_name: Name of the database
            collection_name: Name of the collection
            feature: Feature name to validate

        Returns:
            bool: True if feature exists, False otherwise
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Check if any document exists with this feature
            doc_count = collection.count_documents({"feature": feature})

            if doc_count == 0:
                # Get available features for helpful error message
                pipeline = [
                    {"$group": {"_id": "$feature"}},
                    {"$project": {"feature": "$_id", "_id": 0}},
                    {"$sort": {"feature": 1}}
                ]
                available_features = [doc["feature"] for doc in collection.aggregate(pipeline) if doc.get("feature")]
                logger.info(f"Available features in {collection_name}: {available_features}")
                return False

            logger.debug(f"Feature '{feature}' validated: {doc_count} documents found")
            return True

        except Exception as e:
            logger.error(f"Error validating feature existence: {e}")
            return False

    def count_documents_by_date(self, database_name, collection_name, date_field=None):
        """Count documents grouped by date using MongoDB aggregation with flexible date field detection"""
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Auto-detect date field if not provided
            if not date_field:
                # Get a sample document to detect available date fields
                sample_doc = collection.find_one()
                if not sample_doc:
                    logger.error(f"No documents found in {database_name}.{collection_name}")
                    return []

                # Check for common date field names in order of preference
                potential_date_fields = ['metrics_date', 'compare_date', 'created_date', 'date', 'timestamp']
                date_field = None

                for field in potential_date_fields:
                    if field in sample_doc and sample_doc[field] is not None:
                        date_field = field
                        logger.info(f"Auto-detected date field: {date_field}")
                        break

                if not date_field:
                    # Check nested fields for ata_summary
                    if 'summary_data' in sample_doc and isinstance(sample_doc['summary_data'], dict):
                        if 'compare_date' in sample_doc['summary_data']:
                            date_field = 'summary_data.compare_date'
                            logger.info(f"Auto-detected nested date field: {date_field}")

                if not date_field:
                    logger.error(f"No suitable date field found in {database_name}.{collection_name}")
                    logger.info(f"Available fields in sample document: {list(sample_doc.keys())}")
                    return []

            logger.info(f"Using date field: {date_field} for counting documents by date")

            # Special handling for nested date fields (like ata_summary)
            if '.' in date_field:
                # Handle nested fields like 'summary_data.compare_date'
                pipeline = [
                    {
                        "$addFields": {
                            "date_as_string": {
                                "$cond": {
                                    "if": {"$and": [
                                        {"$ne": [f"${date_field}", None]},
                                        {"$ne": [f"${date_field}", ""]}
                                    ]},
                                    "then": {
                                        "$cond": {
                                            "if": {"$eq": [{"$type": f"${date_field}"}, "date"]},
                                            # If it's a date object, convert to string
                                            "then": {
                                                "$dateToString": {
                                                    "format": "%Y-%m-%d",
                                                    "date": f"${date_field}"
                                                }
                                            },
                                            # If it's a string, extract just the date part (YYYY-MM-DD)
                                            "else": {
                                                "$substr": [f"${date_field}", 0, 10]
                                            }
                                        }
                                    },
                                    "else": "MISSING_DATE"
                                }
                            }
                        }
                    },
                    {
                        "$match": {
                            "date_as_string": {"$ne": "MISSING_DATE"}
                        }
                    },
                    {
                        "$group": {
                            "_id": "$date_as_string",
                            "count": {"$sum": 1}
                        }
                    },
                    {
                        "$sort": {"_id": 1}  # Sort by date ascending
                    }
                ]
            else:
                # Handle regular top-level date fields
                pipeline = [
                    {
                        "$addFields": {
                            "date_as_string": {
                                "$cond": {
                                    "if": {"$and": [
                                        {"$ne": [f"${date_field}", None]},
                                        {"$ne": [f"${date_field}", ""]}
                                    ]},
                                    "then": {
                                        "$cond": {
                                            "if": {"$eq": [{"$type": f"${date_field}"}, "date"]},
                                            # If it's a date object, convert to string
                                            "then": {
                                                "$dateToString": {
                                                    "format": "%Y-%m-%d",
                                                    "date": f"${date_field}"
                                                }
                                            },
                                            # If it's a string, extract just the date part (YYYY-MM-DD)
                                            "else": {
                                                "$substr": [f"${date_field}", 0, 10]
                                            }
                                        }
                                    },
                                    "else": "MISSING_DATE"
                                }
                            }
                        }
                    },
                    {
                        "$match": {
                            "date_as_string": {"$ne": "MISSING_DATE"}
                        }
                    },
                    {
                        "$group": {
                            "_id": "$date_as_string",
                            "count": {"$sum": 1}
                        }
                    },
                    {
                        "$sort": {"_id": 1}  # Sort by date ascending
                    }
                ]

            # Execute aggregation
            results = list(collection.aggregate(pipeline))

            logger.info(f"Retrieved document counts by date from {database_name}.{collection_name}: {len(results)} date entries using field '{date_field}'")
            return results

        except OperationFailure as e:
            logger.error(f"Failed to count documents by date: {e}")
            raise
        except Exception as e:
            logger.error(f"Error counting documents by date: {e}")
            raise

    def analyze_date_storage_formats(self, database_name, collection_name, target_date):
        """
        Analyze how date fields are stored (as strings vs Date objects) for a specific target date
        This helps diagnose date search issues caused by inconsistent date storage formats
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Generate multiple date format candidates for the target date
            date_candidates = []
            if isinstance(target_date, str):
                try:
                    if 'T' in target_date:
                        dt_obj = datetime.fromisoformat(target_date.replace('Z', '+00:00'))
                    else:
                        dt_obj = datetime.strptime(target_date, '%Y-%m-%d')

                    # Add various date format candidates
                    date_candidates.extend([
                        dt_obj,  # datetime object
                        target_date,  # original string
                        dt_obj.strftime('%Y-%m-%d 00:00:00'),  # "2025-07-23 00:00:00"
                        dt_obj.strftime('%Y-%m-%dT%H:%M:%S'),  # "2025-07-23T00:00:00"
                        dt_obj.strftime('%Y-%m-%dT%H:%M:%S.000Z'),  # "2025-07-23T00:00:00.000Z"
                        dt_obj.strftime('%Y-%m-%d')  # "2025-07-23"
                    ])
                except ValueError:
                    date_candidates.append(target_date)
            else:
                date_candidates.append(target_date)

            logger.info(f"Date format analysis - Generated {len(date_candidates)} date candidates for {target_date}")

            # Build aggregation pipeline to analyze date storage formats
            pipeline = [
                # Stage 1: Match documents that might contain the target date in any date field
                {
                    "$match": {
                        "$or": [
                            {"metrics_date": {"$in": date_candidates}},
                            {"created_date": {"$in": date_candidates}},
                            {"compare_date": {"$in": date_candidates}}
                        ]
                    }
                },

                # Stage 2: Add fields to identify data types for each date field
                {
                    "$addFields": {
                        "metrics_date_type": {"$type": "$metrics_date"},
                        "created_date_type": {"$type": "$created_date"},
                        "compare_date_type": {"$type": "$compare_date"},
                        "metrics_date_exists": {"$ne": ["$metrics_date", None]},
                        "created_date_exists": {"$ne": ["$created_date", None]},
                        "compare_date_exists": {"$ne": ["$compare_date", None]}
                    }
                },

                # Stage 3: Group and count by data types
                {
                    "$group": {
                        "_id": {
                            "metrics_date_type": "$metrics_date_type",
                            "created_date_type": "$created_date_type",
                            "compare_date_type": "$compare_date_type"
                        },
                        "count": {"$sum": 1},
                        "sample_docs": {
                            "$push": {
                                "metrics_date": "$metrics_date",
                                "created_date": "$created_date",
                                "compare_date": "$compare_date",
                                "metrics_date_type": "$metrics_date_type",
                                "created_date_type": "$created_date_type",
                                "compare_date_type": "$compare_date_type"
                            }
                        }
                    }
                },

                # Stage 4: Limit sample documents to reduce payload size
                {
                    "$addFields": {
                        "sample_docs": {"$slice": ["$sample_docs", 3]}
                    }
                }
            ]

            # Execute aggregation pipeline
            results = list(collection.aggregate(pipeline))
            logger.info(f"Date format analysis - Aggregation returned {len(results)} type combinations")

            # Process results into a more readable format
            analysis = {
                "metrics_date": {
                    "string_format": 0,
                    "date_object": 0,
                    "missing_null": 0
                },
                "created_date": {
                    "string_format": 0,
                    "date_object": 0,
                    "missing_null": 0
                },
                "compare_date": {
                    "string_format": 0,
                    "date_object": 0,
                    "missing_null": 0
                },
                "type_combinations": [],
                "sample_documents": []
            }

            total_documents = 0

            for result in results:
                count = result['count']
                total_documents += count

                metrics_type = result['_id'].get('metrics_date_type')
                created_type = result['_id'].get('created_date_type')
                compare_type = result['_id'].get('compare_date_type')

                # Count metrics_date types
                if metrics_type == 'string':
                    analysis['metrics_date']['string_format'] += count
                elif metrics_type == 'date':
                    analysis['metrics_date']['date_object'] += count
                elif metrics_type == 'missing' or metrics_type is None:
                    analysis['metrics_date']['missing_null'] += count

                # Count created_date types
                if created_type == 'string':
                    analysis['created_date']['string_format'] += count
                elif created_type == 'date':
                    analysis['created_date']['date_object'] += count
                elif created_type == 'missing' or created_type is None:
                    analysis['created_date']['missing_null'] += count

                # Count compare_date types
                if compare_type == 'string':
                    analysis['compare_date']['string_format'] += count
                elif compare_type == 'date':
                    analysis['compare_date']['date_object'] += count
                elif compare_type == 'missing' or compare_type is None:
                    analysis['compare_date']['missing_null'] += count

                # Add type combination details
                combination = {
                    "metrics_date_type": metrics_type,
                    "created_date_type": created_type,
                    "compare_date_type": compare_type,
                    "document_count": count,
                    "sample_documents": result.get('sample_docs', [])
                }
                analysis['type_combinations'].append(combination)

                # Add sample documents to the main analysis
                for sample in result.get('sample_docs', []):
                    # Convert datetime objects to ISO strings for JSON serialization
                    if isinstance(sample.get('metrics_date'), datetime):
                        sample['metrics_date'] = sample['metrics_date'].isoformat()
                    if isinstance(sample.get('created_date'), datetime):
                        sample['created_date'] = sample['created_date'].isoformat()
                    if isinstance(sample.get('compare_date'), datetime):
                        sample['compare_date'] = sample['compare_date'].isoformat()

                    analysis['sample_documents'].append(sample)

            # Limit sample documents to prevent response bloat
            analysis['sample_documents'] = analysis['sample_documents'][:10]

            logger.info(f"Date format analysis completed - {total_documents} documents analyzed for date {target_date}")
            logger.info(f"metrics_date: {analysis['metrics_date']['string_format']} strings, {analysis['metrics_date']['date_object']} dates, {analysis['metrics_date']['missing_null']} missing")
            logger.info(f"created_date: {analysis['created_date']['string_format']} strings, {analysis['created_date']['date_object']} dates, {analysis['created_date']['missing_null']} missing")
            logger.info(f"compare_date: {analysis['compare_date']['string_format']} strings, {analysis['compare_date']['date_object']} dates, {analysis['compare_date']['missing_null']} missing")

            return {
                'target_date': target_date,
                'total_documents_analyzed': total_documents,
                'analysis': analysis
            }

        except OperationFailure as e:
            logger.error(f"Date format analysis aggregation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error analyzing date storage formats: {e}")
            raise

    def analyze_xconf_group_storage_formats(self, database_name, collection_name, sample_size=1000):
        """
        Analyze how xconf_group fields are stored (as strings vs integers) across the collection
        This helps diagnose xconf_group search issues caused by inconsistent data type storage
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            logger.info(f"xconf_group analysis - Analyzing storage formats across {sample_size} sample documents")

            # Build aggregation pipeline to analyze xconf_group storage formats
            pipeline = [
                # Stage 1: Sample documents that have xconf_group field
                {
                    "$match": {
                        "xconf_group": {"$exists": True, "$ne": None}
                    }
                },

                # Stage 2: Sample documents to avoid analyzing entire collection
                {"$sample": {"size": sample_size}},

                # Stage 3: Add field to identify data type for xconf_group
                {
                    "$addFields": {
                        "xconf_group_type": {"$type": "$xconf_group"},
                        "xconf_group_value": "$xconf_group",
                        "is_numeric_string": {
                            "$cond": {
                                "if": {
                                    "$and": [
                                        {"$eq": [{"$type": "$xconf_group"}, "string"]},
                                        {"$regexMatch": {"input": "$xconf_group", "regex": "^[0-9]+$"}}
                                    ]
                                },
                                "then": True,
                                "else": False
                            }
                        }
                    }
                },

                # Stage 4: Group by data types and numeric characteristics
                {
                    "$group": {
                        "_id": {
                            "xconf_group_type": "$xconf_group_type",
                            "is_numeric_string": "$is_numeric_string"
                        },
                        "count": {"$sum": 1},
                        "sample_values": {
                            "$addToSet": "$xconf_group_value"
                        }
                    }
                },

                # Stage 5: Limit sample values to prevent response bloat
                {
                    "$addFields": {
                        "sample_values": {"$slice": ["$sample_values", 10]}
                    }
                },

                # Stage 6: Sort by count descending
                {"$sort": {"count": -1}}
            ]

            # Execute aggregation pipeline
            results = list(collection.aggregate(pipeline))
            logger.info(f"xconf_group analysis - Aggregation returned {len(results)} type combinations")

            # Process results into a more readable format
            analysis = {
                "xconf_group": {
                    "integer_format": 0,
                    "string_format": 0,
                    "numeric_string_format": 0,  # Strings that look like numbers
                    "non_numeric_string_format": 0,
                    "other_types": 0
                },
                "type_combinations": [],
                "sample_values_by_type": {},
                "recommendations": []
            }

            total_documents = 0

            for result in results:
                count = result['count']
                total_documents += count

                xconf_type = result['_id'].get('xconf_group_type')
                is_numeric_string = result['_id'].get('is_numeric_string', False)
                sample_values = result.get('sample_values', [])

                # Categorize and count by type
                if xconf_type == 'int':
                    analysis['xconf_group']['integer_format'] += count
                    category = "integer_format"
                elif xconf_type == 'string' and is_numeric_string:
                    analysis['xconf_group']['numeric_string_format'] += count
                    category = "numeric_string_format"
                elif xconf_type == 'string' and not is_numeric_string:
                    analysis['xconf_group']['non_numeric_string_format'] += count
                    category = "non_numeric_string_format"
                elif xconf_type == 'string':
                    analysis['xconf_group']['string_format'] += count
                    category = "string_format"
                else:
                    analysis['xconf_group']['other_types'] += count
                    category = "other_types"

                # Store sample values by category
                analysis['sample_values_by_type'][category] = sample_values

                # Add type combination details
                combination = {
                    "xconf_group_type": xconf_type,
                    "is_numeric_string": is_numeric_string,
                    "document_count": count,
                    "percentage": round((count / total_documents) * 100, 2) if total_documents > 0 else 0,
                    "sample_values": sample_values
                }
                analysis['type_combinations'].append(combination)

            # Generate recommendations based on findings
            if analysis['xconf_group']['integer_format'] > 0 and analysis['xconf_group']['numeric_string_format'] > 0:
                analysis['recommendations'].append(
                    "MIXED DATA TYPES DETECTED: Both integer and numeric string formats found. "
                    "This will cause query mismatches. Use $in operator with both formats in queries."
                )

            if analysis['xconf_group']['numeric_string_format'] > analysis['xconf_group']['integer_format']:
                analysis['recommendations'].append(
                    "PREDOMINANTLY STRING FORMAT: Most xconf_group values are stored as strings. "
                    "Consider querying with string values or using the enhanced query processing."
                )

            if analysis['xconf_group']['integer_format'] > analysis['xconf_group']['numeric_string_format']:
                analysis['recommendations'].append(
                    "PREDOMINANTLY INTEGER FORMAT: Most xconf_group values are stored as integers. "
                    "Consider querying with integer values or using the enhanced query processing."
                )

            logger.info(f"xconf_group analysis completed - {total_documents} documents analyzed")
            logger.info(f"integers: {analysis['xconf_group']['integer_format']}, "
                       f"numeric_strings: {analysis['xconf_group']['numeric_string_format']}, "
                       f"non_numeric_strings: {analysis['xconf_group']['non_numeric_string_format']}")

            return {
                'collection_name': collection_name,
                'sample_size_requested': sample_size,
                'total_documents_analyzed': total_documents,
                'analysis': analysis
            }

        except OperationFailure as e:
            logger.error(f"xconf_group analysis aggregation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error analyzing xconf_group storage formats: {e}")
            raise

    def find_xconf_group_values(self, database_name, collection_name, limit_per_type=50, sample_size=5000):
        """
        Discover all unique xconf_group values in a collection with their data types and sample documents
        This helps identify what xconf_group values actually exist in the data
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            logger.info(f"Discovering xconf_group values in {database_name}.{collection_name} (sample size: {sample_size})")

            # Build aggregation pipeline to discover all unique xconf_group values
            pipeline = [
                # Stage 1: Match documents that have xconf_group field
                {
                    "$match": {
                        "xconf_group": {"$exists": True, "$ne": None}
                    }
                },

                # Stage 2: Sample documents to make analysis manageable
                {"$sample": {"size": sample_size}},

                # Stage 3: Add metadata about the xconf_group value
                {
                    "$addFields": {
                        "xconf_group_type": {"$type": "$xconf_group"},
                        "xconf_group_value": "$xconf_group",
                        "is_numeric_string": {
                            "$cond": {
                                "if": {
                                    "$and": [
                                        {"$eq": [{"$type": "$xconf_group"}, "string"]},
                                        {"$regexMatch": {"input": "$xconf_group", "regex": "^\\d+$"}}
                                    ]
                                },
                                "then": True,
                                "else": False
                            }
                        },
                        "sample_doc_id": "$_id",
                        "has_metrics_date": {"$ne": ["$metrics_date", None]},
                        "has_feature": {"$ne": ["$feature", None]}
                    }
                },

                # Stage 4: Group by unique xconf_group value and type
                {
                    "$group": {
                        "_id": {
                            "value": "$xconf_group_value",
                            "type": "$xconf_group_type",
                            "is_numeric_string": "$is_numeric_string"
                        },
                        "document_count": {"$sum": 1},
                        "sample_document_ids": {"$addToSet": "$sample_doc_id"},
                        "has_metrics_date_count": {
                            "$sum": {"$cond": ["$has_metrics_date", 1, 0]}
                        },
                        "has_feature_count": {
                            "$sum": {"$cond": ["$has_feature", 1, 0]}
                        }
                    }
                },

                # Stage 5: Limit sample document IDs to prevent response bloat
                {
                    "$addFields": {
                        "sample_document_ids": {"$slice": ["$sample_document_ids", 3]}
                    }
                },

                # Stage 6: Sort by document count descending to show most common values first
                {"$sort": {"document_count": -1}},

                # Stage 7: Limit results to prevent overwhelming response
                {"$limit": 200}
            ]

            # Execute aggregation pipeline
            results = list(collection.aggregate(pipeline))
            logger.info(f"Found {len(results)} unique xconf_group values")

            # Process results into organized categories
            discovered_values = {
                "integers": [],
                "numeric_strings": [],
                "non_numeric_strings": [],
                "other_types": [],
                "summary": {
                    "total_unique_values": len(results),
                    "total_documents_sampled": sum(r['document_count'] for r in results),
                    "sample_size_requested": sample_size
                }
            }

            for result in results:
                value = result['_id']['value']
                value_type = result['_id']['type']
                is_numeric_string = result['_id'].get('is_numeric_string', False)

                # Convert ObjectId to string for JSON serialization
                sample_doc_ids = [str(doc_id) for doc_id in result.get('sample_document_ids', [])]

                entry = {
                    "value": value,
                    "type": value_type,
                    "document_count": result['document_count'],
                    "has_metrics_date_count": result.get('has_metrics_date_count', 0),
                    "has_feature_count": result.get('has_feature_count', 0),
                    "sample_document_ids": sample_doc_ids
                }

                # Categorize by type
                if value_type == 'int':
                    discovered_values["integers"].append(entry)
                elif value_type == 'string' and is_numeric_string:
                    discovered_values["numeric_strings"].append(entry)
                elif value_type == 'string':
                    discovered_values["non_numeric_strings"].append(entry)
                else:
                    discovered_values["other_types"].append(entry)

            # Update summary with category counts
            discovered_values["summary"].update({
                "integer_count": len(discovered_values["integers"]),
                "numeric_string_count": len(discovered_values["numeric_strings"]),
                "non_numeric_string_count": len(discovered_values["non_numeric_strings"]),
                "other_types_count": len(discovered_values["other_types"])
            })

            logger.info(f"Discovery complete: {discovered_values['summary']['integer_count']} integers, "
                       f"{discovered_values['summary']['numeric_string_count']} numeric strings, "
                       f"{discovered_values['summary']['non_numeric_string_count']} non-numeric strings")

            return {
                'collection_name': collection_name,
                'discovered_values': discovered_values
            }

        except OperationFailure as e:
            logger.error(f"xconf_group discovery aggregation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error discovering xconf_group values: {e}")
            raise

    def search_numeric_xconf_groups(self, database_name, collection_name, additional_filters=None, limit=100):
        """
        Find documents with any numeric xconf_group values (both integers and numeric strings)
        This is useful for finding documents with xconf_group values like 1, "1", "2", etc.
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            logger.info(f"Searching for documents with numeric xconf_group values in {database_name}.{collection_name}")

            # Build query to find numeric xconf_group values
            query = {
                "$or": [
                    # Match integer xconf_group values
                    {"xconf_group": {"$type": "int"}},
                    # Match string xconf_group values that are purely numeric
                    {"xconf_group": {"$regex": "^\\d+$"}}
                ]
            }

            # Add additional filters if provided
            if additional_filters and isinstance(additional_filters, dict):
                # Process the additional filters through our field processing
                processed_filters = process_query_fields(additional_filters)
                # Combine with the xconf_group query using $and
                query = {"$and": [query, processed_filters]}
                logger.info(f"Added additional filters: {processed_filters}")

            logger.info(f"Executing numeric xconf_group search query: {query}")

            # Execute query
            cursor = collection.find(query)
            if limit:
                cursor = cursor.limit(limit)

            # Convert to list and handle ObjectId and datetime serialization
            documents = []
            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO format strings
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                documents.append(doc)

            # Analyze the found xconf_group values
            xconf_values_found = {}
            for doc in documents:
                if 'xconf_group' in doc:
                    value = doc['xconf_group']
                    value_type = type(value).__name__
                    key = f"{value} ({value_type})"
                    xconf_values_found[key] = xconf_values_found.get(key, 0) + 1

            logger.info(f"Found {len(documents)} documents with numeric xconf_group values")
            logger.info(f"Unique numeric xconf_group values found: {list(xconf_values_found.keys())}")

            return {
                'query_used': query,
                'documents_found': len(documents),
                'limit_applied': limit,
                'unique_xconf_values': xconf_values_found,
                'documents': documents
            }

        except OperationFailure as e:
            logger.error(f"Numeric xconf_group search failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error searching numeric xconf_groups: {e}")
            raise

    def analyze_query_statistics(self, database_name, collection_name, query, statistical_options=None):
        """
        Analyze statistical data from a bulk query without returning all documents
        Perfect for large queries with multiple $in operators - returns summary statistics instead of raw data
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Process query fields through standard processing
            processed_query = process_query_fields(query or {})

            logger.info(f"Analyzing query statistics for {database_name}.{collection_name}")
            logger.info(f"Processed query preview: {str(processed_query)[:200]}...")

            # Initialize statistics result
            statistics = {
                "query_metadata": {
                    "database": database_name,
                    "collection": collection_name,
                    "query_size_bytes": len(str(processed_query)),
                    "analysis_timestamp": datetime.now().isoformat()
                },
                "document_counts": {},
                "date_analysis": {},
                "xconf_group_analysis": {},
                "attribute_analysis": {},
                "field_coverage": {},
                "data_quality": {}
            }

            # Get total matching document count efficiently
            total_count = collection.count_documents(processed_query)
            statistics["document_counts"]["total_matching_documents"] = total_count

            logger.info(f"Total matching documents: {total_count}")

            if total_count == 0:
                statistics["document_counts"]["message"] = "No documents match the query"
                return statistics

            # Statistical analysis pipeline
            base_match_stage = {"$match": processed_query}

            # 1. Date Analysis - Find actual dates with data
            date_analysis_pipeline = [
                base_match_stage,
                {
                    "$addFields": {
                        "date_as_string": {
                            "$cond": {
                                "if": {"$eq": [{"$type": "$metrics_date"}, "date"]},
                                "then": {"$dateToString": {"format": "%Y-%m-%d", "date": "$metrics_date"}},
                                "else": {"$substr": ["$metrics_date", 0, 10]}
                            }
                        }
                    }
                },
                {
                    "$group": {
                        "_id": "$date_as_string",
                        "document_count": {"$sum": 1},
                        "unique_features": {"$addToSet": "$feature"},
                        "unique_xconf_groups": {"$addToSet": "$xconf_group"}
                    }
                },
                {"$sort": {"_id": 1}},
                {"$limit": 100}  # Reasonable limit for date analysis
            ]

            date_results = list(collection.aggregate(date_analysis_pipeline))

            # Process date analysis
            dates_with_data = [result["_id"] for result in date_results if result["_id"]]
            statistics["date_analysis"] = {
                "total_dates_with_data": len(dates_with_data),
                "date_range": {
                    "earliest": min(dates_with_data) if dates_with_data else None,
                    "latest": max(dates_with_data) if dates_with_data else None
                },
                "daily_document_counts": {
                    result["_id"]: result["document_count"]
                    for result in date_results[:20]  # Top 20 dates
                },
                "dates_with_data_sample": dates_with_data[:10]  # First 10 dates
            }

            # 2. xconf_group Analysis
            xconf_group_pipeline = [
                base_match_stage,
                {
                    "$group": {
                        "_id": "$xconf_group",
                        "document_count": {"$sum": 1},
                        "data_type": {"$first": {"$type": "$xconf_group"}},
                        "sample_dates": {"$addToSet": {"$dateToString": {"format": "%Y-%m-%d", "date": "$metrics_date"}}}
                    }
                },
                {"$addFields": {"sample_dates": {"$slice": ["$sample_dates", 5]}}},
                {"$sort": {"document_count": -1}},
                {"$limit": 50}  # Top 50 xconf_groups
            ]

            xconf_results = list(collection.aggregate(xconf_group_pipeline))

            statistics["xconf_group_analysis"] = {
                "unique_xconf_groups_count": len(xconf_results),
                "top_xconf_groups": [
                    {
                        "xconf_group": result["_id"],
                        "document_count": result["document_count"],
                        "data_type": result["data_type"],
                        "percentage": round((result["document_count"] / total_count) * 100, 2),
                        "sample_dates": result.get("sample_dates", [])[:3]
                    }
                    for result in xconf_results[:20]  # Top 20 for detailed analysis
                ],
                "xconf_group_distribution": {
                    str(result["_id"]): result["document_count"]
                    for result in xconf_results
                }
            }

            # 3. Attribute Analysis (imageName from attributes.imageName)
            if "attributes.imageName" in str(processed_query):
                attribute_pipeline = [
                    base_match_stage,
                    {
                        "$group": {
                            "_id": "$attributes.imageName",
                            "document_count": {"$sum": 1},
                            "unique_dates": {"$addToSet": {"$dateToString": {"format": "%Y-%m-%d", "date": "$metrics_date"}}},
                            "unique_xconf_groups": {"$addToSet": "$xconf_group"}
                        }
                    },
                    {"$addFields": {
                        "date_coverage": {"$size": "$unique_dates"},
                        "xconf_group_coverage": {"$size": "$unique_xconf_groups"}
                    }},
                    {"$sort": {"document_count": -1}},
                    {"$limit": 30}  # Top 30 image names
                ]

                attribute_results = list(collection.aggregate(attribute_pipeline))

                statistics["attribute_analysis"] = {
                    "unique_image_names_count": len(attribute_results),
                    "top_image_names": [
                        {
                            "image_name": result["_id"],
                            "document_count": result["document_count"],
                            "date_coverage": result["date_coverage"],
                            "xconf_group_coverage": result["xconf_group_coverage"],
                            "percentage": round((result["document_count"] / total_count) * 100, 2)
                        }
                        for result in attribute_results[:15]  # Top 15 for detailed view
                    ]
                }

            # 4. Field Coverage Analysis
            field_coverage_pipeline = [
                base_match_stage,
                {"$sample": {"size": min(1000, total_count)}},  # Sample for field analysis
                {
                    "$project": {
                        "has_feature": {"$ne": ["$feature", None]},
                        "has_xconf_group": {"$ne": ["$xconf_group", None]},
                        "has_metrics_date": {"$ne": ["$metrics_date", None]},
                        "has_attributes": {"$ne": ["$attributes", None]},
                        "has_attributes_imageName": {"$ne": ["$attributes.imageName", None]}
                    }
                },
                {
                    "$group": {
                        "_id": None,
                        "total_sampled": {"$sum": 1},
                        "has_feature_count": {"$sum": {"$cond": ["$has_feature", 1, 0]}},
                        "has_xconf_group_count": {"$sum": {"$cond": ["$has_xconf_group", 1, 0]}},
                        "has_metrics_date_count": {"$sum": {"$cond": ["$has_metrics_date", 1, 0]}},
                        "has_attributes_count": {"$sum": {"$cond": ["$has_attributes", 1, 0]}},
                        "has_attributes_imageName_count": {"$sum": {"$cond": ["$has_attributes_imageName", 1, 0]}}
                    }
                }
            ]

            coverage_results = list(collection.aggregate(field_coverage_pipeline))
            if coverage_results:
                coverage_data = coverage_results[0]
                total_sampled = coverage_data["total_sampled"]
                statistics["field_coverage"] = {
                    "sample_size": total_sampled,
                    "field_presence_rates": {
                        "feature": round((coverage_data["has_feature_count"] / total_sampled) * 100, 2),
                        "xconf_group": round((coverage_data["has_xconf_group_count"] / total_sampled) * 100, 2),
                        "metrics_date": round((coverage_data["has_metrics_date_count"] / total_sampled) * 100, 2),
                        "attributes": round((coverage_data["has_attributes_count"] / total_sampled) * 100, 2),
                        "attributes.imageName": round((coverage_data["has_attributes_imageName_count"] / total_sampled) * 100, 2)
                    }
                }

            # 5. Data Quality Summary
            statistics["data_quality"] = {
                "completeness_score": statistics["field_coverage"]["field_presence_rates"]["metrics_date"] if "field_coverage" in statistics else 0,
                "date_consistency": len(dates_with_data) > 0,
                "xconf_group_diversity": len(xconf_results),
                "analysis_confidence": "High" if total_count > 100 else "Medium" if total_count > 10 else "Low"
            }

            logger.info("Statistical analysis completed successfully")
            logger.info(f"Found {statistics['date_analysis']['total_dates_with_data']} dates with data")
            logger.info(f"Found {statistics['xconf_group_analysis']['unique_xconf_groups_count']} unique xconf_groups")

            return statistics

        except OperationFailure as e:
            logger.error(f"Statistical analysis aggregation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error analyzing query statistics: {e}")
            raise

    def count_unique_documents_by_date(self, database_name, collection_name, target_date, date_field=None, feature=None):
        """
        Count unique DocumentDB _id values for a specific date to get accurate document counts
        This method ensures no duplicate counting and provides the most reliable document count

        Args:
            database_name: Name of the database
            collection_name: Name of the collection
            target_date: Date to count documents for
            date_field: Date field to use (optional, will auto-detect)
            feature: Feature name to filter by (optional, e.g., 'speed_test', 'all_issues_error_compare')
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Select database and collection
            db = self.client[database_name]
            collection = db[collection_name]

            # Auto-detect date field if not provided
            if not date_field:
                # Get a sample document to detect available date fields
                sample_doc = collection.find_one()
                if not sample_doc:
                    logger.error(f"No documents found in {database_name}.{collection_name}")
                    return {
                        'target_date': target_date,
                        'unique_document_count': 0,
                        'date_field_used': None,
                        'error': 'No documents found in collection'
                    }

                # Check for common date field names in order of preference
                potential_date_fields = ['metrics_date', 'compare_date', 'created_date', 'date', 'timestamp']
                date_field = None

                for field in potential_date_fields:
                    if field in sample_doc and sample_doc[field] is not None:
                        date_field = field
                        logger.info(f"Auto-detected date field: {date_field}")
                        break

                # Check nested fields for ata_summary
                if not date_field:
                    if 'summary_data' in sample_doc and isinstance(sample_doc['summary_data'], dict):
                        if 'compare_date' in sample_doc['summary_data']:
                            date_field = 'summary_data.compare_date'
                            logger.info(f"Auto-detected nested date field: {date_field}")

                if not date_field:
                    logger.error(f"No suitable date field found in {database_name}.{collection_name}")
                    return {
                        'target_date': target_date,
                        'unique_document_count': 0,
                        'date_field_used': None,
                        'error': 'No suitable date field found',
                        'available_fields': list(sample_doc.keys())
                    }

            logger.info(f"Counting unique documents for date {target_date} using field: {date_field}" +
                       (f" with feature filter: {feature}" if feature else ""))

            # Generate multiple date format candidates for the target date
            date_candidates = []
            if isinstance(target_date, str):
                try:
                    if 'T' in target_date:
                        dt_obj = datetime.fromisoformat(target_date.replace('Z', '+00:00'))
                    else:
                        dt_obj = datetime.strptime(target_date, '%Y-%m-%d')

                    # Add various date format candidates
                    date_candidates.extend([
                        dt_obj,  # datetime object
                        target_date,  # original string
                        dt_obj.strftime('%Y-%m-%d 00:00:00'),  # "2025-07-23 00:00:00"
                        dt_obj.strftime('%Y-%m-%dT%H:%M:%S'),  # "2025-07-23T00:00:00"
                        dt_obj.strftime('%Y-%m-%dT%H:%M:%S.000Z'),  # "2025-07-23T00:00:00.000Z"
                        dt_obj.strftime('%Y-%m-%d')  # "2025-07-23"
                    ])
                except ValueError:
                    date_candidates.append(target_date)
            else:
                date_candidates.append(target_date)

            logger.info(f"Generated {len(date_candidates)} date candidates for unique count")

            # Build aggregation pipeline to count unique _id values
            if '.' in date_field:
                # Handle nested date fields like 'summary_data.compare_date'
                match_stage = {f"{date_field}": {"$in": date_candidates}}
            else:
                # Handle regular top-level date fields
                match_stage = {date_field: {"$in": date_candidates}}

            # Add feature filter if provided
            if feature:
                match_stage["feature"] = feature
                logger.info(f"Added feature filter: {feature}")

            pipeline = [
                # Stage 1: Match documents with the target date
                {"$match": match_stage},

                # Stage 2: Group by _id to ensure uniqueness and count
                {
                    "$group": {
                        "_id": "$_id",  # Group by document _id to ensure uniqueness
                        "document_exists": {"$sum": 1}  # Should always be 1 per unique _id
                    }
                },

                # Stage 3: Count the unique _id values
                {
                    "$count": "unique_document_count"
                }
            ]

            # Execute aggregation pipeline
            results = list(collection.aggregate(pipeline))

            # Extract count from results
            unique_count = 0
            if results and len(results) > 0:
                unique_count = results[0].get('unique_document_count', 0)

            logger.info(f"Found {unique_count} unique documents for date {target_date}")

            # Also get sample _id values for verification
            sample_pipeline = [
                {"$match": match_stage},
                {"$project": {"_id": 1, date_field.replace('.', '_'): f"${date_field}"}},
                {"$limit": 5}
            ]

            sample_results = list(collection.aggregate(sample_pipeline))

            # Convert ObjectId to string for JSON serialization
            for sample in sample_results:
                if '_id' in sample:
                    sample['_id'] = str(sample['_id'])
                # Convert datetime objects to ISO strings
                for key, value in sample.items():
                    if isinstance(value, datetime):
                        sample[key] = value.isoformat()

            result = {
                'target_date': target_date,
                'unique_document_count': unique_count,
                'date_field_used': date_field,
                'feature_filter': feature,
                'date_candidates_generated': len(date_candidates),
                'sample_documents': sample_results
            }

            logger.info(f"Unique document count completed - {unique_count} unique documents found for {target_date}")
            return result

        except OperationFailure as e:
            logger.error(f"Unique document count aggregation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error counting unique documents by date: {e}")
            raise



    def close(self):
        """Close the connection"""
        if self.client:
            self.client.close()
            logger.info("DocumentDB connection closed")

    def query_documents_proper_date_range(self, database_name, collection_name, query=None, start_date=None, end_date=None, limit=None):
        """
        Proper MongoDB date range query using $gte and $lte operators
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Build base query
            base_query = query or {}

            # Process all query fields (dates and xconf_group) first
            base_query = process_query_fields(base_query)

            # If date range provided and no metrics_date in query, add proper range filter
            if start_date and end_date and 'metrics_date' not in base_query:
                # Parse start_date
                if isinstance(start_date, str):
                    if 'T' in start_date:
                        start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                    else:
                        start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                        # Set to beginning of day
                        start_dt = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
                else:
                    start_dt = start_date

                # Parse end_date
                if isinstance(end_date, str):
                    if 'T' in end_date:
                        end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                    else:
                        end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                        # Set to end of day
                        end_dt = end_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
                else:
                    end_dt = end_date

                # Add proper MongoDB date range filter
                base_query["metrics_date"] = {
                    "$gte": start_dt,
                    "$lte": end_dt
                }
                logger.info(f"Added proper date range filter: {start_dt} to {end_dt}")

            # Execute query
            db = self.client[database_name]
            collection = db[collection_name]

            cursor = collection.find(base_query)
            if limit:
                cursor = cursor.limit(limit)

            # Convert to list and handle ObjectId and datetime serialization
            documents = []
            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO format strings
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                documents.append(doc)

            logger.info(f"Retrieved {len(documents)} documents from {database_name}.{collection_name} with proper date range")
            return documents

        except OperationFailure as e:
            logger.error(f"Proper date range query operation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error querying documents with proper date range: {e}")
            raise

    def query_documents_streaming(self, database_name, collection_name, query=None, start_date=None, end_date=None, batch_size=400, max_documents=None):
        """
        Stream documents in batches to avoid memory issues with large datasets
        """
        try:
            if not self.client:
                raise RuntimeError("Not connected to DocumentDB")

            # Build base query
            base_query = query or {}

            # Process all query fields (dates and xconf_group) first
            base_query = process_query_fields(base_query)

            # If date range provided and no metrics_date in query, add proper range filter
            if start_date and end_date and 'metrics_date' not in base_query:
                # Parse start_date
                if isinstance(start_date, str):
                    if 'T' in start_date:
                        start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                    else:
                        start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                        start_dt = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
                else:
                    start_dt = start_date

                # Parse end_date
                if isinstance(end_date, str):
                    if 'T' in end_date:
                        end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                    else:
                        end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                        end_dt = end_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
                else:
                    end_dt = end_date

                base_query["metrics_date"] = {
                    "$gte": start_dt,
                    "$lte": end_dt
                }
                logger.info(f"Added streaming date range filter: {start_dt} to {end_dt}")

            # Execute query with cursor
            db = self.client[database_name]
            collection = db[collection_name]

            cursor = collection.find(base_query)
            if max_documents:
                cursor = cursor.limit(max_documents)

            # Process documents in batches to avoid memory issues
            all_documents = []
            batch_documents = []
            document_count = 0

            for doc in cursor:
                # Convert ObjectId to string for JSON serialization
                if '_id' in doc:
                    doc['_id'] = str(doc['_id'])

                # Convert datetime objects to ISO format strings
                for key, value in doc.items():
                    if isinstance(value, datetime):
                        doc[key] = value.isoformat()

                batch_documents.append(doc)
                document_count += 1

                # Process batch when it reaches batch_size
                if len(batch_documents) >= batch_size:
                    all_documents.extend(batch_documents)
                    logger.info(f"Processed batch: {document_count} documents so far")
                    batch_documents = []  # Clear batch to free memory

                # Safety check for memory limits - only apply if no explicit limit set and using small memory
                # With 1024MB+ memory and S3 storage, we can handle much larger datasets
                # Skip this check completely since user has adequate memory and uses S3 storage
                # if max_documents is None and document_count >= 2000:  # Higher limit for larger memory
                #     logger.warning(f"Reached conservative document limit ({document_count}) to prevent memory issues")
                #     break

            # Add remaining documents from final batch
            if batch_documents:
                all_documents.extend(batch_documents)

            logger.info(f"Retrieved {len(all_documents)} documents from {database_name}.{collection_name} with streaming")
            return all_documents

        except OperationFailure as e:
            logger.error(f"Streaming query operation failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error querying documents with streaming: {e}")
            raise

class S3Storage:
    """S3 storage manager for saving query results"""

    def __init__(self):
        self.s3_client = None
        self.bucket_name = None
        self.prefix = None

    def initialize(self):
        """Initialize S3 client and get configuration from environment variables"""
        try:
            # Get S3 configuration from environment variables
            self.bucket_name = os.environ.get('S3_ATA_BUCKET')
            self.prefix = os.environ.get('S3_ATA_PREFIX', '').rstrip('/')

            if not self.bucket_name:
                raise ValueError("Missing required S3_ATA_BUCKET environment variable")

            # Initialize S3 client
            self.s3_client = boto3.client('s3')
            logger.info(f"S3 client initialized for bucket: {self.bucket_name}")

        except Exception as e:
            logger.error(f"Error initializing S3 client: {e}")
            raise

    def store_results(self, data, operation, database_name, collection_name, rdk_type=None, metrics_date=None, feature=None):
        """Store query results to S3 with user-friendly filename formatting

        Creates readable filenames in format: {collection}_{feature}_{date}_{unique_id}.json
        Example: ata_results_subprocess_2025-08-06_a1b2c3d4.json
        """
        try:
            if not self.s3_client:
                raise RuntimeError("S3 client not initialized")

            # Generate unique ID (8 characters) instead of full timestamp
            import hashlib
            timestamp_str = datetime.now().strftime('%Y-%m-%dT%H-%M-%S')
            unique_hash = hashlib.md5(f"{operation}-{timestamp_str}".encode()).hexdigest()[:8]

            # Simplify collection names for readability
            collection_mappings = {
                'automated_threshold_analysis': 'ata_results',
                'daily_metrics': 'daily_metrics',
                'vtc': 'vtc'
            }
            simple_collection = collection_mappings.get(collection_name, collection_name)

            # Normalize date to YYYY-MM-DD format
            normalized_date = None
            if metrics_date:
                normalized_date = self._normalize_date_for_filename(metrics_date)

            # Build filename parts in logical order: collection_feature_date_uniqueID
            filename_parts = [simple_collection]

            if feature:
                # Clean feature name for filename (remove special chars)
                clean_feature = self._sanitize_filename_part(feature)
                filename_parts.append(clean_feature)

            if normalized_date:
                filename_parts.append(normalized_date)

            if rdk_type:
                # Add rdk_type if provided (for export_by_rdk_type operations)
                clean_rdk_type = self._sanitize_filename_part(rdk_type)
                filename_parts.append(clean_rdk_type)

            filename_parts.append(unique_hash)
            filename = "_".join(filename_parts) + ".json"

            # Create full S3 key with prefix
            s3_key = f"{self.prefix}/{filename}" if self.prefix else filename

            # Format data as pretty JSON
            json_content = json.dumps(data, indent=2, default=json_serializer, ensure_ascii=False)

            # Upload to S3
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=s3_key,
                Body=json_content,
                ContentType='application/json'
            )

            logger.info(f"Successfully stored results to S3: s3://{self.bucket_name}/{s3_key}")
            return s3_key

        except ClientError as e:
            logger.error(f"S3 client error: {e}")
            raise
        except Exception as e:
            logger.error(f"Error storing results to S3: {e}")
            raise

    def _normalize_date_for_filename(self, date_value):
        """Normalize various date formats to YYYY-MM-DD for filename"""
        try:
            if isinstance(date_value, str):
                # Handle various string formats
                if 'T' in date_value:
                    # ISO format: "2025-08-06T00:00:00" or "2025-08-06T00:00:00.000Z"
                    date_part = date_value.split('T')[0]
                elif ' ' in date_value:
                    # Space format: "2025-08-06 00:00:00"
                    date_part = date_value.split(' ')[0]
                else:
                    # Assume already in YYYY-MM-DD format
                    date_part = date_value

                # Validate format
                datetime.strptime(date_part, '%Y-%m-%d')
                return date_part

            elif isinstance(date_value, datetime):
                # Convert datetime object to string
                return date_value.strftime('%Y-%m-%d')

        except (ValueError, AttributeError) as e:
            logger.warning(f"Could not normalize date '{date_value}' for filename: {e}")

        return None

    def _sanitize_filename_part(self, part):
        """Sanitize a string for safe use in filenames"""
        import re
        if not part:
            return ""

        # Replace spaces and special characters with underscores
        # Keep only alphanumeric, underscore, and hyphen
        sanitized = re.sub(r'[^a-zA-Z0-9_-]', '_', str(part))

        # Remove multiple consecutive underscores
        sanitized = re.sub(r'_+', '_', sanitized)

        # Remove leading/trailing underscores
        sanitized = sanitized.strip('_')

        return sanitized.lower()  # Convert to lowercase for consistency

def lambda_handler(event, context):
    # New operation: list_dates_for_feature
    if event.get("operation") == "list_dates_for_feature":
        database = event["database"]
        collection = event["collection"]
        feature = event["feature"]
        date_field = event.get("date_field", "metrics_date")
        db_conn = DocumentDBConnection()
        try:
            dates = db_conn.list_dates_for_feature(database, collection, feature, date_field)
            return {"dates": dates, "feature": feature, "date_field": date_field}
        finally:
            db_conn.close()
    """
    AWS Lambda handler function for DocumentDB operations and optionally storing to S3

    Expected event structure for querying:
    {
        "queryMongoDB": true,
        "database": "database_name",
        "collection": "collection_name",
        "query": {...},        // Optional MongoDB query
        "limit": 100,          // Optional limit
        "storeToS3": true,     // Optional S3 storage
        "start_date": "2025-05-20",  // Optional start date for range query
        "end_date": "2025-05-25",    // Optional end date for range query
        "query_strategy": "streaming"   // Optional: "standard", "date_range", "hybrid", "proper_range", "streaming"
    }

    Expected event structure for listing collections:
    {
        "operation": "list_collections",
        "database": "database_name",
        "storeToS3": false     // Optional S3 storage
    }

    Expected event structure for deleting documents by date:
    {
        "operation": "delete_by_date",
        "database": "database_name",
        "collection": "collection_name",
        "target_date": "2025-05-24",
        "confirm_deletion": true,  // Required for safety
        "storeToS3": false     // Optional S3 storage
    }

    Expected event structure for deleting documents by feature and date:
    {
        "operation": "delete_by_feature_and_date",
        "database": "database_name",
        "collection": "collection_name",
        "target_date": "2025-08-06",
        "feature": "subprocess",       // Required: specific feature to delete
        "confirm_deletion": true,      // Required for safety
        "storeToS3": false     // Optional S3 storage
    }

    Expected event structure for counting documents by date:
    {
        "operation": "count_by_date",
        "database": "database_name",
        "collection": "collection_name",
        "date_field": "metrics_date",  // Optional, defaults to "metrics_date"
        "storeToS3": false     // Optional S3 storage
    }

    Expected event structure for analyzing date storage formats:
    {
        "operation": "analyze_date_formats",
        "database": "database_name",
        "collection": "collection_name",
        "target_date": "2025-07-23",  // Date to analyze storage formats for
        "storeToS3": false     // Optional S3 storage
    }

    Expected event structure for analyzing xconf_group storage formats:
    {
        "operation": "analyze_xconf_group_formats",
        "database": "database_name",
        "collection": "collection_name",
        "sample_size": 1000,  // Optional sample size (default: 1000)
        "storeToS3": false    // Optional S3 storage
    }

    Expected event structure for discovering xconf_group values:
    {
        "operation": "discover_xconf_group_values",
        "database": "database_name",
        "collection": "collection_name",
        "sample_size": 5000,  // Optional sample size (default: 5000)
        "storeToS3": true     // Optional S3 storage
    }

    Expected event structure for searching numeric xconf_group values:
    {
        "operation": "search_numeric_xconf_groups",
        "database": "database_name",
        "collection": "collection_name",
        "additional_filters": {"metrics_date": "2025-08-10"},  // Optional extra query filters
        "limit": 100,         // Optional document limit (default: 100)
        "storeToS3": true     // Optional S3 storage
    }

    Expected event structure for counting unique documents by date:
    {
        "operation": "count_unique_documents",
        "database": "database_name",
        "collection": "collection_name",
        "target_date": "2025-07-23",  // Date to count unique documents for
        "date_field": "metrics_date",  // Optional, will auto-detect if not provided
        "feature": "speed_test",       // Optional, filter by feature name
        "storeToS3": false     // Optional S3 storage
    }

    Expected event structure for analyzing bulk query statistics:
    {
        "operation": "analyze_bulk_query_statistics",
        "database": "database_name",
        "collection": "collection_name",
        "bulk_query": {               // MongoDB query object with multiple filters
            "attributes.imageName": {"$in": ["image1", "image2", ...]},
            "metrics_date": {"$in": ["2025-05-20", "2025-05-21", ...]}
        },
        "storeToS3": true             // Optional S3 storage for statistics results
    }
    """

    db_connection = None
    s3_storage = None

    try:
        # Determine operation type
        operation = event.get('operation')
        query_mongodb = event.get('queryMongoDB', False)

        # Handle legacy queryMongoDB format and new operation format
        if not operation and not query_mongodb:
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'Either "operation" parameter or "queryMongoDB": true flag must be specified'
                }, default=json_serializer)
            }

        # Set operation for legacy format
        if query_mongodb and not operation:
            operation = 'query'

        # Validate database parameter (required for all operations)
        database_name = event.get('database')
        if not database_name:
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': 'database parameter is required'
                }, default=json_serializer)
            }

        # Connect to DocumentDB
        db_connection = DocumentDBConnection()
        db_connection.connect()

        # Handle different operations
        if operation == 'list_collections':
            # List collections operation
            collections = db_connection.list_collections(database_name)

            response_data = {
                'success': True,
                'operation': 'list_collections',
                'database': database_name,
                'collections': collections,
                'count': len(collections)
            }

        elif operation == 'delete_by_date':
            # Delete documents by date operation
            collection_name = event.get('collection')
            target_date = event.get('target_date')
            confirm_deletion = event.get('confirm_deletion', False)

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for delete_by_date operation'
                    }, default=json_serializer)
                }

            if not target_date:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'target_date parameter is required for delete_by_date operation'
                    }, default=json_serializer)
                }

            deleted_count = db_connection.delete_documents_by_date(
                database_name=database_name,
                collection_name=collection_name,
                target_date=target_date,
                confirm_deletion=confirm_deletion
            )

            response_data = {
                'success': True,
                'operation': 'delete_by_date',
                'database': database_name,
                'collection': collection_name,
                'target_date': target_date,
                'deleted_count': deleted_count
            }

        elif operation == 'delete_by_feature_and_date':
            # Delete documents by feature and date operation
            collection_name = event.get('collection')
            target_date = event.get('target_date')
            feature = event.get('feature')
            confirm_deletion = event.get('confirm_deletion', False)

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for delete_by_feature_and_date operation'
                    }, default=json_serializer)
                }

            if not target_date:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'target_date parameter is required for delete_by_feature_and_date operation'
                    }, default=json_serializer)
                }

            if not feature:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'feature parameter is required for delete_by_feature_and_date operation'
                    }, default=json_serializer)
                }

            deleted_count = db_connection.delete_documents_by_feature_and_date(
                database_name=database_name,
                collection_name=collection_name,
                target_date=target_date,
                feature=feature,
                confirm_deletion=confirm_deletion
            )

            response_data = {
                'success': True,
                'operation': 'delete_by_feature_and_date',
                'database': database_name,
                'collection': collection_name,
                'target_date': target_date,
                'feature': feature,
                'deleted_count': deleted_count
            }

        elif operation == 'count_by_date':
            # Count documents by date operation
            collection_name = event.get('collection')
            date_field = event.get('date_field')  # Optional - will auto-detect if not provided

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for count_by_date operation'
                    }, default=json_serializer)
                }

            count_results = db_connection.count_documents_by_date(
                database_name=database_name,
                collection_name=collection_name,
                date_field=date_field
            )

            # Determine the actual date field used (either provided or auto-detected)
            actual_date_field = date_field if date_field else "auto-detected"

            response_data = {
                'success': True,
                'operation': 'count_by_date',
                'database': database_name,
                'collection': collection_name,
                'date_field': actual_date_field,
                'results': count_results,
                'total_dates': len(count_results)
            }

        elif operation == 'export_by_rdk_type':
            # Export documents by RDK type operation
            collection_name = event.get('collection')
            target_date = event.get('target_date')
            rdk_type = event.get('rdk_type')
            limit = event.get('limit')

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for export_by_rdk_type operation'
                    }, default=json_serializer)
                }

            if not target_date:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'target_date parameter is required for export_by_rdk_type operation'
                    }, default=json_serializer)
                }

            if not rdk_type:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'rdk_type parameter is required for export_by_rdk_type operation'
                    }, default=json_serializer)
                }

            # Export documents by RDK type
            documents = db_connection.export_by_rdk_type(
                database_name=database_name,
                collection_name=collection_name,
                target_date=target_date,
                rdk_type=rdk_type,
                limit=limit
            )

            response_data = {
                'success': True,
                'operation': 'export_by_rdk_type',
                'database': database_name,
                'collection': collection_name,
                'target_date': target_date,
                'rdk_type': rdk_type,
                'document_count': len(documents),
                'documents': documents
            }

        elif operation == 'analyze_date_formats':
            # Analyze date storage formats operation
            collection_name = event.get('collection')
            target_date = event.get('target_date')

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for analyze_date_formats operation'
                    }, default=json_serializer)
                }

            if not target_date:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'target_date parameter is required for analyze_date_formats operation'
                    }, default=json_serializer)
                }

            # Analyze date storage formats
            analysis_result = db_connection.analyze_date_storage_formats(
                database_name=database_name,
                collection_name=collection_name,
                target_date=target_date
            )

            response_data = {
                'success': True,
                'operation': 'analyze_date_formats',
                'database': database_name,
                'collection': collection_name,
                'target_date': analysis_result['target_date'],
                'total_documents_analyzed': analysis_result['total_documents_analyzed'],
                'analysis': analysis_result['analysis']
            }

        elif operation == 'analyze_xconf_group_formats':
            # Analyze xconf_group storage formats operation
            collection_name = event.get('collection')
            sample_size = event.get('sample_size', 1000)  # Default to 1000 samples

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for analyze_xconf_group_formats operation'
                    }, default=json_serializer)
                }

            # Analyze xconf_group storage formats
            analysis_result = db_connection.analyze_xconf_group_storage_formats(
                database_name=database_name,
                collection_name=collection_name,
                sample_size=sample_size
            )

            response_data = {
                'success': True,
                'operation': 'analyze_xconf_group_formats',
                'database': database_name,
                'collection': collection_name,
                'sample_size_requested': analysis_result['sample_size_requested'],
                'total_documents_analyzed': analysis_result['total_documents_analyzed'],
                'analysis': analysis_result['analysis']
            }

        elif operation == 'discover_xconf_group_values':
            # Discover all unique xconf_group values in collection
            collection_name = event.get('collection')
            sample_size = event.get('sample_size', 5000)  # Default to 5000 samples

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for discover_xconf_group_values operation'
                    }, default=json_serializer)
                }

            # Discover xconf_group values
            discovery_result = db_connection.find_xconf_group_values(
                database_name=database_name,
                collection_name=collection_name,
                sample_size=sample_size
            )

            response_data = {
                'success': True,
                'operation': 'discover_xconf_group_values',
                'database': database_name,
                'collection': collection_name,
                'sample_size_requested': sample_size,
                'discovered_values': discovery_result['discovered_values']
            }

        elif operation == 'search_numeric_xconf_groups':
            # Search for documents with any numeric xconf_group values
            collection_name = event.get('collection')
            additional_filters = event.get('additional_filters')  # Optional extra query filters
            limit = event.get('limit', 100)  # Default limit to 100 documents

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for search_numeric_xconf_groups operation'
                    }, default=json_serializer)
                }

            # Search for numeric xconf_group values
            search_result = db_connection.search_numeric_xconf_groups(
                database_name=database_name,
                collection_name=collection_name,
                additional_filters=additional_filters,
                limit=limit
            )

            response_data = {
                'success': True,
                'operation': 'search_numeric_xconf_groups',
                'database': database_name,
                'collection': collection_name,
                'query_used': search_result['query_used'],
                'documents_found': search_result['documents_found'],
                'limit_applied': search_result['limit_applied'],
                'unique_xconf_values': search_result['unique_xconf_values'],
                'documents': search_result['documents']
            }

        elif operation == 'count_unique_documents':
            # Count unique documents by date operation
            collection_name = event.get('collection')
            target_date = event.get('target_date')
            date_field = event.get('date_field')  # Optional - will auto-detect if not provided
            feature = event.get('feature')  # Optional - filter by feature

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for count_unique_documents operation'
                    }, default=json_serializer)
                }

            if not target_date:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'target_date parameter is required for count_unique_documents operation'
                    }, default=json_serializer)
                }

            # Count unique documents by date
            count_result = db_connection.count_unique_documents_by_date(
                database_name=database_name,
                collection_name=collection_name,
                target_date=target_date,
                date_field=date_field,
                feature=feature
            )

            response_data = {
                'success': True,
                'operation': 'count_unique_documents',
                'database': database_name,
                'collection': collection_name,
                'target_date': count_result['target_date'],
                'unique_document_count': count_result['unique_document_count'],
                'date_field_used': count_result['date_field_used'],
                'feature_filter': count_result['feature_filter'],
                'date_candidates_generated': count_result['date_candidates_generated'],
                'sample_documents': count_result['sample_documents']
            }

            # Add error information if present
            if 'error' in count_result:
                response_data['error'] = count_result['error']
                if 'available_fields' in count_result:
                    response_data['available_fields'] = count_result['available_fields']

        elif operation == 'analyze_bulk_query_statistics':
            # Analyze bulk query statistics operation
            collection_name = event.get('collection')
            bulk_query = event.get('bulk_query')

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for analyze_bulk_query_statistics operation'
                    }, default=json_serializer)
                }

            if not bulk_query:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'bulk_query parameter is required for analyze_bulk_query_statistics operation'
                    }, default=json_serializer)
                }

            # Analyze bulk query statistics
            statistics_result = db_connection.analyze_query_statistics(
                database_name=database_name,
                collection_name=collection_name,
                query=bulk_query
            )

            response_data = {
                'success': True,
                'operation': 'analyze_bulk_query_statistics',
                'database': database_name,
                'collection': collection_name,
                'statistics': statistics_result
            }

        elif operation == 'query' or query_mongodb:
            # Query operation (existing functionality)
            collection_name = event.get('collection')

            if not collection_name:
                return {
                    'statusCode': 400,
                    'body': json.dumps({
                        'error': 'collection parameter is required for query operation'
                    }, default=json_serializer)
                }

            # Get optional parameters for query operation
            query = event.get('query', {})
            limit = event.get('limit')
            start_date = event.get('start_date')
            end_date = event.get('end_date')
            query_strategy = event.get('query_strategy', 'hybrid')  # Default to hybrid approach

            # Query documents - choose strategy based on parameters
            if query_strategy == "streaming" and start_date and end_date:
                documents = db_connection.query_documents_streaming(
                    database_name=database_name,
                    collection_name=collection_name,
                    query=query,
                    start_date=start_date,
                    end_date=end_date,
                    batch_size=50,  # Smaller batch size for memory efficiency
                    max_documents=limit
                )
                query_method = "streaming"
            elif query_strategy == "proper_range" and start_date and end_date:
                documents = db_connection.query_documents_proper_date_range(
                    database_name=database_name,
                    collection_name=collection_name,
                    query=query,
                    start_date=start_date,
                    end_date=end_date,
                    limit=limit
                )
                query_method = "proper_range"
            elif query_strategy == "hybrid":
                documents = db_connection.query_documents_hybrid_date(
                    database_name=database_name,
                    collection_name=collection_name,
                    query=query,
                    start_date=start_date,
                    end_date=end_date,
                    limit=limit
                )
                query_method = "hybrid"
            elif query_strategy == "date_range" and start_date and end_date:
                documents = db_connection.query_documents_date_range(
                    database_name=database_name,
                    collection_name=collection_name,
                    query=query,
                    start_date=start_date,
                    end_date=end_date,
                    limit=limit
                )
                query_method = "date_range"
            else:
                # Standard query with date field processing
                documents = db_connection.query_documents(
                    database_name=database_name,
                    collection_name=collection_name,
                    query=query,
                    limit=limit
                )
                query_method = "standard"

            # Prepare response data for query operation
            response_data = {
                'success': True,
                'operation': 'query',
                'database': database_name,
                'collection': collection_name,
                'query_method': query_method,
                'count': len(documents),
                'documents': documents
            }

            # Add date range info if used
            if start_date and end_date:
                response_data['date_range'] = {
                    'start_date': start_date,
                    'end_date': end_date
                }

        else:
            return {
                'statusCode': 400,
                'body': json.dumps({
                    'error': f'Unsupported operation: {operation}'
                }, default=json_serializer)
            }

        # Store to S3 if requested (for any operation)
        store_to_s3 = event.get('storeToS3', False)
        s3_key = None
        if store_to_s3:
            try:
                s3_storage = S3Storage()
                s3_storage.initialize()

                # Determine collection name for S3 storage
                collection_for_s3 = event.get('collection', 'no-collection')

                # Include rdk_type in filename for export_by_rdk_type operation
                rdk_type_for_s3 = None
                if operation == 'export_by_rdk_type':
                    rdk_type_for_s3 = event.get('rdk_type')

                # Extract date from query or operation parameters for filename (supports multiple date field names)
                metrics_date_for_s3 = None
                if operation == 'query' and 'query' in event:
                    query_obj = event.get('query', {})
                    # Check for common date field names
                    date_fields = ['metrics_date', 'compare_date', 'date', 'target_date', 'query_date']
                    for date_field in date_fields:
                        if date_field in query_obj:
                            metrics_date_for_s3 = query_obj[date_field]
                            break
                elif operation in ['delete_by_date', 'delete_by_feature_and_date']:
                    # Use target_date from delete operations
                    metrics_date_for_s3 = event.get('target_date')

                # Extract feature information for filename
                feature_for_s3 = None

                # Method 1: Direct from event parameters (delete_by_feature_and_date operation)
                if operation == 'delete_by_feature_and_date':
                    feature_for_s3 = event.get('feature')

                # Method 2: From query object (queries with feature filter)
                elif operation == 'query' and 'query' in event:
                    query_obj = event.get('query', {})
                    feature_for_s3 = query_obj.get('feature')

                # Method 3: Extract from response data (if documents contain feature info)
                if not feature_for_s3 and 'documents' in response_data and response_data['documents']:
                    # Try to extract feature from first document
                    first_doc = response_data['documents'][0]
                    if isinstance(first_doc, dict):
                        feature_for_s3 = first_doc.get('feature')

                # Method 4: Extract from results array (if present)
                if not feature_for_s3 and 'results' in response_data and response_data['results']:
                    # Try to extract from results structure
                    if isinstance(response_data['results'], list) and len(response_data['results']) > 0:
                        first_result = response_data['results'][0]
                        if isinstance(first_result, dict):
                            feature_for_s3 = first_result.get('feature')

                s3_key = s3_storage.store_results(
                    data=response_data,
                    operation=operation,
                    database_name=database_name,
                    collection_name=collection_for_s3,
                    rdk_type=rdk_type_for_s3,
                    metrics_date=metrics_date_for_s3,
                    feature=feature_for_s3
                )

                # When storing to S3, remove ALL documents from Lambda response for download-only use case
                # Keep only essential metadata
                if 'documents' in response_data:
                    document_count = len(response_data['documents'])
                    # Remove all documents from response - user only wants to download
                    del response_data['documents']
                    response_data['total_documents_in_s3'] = document_count
                    logger.info(f"Removed all {document_count} documents from response - available for download in S3")

                if 'summaries' in response_data:
                    summary_count = len(response_data['summaries'])
                    del response_data['summaries']
                    response_data['total_summaries_in_s3'] = summary_count
                    logger.info(f"Removed all {summary_count} summaries from response - available for download in S3")

                if 'results' in response_data and isinstance(response_data['results'], list) and len(response_data['results']) > 10:
                    results_count = len(response_data['results'])
                    del response_data['results']
                    response_data['total_results_in_s3'] = results_count
                    logger.info(f"Removed all {results_count} results from response - available for download in S3")

                response_data['s3_location'] = s3_key
                response_data['download_note'] = 'Complete dataset stored in S3 for download. No data included in this response.'
                response_data['s3_download_url'] = f"s3://{s3_storage.bucket_name}/{s3_key}"

            except Exception as s3_error:
                logger.error(f"S3 storage failed: {s3_error}")
                response_data['s3_error'] = str(s3_error)

        # Return successful response
        return {
            'statusCode': 200,
            'body': json.dumps(response_data, default=json_serializer)
        }

    except ValueError as e:
        logger.error(f"Configuration error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': f'Configuration error: {str(e)}'
            }, default=json_serializer)
        }

    except (ConnectionFailure, OperationFailure) as e:
        logger.error(f"Database error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': f'Database error: {str(e)}'
            }, default=json_serializer)
        }

    except ClientError as e:
        logger.error(f"AWS service error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': f'AWS service error: {str(e)}'
            }, default=json_serializer)
        }

    except Exception as e:
        logger.error(f"Unexpected error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({
                'error': f'Internal server error: {str(e)}'
            }, default=json_serializer)
        }

    finally:
        # Clean up connection
        if db_connection:
            db_connection.close()
