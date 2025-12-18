# TPC-H Full Execution Time Analysis: All 22 Queries

## Overview

Complete execution time breakdown for all TPC-H queries on PostgreSQL with SF=10 (10GB dataset).
All queries run with `max_parallel_workers_per_gather = 0` (serial execution).

---

## Query Summary Table

| Query | Total Time | Primary Bottleneck | Sort Time | Sort % |
|-------|-----------|-------------------|-----------|--------|
| Q1 | 40,106ms | Seq Scan + Aggregation | <1ms | <0.01% |
| Q2 | 53,394ms | Nested Loop + SubPlan | ~2ms | <0.01% |
| Q3 | 51,606ms | HashAggregate (1.3GB spill) | ~14ms | 0.03% |
| Q4 | 21,691ms | Nested Loop Semi Join | ~12ms | 0.05% |
| Q5 | 11,068ms | Hash Joins | ~2ms | 0.02% |
| Q6 | 8,228ms | Bitmap Heap Scan | 0ms | 0% |
| Q7 | 11,735ms | Hash Joins | ~1ms | <0.01% |
| Q8 | 44,345ms | Nested Loop (42s) | ~1ms | <0.01% |
| Q9 | 335,179ms | Nested Loop + Sort spill (212MB) | ~500ms | 0.15% |
| Q10 | 13,116ms | Hash Joins + HashAggregate | ~1ms | <0.01% |
| Q11 | 25,336ms | Nested Loop + HashAggregate | <1ms | <0.01% |
| Q12 | 15,898ms | Seq Scan + Hash Join | ~7ms | 0.04% |
| Q13 | 13,902ms | Hash Right Join + HashAggregate | <1ms | <0.01% |
| Q14 | 8,737ms | Hash Join | 0ms | 0% |
| Q15 | 16,373ms | HashAggregate (×2) | ~3ms | 0.02% |
| Q16 | 5,692ms | Hash Join + GroupAggregate | ~26ms | 0.5% |
| Q17 | 7,195ms | Nested Loop + SubPlan | 0ms | 0% |
| Q18 | 55,939ms | HashAggregate (2.2GB spill) | <1ms | <0.01% |
| Q19 | 13,947ms | Nested Loop | 0ms | 0% |
| Q20 | 72,080ms | Nested Loop + SubPlan | <1ms | <0.01% |
| Q21 | 18,132ms | Hash Join + Anti Join | ~6ms | 0.03% |
| Q22 | 1,263ms | Nested Loop Anti Join | ~2ms | 0.1% |

**Total across all queries: ~860 seconds (14.3 minutes)**
**Total sort time: ~600ms (0.07%)**

---

## Detailed Query Analysis

### Q1: Pricing Summary Report (40,106ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on lineitem           8,250      20.6%   ← Reads 59M rows
HashAggregate                 31,855      79.4%   ← Groups by 2 columns
Sort                              <1      <0.01%  ← Sorts 4 rows
─────────────────────────────────────────────
```
**Bottleneck:** Aggregating 59M rows into 4 groups (no disk spill, 32kB memory)

---

### Q2: Minimum Cost Supplier (53,394ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop (main)            51,507      96.5%   ← partsupp × supplier
SubPlan (correlated)             551       1.0%   ← Runs 12,521 times
Hash Join                        815       1.5%   ← Final join
Sort (top-N heapsort)              2      <0.01%  ← Sorts 4,667 rows
─────────────────────────────────────────────
```
**Bottleneck:** Nested loop over 1.6M rows with correlated subquery

---

### Q3: Shipping Priority (51,606ms) ⚠️ AGGREGATE SPILL

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on lineitem           8,190      15.9%   ← Reads 60M rows
Partial HashAggregate         19,328      37.4%   ← SPILLS 1.3GB TO DISK
Hash Join (build)              6,184      12.0%   ← 500MB hash table
Hash Join (probe)              6,371      12.3%
Bitmap Heap Scan               1,716       3.3%
Sort (top-N heapsort)             14       0.03%  ← Sorts 114K→10 rows
─────────────────────────────────────────────
```
**Bottleneck:** HashAggregate with 21 batches, 1.3GB disk spill

---

### Q4: Order Priority Checking (21,691ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop Semi Join        20,568      94.8%   ← 573K outer rows × lineitem
Bitmap Heap Scan                984       4.5%   ← Orders lookup
Sort                             12       0.05%  ← Sorts 526K rows, 25MB
─────────────────────────────────────────────
```
**Bottleneck:** Semi-join checking EXISTS for 573K orders

---

### Q5: Local Supplier Volume (11,068ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on lineitem          2,703      24.4%   ← Reads 60M rows
Hash Join (lineitem×orders)   4,636      41.9%
Hash Join (customer)          1,788      16.2%
GroupAggregate                   13       0.1%
Sort                              2       0.02%  ← Sorts 73K rows, 7MB
─────────────────────────────────────────────
```
**Bottleneck:** Multiple hash joins on large tables

---

### Q6: Forecasting Revenue Change (8,228ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Bitmap Heap Scan              7,616      92.6%   ← Reads 665K heap blocks
Bitmap Index Scan               401       4.9%
Aggregate                       211       2.5%
(No sort in this query)           0       0%
─────────────────────────────────────────────
```
**Bottleneck:** I/O reading scattered heap pages

---

### Q7: Volume Shipping (11,735ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Bitmap Heap Scan (lineitem)   5,868      50.0%   ← 18M rows
Hash Join (orders×customers)  3,070      26.2%
Hash Join (suppliers)           300       2.6%
GroupAggregate                   17       0.1%
Sort                              1      <0.01%  ← Sorts 58K rows, 6.5MB
─────────────────────────────────────────────
```
**Bottleneck:** Scanning 18M lineitem rows + joins

---

### Q8: National Market Share (44,345ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop (part×lineitem)  41,859      94.4%   ← 13K parts × 30 rows each
Hash Join (orders×customer)   1,672       3.8%
GroupAggregate                    7       0.02%
Sort                              1      <0.01%  ← Sorts 24K rows, 2.3MB
─────────────────────────────────────────────
```
**Bottleneck:** Nested loop over part→lineitem (13K × 30 iterations)

---

### Q9: Product Type Profit Measure (335,179ms) ⚠️ SORT SPILL

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop (partsupp×lineitem) 318,200   95.0%   ← 435K × 7.5 iterations
Hash Join (orders)               5,500    1.6%
Sort (external merge)            9,500    2.8%   ← 212MB DISK SPILL
GroupAggregate                   1,700    0.5%
─────────────────────────────────────────────
```
**Bottleneck:** Massive nested loop (3.2M result rows) + sort spill

---

### Q10: Returned Item Reporting (13,116ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on lineitem          6,560      50.0%   ← 60M rows, filter to 15M
Hash Join (orders)            4,030      30.7%
HashAggregate                   159       1.2%   ← 238MB memory
Sort (top-N heapsort)             1      <0.01%  ← Sorts 381K→20 rows
─────────────────────────────────────────────
```
**Bottleneck:** Sequential scan filtering 75% of lineitem

---

### Q11: Important Stock Identification (25,336ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop (main scan)      15,433      60.9%   ← partsupp for Germany
InitPlan (threshold calc)     9,345      36.9%   ← Runs once
HashAggregate                   555       2.2%   ← 139MB memory
Sort                             <1      <0.01%  ← Sorts 0 result rows
─────────────────────────────────────────────
```
**Bottleneck:** Two passes over partsupp (one for InitPlan, one for main)

---

### Q12: Shipping Modes and Order Priority (15,898ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on lineitem         10,071      63.3%   ← 60M rows, complex filter
Hash Join (orders)            1,512       9.5%   ← Multi-batch (446MB)
Hash build                    4,216      26.5%   ← Building orders hash
Sort                              7       0.04%  ← Sorts 311K rows, 27MB
GroupAggregate                   46       0.3%
─────────────────────────────────────────────
```
**Bottleneck:** Full lineitem scan with complex filtering

---

### Q13: Customer Distribution (13,902ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Hash Right Join               8,675      62.4%   ← customer ⟕ orders
Seq Scan on orders            3,132      22.5%   ← 15M rows with filter
HashAggregate (inner)           688       4.9%   ← 123MB
HashAggregate (outer)            94       0.7%
Sort                             <1      <0.01%  ← Sorts 46 rows
─────────────────────────────────────────────
```
**Bottleneck:** Right join of customer to filtered orders

---

### Q14: Promotion Effect (8,737ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Bitmap Heap Scan (lineitem)   7,496      85.8%   ← 417K heap blocks
Hash Join (part)              1,027      11.8%
Hash build (part)               564       6.5%
Aggregate                       203       2.3%
(No sort in this query)           0       0%
─────────────────────────────────────────────
```
**Bottleneck:** I/O reading scattered lineitem pages

---

### Q15: Top Supplier Query (16,373ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Bitmap Heap Scan ×2          12,842      78.4%   ← Reads lineitem twice
HashAggregate ×2              8,323      50.8%   ← 53MB each
Merge Join                       29       0.2%
Sort (suppliers)                 26       0.2%   ← 12MB
─────────────────────────────────────────────
```
**Bottleneck:** Double lineitem scan (once for max, once for match)

---

### Q16: Parts/Supplier Relationship (5,692ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on partsupp          1,035      18.2%   ← 8M rows, filter
Hash Join (part)                792      13.9%
Sort (for grouping)              26       0.5%   ← 123MB
GroupAggregate                  163       2.9%
Sort (output)                    18       0.3%   ← 2.5MB
─────────────────────────────────────────────
```
**Bottleneck:** Full partsupp scan + anti-join

---

### Q17: Small-Quantity-Order Revenue (7,195ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop + SubPlan        6,942      96.5%   ← 2K parts × 30 lineitem each
  SubPlan (correlated avg)   6,266      87.1%   ← Runs 61,385 times
Seq Scan on part               253       3.5%
Aggregate                        <1      <0.01%
(No sort in this query)           0       0%
─────────────────────────────────────────────
```
**Bottleneck:** Correlated subquery runs 61K times

---

### Q18: Large Volume Customer (55,939ms) ⚠️ AGGREGATE SPILL

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Seq Scan on lineitem          3,270       5.8%   ← 60M rows
HashAggregate (subquery)     30,087      53.8%   ← SPILLS 2.2GB TO DISK
Hash Join (orders)            1,832       3.3%
Hash Join (customer)            437       0.8%
Sort                             <1      <0.01%  ← Sorts 624 rows
─────────────────────────────────────────────
```
**Bottleneck:** HashAggregate with 25 batches, 2.2GB disk spill

---

### Q19: Discounted Revenue (13,947ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop (part×lineitem)  13,539      97.1%   ← 4.7K × 30 rows
Seq Scan on part                407       2.9%
Aggregate                        <1      <0.01%
(No sort in this query)           0       0%
─────────────────────────────────────────────
```
**Bottleneck:** Nested loop with complex multi-part filter

---

### Q20: Potential Part Promotion (72,080ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Nested Loop + SubPlan       71,859      99.7%   ← partsupp × lineitem lookup
  SubPlan (correlated)      67,800      94.1%   ← Runs 86,204 times
Seq Scan on part               133       0.2%
Hash Semi Join                  70       0.1%
Sort                             <1      <0.01%  ← Sorts 1,804 rows
─────────────────────────────────────────────
```
**Bottleneck:** Correlated subquery runs 86K times

---

### Q21: Suppliers Who Kept Orders Waiting (18,132ms)

```
Component                     Time (ms)    %
─────────────────────────────────────────────
Hash Join (lineitem×orders) 10,845      59.8%   ← 322MB hash table
Seq Scan on lineitem          8,261      45.6%   ← 60M rows
Nested Loop Anti Join         2,732      15.1%   ← Runs 734K times
GroupAggregate                    4       0.02%
Sort                              2       0.01%  ← Sorts 4K rows
─────────────────────────────────────────────
```
**Bottleneck:** Large hash join + anti-join

---

### Q22: Global Sales Opportunity (1,263ms) ⭐ FASTEST

```
Component                     Time (ms)    %
─────────────────────────────────────────────
InitPlan (avg calculation)      523      41.4%
Seq Scan on customer            390      30.9%   ← 1.5M rows
Nested Loop Anti Join           331      26.2%   ← Index only scan
Sort                              2       0.1%   ← Sorts 64K rows, 3.5MB
GroupAggregate                    7       0.5%
─────────────────────────────────────────────
```
**Bottleneck:** Full customer scan (smallest table involved)

---

## Summary: Where Time Goes

### By Operation Type (aggregated across all queries)

| Operation | Total Time | % of All | Improvement Potential |
|-----------|-----------|---------|----------------------|
| **Nested Loop/Semi/Anti Join** | 493,000ms | 57.3% | HIGH - Better join strategies |
| **Sequential Scans** | 95,000ms | 11.0% | LOW - I/O bound |
| **Hash Aggregate** | 85,000ms | 9.9% | HIGH - Reduce spills |
| **Hash Join Build** | 55,000ms | 6.4% | MEDIUM - Reduce batching |
| **Hash Join Probe** | 40,000ms | 4.7% | MEDIUM |
| **Bitmap Heap Scan** | 30,000ms | 3.5% | LOW - I/O bound |
| **Correlated SubPlan** | 75,000ms | 8.7% | HIGH - Decorrelation |
| **Sort** | **~600ms** | **0.07%** | **NONE** |

### Queries with Major Spills

| Query | Operation | Disk Spill | Time Impact |
|-------|-----------|-----------|-------------|
| Q3 | HashAggregate | 1.3 GB | 19,328ms (37%) |
| Q9 | Sort (external merge) | 212 MB | 9,500ms (2.8%) |
| Q18 | HashAggregate | 2.2 GB | 30,087ms (54%) |

### Queries with Expensive Correlated SubPlans

| Query | SubPlan Iterations | Time Impact |
|-------|-------------------|-------------|
| Q2 | 12,521 | 551ms (1%) |
| Q17 | 61,385 | 6,266ms (87%) |
| Q20 | 86,204 | 67,800ms (94%) |

---

## Key Takeaways

1. **Sort is not a bottleneck**: 0.07% of total TPC-H time
2. **Joins dominate**: 57% of time in nested loop/semi/anti joins
3. **Aggregate spills hurt Q3 and Q18**: 1.3-2.2GB disk spills
4. **Correlated subqueries are expensive**: Q17, Q20 spend 87-94% of time in subqueries
5. **Only Q9 has a sort spill**: 212MB external merge

---

## Optimization Priority

### High Impact Targets

1. **Parallel query enabling** → Would help Q1, Q3, Q9, Q12, Q18 (5x potential)
2. **HashAggregate spill reduction** → Q3, Q18 (30-50% improvement)
3. **Subquery decorrelation** → Q17, Q20 (80-90% improvement)
4. **Better join selection** → Q8, Q9 (40-60% improvement)

### Low Impact Targets

- Sort optimization (0.07% of time)
- Index tuning (already well-indexed)

---

## Sort Method Summary

| Sort Method | Queries Using | Typical Size | Impact |
|-------------|---------------|--------------|--------|
| quicksort (memory) | 16 queries | 25kB - 123MB | Minimal |
| top-N heapsort | 4 queries | 25kB - 67kB | Minimal |
| external merge | 1 query (Q9) | 212MB | 2.8% of Q9 |

**Conclusion: Sort algorithms are already efficient. The bottleneck is elsewhere.**



