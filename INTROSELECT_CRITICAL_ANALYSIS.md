# Critical Analysis: IntroSelect for PostgreSQL TPC-H

## Executive Summary

**The IntroSelect proposal is theoretically sound but will have minimal practical impact on TPC-H performance.** The fundamental assumption that sorting is a bottleneck in TPC-H queries is incorrect based on actual query execution data.

---

## Empirical Evidence: Where Does Time Actually Go?

### Q3: The "Integer Sort" Query

```
Total Execution Time: 48,378ms

Time Breakdown:
├── Seq Scan on lineitem:           7,281ms  (15.0%)
├── Partial HashAggregate:         17,512ms  (36.2%)
├── Hash Join (lineitem/orders):    6,184ms  (12.8%)
├── Hash Join (customer):           6,371ms  (13.2%)
├── Finalize GroupAggregate:           59ms  (0.1%)
└── Sort (top-N heapsort):            ~14ms  (0.03%) ← TARGET
    └── Input: 113,934 rows → Output: 10 rows
```

**Sort percentage of total: 0.03%**

### Q2: The "Text Sort" Query

```
Total Execution Time: 55,533ms

Time Breakdown:
├── Nested Loop joins:             53,685ms  (96.7%)
├── Hash Join operations:             878ms  (1.6%)
├── SubPlan (runs 12,521 times):      ~500ms (0.9%)
└── Sort (top-N heapsort):             ~2ms  (0.004%) ← TARGET
    └── Input: 4,667 rows → Output: 100 rows
```

**Sort percentage of total: 0.004%**

### Q21: The "Supplier Wait" Query

```
Total Execution Time: 18,132ms

Time Breakdown:
├── Nested Loop Anti Join:         15,133ms  (83.5%)
├── Nested Loop Semi Join:          2,732ms  (15.1%)
├── Hash Join operations:             268ms  (1.5%)
├── GroupAggregate + Sort:              6ms  (0.03%) ← TARGET
    └── Input: 4,009 rows → Output: 100 rows
```

**Sort percentage of total: 0.03%**

---

## Reality vs. Document Claims

| Query | Document Claim | Actual Sort Time | Actual Impact |
|-------|---------------|------------------|---------------|
| Q3 | "Negligible (< 2%)" | 0.03% | ✓ Correct |
| Q18 | "Negligible (< 2%)" | ~0.03% | ✓ Correct |
| Q2 | **"High (15-25%)"** | **0.004%** | ✗ Incorrect |
| Q21 | **"High (15-25%)"** | **0.03%** | ✗ Incorrect |

**The document's claim that Q2/Q21 would see 15-25% improvement is not supported by evidence.**

---

## Why the Document's Analysis Is Flawed

### Flaw 1: Assumed Sort Dominates Text Queries

The document states:
> "Bottleneck: Sorting dominates due to expensive strcoll."

**Reality:** In Q2 and Q21, the sort input is only 4,000-5,000 rows after filtering. Even with expensive text comparisons, sorting 4,667 rows takes ~2ms. The actual bottlenecks are:
- Nested Loop joins (running 12,000+ times)
- Correlated subqueries
- Hash table construction

### Flaw 2: Conflated Comparison Count with Wall-Clock Time

The document focuses on comparison count reduction:
> "IntroSelect: Reduces comparisons by 2.6x"

**Reality:** Even if we reduce comparisons by 10x, we'd save:
- Q2: 2ms × 90% = 1.8ms saved out of 55,533ms total
- Q21: 6ms × 90% = 5.4ms saved out of 18,132ms total

This is **0.003% to 0.03%** improvement, not 15-25%.

### Flaw 3: Ignored TPC-H Query Structure

TPC-H queries are designed to stress:
- Join algorithms (hash, merge, nested loop)
- Aggregation (GROUP BY, SUM, COUNT)
- Subquery execution (EXISTS, IN)

The `ORDER BY ... LIMIT` at the end processes a **small, already-filtered result set**:

| Query | Rows to Sort | vs. Rows Scanned |
|-------|-------------|------------------|
| Q3 | 113,934 | 60M+ |
| Q2 | 4,667 | 2M+ |
| Q21 | 4,009 | 60M+ |

---

## Would IntroSelect Help Any Workload?

### Yes, in specific scenarios:

1. **Simple LIMIT queries on large tables without filtering:**
   ```sql
   SELECT * FROM billion_row_table ORDER BY column LIMIT 100;
   -- Here: N=1B, K=100, sort is the query
   ```

2. **Index-only scans with ORDER BY LIMIT:**
   ```sql
   SELECT id FROM table ORDER BY value LIMIT 1000;
   -- If no index covers the order, full table sort
   ```

3. **Real-time analytics dashboards:**
   ```sql
   SELECT * FROM events WHERE timestamp > now() - interval '1 hour'
   ORDER BY metric DESC LIMIT 10;
   -- If WHERE clause still returns millions of rows
   ```

### No, for TPC-H because:

- Complex joins reduce the dataset before sorting
- Aggregation creates small result sets
- Sort input is typically < 100K rows
- Join/aggregation time dominates (96%+ of query time)

---

## What Would Actually Improve TPC-H Performance?

Based on the execution plans, the real bottlenecks are:

### 1. Join Optimization (60-80% of time)
```
Q21: Nested Loop runs 734,523 times
Q2:  SubPlan runs 12,521 times
```
Optimizing join algorithms or pushing predicates would have 10-100x more impact.

### 2. Aggregation (10-40% of time)
```
Q3: Partial HashAggregate uses 1.3GB disk
```
Better memory management or incremental aggregation.

### 3. Scan Optimization (10-20% of time)
```
Q3: Seq Scan on lineitem reads 60M rows, filters to 32M
```
Better use of indexes or partition pruning.

### 4. Parallelism
Current queries run with `max_parallel_workers_per_gather = 0`. Enabling parallelism would provide much larger gains.

---

## Recommendation

### For TPC-H Benchmark Improvement:
❌ **Do not pursue IntroSelect** — The sort is not a bottleneck in any TPC-H query.

### For General PostgreSQL Improvement:
⚠️ **IntroSelect is valid but niche** — Only helps when:
- Sorting is the primary operation (not TPC-H)
- Input is large (millions of rows)
- LIMIT is moderate (100-10,000)
- No prior filtering/joining reduces the dataset

### Better Optimization Targets:
1. **Parallel query improvements** — Would help all TPC-H queries
2. **Join algorithm selection** — Major impact on Q2, Q21
3. **Aggregation spill handling** — Major impact on Q3, Q18
4. **Subquery optimization** — Major impact on Q2, Q21

---

## Conclusion

The IntroSelect analysis document makes a critical error: **assuming sorting is a bottleneck in TPC-H queries when it actually consumes < 0.1% of query time.**

The algorithmic improvement (O(N log K) → O(N)) is real, but:
- N is small after joins/filtering (thousands, not millions)
- Sort time is already negligible (2-14ms)
- Other operations dominate (joins, aggregations, scans)

**For TPC-H performance gains, focus on join/aggregation optimization, not sorting.**



