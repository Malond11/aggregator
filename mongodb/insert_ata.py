#!/usr/bin/env python3
"""
Insert ATA (Automated Threshold Analysis) documents into MongoDB.

This script inserts documents into the automated_threshold_analysis collection
with proper error handling and verification.
"""

import json
import pymongo
from datetime import datetime
from pymongo import UpdateOne

# --- Configuration ---
MONGO_URI = "mongodb://admin:pass@localhost:27017/"
DB_NAME = "release_hound_2_0"
COLLECTION_NAME = "automated_threshold_analysis"
JSON_FILE_PATH = "/Users/malond871@cable.comcast.com/Downloads/ata_results_rdkb2025-10-09CGM4981COMComcast8.3s98.3s10PI30PI30.json"

def convert_dates_to_strings(doc):
    """Recursively convert datetime objects to date strings in YYYY-MM-DD format."""
    if isinstance(doc, dict):
        for key, value in doc.items():
            if key in ["base_version_date", "compare_date", "compare_version_date", "analysis_date", "created_date", "metrics_date"]:
                if isinstance(value, datetime):
                    doc[key] = value.strftime('%Y-%m-%d')
                # If already a string in another format, ensure it's in YYYY-MM-DD
                elif isinstance(value, str):
                    try:
                        # Try parsing ISO format first
                        if 'T' in value:
                            date_obj = datetime.fromisoformat(value.replace('Z', '+00:00'))
                            doc[key] = date_obj.strftime('%Y-%m-%d')
                        else:
                            # Try standard date formats
                            for fmt in ['%Y-%m-%d', '%m/%d/%Y', '%Y-%m-%d %H:%M:%S']:
                                try:
                                    date_obj = datetime.strptime(value, fmt)
                                    doc[key] = date_obj.strftime('%Y-%m-%d')
                                    break
                                except ValueError:
                                    continue
                            else:
                                print(f"Warning: Could not standardize date format for '{key}': '{value}'")
                    except Exception as e:
                        print(f"Warning: Could not parse date for '{key}': '{value}'. Error: {e}")
            elif isinstance(value, (dict, list)):
                convert_dates_to_strings(value)
    elif isinstance(doc, list):
        for item in doc:
            convert_dates_to_strings(item)
    return doc

def build_ata_upsert_key(doc: dict) -> dict:
    """Build a robust upsert key for ATA documents based on common identifying fields."""
    key = {}
    
    # Core ATA identifying fields
    for field in ["feature", "run_id", "analysis_date", "comparison_type"]:
        value = doc.get(field)
        if value is not None and value != "":
            key[field] = value
    
    # Additional identifiers from attributes if present
    attributes = doc.get("attributes", {})
    if isinstance(attributes, dict):
        for field in ["base_version", "compare_version", "model", "partner"]:
            value = attributes.get(field)
            if value is not None and value != "":
                key[f"attributes.{field}"] = value
    
    # Legacy field support
    for field in ["base_version", "compare_version", "model", "partner", "xconf_group", "metrics_date"]:
        value = doc.get(field)
        if value is not None and value != "":
            key[field] = value
    
    return key

def verify_connection_and_collection(client, db_name, collection_name):
    """Verify MongoDB connection and collection accessibility."""
    try:
        # Test connection
        client.server_info()
        print(f"✓ MongoDB connection successful")
        
        # Access database and collection
        db = client[db_name]
        collection = db[collection_name]
        
        # Test collection access
        count_before = collection.count_documents({})
        print(f"✓ Collection '{collection_name}' accessible with {count_before} documents")
        
        return collection, count_before
    except Exception as e:
        print(f"✗ Connection/collection verification failed: {e}")
        return None, None

def main():
    """Insert ATA documents into automated_threshold_analysis collection."""
    client = None
    try:
        # Connect to MongoDB with verification
        print(f"Connecting to MongoDB at {MONGO_URI}")
        client = pymongo.MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        
        # Verify connection and collection
        collection, count_before = verify_connection_and_collection(client, DB_NAME, COLLECTION_NAME)
        if collection is None:
            return

        # Load and validate JSON data
        print(f"Loading data from {JSON_FILE_PATH}")
        with open(JSON_FILE_PATH, 'r') as f:
            data = json.load(f)

        # Handle multiple JSON structures
        if isinstance(data, list):
            documents_from_file = data
        elif isinstance(data, dict):
            # Check for common key names
            if "ata_results" in data:
                documents_from_file = data["ata_results"]
            elif "documents" in data:
                documents_from_file = data["documents"]
            elif "results" in data:
                documents_from_file = data["results"]
            else:
                print("Error: JSON structure not recognized.")
                print(f"Expected list or dict with 'ata_results', 'documents', or 'results' key.")
                print(f"Found keys: {list(data.keys())}")
                return
        else:
            print("Error: JSON data is not a list or dict.")
            return

        if not isinstance(documents_from_file, list):
            print("Error: Documents data is not a list.")
            return

        print(f"Found {len(documents_from_file)} documents in JSON file")

        # Prepare documents
        prepared_docs = []
        skipped_docs = 0
        for i, raw in enumerate(documents_from_file):
            if not isinstance(raw, dict):
                print(f"Skipping non-dict document at index {i}")
                skipped_docs += 1
                continue
            
            # Remove MongoDB _id if present to avoid conflicts
            raw.pop('_id', None)
            
            # Convert dates and add to prepared list
            prepared_docs.append(convert_dates_to_strings(raw))

        if not prepared_docs:
            print("No valid documents to process.")
            return

        print(f"Prepared {len(prepared_docs)} documents for insertion (skipped {skipped_docs})")

        # Show sample document structure
        if prepared_docs:
            sample_doc = prepared_docs[0]
            print(f"Sample document keys: {list(sample_doc.keys())}")
            sample_key = build_ata_upsert_key(sample_doc)
            print(f"Sample upsert key: {sample_key}")

        # Build bulk upsert operations
        ops = []
        key_stats = {"empty_keys": 0, "valid_keys": 0}
        
        for i, doc in enumerate(prepared_docs):
            key = build_ata_upsert_key(doc)
            
            if not key:
                # Fallback: use a timestamp-based unique key for documents without identifiable fields
                fallback_key = {
                    "_insertion_time": datetime.utcnow().isoformat(),
                    "_doc_index": i
                }
                ops.append(UpdateOne(fallback_key, {"$setOnInsert": doc}, upsert=True))
                key_stats["empty_keys"] += 1
            else:
                # Use $set to update existing documents or insert new ones
                ops.append(UpdateOne(key, {"$set": doc}, upsert=True))
                key_stats["valid_keys"] += 1

        if not ops:
            print("No operations generated.")
            return

        print(f"Generated {len(ops)} operations (valid keys: {key_stats['valid_keys']}, fallback keys: {key_stats['empty_keys']})")

        # Execute bulk operations
        print("Executing bulk write...")
        result = collection.bulk_write(ops, ordered=False)
        
        # Get detailed results
        upserted = getattr(result, 'upserted_count', 0)
        modified = result.modified_count
        matched = result.matched_count
        
        # Verify final count
        count_after = collection.count_documents({})
        
        print(f"✓ Bulk upsert complete:")
        print(f"  - Inserted (new): {upserted}")
        print(f"  - Updated (existing): {modified}")  
        print(f"  - Matched (no change): {matched - modified}")
        print(f"  - Collection count: {count_before} → {count_after}")
        
        if upserted == 0 and modified == 0:
            print("⚠️  No documents were inserted or modified. This might indicate:")
            print("     1. All documents already exist with identical content")
            print("     2. Upsert keys are not working as expected")
            print("     3. Document structure issues")
        else:
            print(f"✅ Successfully processed {upserted + modified} documents")
            
        # Show some sample documents from the collection
        if count_after > 0:
            print(f"\nSample documents in collection:")
            for i, doc in enumerate(collection.find().limit(2)):
                doc.pop('_id', None)  # Remove _id for cleaner display
                print(f"  Document {i+1}: {doc.get('feature', 'unknown')} - {doc.get('run_id', 'no run_id')}")

    except FileNotFoundError:
        print(f"✗ Error: JSON file not found at '{JSON_FILE_PATH}'")
        print("  Please verify the file path is correct")
    except json.JSONDecodeError as e:
        print(f"✗ Error: Could not decode JSON from '{JSON_FILE_PATH}': {e}")
        print("  Please verify the JSON file is valid")
    except pymongo.errors.ConnectionFailure as e:
        print(f"✗ Error: Could not connect to MongoDB: {e}")
        print("  Please verify MongoDB is running and connection details are correct")
    except pymongo.errors.BulkWriteError as e:
        print(f"✗ Error during bulk write operation: {e}")
        print("  Some documents may have been processed successfully")
        # Show write errors if any
        if hasattr(e, 'details') and 'writeErrors' in e.details:
            print(f"  Write errors: {len(e.details['writeErrors'])}")
            for error in e.details['writeErrors'][:3]:  # Show first 3 errors
                print(f"    - {error}")
    except Exception as e:
        print(f"✗ An unexpected error occurred: {e}")
        import traceback
        traceback.print_exc()
    finally:
        if client:
            client.close()
            print("MongoDB connection closed")

if __name__ == "__main__":
    main()