"""
Change applier for PostgreSQL function evolution.

Applies SEARCH/REPLACE blocks from LLM output to source files.
"""

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple, Optional, Set

from .extractor import ExtractedFunction


@dataclass
class AppliedChange:
    """Represents a successfully applied change."""
    search_text: str
    replace_text: str
    file: str
    success: bool
    message: str = ""


def extract_search_replace_blocks(llm_response: str) -> List[Tuple[str, str]]:
    """
    Extract all SEARCH/REPLACE blocks from LLM response.
    
    Args:
        llm_response: Raw LLM output containing SEARCH/REPLACE blocks
        
    Returns:
        List of (search_text, replace_text) tuples
    """
    # Pattern matches the SEARCH/REPLACE format
    pattern = r"<<<<<<< SEARCH\n(.*?)\n=======\n(.*?)\n>>>>>>> REPLACE"
    matches = re.findall(pattern, llm_response, re.DOTALL)
    
    # Also try without trailing newline before markers (more lenient)
    if not matches:
        pattern = r"<<<<<<< SEARCH\s*\n(.*?)=======\s*\n(.*?)>>>>>>> REPLACE"
        matches = re.findall(pattern, llm_response, re.DOTALL)
    
    return [(m[0].rstrip('\n'), m[1].rstrip('\n')) for m in matches]


def apply_changes_to_content(
    content: str,
    changes: List[Tuple[str, str]]
) -> Tuple[str, List[AppliedChange]]:
    """
    Apply SEARCH/REPLACE changes to file content.
    
    Args:
        content: Original file content
        changes: List of (search_text, replace_text) tuples
        
    Returns:
        (modified_content, list of AppliedChange results)
    """
    results = []
    modified = content
    
    for search_text, replace_text in changes:
        if search_text in modified:
            # Apply the change
            modified = modified.replace(search_text, replace_text, 1)
            results.append(AppliedChange(
                search_text=search_text[:100] + "..." if len(search_text) > 100 else search_text,
                replace_text=replace_text[:100] + "..." if len(replace_text) > 100 else replace_text,
                file="",  # Will be set by caller
                success=True,
                message="Applied successfully"
            ))
        else:
            # Try to diagnose the failure
            message = "SEARCH text not found in file"
            
            # Check for whitespace issues
            normalized_search = ' '.join(search_text.split())
            normalized_content = ' '.join(modified.split())
            if normalized_search in normalized_content:
                message = "SEARCH text found with different whitespace - exact match required"
            
            results.append(AppliedChange(
                search_text=search_text[:100] + "..." if len(search_text) > 100 else search_text,
                replace_text=replace_text[:100] + "..." if len(replace_text) > 100 else replace_text,
                file="",
                success=False,
                message=message
            ))
    
    return modified, results


class ChangeApplier:
    """
    Applies LLM-generated changes to PostgreSQL source files.
    """
    
    def __init__(self, base_path: Path, target_functions: List[ExtractedFunction]):
        """
        Initialize applier.
        
        Args:
            base_path: Base path to PostgreSQL source
            target_functions: List of functions being evolved (to determine which files to modify)
        """
        self.base_path = Path(base_path)
        self.target_functions = target_functions
        
        # Collect unique files that might be modified
        self.target_files: Set[str] = set(f.file for f in target_functions)
    
    def apply_to_copy(
        self,
        llm_response: str,
        output_dir: Optional[Path] = None,
        copy_full_source: bool = False
    ) -> Tuple[Path, List[AppliedChange], bool]:
        """
        Apply changes to a copy of the source tree.
        
        Args:
            llm_response: Raw LLM output with SEARCH/REPLACE blocks
            output_dir: Directory to copy source to (uses temp dir if None)
            copy_full_source: If True, copy entire source tree first (needed for building)
            
        Returns:
            (output_path, list of changes, overall_success)
        """
        # Extract changes from LLM response
        changes = extract_search_replace_blocks(llm_response)
        
        if not changes:
            return None, [], False
        
        # Create output directory
        if output_dir is None:
            output_dir = Path(tempfile.mkdtemp(prefix="pg_evolution_"))
        else:
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
        
        # If copy_full_source, copy the entire source tree first
        if copy_full_source:
            if output_dir.exists() and any(output_dir.iterdir()):
                # Directory not empty, don't overwrite
                pass
            else:
                # Use shutil.copytree with ignore to skip .git and build dirs
                def ignore_patterns(dir, files):
                    ignored = []
                    for f in files:
                        if f in ['.git', 'build', 'build_evolved', '__pycache__', 
                                 '*.o', '*.pyc', 'openevolve_postgres']:
                            ignored.append(f)
                    return ignored
                
                shutil.copytree(
                    self.base_path, 
                    output_dir, 
                    ignore=ignore_patterns,
                    dirs_exist_ok=True
                )
        
        all_results = []
        all_success = True
        
        # Apply changes to each target file
        for rel_path in self.target_files:
            src_path = self.base_path / rel_path
            dst_path = output_dir / rel_path
            
            # Ensure parent directory exists
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Read original content (from source if not copying full, else from dest)
            if copy_full_source and dst_path.exists():
                # Read from the copied destination
                with open(dst_path, 'r') as f:
                    content = f.read()
            else:
                # Read from original source
                with open(src_path, 'r') as f:
                    content = f.read()
            
            # Apply changes
            modified_content, results = apply_changes_to_content(content, changes)
            
            # Update file info in results
            for r in results:
                r.file = rel_path
            all_results.extend(results)
            
            # Check if any changes were applied to this file
            if content != modified_content:
                # Write modified file
                with open(dst_path, 'w') as f:
                    f.write(modified_content)
            elif not copy_full_source:
                # Copy original (changes might be in a different file)
                shutil.copy2(src_path, dst_path)
        
        # Check overall success
        all_success = all(r.success for r in all_results) and len(all_results) > 0
        
        return output_dir, all_results, all_success
    
    def apply_in_place(
        self,
        llm_response: str,
        dry_run: bool = True
    ) -> Tuple[List[AppliedChange], bool]:
        """
        Apply changes directly to source files (use with caution!).
        
        Args:
            llm_response: Raw LLM output with SEARCH/REPLACE blocks
            dry_run: If True, only report what would be changed without modifying files
            
        Returns:
            (list of changes, overall_success)
        """
        changes = extract_search_replace_blocks(llm_response)
        
        if not changes:
            return [], False
        
        all_results = []
        
        for rel_path in self.target_files:
            src_path = self.base_path / rel_path
            
            with open(src_path, 'r') as f:
                content = f.read()
            
            modified_content, results = apply_changes_to_content(content, changes)
            
            for r in results:
                r.file = rel_path
            all_results.extend(results)
            
            if not dry_run and content != modified_content:
                with open(src_path, 'w') as f:
                    f.write(modified_content)
        
        all_success = all(r.success for r in all_results) and len(all_results) > 0
        
        return all_results, all_success


def format_change_results(results: List[AppliedChange]) -> str:
    """Format change results for display."""
    output = []
    
    for i, r in enumerate(results, 1):
        status = "✓" if r.success else "✗"
        output.append(f"\n{status} Change {i} ({r.file}):")
        output.append(f"  Status: {r.message}")
        output.append(f"  Search: {r.search_text[:60]}...")
        output.append(f"  Replace: {r.replace_text[:60]}...")
    
    success_count = sum(1 for r in results if r.success)
    output.append(f"\n{success_count}/{len(results)} changes applied successfully")
    
    return "\n".join(output)

