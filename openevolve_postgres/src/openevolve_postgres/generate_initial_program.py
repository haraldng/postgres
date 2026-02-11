#!/usr/bin/env python3
"""
Generate the initial program file for OpenEvolve.

This creates a "virtual multi-file" representation that OpenEvolve can evolve.
The format uses markers to indicate which file and function each section belongs to.

Usage:
    python -m openevolve_postgres.generate_initial_program
    python -m openevolve_postgres.generate_initial_program --config config.yaml --output initial_program.c
"""

import argparse
from pathlib import Path
from .extractor import FunctionExtractor


HEADER_TEMPLATE = """/*
 * PostgreSQL Optimizer Functions - Evolution Target
 * 
 * This file contains the target functions for evolutionary optimization.
 * Each function is marked with its source file location.
 * 
 * FORMAT:
 *   // === FILE: <relative_path> ===
 *   // === FUNCTION: <function_name> ===
 *   <function body>
 *   // === END FUNCTION ===
 * 
 * The evaluator will parse this format and apply changes to the actual
 * PostgreSQL source tree.
 * 
 * Generated from: {config_path}
 */

"""

FUNCTION_TEMPLATE = """// === FILE: {file} ===
// === FUNCTION: {name} ===
// Description: {description}
// Hints: {hints}
{body}
// === END FUNCTION ===

"""

CONTEXT_TEMPLATE = """// === CONTEXT: {id} ===
// File: {file}
// Description: {description}
// (Read-only reference - do not modify)
/*
{code}
*/
// === END CONTEXT ===

"""


def generate_initial_program(config_path: str, output_path: str, 
                              postgres_source_dir: str = None) -> str:
    """
    Generate the initial program file from config.
    
    Args:
        config_path: Path to config.yaml
        output_path: Path to write initial_program.c
        postgres_source_dir: Path to PostgreSQL source (optional)
        
    Returns:
        Path to generated file
    """
    extractor = FunctionExtractor(config_path, postgres_source_dir)
    
    # Start with header
    content = HEADER_TEMPLATE.format(config_path=config_path)
    
    # Add context sections (read-only reference)
    contexts = extractor.extract_context()
    if contexts:
        content += "/* =========== READ-ONLY CONTEXT =========== */\n\n"
        for ctx in contexts:
            content += CONTEXT_TEMPLATE.format(
                id=ctx.id,
                file=ctx.file,
                description=ctx.description,
                code=ctx.code
            )
    
    # Add target functions
    content += "/* =========== EVOLUTION TARGETS =========== */\n\n"
    
    functions = extractor.extract_targets()
    for func in functions:
        hints = ", ".join(func.optimization_hints) if func.optimization_hints else "None"
        content += FUNCTION_TEMPLATE.format(
            file=func.file,
            name=func.name,
            description=func.description,
            hints=hints,
            body=func.body
        )
    
    # Write output
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, 'w') as f:
        f.write(content)
    
    print(f"Generated initial program: {output}")
    print(f"  - PostgreSQL source: {extractor.base_path}")
    print(f"  - {len(functions)} target functions")
    print(f"  - {len(contexts)} context snippets")
    print(f"  - {len(content)} characters")
    
    return str(output)


def main():
    parser = argparse.ArgumentParser(
        description="Generate initial program file for OpenEvolve"
    )
    parser.add_argument(
        "--config", 
        default="config.yaml",
        help="Path to config.yaml"
    )
    parser.add_argument(
        "--output",
        default="initial_program.c",
        help="Output file path"
    )
    parser.add_argument(
        "--postgres-source",
        default=None,
        help="Path to PostgreSQL source directory"
    )
    args = parser.parse_args()
    
    generate_initial_program(args.config, args.output, args.postgres_source)


if __name__ == "__main__":
    main()

