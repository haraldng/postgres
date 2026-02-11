#!/usr/bin/env python3
"""
OpenEvolve Evaluator Wrapper for PostgreSQL Evolution

This file serves as the entry point for OpenEvolve to call into the
openevolve_postgres package. OpenEvolve requires a file path with an
`evaluate()` function, so this wrapper imports and re-exports it.

Usage:
    openevolve initial_program.c ./evaluator_wrapper.py --config config.yaml
"""

# Re-export the evaluate function from the package
from openevolve_postgres import evaluate

# Also make cascade evaluation stages available
from openevolve_postgres.postgres_evaluator import (
    evaluate_stage1,
    evaluate_stage2, 
    evaluate_stage3,
)

__all__ = ["evaluate", "evaluate_stage1", "evaluate_stage2", "evaluate_stage3"]

