"""
OpenEvolve PostgreSQL - Evolutionary optimization for PostgreSQL

This package provides tools for evolving PostgreSQL optimizer code using LLMs.

Example usage:

    # Generate initial program from PostgreSQL source
    from openevolve_postgres import generate_initial_program
    generate_initial_program(
        config_path="config.yaml",
        output_path="initial_program.c",
        postgres_source_dir="/path/to/postgres"
    )

    # Or use with OpenEvolve directly
    # openevolve initial_program.c openevolve_postgres.postgres_evaluator
"""

__version__ = "0.1.0"

from .evaluator import PostgresEvaluator, BenchmarkResult
from .postgres_evaluator import evaluate
from .extractor import FunctionExtractor, ExtractedFunction, get_postgres_source_dir
from .applier import ChangeApplier, extract_search_replace_blocks
from .generate_initial_program import generate_initial_program

__all__ = [
    "PostgresEvaluator",
    "BenchmarkResult", 
    "evaluate",
    "FunctionExtractor",
    "ExtractedFunction",
    "ChangeApplier",
    "extract_search_replace_blocks",
    "generate_initial_program",
    "get_postgres_source_dir",
]

