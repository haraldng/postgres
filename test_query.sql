-- Test queries for incremental sort optimization
-- Run with: psql -f test_query.sql

\echo '=== Setup ==='
\timing on

-- Create test table if not exists
DROP TABLE IF EXISTS incsort_test;
CREATE TABLE incsort_test AS
SELECT 
    (g / 100) as prefix_key,  -- ~1000 distinct values, ~100 rows each
    random() * 10000 as sort_key,
    repeat('x', 100) as payload
FROM generate_series(1, 100000) g;

CREATE INDEX ON incsort_test(prefix_key);
ANALYZE incsort_test;

\echo ''
\echo '=== Query 1: LIMIT 10 (biggest optimization impact) ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 10;

\echo ''
\echo '=== Query 2: LIMIT 5 (even more impact) ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 5;

\echo ''
\echo '=== Query 3: LIMIT 50 ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM incsort_test
ORDER BY prefix_key, sort_key DESC
LIMIT 50;

\echo ''
\echo '=== Query 4: No LIMIT (should be unchanged) ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT prefix_key, AVG(sort_key) 
FROM incsort_test
GROUP BY prefix_key
ORDER BY prefix_key
LIMIT 100;

\echo ''
\echo 'Done!'



