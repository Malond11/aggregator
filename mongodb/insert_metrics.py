import json
import pymongo
from datetime import datetime

# --- Configuration ---
MONGO_URI = "mongodb://admin:pass@localhost:27017/"
DB_NAME = "release_hound_2_0"
COLLECTION_NAME = "daily_metrics"
JSON_FILE_PATH = "/Users/malond871@cable.comcast.com/Downloads/daily_metrics_crashes_b822fa86.json"

def convert_to_bson_dates(doc):
    """Recursively convert date strings to datetime objects."""
    if isinstance(doc, dict):
        for key, value in doc.items():
            if key in ["metrics_date", "created_date"]:
                if isinstance(value, str):
                    try:
                        # Handle ISO format with 'Z'
                        if value.endswith('Z'):
                            doc[key] = datetime.fromisoformat(value.replace('Z', '+00:00'))
                        else:
                            doc[key] = datetime.fromisoformat(value)
                    except ValueError as e:
                        print(f"Warning: Could not parse date '{value}'. Error: {e}")
                # Handle cases where the date might already be in a BSON-like format
                elif isinstance(value, dict) and "$date" in value:
                    try:
                        # The value is already in a format that pymongo might understand,
                        # but it's safer to parse it to a datetime object.
                        date_str = value["$date"]
                        if date_str.endswith('Z'):
                           doc[key] = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
                        else:
                           doc[key] = datetime.fromisoformat(date_str)
                    except (ValueError, TypeError) as e:
                        print(f"Warning: Could not parse BSON-like date '{value}'. Error: {e}")

            elif isinstance(value, (dict, list)):
                doc[key] = convert_to_bson_dates(value)  # assign back the processed value
        return doc
    elif isinstance(doc, list):
        return [convert_to_bson_dates(item) for item in doc]  # return processed list
    return doc

def main():
    """Connects to MongoDB, reads data, and inserts it into the collection."""
    try:
        # Connect to MongoDB
        client = pymongo.MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        db = client[DB_NAME]
        collection = db[COLLECTION_NAME]

        # Read and parse the JSON file
        with open(JSON_FILE_PATH, 'r') as f:
            data = json.load(f)

        # Determine the list of documents to insert
        if isinstance(data, dict):
            # Try to extract documents from a key like 'documents'
            if "documents" in data and isinstance(data["documents"], list):
                data = data["documents"]
            else:
                print("Error: JSON root is a dict and does not contain a 'documents' list.")
                data = []

        # Process and insert each document
        documents_to_insert = []
        for doc in data:
            # The _id from the file might cause conflicts if it's just a string.
            # MongoDB will generate a unique ObjectId if _id is not present.
            if isinstance(doc, dict):
                if '_id' in doc:
                    del doc['_id']
                processed_doc = convert_to_bson_dates(doc)
                if isinstance(processed_doc, dict):
                    documents_to_insert.append(processed_doc)
                else:
                    print(f"Warning: Skipping non-dict document after processing: {processed_doc}")
            else:
                print(f"Warning: Skipping non-dict document: {doc}")

        if documents_to_insert:
            collection.insert_many(documents_to_insert)
            print(f"Successfully inserted {len(documents_to_insert)} documents into '{COLLECTION_NAME}'.")
        else:
            print("No documents to insert.")

    except FileNotFoundError:
        print(f"Error: JSON file not found at '{JSON_FILE_PATH}'")
    except json.JSONDecodeError:
        print(f"Error: Could not decode JSON from '{JSON_FILE_PATH}'")
    except pymongo.errors.ConnectionFailure as e:
        print(f"Error: Could not connect to MongoDB: {e}")
    except Exception as e:
        print(f"An unexpected error occurred: {e}")
    finally:
        if 'client' in locals() and client:
            client.close()

if __name__ == "__main__":
    main()
