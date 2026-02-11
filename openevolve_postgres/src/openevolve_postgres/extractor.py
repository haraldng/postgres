"""
Function extractor for PostgreSQL C source files.

Parses C files and extracts specified functions based on config.
"""

import os
import re
import yaml
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Dict, Optional, Tuple


@dataclass
class ExtractedFunction:
    """Represents an extracted function from source code."""
    id: str
    file: str
    name: str
    body: str  # Full function including signature
    start_line: int
    end_line: int
    description: str = ""
    optimization_hints: List[str] = field(default_factory=list)


@dataclass
class ContextSnippet:
    """Read-only context snippet for LLM reference."""
    id: str
    file: str
    code: str
    description: str = ""


def find_function_bounds(source: str, function_name: str) -> Tuple[int, int]:
    """
    Find start and end line of a C function by matching braces.
    
    Args:
        source: Full source file content
        function_name: Name of the function to find
        
    Returns:
        (start_line, end_line) - 1-indexed, inclusive
        
    Raises:
        ValueError: If function not found or braces don't match
    """
    lines = source.split('\n')
    
    # Find function start - look for function name followed by (
    # Handle both "func_name(" and "func_name (" patterns
    func_pattern = rf'\b{re.escape(function_name)}\s*\('
    start_line = None
    func_line_idx = None
    
    for i, line in enumerate(lines):
        if re.search(func_pattern, line):
            func_line_idx = i
            # Walk backwards to find return type / static keyword / comments
            j = i
            while j > 0:
                prev_line = lines[j - 1].strip()
                # Stop if we hit an empty line or end of previous function/comment
                if prev_line == '' or prev_line == '*/':
                    break
                # Include lines that look like part of the signature
                if prev_line.endswith(';') or prev_line.endswith('}'):
                    break
                j -= 1
            start_line = j
            break
    
    if start_line is None:
        raise ValueError(f"Function '{function_name}' not found in source")
    
    # Find matching closing brace
    brace_count = 0
    in_function = False
    end_line = None
    
    for i in range(func_line_idx, len(lines)):
        line = lines[i]
        # Count braces (simple approach - doesn't handle strings/comments perfectly)
        for char in line:
            if char == '{':
                brace_count += 1
                in_function = True
            elif char == '}':
                brace_count -= 1
                if in_function and brace_count == 0:
                    end_line = i + 1  # 1-indexed
                    # Convert start_line to 1-indexed
                    return (start_line + 1, end_line)
    
    raise ValueError(f"Could not find closing brace for function '{function_name}'")


def extract_lines(source: str, start_line: int, end_line: int) -> str:
    """
    Extract lines from source (1-indexed, inclusive).
    """
    lines = source.split('\n')
    return '\n'.join(lines[start_line - 1:end_line])


def get_postgres_source_dir() -> Path:
    """
    Get PostgreSQL source directory from environment or config.
    
    Checks in order:
    1. POSTGRES_SOURCE_DIR environment variable
    2. Current directory if it looks like PostgreSQL source
    3. Parent directory if it looks like PostgreSQL source
    
    Returns:
        Path to PostgreSQL source directory
        
    Raises:
        ValueError: If PostgreSQL source directory cannot be found
    """
    # Check environment variable first
    env_path = os.environ.get("POSTGRES_SOURCE_DIR")
    if env_path:
        path = Path(env_path)
        if path.exists():
            return path.resolve()
    
    # Check current directory
    cwd = Path.cwd()
    if (cwd / "src/backend/optimizer").exists():
        return cwd.resolve()
    
    # Check parent directory
    parent = cwd.parent
    if (parent / "src/backend/optimizer").exists():
        return parent.resolve()
    
    raise ValueError(
        "PostgreSQL source directory not found. "
        "Set POSTGRES_SOURCE_DIR environment variable or run from PostgreSQL source directory."
    )


class FunctionExtractor:
    """
    Extracts functions from PostgreSQL source based on configuration.
    """
    
    def __init__(self, config_path: str, postgres_source_dir: Optional[str] = None):
        """
        Initialize extractor with config file.
        
        Args:
            config_path: Path to YAML config file
            postgres_source_dir: Path to PostgreSQL source (uses env var if not provided)
        """
        self.config_path = Path(config_path)
        self.config_dir = self.config_path.parent
        
        with open(config_path) as f:
            self.config = yaml.safe_load(f)
        
        # Determine PostgreSQL source directory
        if postgres_source_dir:
            self.base_path = Path(postgres_source_dir).resolve()
        elif 'base_path' in self.config:
            # Resolve base_path relative to config file
            base_path = self.config.get('base_path', '.')
            self.base_path = (self.config_dir / base_path).resolve()
        else:
            # Try to find PostgreSQL source automatically
            self.base_path = get_postgres_source_dir()
        
        # Cache for file contents
        self._file_cache: Dict[str, str] = {}
    
    def _get_file_content(self, rel_path: str) -> str:
        """Get file content, using cache."""
        if rel_path not in self._file_cache:
            full_path = self.base_path / rel_path
            if not full_path.exists():
                raise FileNotFoundError(f"Source file not found: {full_path}")
            with open(full_path, 'r') as f:
                self._file_cache[rel_path] = f.read()
        return self._file_cache[rel_path]
    
    def extract_targets(self) -> List[ExtractedFunction]:
        """
        Extract all target functions defined in config.
        
        Returns:
            List of ExtractedFunction objects
        """
        functions = []
        
        for target in self.config.get('targets', []):
            source = self._get_file_content(target['file'])
            start, end = find_function_bounds(source, target['function_name'])
            body = extract_lines(source, start, end)
            
            functions.append(ExtractedFunction(
                id=target['id'],
                file=target['file'],
                name=target['function_name'],
                body=body,
                start_line=start,
                end_line=end,
                description=target.get('description', ''),
                optimization_hints=target.get('optimization_hints', [])
            ))
        
        return functions
    
    def extract_context(self) -> List[ContextSnippet]:
        """
        Extract all context snippets defined in config.
        
        Returns:
            List of ContextSnippet objects
        """
        snippets = []
        
        for ctx in self.config.get('context', []):
            source = self._get_file_content(ctx['file'])
            
            if 'start_line' in ctx and 'end_line' in ctx:
                code = extract_lines(source, ctx['start_line'], ctx['end_line'])
            elif 'functions' in ctx:
                # Extract multiple functions
                parts = []
                for func_name in ctx['functions']:
                    try:
                        start, end = find_function_bounds(source, func_name)
                        parts.append(extract_lines(source, start, end))
                    except ValueError:
                        pass
                code = '\n\n'.join(parts)
            else:
                code = ""
            
            snippets.append(ContextSnippet(
                id=ctx['id'],
                file=ctx['file'],
                code=code,
                description=ctx.get('description', '')
            ))
        
        return snippets
    
    def get_file_path(self, rel_path: str) -> Path:
        """Get absolute path for a relative file path."""
        return self.base_path / rel_path


if __name__ == "__main__":
    # Quick test
    import sys
    
    config_path = sys.argv[1] if len(sys.argv) > 1 else "config.yaml"
    extractor = FunctionExtractor(config_path)
    
    print(f"PostgreSQL source: {extractor.base_path}")
    print("Extracting target functions...")
    for func in extractor.extract_targets():
        print(f"\n{func.name} ({func.file})")
        print(f"  Lines: {func.start_line}-{func.end_line}")
        print(f"  Size: {len(func.body)} chars, {func.body.count(chr(10))+1} lines")
        print(f"  First line: {func.body.split(chr(10))[0][:60]}...")
    
    print("\n\nExtracting context snippets...")
    for ctx in extractor.extract_context():
        print(f"\n{ctx.id} ({ctx.file})")
        print(f"  Size: {len(ctx.code)} chars")
        print(f"  Description: {ctx.description}")

