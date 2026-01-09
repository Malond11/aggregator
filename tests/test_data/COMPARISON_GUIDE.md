# Test Data Strategy: Production Dump vs Curated Scenarios

## Your Current Approach (Production Dump)

### What You Have:
- **VTC File:** `common/vtc_2025-10-23_a5c32794.json` (7,137 lines)
- **Content:** All 297 VTC entries from production on 2025-10-23
- **Daily Metrics:** Complete production data for entire day

### File Structure:
```
tests/test_data/
└── common/
    └── vtc_2025-10-23_a5c32794.json  # 297 VTC entries, 7000+ lines
```

### Example Entry:
```json
{
  "_id": "68faf35efc11f3388f0f360a",
  "run_id": "rdkb2025-10-23CGM4331COMComcast8.3s98.2p2s2PI30PI30",
  "base_penetration": "PI30",
  "base_total_device_count": 15,
  "base_version": "CGM4331COM_8.3s9_PROD_sey",
  "compare_version": "CGM4331COM_8.2p2s2_PROD_sey",
  "compare_date": "2025-10-23",
  "partner": "Comcast",
  "platform": "rdkb",
  // ... plus 296 more entries
}
```

### Problems:
1. ❌ **Unclear Test Intent:** Which of the 297 entries is testing what?
2. ❌ **Slow:** 7000+ lines to parse every test run
3. ❌ **Unmaintainable:** Can't easily modify data to test specific scenarios
4. ❌ **No Edge Cases:** Only has "whatever production had that day"
5. ❌ **Version Control Noise:** Large files create big diffs
6. ❌ **Can't Create Specific Tests:** Want to test "No Go" decision? Can't engineer that
7. ❌ **Coupling to Production:** If production changes, tests break

---

## Recommended Approach (Curated Scenarios)

### What You Should Have:
- **Multiple Small Files:** One per test scenario
- **Focused Data:** Only what's needed for each specific test
- **Clear Intent:** Each file name describes what it tests

### File Structure:
```
tests/test_data/unscheduled_reboots/
├── README.md                              # Documents all scenarios
├── vtc/
│   ├── scenario_go_decision.json          # 25 lines - 1 VTC
│   ├── scenario_no_go_decision.json       # 25 lines - 1 VTC
│   ├── scenario_edge_case_no_data.json    # 25 lines - 1 VTC
│   └── scenario_multi_penetration.json    # 75 lines - 3 VTCs
│
└── daily_metrics/
    ├── scenario_go_decision.json          # 212 lines - 7 days × 2 versions
    ├── scenario_no_go_decision.json       # 212 lines
    ├── scenario_edge_case_no_data.json    # 20 lines - sparse data
    └── scenario_multi_penetration.json    # 420 lines - 7 days × 3 pens × 2 ver
```

### Example Entry (Curated):
```json
// vtc/scenario_go_decision.json
{
  "_id": "test_unscheduled_reboots_go_001",
  "base_penetration": "general_population",
  "base_total_device_count": 10000,
  "base_version": "CGM4331COM_8.3s9_PROD_sey",
  "compare_version": "CGM4331COM_8.2p2s2_PROD_sey",
  "compare_date": "2025-10-23",
  "partner": "Comcast",
  "platform": "rdkb",
  "info_text": "Test: Base has higher reboot rate → should return Go",
  "feature": "unscheduled_reboots"
}
```

### Benefits:
1. ✅ **Clear Test Intent:** File name tells you what's being tested
2. ✅ **Fast:** Each file is 25-400 lines instead of 7000+
3. ✅ **Maintainable:** Easy to modify data for specific test cases
4. ✅ **Tests Edge Cases:** Create scenarios that don't exist in production
5. ✅ **Clean Git Diffs:** Small files = readable changes
6. ✅ **Engineered Tests:** Can create exact scenarios (Go/No Go/Edge cases)
7. ✅ **Independent:** Tests don't depend on production data state

---

## Side-by-Side Comparison

| Aspect | Production Dump | Curated Scenarios |
|--------|----------------|-------------------|
| **File Count** | 1 massive file | 8-10 focused files |
| **Total Lines** | 7,137 | ~1,200 (total across all files) |
| **VTC Entries** | 297 | 5-10 (1-3 per scenario) |
| **Load Time** | Slow (parse 7K lines) | Fast (parse ~200 lines) |
| **Test Clarity** | ❌ Unknown | ✅ Crystal clear |
| **Maintainability** | ❌ Hard to edit | ✅ Easy to edit |
| **Version Control** | ❌ Large diffs | ✅ Small diffs |
| **Edge Cases** | ❌ Only what production had | ✅ Designed edge cases |
| **Test Isolation** | ❌ All scenarios mixed | ✅ Each file = 1 test |
| **Documentation** | ❌ None | ✅ README + comments |

---

## Migration Path

### Step 1: Keep Current Dump for Reference
```bash
# Move production dump to archive
mv tests/test_data/common/vtc_2025-10-23_a5c32794.json \
   tests/test_data/common/archive/production_dump_2025-10-23.json
```

### Step 2: Extract Representative Scenarios

#### From your 297 VTC entries, pick:
1. **One "Go" decision case** (compare is better)
2. **One "No Go" decision case** (compare is worse)
3. **One edge case** (unusual data pattern)

#### Extract Tool (create this):
```bash
# Extract VTC #5 and its metrics
python tests/test_data/scripts/extract_vtc.py \
  --from tests/test_data/common/archive/production_dump_2025-10-23.json \
  --vtc-index 5 \
  --output tests/test_data/unscheduled_reboots/vtc/from_production_example.json
```

### Step 3: Create Engineered Scenarios

Instead of using production data as-is, **modify it** to create specific test cases:

```python
# Example: Create "No Go" scenario from production data
# Take production VTC, but REVERSE the reboot rates in daily_metrics

# Original production: base=0.5%, compare=0.3% (would be Go)
# Modified for test:   base=0.3%, compare=0.8% (should be No Go)
```

### Step 4: Document Everything

Create `README.md` for each feature explaining:
- What each scenario tests
- Expected outcome
- Why the data is shaped that way

---

## Practical Example: Your Unscheduled Reboots Data

### What You Currently Have:
```
common/vtc_2025-10-23_a5c32794.json:
  - 297 VTC entries
  - Partners: Comcast, Charter, Cox, Rogers, Shaw, Videotron
  - Platforms: rdkb, scxi11bei, xg1v4, xg2v2, etc.
  - Penetrations: PI30, general_population, I1, I2, PP1, etc.
  - All from one specific day (2025-10-23)
```

### What You Should Create:

#### Scenario 1: Basic "Go" Decision
**File:** `vtc/scenario_go_decision.json`
- 1 VTC: Comcast, rdkb, general_population
- Base version has 1.4% reboot rate
- Compare version has 0.47% reboot rate
- Result: Should return "Go"

#### Scenario 2: Basic "No Go" Decision
**File:** `vtc/scenario_no_go_decision.json`
- 1 VTC: Comcast, rdkb, general_population
- Base version has 0.5% reboot rate
- Compare version has 2.3% reboot rate (exceeds threshold)
- Result: Should return "No Go"

#### Scenario 3: Multi-Penetration
**File:** `vtc/scenario_multi_penetration.json`
- 3 VTCs: Same platform/partner, different penetrations (general_population, I1, PP1)
- Tests penetration aggregation logic
- Each penetration has different device counts and rates
- Result: Should correctly aggregate across penetrations

#### Scenario 4: Edge Case - Insufficient Data
**File:** `vtc/scenario_insufficient_data.json`
- 1 VTC with only 1-2 days of metrics instead of 7+
- Tests handling of sparse data
- Result: Should handle gracefully (error or skip)

#### Scenario 5: Sub-Type Testing (if applicable)
**File:** `vtc/scenario_subtype_ewan.json`
- 1 VTC: general_population_ewan
- Tests penetration suffix handling
- Result: Should process sub-type correctly

---

## Code Changes Needed

### Update Test Data Loader

Currently (probably loads single file):
```python
# tests/test_data/loader.py
def load_test_data(feature):
    # Loads huge production dump
    with open(f"common/vtc_2025-10-23.json") as f:
        all_vtcs = json.load(f)
    # Returns ALL 297 entries
    return all_vtcs
```

Should be (loads specific scenario):
```python
# tests/test_data/loader.py
def load_test_data(feature, scenario="scenario_go_decision"):
    """Load VTC and daily_metrics for specific test scenario"""
    
    # Load VTC
    vtc_path = f"test_data/{feature}/vtc/{scenario}.json"
    with open(vtc_path) as f:
        vtc = json.load(f)
    
    # Load matching daily_metrics
    metrics_path = f"test_data/{feature}/daily_metrics/{scenario}.json"
    with open(metrics_path) as f:
        metrics = json.load(f)
    
    return vtc, pd.DataFrame(metrics)
```

---

## Common Questions

### Q: Should I delete the production dump?
**A:** No! Keep it as a reference in `archive/` folder. It's useful for:
- Extracting real examples when needed
- Validating that curated data is realistic
- Debugging production issues

### Q: How many scenarios do I need?
**A:** Start with 3-5:
1. Happy path "Go" decision
2. Happy path "No Go" decision  
3. Edge case (no data / sparse data)
4. Multi-penetration (if applicable)
5. Sub-type testing (if applicable)

### Q: Can I use real production data?
**A:** Yes, but **curate** it:
1. Extract one representative VTC from production
2. Keep only the daily_metrics for that VTC's versions
3. Optionally modify to ensure specific outcome
4. Document why you chose this example

### Q: What if I need all 297 VTC entries for a test?
**A:** You probably don't! Ask yourself:
- What am I actually testing?
- Can I test it with 1-3 VTCs instead?
- If you truly need bulk testing, that's a different type of test (performance/load testing)

### Q: How do I know my curated data is realistic?
**A:** Cross-reference with production dump:
- Check that field names match
- Verify data types are correct
- Ensure value ranges are realistic
- Run a quick validation script

---

## Recommendation for Your Situation

Based on your `unscheduled_reboots` test data:

### Short Term (This Week):
1. ✅ **Keep** your production dump in `archive/`
2. ✅ **Create** 3 curated scenarios:
   - `scenario_go_decision.json` (already created ✓)
   - `scenario_no_go_decision.json` (reverse the rates)
   - `scenario_multi_penetration.json` (pick 2-3 different penetrations)
3. ✅ **Update** test runner to use curated files
4. ✅ **Document** in README what each tests

### Medium Term (Next Sprint):
1. Create scenarios for other features (crashes, speed_test, etc.)
2. Build test data generation scripts
3. Add validation scripts to ensure data quality
4. Update CI/CD to run scenario-based tests

### Long Term:
1. Build library of reusable test scenarios
2. Share test data patterns across team
3. Auto-generate test data from templates
4. Version test data alongside code

---

## Final Answer: Your Specific Question

> Should I keep as is or should instead I have only one vtc document, and in daily metrics I should have matching penetrations base and compare versions instead of all the documents that exists?

**Answer:** **Definitely use the curated approach!**

### Do NOT:
- ❌ Keep all 297 VTC entries in test data
- ❌ Include all daily_metrics documents from entire day
- ❌ Use production dumps directly as test fixtures

### DO:
- ✅ Create separate test scenarios (3-10 files)
- ✅ Each scenario has 1-3 VTC entries max
- ✅ Daily_metrics contains ONLY data for those VTC versions
- ✅ Match penetrations between VTC and daily_metrics
- ✅ Focus on **test intent** not **data completeness**

### Your Specific Case:
```
Instead of:
  common/vtc_2025-10-23_a5c32794.json  (297 VTCs, 7000 lines)

Create:
  unscheduled_reboots/
    vtc/
      scenario_go_decision.json         (1 VTC, 25 lines)
      scenario_no_go_decision.json      (1 VTC, 25 lines)
      scenario_multi_penetration.json   (3 VTCs, 75 lines)
    daily_metrics/
      scenario_go_decision.json         (14 records = 7 days × 2 versions)
      scenario_no_go_decision.json      (14 records = 7 days × 2 versions)
      scenario_multi_penetration.json   (42 records = 7 days × 3 pens × 2 ver)
```

This approach is:
- **Faster** to load and execute
- **Clearer** what's being tested
- **Easier** to maintain
- **Better** for version control
- **More powerful** for testing edge cases

**Start with the curated approach from day one!** 🎯