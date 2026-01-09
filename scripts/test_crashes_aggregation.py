
import os
import json
from datetime import datetime
from pymongo import MongoClient
import pandas as pd

def test_aggregation():
    # Use URI from .env.local-otel
    mongo_uri = "mongodb://admin:pass@localhost:27017/release_hound_2_0?authSource=admin"
    client = MongoClient(mongo_uri)
    db = client.get_database()
    collection = db.daily_metrics

    # Target parameters
    target_date = datetime(2025, 12, 3)
    feature = "crashes"

    pipeline = [
        # Match feature and date
        { "$match": { "feature": feature, "metrics_date": target_date } },
        
        # Project necessary fields and convert parameters to array
        { "$project": { 
            "version": "$attributes.imageName", 
            "partner": "$attributes.partner",
            "xconf_group": 1,
            "params": { "$objectToArray": "$parameters" } 
        } },
        
        # Unwind processes
        { "$unwind": "$params" },
        
        # Deconstruct hierarchy into a flat list of levels per process
        { "$addFields": {
            "levels": {
                "$concatArrays": [
                    # Level 0 (Process)
                    [{
                        "metric_path": "$params.k",
                        "hierarchy_level": 0,
                        "device_reported": "$params.v.metrics.device_reported",
                        "total_reported": "$params.v.metrics.total_reported",
                        "metrics_average": "$params.v.metrics.metrics_average"
                    }],
                    # Level 1 (Crash IDs)
                    { "$map": {
                        "input": { "$ifNull": ["$params.v.levelone", []] },
                        "as": "l1",
                        "in": {
                            "metric_path": { "$concat": ["$params.k", "/", { "$toString": "$$l1.parameter" }] },
                            "hierarchy_level": 1,
                            "device_reported": "$$l1.metrics.device_reported",
                            "total_reported": "$$l1.metrics.total_reported",
                            "metrics_average": "$$l1.metrics.metrics_average"
                        }
                    } }
                    # Support for deeper levels can be added here
                ]
            }
        } },
        
        # Unwind levels
        { "$unwind": "$levels" },
        
        # Group by version and metric path to aggregate across penetrations
        { "$group": {
            "_id": { 
                "version": "$version", 
                "metric_path": "$levels.metric_path",
                "hierarchy_level": "$levels.hierarchy_level"
            },
            "device_reported": { "$sum": "$levels.device_reported" },
            "total_reported": { "$max": "$levels.total_reported" } 
        } },
        
        # Final projection to match application expectations
        { "$project": {
            "_id": 0,
            "version": "$_id.version",
            "metric_path": "$_id.metric_path",
            "hierarchy_level": "$_id.hierarchy_level",
            "device_reported": 1,
            "total_reported": 1,
            "metrics_percentage": { 
                "$cond": [
                    { "$gt": ["$total_reported", 0] },
                    { "$multiply": [{ "$divide": ["$device_reported", "$total_reported"] }, 100] },
                    0
                ]
            },
            # Extract marker (first part of path)
            "marker": { "$arrayElemAt": [{ "$split": ["$_id.metric_path", "/"] }, 0] },
            # Extract error_code (everything after first slash)
            "error_code": { 
                "$let": {
                    "vars": { "parts": { "$split": ["$_id.metric_path", "/"] } },
                    "in": {
                        "$cond": [
                            { "$gt": [{ "$size": "$$parts" }, 1] },
                            { "$reduce": {
                                "input": { "$slice": ["$$parts", 1, { "$size": "$$parts" }] },
                                "initialValue": "",
                                "in": { "$cond": [{ "$eq": ["$$value", ""] }, "$$this", { "$concat": ["$$value", "/", "$$this"] }] }
                            } },
                            ""
                        ]
                    }
                }
            }
        } },

        
        # Sort for readability
        { "$sort": { "version": 1, "metric_path": 1 } }
    ]

    print(f"Executing aggregation for feature='{feature}' on date='{target_date}'...")
    cursor = collection.aggregate(pipeline)
    
    results = list(cursor)
    print(f"Retrieved {len(results)} aggregated records.")
    
    if results:
        df = pd.DataFrame(results)
        print("\nSample Results (First 10):")
        print(df.head(10).to_string())
        
        # Verify specific structure
        sample = results[0]
        required_fields = ['metric_path', 'hierarchy_level', 'device_reported', 'total_reported', 'metrics_percentage']
        missing = [f for f in required_fields if f not in sample]
        if not missing:
            print("\n✓ ALL REQUIRED FIELDS PRESENT")
        else:
            print(f"\n✗ MISSING FIELDS: {missing}")
    else:
        print("\n✗ NO RESULTS RETURNED")

    client.close()

if __name__ == "__main__":
    test_aggregation()
