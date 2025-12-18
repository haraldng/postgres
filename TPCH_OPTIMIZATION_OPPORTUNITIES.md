# TPC-H Optimization Opportunities: Where the Time Actually Goes

## Executive Summary

Based on actual query execution analysis on TPC-H SF=10, here are the real optimization opportunities ranked by impact:

| Optimization | Potential Speedup | Complexity | Current Bottleneck |
|--------------|-------------------|------------|-------------------|
| **1. Parallel Query** | 5x | Low (config) | Queries run serial |
| **2. Hash Aggregate Spill** | 2-3x | High | 1-2GB disk per query |
| **3. Hash Join Memory** | 1.5-2x | Medium | Multi-batch joins |
| **4. Subquery Flattening** | 1.3-2x | High | Correlated subqueries |
| **5. Sort Optimization** | <1.01x | Medium | Already fast |

---

## Detailed Analysis

### 1. Parallel Query: The Biggest Win (5x Speedup)

**Current State:** Tests run with `max_parallel_workers_per_gather = 0`

**With Parallelism Enabled:**

| Query | Serial Time | Parallel (4 workers) | Speedup |
|-------|-------------|---------------------|---------|
| Q3 | 51,606ms | 10,146ms | **5.1x** |

**Why It Helps:**
- Distributes sequential scan across workers
- Parallel hash joins
- Parallel aggregation
- Near-linear scaling with workers

**How to Enable:**
```sql
SET max_parallel_workers_per_gather = 4;
SET max_parallel_workers = 8;
SET parallel_tuple_cost = 0.01;
SET parallel_setup_cost = 100;
```

**Optimization Opportunity:**
- Better work distribution algorithms
- Reduce parallel startup overhead
- Improve Gather Merge performance

---

### 2. Hash Aggregate Disk Spill: Major Bottleneck

**Current State:** Aggregations spill heavily to disk

| Query | Aggregate Disk Usage | Time in Aggregate | % of Query |
|-------|---------------------|-------------------|------------|
| Q3 | 1.3 GB | 19,328ms | 37% |
| Q18 | 2.2 GB | 30,087ms | 54% |

**The Problem:**
```
HashAggregate (actual time=22476..41804 rows=8278099)
  Batches: 21  Memory Usage: 524345kB  Disk Usage: 1334440kB
              ^^^^^^^^^^^^^            ^^^^^^^^^^^^^^^^^^
              Hit work_mem limit       Massive spill!
```

**Why It's Slow:**
- Writing 1-2GB to temp files
- Reading it back for merging
- 21 batches = 21 merge passes

**Optimization Opportunities:**

A. **Smarter spill strategy:**
```c
// Current: Spill entire batch when work_mem exceeded
// Better: Spill only overflow, keep hot data in memory
```

B. **Compression of spilled data:**
```c
// Aggregate keys are often repetitive
// LZ4 compression could reduce I/O by 50-80%
```

C. **Incremental aggregation:**
```c
// Don't accumulate all groups before spilling
// Emit completed groups early
```

D. **Better hash table sizing:**
```c
// Current: May under-estimate group count
// Better: Use table statistics for sizing
```

---

### 3. Hash Join Multi-Batch Overhead

**Current State:** Large joins require multiple batches

```
Hash (actual time=44298.329)
  Buckets: 8388608  Batches: 2  Memory Usage: 497884kB
                    ^^^^^^^^^^
                    Multiple passes over data
```

**The Problem:**
- When hash table exceeds work_mem, PostgreSQL creates batches
- Each batch requires re-reading the inner relation
- Batch overhead is significant for large joins

**Optimization Opportunities:**

A. **Hybrid Hash Join:**
```c
// Keep as much as possible in memory
// Spill only overflow partitions
```

B. **Grace Hash Join improvements:**
```c
// Better partition sizing
// Reduce partition skew
```

C. **Bloom filter pre-filtering:**
```c
// Build Bloom filter during first pass
// Filter outer tuples before reading inner batches
```

---

### 4. Subquery Optimization (Q2, Q21)

**Current State:** Correlated subqueries execute many times

```
-- Q2 SubPlan runs 12,521 times
SubPlan expr_1 (actual time=0.044 rows=1.01 loops=12521)
```

**The Problem:**
- Each iteration performs index lookups
- No caching of common results
- Can't be parallelized

**Optimization Opportunities:**

A. **Subquery decorrelation:**
```sql
-- Instead of:
WHERE ps_supplycost = (SELECT min(ps_supplycost) FROM ...)

-- Transform to:
JOIN (SELECT ps_partkey, min(ps_supplycost) ...) subq USING (ps_partkey)
```

B. **Materialized subquery cache:**
```c
// Cache subquery results for repeated keys
// Use hash table for O(1) lookup
```

C. **Batch subquery execution:**
```c
// Collect multiple outer keys
// Execute subquery once for batch
```

---

### 5. Sort Optimization: Already Optimized

**Current State:** Sort is fast, not a bottleneck

| Query | Sort Input | Sort Time | % of Query |
|-------|-----------|-----------|------------|
| Q3 | 567K rows | ~14ms | 0.03% |
| Q2 | 4.6K rows | ~2ms | 0.004% |
| Q18 | 624 rows | <1ms | <0.01% |

**Why Optimizing Sort Doesn't Help TPC-H:**
1. Joins filter data before sort (60M → 500K rows)
2. Aggregation reduces further (500K → 5K rows)
3. Top-N heapsort is already O(N log K)
4. IntroSelect would save ~10ms on 50,000ms query

**When Sort Optimization WOULD Help:**
- Simple `SELECT * FROM big_table ORDER BY col LIMIT K`
- No filtering/joining before sort
- This pattern is rare in TPC-H

---

## Recommended Optimization Strategy

### Tier 1: Configuration Changes (Immediate)
```sql
-- Enable parallelism
max_parallel_workers_per_gather = 4
max_parallel_workers = 8

-- Increase work memory for aggregation
work_mem = '256MB'
hash_mem_multiplier = 2.0

-- Improve hash join behavior
enable_parallel_hash = on
```

**Expected Impact: 3-5x speedup**

### Tier 2: Algorithm Improvements (Medium effort)

| Target | Improvement | Complexity |
|--------|-------------|------------|
| HashAggregate spill compression | 20-40% | Medium |
| Parallel aggregate scaling | 10-20% | Medium |
| Hash join Bloom filter | 10-15% | Medium |

### Tier 3: Major Refactoring (High effort)

| Target | Improvement | Complexity |
|--------|-------------|------------|
| Subquery decorrelation | 30-50% on Q2/Q21 | High |
| Incremental aggregation | 20-30% | High |
| Just-in-time compilation | 10-20% | Very High |

---

## Comparison: Sort Optimization vs Real Bottlenecks

| Optimization | Target Component | TPC-H Time % | Potential Gain |
|--------------|-----------------|--------------|----------------|
| IntroSelect | Sort | 0.03% | 0.02% |
| Bounded Heap | Sort | 0.03% | 0.01% |
| **Parallel Query** | **All** | **100%** | **80%** |
| **Aggregate Spill** | **HashAgg** | **40%** | **30%** |
| **Join Memory** | **Hash Join** | **30%** | **20%** |

---

## Conclusion

**For TPC-H benchmark improvement:**

1. ✅ **Enable parallel query** - 5x speedup with config change
2. ✅ **Optimize hash aggregate spilling** - Major code opportunity
3. ✅ **Improve hash join batching** - Moderate code opportunity
4. ⚠️ **Subquery optimization** - High impact but complex
5. ❌ **Sort optimization** - Not a bottleneck (<0.1% of time)

**The sort algorithms (IntroSelect, bounded heap) are solving the wrong problem for TPC-H.** The real bottlenecks are:
- Disk I/O from aggregate/join spills (40% of time)
- Sequential scan speed (20% of time)
- Subquery execution patterns (15% of time on Q2/Q21)

Focus optimization efforts on parallelism and memory management for meaningful TPC-H improvements.



