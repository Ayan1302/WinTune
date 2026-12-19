"""WinTune Next: declarative, reproducible Windows optimisation.

Measure first, decide with evidence, apply journal-first with verified
undo, then watch for drift. The Python package is the analytics and
planning core (read-only by default); the PowerShell modules in ``lib/``
are the Windows-side surface and are dry-run by default.

This module is the single source of truth for the project version.
"""

__version__ = "1.4.3"

__all__ = ["__version__"]
