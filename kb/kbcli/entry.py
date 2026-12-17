"""Load the stdlib-only installer even when runtime dependencies are missing."""
import json
import sys


def main():
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.version_info < (3, 10):
        print('{"error":"requires_python_3.10"}')
        return 2
    installing = sys.argv[1:2] == ["bootstrap"]
    try:
        if installing:
            from .setup import main as bootstrap
        else:
            from .__main__ import main as cli
    except ImportError as exc:
        hint = ("Use Python with SQLite FTS5 and trigram support."
                if exc.name in ("_sqlite3", "sqlite3")
                else "Run python <toolkit>/kb/kb bootstrap or read INDEX.md directly.")
        print(json.dumps({"error": "missing_dependency", "module": exc.name, "hint": hint}))
        return 2
    return bootstrap(sys.argv[2:]) if installing else cli()
