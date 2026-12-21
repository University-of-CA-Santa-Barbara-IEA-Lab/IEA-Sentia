from __future__ import annotations

import argparse
import shutil
from pathlib import Path


PRUNE_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    "tests",
    "test",
}

PRUNE_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".log",
}


def prune_path(root: Path, *, dry_run: bool) -> tuple[int, int]:
    removed_files = 0
    removed_dirs = 0

    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        if path.is_dir() and path.name in PRUNE_DIR_NAMES:
            removed_dirs += 1
            if not dry_run:
                shutil.rmtree(path, ignore_errors=True)
            continue
        if path.is_file() and path.suffix in PRUNE_SUFFIXES:
            removed_files += 1
            if not dry_run:
                path.unlink(missing_ok=True)

    return removed_files, removed_dirs


def main() -> None:
    parser = argparse.ArgumentParser(description="Remove cache/test files from a Python virtualenv.")
    parser.add_argument("venv", type=Path, help="Path to the virtualenv to prune.")
    parser.add_argument("--dry-run", action="store_true", help="Report what would be removed.")
    args = parser.parse_args()

    venv = args.venv.resolve()
    if not (venv / "pyvenv.cfg").is_file():
        raise SystemExit(f"{venv} does not look like a Python virtualenv.")

    files, dirs = prune_path(venv, dry_run=args.dry_run)
    mode = "Would remove" if args.dry_run else "Removed"
    print(f"{mode} {files} files and {dirs} directories from {venv}.")


if __name__ == "__main__":
    main()
