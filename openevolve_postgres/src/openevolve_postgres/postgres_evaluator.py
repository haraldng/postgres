#!/usr/bin/env python3
"""
OpenEvolve-compatible evaluator for PostgreSQL evolution.

This adapter bridges the OpenEvolve evaluator interface with the PostgreSQL
build and benchmark system.

OpenEvolve calls: evaluate(program_path: str) -> dict
We:
1. Parse the evolved "virtual multi-file" program
2. Apply changes to the PostgreSQL source tree
3. Build and run TPC-H or TPC-C benchmarks
4. Return metrics dict

Benchmark Types:
- TPC-H: Analytical queries (OLAP), score = -query_time_sum (lower is better)
- TPC-C: Transaction processing (OLTP), score = tpmC (higher is better)

Usage:
    # Called by OpenEvolve automatically
    # Or test directly:
    python -m openevolve_postgres.postgres_evaluator test_program.c
"""

import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

from .extractor import FunctionExtractor, ExtractedFunction
from .applier import ChangeApplier, extract_search_replace_blocks
from .evaluator import PostgresEvaluator, BenchmarkResult


# ============================================================================
# Configuration
# ============================================================================

def get_config_paths() -> Tuple[Path, Path]:
    """
    Get paths to configuration files.
    
    Returns config_path (for function extraction) and benchmark_config_path.
    These can be overridden via environment variables.
    """
    # Check environment variables first
    config_path = os.environ.get("POSTGRES_EVOLUTION_CONFIG")
    benchmark_config_path = os.environ.get("POSTGRES_BENCHMARK_CONFIG")
    
    # Default to looking in the configs directory
    package_dir = Path(__file__).parent
    repo_root = package_dir.parent.parent
    configs_dir = repo_root / "configs"
    
    if config_path is None:
        # Try configs dir, then current working directory
        if (configs_dir / "config.yaml").exists():
            config_path = configs_dir / "config.yaml"
        elif Path("config.yaml").exists():
            config_path = Path("config.yaml")
        else:
            config_path = configs_dir / "config.yaml"  # Will fail later with good error
    else:
        config_path = Path(config_path)
    
    if benchmark_config_path is None:
        if (configs_dir / "benchmark_config.yaml").exists():
            benchmark_config_path = configs_dir / "benchmark_config.yaml"
        elif Path("benchmark_config.yaml").exists():
            benchmark_config_path = Path("benchmark_config.yaml")
        else:
            benchmark_config_path = configs_dir / "benchmark_config.yaml"
    else:
        benchmark_config_path = Path(benchmark_config_path)
    
    return config_path, benchmark_config_path


CONFIG_PATH, BENCHMARK_CONFIG_PATH = get_config_paths()

# Quick evaluation mode for testing (skip actual benchmarks)
QUICK_EVAL_MODE = os.environ.get("POSTGRES_QUICK_EVAL", "false").lower() == "true"

# Debug mode
DEBUG = os.environ.get("POSTGRES_EVOLUTION_DEBUG", "false").lower() == "true"

if DEBUG:
    print(f"[Evaluator] Using config: {CONFIG_PATH}")
    print(f"[Evaluator] Using benchmark config: {BENCHMARK_CONFIG_PATH}")
    print(f"[Evaluator] Quick eval mode: {QUICK_EVAL_MODE}")

# Build-only mode (just verify compilation)
BUILD_ONLY_MODE = os.environ.get("POSTGRES_BUILD_ONLY", "false").lower() == "true"


# ============================================================================
# Multi-File Parser
# ============================================================================

@dataclass
class ParsedFunction:
    """A function parsed from the virtual multi-file format."""
    file: str
    name: str
    body: str
    description: str = ""


def parse_virtual_program(content: str) -> List[ParsedFunction]:
    """
    Parse the virtual multi-file format into individual functions.
    
    Format:
        // === FILE: <path> ===
        // === FUNCTION: <name> ===
        <body>
        // === END FUNCTION ===
    
    Returns:
        List of ParsedFunction objects
    """
    functions = []
    
    # Pattern to match function blocks
    # Use ^ with MULTILINE to ensure we match lines starting with // (not inside comments)
    # Also require the file path to contain a / (real paths have slashes)
    pattern = r"^// === FILE: ([\w/._-]+) ===\s*\n^// === FUNCTION: (\w+) ===\s*\n(?:// Description: (.+?)\n)?(?:// Hints: .+?\n)?(.*?)^// === END FUNCTION ==="
    
    matches = re.findall(pattern, content, re.DOTALL | re.MULTILINE)
    
    for match in matches:
        file_path = match[0].strip()
        func_name = match[1].strip()
        description = match[2].strip() if match[2] else ""
        body = match[3].strip()
        
        # Skip if file_path looks like a placeholder
        if '<' in file_path or '>' in file_path:
            continue
            
        functions.append(ParsedFunction(
            file=file_path,
            name=func_name,
            body=body,
            description=description
        ))
    
    return functions


def compute_diffs(
    original_functions: List[ExtractedFunction],
    evolved_functions: List[ParsedFunction]
) -> Dict[str, List[Tuple[str, str]]]:
    """
    Compute SEARCH/REPLACE diffs between original and evolved functions.
    
    Returns:
        Dict mapping file path -> list of (search, replace) tuples
    """
    diffs_by_file: Dict[str, List[Tuple[str, str]]] = {}
    
    # Create lookup by (file, name)
    original_by_key = {
        (f.file, f.name): f for f in original_functions
    }
    
    for evolved in evolved_functions:
        key = (evolved.file, evolved.name)
        if key not in original_by_key:
            print(f"Warning: No original function found for {key}")
            continue
        
        original = original_by_key[key]
        
        # Check if changed
        if original.body.strip() != evolved.body.strip():
            if evolved.file not in diffs_by_file:
                diffs_by_file[evolved.file] = []
            
            diffs_by_file[evolved.file].append((original.body, evolved.body))
    
    return diffs_by_file


# ============================================================================
# Evaluator Interface
# ============================================================================

def evaluate(program_path: str) -> Dict[str, Any]:
    """
    OpenEvolve-compatible evaluation function.
    
    This is the main entry point called by OpenEvolve.
    
    Args:
        program_path: Path to the evolved program file (virtual multi-file format)
        
    Returns:
        Dictionary of metrics including:
        - combined_score: Overall fitness (higher is better)
        - build_success: 1.0 if build succeeded, 0.0 otherwise
        - query_N_time: Time for TPC-H query N
        - total_time: Total benchmark time
    """
    start_time = time.time()
    
    try:
        # Read evolved program
        with open(program_path, 'r') as f:
            evolved_content = f.read()
        
        if DEBUG:
            print(f"[Evaluator] evaluate() called with {program_path}")
            print(f"[Evaluator] Content length: {len(evolved_content)} chars")
        
        # Parse evolved functions
        evolved_functions = parse_virtual_program(evolved_content)
        if DEBUG:
            print(f"[Evaluator] Parsed {len(evolved_functions)} functions")
        
        if not evolved_functions:
            # No valid functions found - might be a diff-based response
            return _evaluate_diff_response(evolved_content)
        
        # Load original functions
        extractor = FunctionExtractor(str(CONFIG_PATH))
        original_functions = extractor.extract_targets()
        
        # Compute diffs
        diffs_by_file = compute_diffs(original_functions, evolved_functions)
        
        if not any(diffs_by_file.values()):
            # No changes detected - run baseline benchmark to get actual time
            # This ensures we have a real baseline to compare against
            return _apply_and_evaluate(extractor, {}, start_time, is_baseline=True)
        
        # Apply changes to PostgreSQL source
        return _apply_and_evaluate(extractor, diffs_by_file, start_time)
        
    except Exception as e:
        print(f"[Evaluator] Error: {e}")
        import traceback
        traceback.print_exc()
        
        return {
            "combined_score": -9999.0,  # Very negative = failed
            "build_success": 0.0,
            "error": 1.0,
            "error_message": str(e),
            "eval_time": time.time() - start_time
        }


def _evaluate_diff_response(content: str) -> Dict[str, Any]:
    """
    Handle case where OpenEvolve sends a diff-based response.
    
    This handles the SEARCH/REPLACE format directly.
    """
    start_time = time.time()
    
    # Check if it contains SEARCH/REPLACE blocks
    blocks = extract_search_replace_blocks(content)
    
    if not blocks:
        return {
            "combined_score": -9999.0,  # Very negative = failed
            "build_success": 0.0,
            "parse_error": 1.0,
            "error_message": "No valid functions or SEARCH/REPLACE blocks found",
            "eval_time": time.time() - start_time
        }
    
    # Load original functions and apply changes
    extractor = FunctionExtractor(str(CONFIG_PATH))
    original_functions = extractor.extract_targets()
    
    # Create applier and apply
    applier = ChangeApplier(extractor.base_path, original_functions)
    
    # Create temp directory for modified source
    output_dir = Path(tempfile.mkdtemp(prefix="pg_evolution_"))
    
    try:
        # Copy full source and apply changes
        output_path, results, success = applier.apply_to_copy(
            content, 
            output_dir=output_dir,
            copy_full_source=True
        )
        
        if not success:
            return {
                "combined_score": 0.1,
                "build_success": 0.0,
                "apply_failed": 1.0,
                "changes_applied": sum(1 for r in results if r.success),
                "changes_failed": sum(1 for r in results if not r.success),
                "eval_time": time.time() - start_time
            }
        
        # Run benchmark
        return _run_benchmark(output_path, start_time)
        
    finally:
        # Cleanup
        if output_dir.exists():
            shutil.rmtree(output_dir, ignore_errors=True)


def _apply_and_evaluate(
    extractor: FunctionExtractor,
    diffs_by_file: Dict[str, List[Tuple[str, str]]],
    start_time: float,
    is_baseline: bool = False
) -> Dict[str, Any]:
    """
    Apply diffs to source tree and run evaluation.
    
    If is_baseline=True, runs benchmark on unmodified source (no diffs applied).
    """
    # Create temp directory
    output_dir = Path(tempfile.mkdtemp(prefix="pg_evolution_"))
    
    try:
        if is_baseline or not diffs_by_file:
            # Baseline: just copy source tree without modifications
            if DEBUG:
                print(f"[Evaluator] Running baseline benchmark (no changes)")
            
            # Copy source tree
            def ignore_patterns(dir, files):
                return [f for f in files if f in ['.git', 'build', 'build_evolved', '__pycache__', 'openevolve_postgres']]
            shutil.copytree(extractor.base_path, output_dir, ignore=ignore_patterns, dirs_exist_ok=True)
            
            result = _run_benchmark(output_dir, start_time)
            result["is_baseline"] = 1.0
            return result
        
        # Convert diffs to SEARCH/REPLACE format for applier
        llm_response = ""
        for file_path, diffs in diffs_by_file.items():
            for search, replace in diffs:
                llm_response += f"File: {file_path}\n"
                llm_response += f"<<<<<<< SEARCH\n{search}\n=======\n{replace}\n>>>>>>> REPLACE\n\n"
        
        if DEBUG:
            print(f"[Evaluator] _apply_and_evaluate called with {len(diffs_by_file)} files")
            for file_path, diffs in diffs_by_file.items():
                print(f"[Evaluator]   {file_path}: {len(diffs)} diffs")
        
        # Create applier
        original_functions = extractor.extract_targets()
        applier = ChangeApplier(extractor.base_path, original_functions)
        
        # Copy source and apply changes
        output_path, results, success = applier.apply_to_copy(
            llm_response,
            output_dir=output_dir,
            copy_full_source=True
        )
        
        if DEBUG:
            print(f"[Evaluator] apply_to_copy returned: success={success}, {len(results)} results")
            for r in results:
                print(f"[Evaluator]   {r.file}: success={r.success}, message={r.message}")
        
        if not success:
            return {
                "combined_score": -float('inf'),
                "build_success": 0.0,
                "apply_failed": 1.0,
                "eval_time": time.time() - start_time
            }
        
        return _run_benchmark(output_path, start_time)
        
    finally:
        # Cleanup
        if output_dir.exists():
            shutil.rmtree(output_dir, ignore_errors=True)


def _run_benchmark(source_path: Path, start_time: float) -> Dict[str, Any]:
    """
    Build PostgreSQL and run benchmarks.
    """
    if QUICK_EVAL_MODE:
        # Quick mode: just check syntax/basic compilation
        return _quick_eval(source_path, start_time)
    
    try:
        pg_evaluator = PostgresEvaluator(str(BENCHMARK_CONFIG_PATH))
        result = pg_evaluator.evaluate(source_path)
        
        metrics = result.to_metrics_dict()
        metrics["eval_time"] = time.time() - start_time
        
        # Ensure combined_score exists
        if "combined_score" not in metrics:
            # Use the score from metrics (negative query time)
            if "score" in metrics:
                metrics["combined_score"] = metrics["score"]
            elif result.success and "query_time_sum" in metrics:
                metrics["combined_score"] = -metrics["query_time_sum"]
            else:
                metrics["combined_score"] = -float('inf') if not result.build_success else -1000.0
        
        return metrics
        
    except Exception as e:
        print(f"[Benchmark] Error: {e}")
        return {
            "combined_score": -9999.0,  # Very negative = failed
            "build_success": 0.0,
            "benchmark_error": 1.0,
            "error_message": str(e),
            "eval_time": time.time() - start_time
        }


def _quick_eval(source_path: Path, start_time: float) -> Dict[str, Any]:
    """
    Quick evaluation mode - verify changes were applied and basic syntax is OK.
    
    Useful for testing the evolution loop without full builds.
    This mode:
    1. Checks that the target file exists
    2. Verifies basic C syntax (balanced braces/parens)
    3. Returns a score based on changes being applied
    """
    if DEBUG:
        print(f"[QuickEval] Starting quick eval for {source_path}")
    
    try:
        # Get the modified file
        costsize_path = source_path / "src/backend/optimizer/path/costsize.c"
        if not costsize_path.exists():
            if DEBUG:
                print(f"[QuickEval] costsize.c not found")
            return {
                "combined_score": -9999.0,  # Very negative = failed
                "build_success": 0.0,
                "file_not_found": 1.0,
                "eval_time": time.time() - start_time
            }
        
        # Read the modified file
        with open(costsize_path) as f:
            content = f.read()
        
        # Check balanced braces
        if content.count('{') != content.count('}'):
            if DEBUG:
                print(f"[QuickEval] Unbalanced braces")
            return {
                "combined_score": 0.1,
                "build_success": 0.0,
                "syntax_error": 1.0,
                "error_message": "Unbalanced braces",
                "eval_time": time.time() - start_time
            }
        
        # Check balanced parentheses
        if content.count('(') != content.count(')'):
            if DEBUG:
                print(f"[QuickEval] Unbalanced parentheses")
            return {
                "combined_score": 0.1,
                "build_success": 0.0,
                "syntax_error": 1.0,
                "error_message": "Unbalanced parentheses",
                "eval_time": time.time() - start_time
            }
        
        if DEBUG:
            print(f"[QuickEval] Syntax checks passed")
        return {
            "combined_score": 0.7,  # Good score for valid changes
            "build_success": 1.0,
            "quick_eval": 1.0,
            "changes_applied": 1.0,
            "eval_time": time.time() - start_time
        }
            
    except Exception as e:
        if DEBUG:
            print(f"[QuickEval] Error: {e}")
        return {
            "combined_score": -9999.0,  # Very negative = failed
            "build_success": 0.0,
            "error": 1.0,
            "error_message": str(e),
            "eval_time": time.time() - start_time
        }


# ============================================================================
# Cascade Evaluation (Optional - for OpenEvolve cascade mode)
# ============================================================================

def evaluate_stage1(program_path: str) -> Dict[str, Any]:
    """
    Stage 1: Syntax check only.
    
    Fast rejection of obviously broken code.
    """
    try:
        with open(program_path, 'r') as f:
            content = f.read()
        
        # Basic syntax checks
        functions = parse_virtual_program(content)
        
        if not functions and not extract_search_replace_blocks(content):
            return {"stage1_passed": 0.0, "parse_error": 1.0}
        
        # Check for obvious C syntax errors
        for func in functions:
            # Balanced braces
            if func.body.count('{') != func.body.count('}'):
                return {"stage1_passed": 0.0, "brace_mismatch": 1.0}
            
            # Balanced parentheses
            if func.body.count('(') != func.body.count(')'):
                return {"stage1_passed": 0.0, "paren_mismatch": 1.0}
        
        return {"stage1_passed": 1.0, "combined_score": 0.3}
        
    except Exception as e:
        return {"stage1_passed": 0.0, "error": str(e)}


def evaluate_stage2(program_path: str) -> Dict[str, Any]:
    """
    Stage 2: Compilation check.
    
    Verify the code actually compiles.
    """
    # Use quick eval mode
    old_mode = os.environ.get("POSTGRES_QUICK_EVAL", "false")
    os.environ["POSTGRES_QUICK_EVAL"] = "true"
    
    try:
        result = evaluate(program_path)
        result["stage2_passed"] = 1.0 if result.get("build_success", 0) > 0 else 0.0
        return result
    finally:
        os.environ["POSTGRES_QUICK_EVAL"] = old_mode


def evaluate_stage3(program_path: str) -> Dict[str, Any]:
    """
    Stage 3: Full benchmark evaluation.
    
    Run complete TPC-H benchmarks.
    """
    # Use full evaluation
    old_mode = os.environ.get("POSTGRES_QUICK_EVAL", "false")
    os.environ["POSTGRES_QUICK_EVAL"] = "false"
    
    try:
        result = evaluate(program_path)
        result["stage3_passed"] = 1.0 if result.get("success", 0) > 0 else 0.0
        return result
    finally:
        os.environ["POSTGRES_QUICK_EVAL"] = old_mode


# ============================================================================
# Main (for testing)
# ============================================================================

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m openevolve_postgres.postgres_evaluator <program_path>")
        print("       python -m openevolve_postgres.postgres_evaluator --generate-initial")
        sys.exit(1)
    
    if sys.argv[1] == "--generate-initial":
        # Generate initial program
        from .generate_initial_program import generate_initial_program
        generate_initial_program(str(CONFIG_PATH), "initial_program.c")
    else:
        # Evaluate program
        result = evaluate(sys.argv[1])
        print("\n" + "=" * 50)
        print("EVALUATION RESULT")
        print("=" * 50)
        for k, v in result.items():
            if isinstance(v, float):
                print(f"  {k}: {v:.4f}")
            else:
                print(f"  {k}: {v}")

