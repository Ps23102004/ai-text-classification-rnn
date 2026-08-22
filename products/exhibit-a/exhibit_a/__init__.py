"""Exhibit A: issue-scoped evidence selection over your own message archive.

Offline by design. The model selects; the code copies.
"""
from exhibit_a.types import TOOL_NAME, TOOL_VERSION

__version__ = TOOL_VERSION
__all__ = ["TOOL_NAME", "TOOL_VERSION", "__version__", "run_case"]


def __getattr__(name: str) -> object:
    # Lazy so that `import exhibit_a` stays light; the pipeline pulls in
    # every module (reportlab included).
    if name == "run_case":
        from exhibit_a.pipeline import run_case

        return run_case
    raise AttributeError(f"module 'exhibit_a' has no attribute {name!r}")
