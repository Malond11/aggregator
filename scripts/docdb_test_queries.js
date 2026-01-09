// ===========================================
// DocumentDB Performance Test Queries
// Database: release_hound_2_0
// Collection: daily_metrics
// ===========================================

// QUERY 1: Simple fetch test (copy everything between the lines)
// ---------------------------------------------------------------
var testVersion = "SCXI11BEI_6.6p32s3_PROD_sdy";
var testPartner = "comcast";
var testPenetration = "general_population";
var startDate = new Date("2025-12-12");
var endDate = new Date("2025-12-19");

var start = new Date();

var results = db.daily_metrics.find(
  {
    "feature": "crashes",
    "attributes.imageName": testVersion,
    "attributes.partner": testPartner,
    "xconf_group": testPenetration,
    "metrics_date": { $gte: startDate, $lte: endDate }
  },
  {
    "attributes.imageName": 1,
    "attributes.partner": 1,
    "xconf_group": 1,
    "metrics_date": 1,
    "parameters": 1,
    "_id": 0
  }
).toArray();

var elapsed = (new Date() - start) / 1000;

print("Documents returned: " + results.length);
print("Elapsed time: " + elapsed + " seconds");
// ---------------------------------------------------------------


// QUERY 2: Check index usage (copy everything between the lines)
// ---------------------------------------------------------------
db.daily_metrics.find(
  {
    "feature": "crashes",
    "attributes.imageName": "SCXI11BEI_6.6p32s3_PROD_sdy",
    "attributes.partner": "comcast",
    "xconf_group": "general_population",
    "metrics_date": { $gte: new Date("2025-12-12"), $lte: new Date("2025-12-19") }
  }
).explain("executionStats")
// ---------------------------------------------------------------


// QUERY 3: List existing indexes on daily_metrics
// ---------------------------------------------------------------
db.daily_metrics.getIndexes()
// ---------------------------------------------------------------


// QUERY 4: Count documents matching the filter
// ---------------------------------------------------------------
db.daily_metrics.countDocuments({
  "feature": "crashes",
  "attributes.imageName": "SCXI11BEI_6.6p32s3_PROD_sdy",
  "attributes.partner": "comcast",
  "xconf_group": "general_population",
  "metrics_date": { $gte: new Date("2025-12-12"), $lte: new Date("2025-12-19") }
})
// ---------------------------------------------------------------


// QUERY 5: Sample one document to see structure
// ---------------------------------------------------------------
db.daily_metrics.findOne({"feature": "crashes"})
// ---------------------------------------------------------------
