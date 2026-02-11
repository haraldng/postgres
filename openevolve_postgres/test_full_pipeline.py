#!/usr/bin/env python3
"""
Full Evolution Pipeline Test

Tests the complete flow:
1. Extract functions from PostgreSQL source
2. Build prompt for LLM
3. Call LLM to suggest changes
4. Apply changes to source copy
5. Build modified PostgreSQL
6. Run TPC-H benchmark
7. Compare metrics

This is a slow integration test - run with:
    python test_full_pipeline.py
"""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from extractor import FunctionExtractor
from prompt_builder import build_evolution_prompt
from applier import ChangeApplier, extract_search_replace_blocks
from llm_client import LLMClient
from evaluator import PostgresEvaluator, BenchmarkResult


def run_full_pipeline():
    """Run the complete evolution pipeline."""
    
    print("=" * 70)
    print("POSTGRESQL EVOLUTION - FULL PIPELINE TEST")
    print("=" * 70)
    
    # Check for API key
    try:
        llm = LLMClient()
        print(f"\n✓ LLM configured: {llm.model}")
    except ValueError as e:
        print(f"\n✗ LLM not configured: {e}")
        print("Set OPENAI_API_KEY or api_key in llm_config.yaml")
        return None
    
    # ==========================================================================
    # STEP 1: Extract functions
    # ==========================================================================
    print("\n" + "-" * 70)
    print("STEP 1: Extracting target functions")
    print("-" * 70)
    
    config_path = Path(__file__).parent / "config.yaml"
    extractor = FunctionExtractor(str(config_path))
    
    functions = extractor.extract_targets()
    contexts = extractor.extract_context()
    
    print(f"  Extracted {len(functions)} functions:")
    for f in functions:
        print(f"    - {f.name} ({f.file}, lines {f.start_line}-{f.end_line})")
    
    print(f"  Extracted {len(contexts)} context snippets")
    
    # Use just cost_tuplesort for this test
    target_func = next(f for f in functions if f.name == "cost_tuplesort")
    
    # ==========================================================================
    # STEP 2: Build evolution prompt
    # ==========================================================================
    print("\n" + "-" * 70)
    print("STEP 2: Building evolution prompt")
    print("-" * 70)
    
    # For a real test, we'd have parent metrics from a previous run
    # For now, use placeholder metrics
    parent_metrics = {
        "benchmark": "tpch",
        "total_time": 100.0,
        "score": 10.0
    }
    
    prompt = build_evolution_prompt(
        [target_func],
        contexts,
        parent_metrics=parent_metrics
    )
    
    print(f"  System message: {len(prompt['system'])} chars")
    print(f"  User message: {len(prompt['user'])} chars")
    
    # Add specific instruction for testable change
    # Extract exact lines from source for reliable matching
    lines = target_func.body.split('\n')
    exact_search = None
    for i, line in enumerate(lines):
        if 'if (tuples < 2.0)' in line and i > 0:
            exact_search = '\n'.join(lines[i-2:i+3])
            break
    
    if not exact_search:
        print("  ✗ Could not find target lines for modification")
        return None
    
    modified_user = prompt["user"] + f"""

FOR THIS TEST: Make a simple optimization to cost_tuplesort.
Add a comment "/* EVOLVED: Optimization test */" to mark your change.

Use this EXACT text for your SEARCH section (copy precisely including tabs):
{exact_search}

Output only the SEARCH/REPLACE block."""

    # ==========================================================================
    # STEP 3: Call LLM
    # ==========================================================================
    print("\n" + "-" * 70)
    print("STEP 3: Calling LLM for optimization suggestions")
    print("-" * 70)
    
    print(f"  Sending request to {llm.model}...")
    start_time = time.time()
    
    response = llm.generate(prompt["system"], modified_user)
    
    llm_time = time.time() - start_time
    print(f"  Response received in {llm_time:.1f}s")
    print(f"  Response length: {len(response)} chars")
    print(f"\n  Response preview:")
    print("  " + "\n  ".join(response[:500].split('\n')))
    if len(response) > 500:
        print("  ...")
    
    # ==========================================================================
    # STEP 4: Apply changes
    # ==========================================================================
    print("\n" + "-" * 70)
    print("STEP 4: Applying changes to PostgreSQL source")
    print("-" * 70)
    
    changes = extract_search_replace_blocks(response)
    print(f"  Extracted {len(changes)} SEARCH/REPLACE block(s)")
    
    if not changes:
        print("  ✗ No valid changes extracted from LLM response")
        print("  The LLM did not follow the SEARCH/REPLACE format")
        return None
    
    applier = ChangeApplier(extractor.base_path, [target_func])
    
    # Apply to a copy (copy_full_source=True needed for building)
    output_dir, results, apply_success = applier.apply_to_copy(
        response, 
        copy_full_source=True  # Copy entire source tree for building
    )
    
    if not apply_success:
        print("  ✗ Failed to apply changes:")
        for r in results:
            status = "✓" if r.success else "✗"
            print(f"    {status} {r.message}")
        return None
    
    print(f"  ✓ Changes applied to: {output_dir}")
    for r in results:
        if r.success:
            print(f"    ✓ {r.file}: {r.message}")
    
    # Verify the change
    modified_file = output_dir / target_func.file
    with open(modified_file) as f:
        content = f.read()
    
    if "EVOLVED" in content:
        print(f"  ✓ Verified: 'EVOLVED' marker found in modified file")
    else:
        print(f"  ⚠ Warning: 'EVOLVED' marker not found (change may be different)")
    
    # ==========================================================================
    # STEP 5 & 6: Build and Benchmark
    # ==========================================================================
    print("\n" + "-" * 70)
    print("STEP 5 & 6: Building PostgreSQL and running benchmark")
    print("-" * 70)
    
    benchmark_config = Path(__file__).parent / "benchmark_config.yaml"
    evaluator = PostgresEvaluator(str(benchmark_config))
    
    print(f"  Building modified PostgreSQL...")
    print(f"  This may take several minutes...")
    
    start_time = time.time()
    result = evaluator.evaluate(output_dir)
    eval_time = time.time() - start_time
    
    # ==========================================================================
    # STEP 7: Report results
    # ==========================================================================
    print("\n" + "-" * 70)
    print("STEP 7: Results")
    print("-" * 70)
    
    print(f"\n  Evaluation completed in {eval_time:.1f}s")
    print(f"  Success: {result.success}")
    
    if result.error_message:
        print(f"  Error: {result.error_message}")
    
    print(f"\n  Timing breakdown:")
    print(f"    Build time:     {result.build_time:.1f}s")
    print(f"    Setup time:     {result.setup_time:.1f}s")
    print(f"    Benchmark time: {result.benchmark_time:.1f}s")
    print(f"    Total time:     {result.total_time:.1f}s")
    
    if result.query_times:
        print(f"\n  Query times:")
        for q, t in sorted(result.query_times.items()):
            if t == float('inf'):
                print(f"    Q{q}: TIMEOUT/ERROR")
            else:
                print(f"    Q{q}: {t:.2f}s")
    
    print(f"\n  Metrics for OpenEvolve:")
    metrics = result.to_metrics_dict()
    for k, v in metrics.items():
        print(f"    {k}: {v}")
    
    # ==========================================================================
    # Summary
    # ==========================================================================
    print("\n" + "=" * 70)
    print("PIPELINE SUMMARY")
    print("=" * 70)
    
    steps = [
        ("Extract functions", True),
        ("Build prompt", True),
        ("LLM response", len(changes) > 0),
        ("Apply changes", apply_success),
        ("Build PostgreSQL", result.build_success),
        ("Run benchmark", result.success),
    ]
    
    for step, success in steps:
        status = "✓" if success else "✗"
        print(f"  {status} {step}")
    
    all_success = all(s[1] for s in steps)
    
    if all_success:
        print(f"\n  🎉 Full pipeline completed successfully!")
        print(f"     Score: {metrics.get('score', 0):.2f}")
    else:
        print(f"\n  ⚠ Pipeline completed with issues")
    
    return result


if __name__ == "__main__":
    print("\nThis test will:")
    print("  1. Extract cost_tuplesort function")
    print("  2. Ask LLM for an optimization")
    print("  3. Apply the suggested changes")
    print("  4. Build modified PostgreSQL (~2-5 min)")
    print("  5. Run TPC-H queries (~1-5 min)")
    print("\nTotal time: ~5-15 minutes\n")
    
    result = run_full_pipeline()
    
    if result and result.success:
        sys.exit(0)
    else:
        sys.exit(1)
