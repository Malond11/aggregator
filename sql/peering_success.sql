/*
DECISION LOGIC EXPLANATION (3-Sigma Statistical Analysis):

This decision engine implements a multi-layered statistical approach for error rate analysis:

1. BASE ZERO RULE (Line 18):
   - IF base_affected_count = 0 → 'No Go'
   - Rationale: No baseline data means we cannot make reliable comparisons

2. DATE WISE COMPARISON MODE - POST (Lines 19-34):
   - Condition: avg_data.comparison_type = 'Date Wise Comparison'
   - All three sub-conditions must be TRUE for 'No Go':
     a) 3-Sigma Threshold: (3 × std_dev) + moving_average < compare_metrics
     b) Percentage Increase: ((compare_metrics - base_metrics) / base_metrics) × 100 > 100%
        (i.e., compare_metrics doubled from base_metrics)
     c) Significance Filter: compare_metrics > 0.05 (5% minimum threshold)

3. ULTRA-LOW THRESHOLD RULE (Line 35):
   - IF compare_metrics < 0.00021 → 'Go'
   - Rationale: Negligible impact filter - values this low are considered noise

4. NON-DATE-WISE COMPARISON MODE - PRE (Lines 36-52):
   - Condition: avg_data.comparison_type != 'Date Wise Comparison'
   - Both sub-conditions must be TRUE for 'No Go':
     a) Absolute Difference: (compare_metrics - moving_average) > 2
     b) 3-Sigma Threshold: (3 × std_dev) + moving_average < compare_metrics
5. DEFAULT FALLBACK (Line 53):  
   - ELSE → 'Go'
   - Applied when none of the above conditions trigger a 'No Go'