#!/usr/bin/env python3
# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import argparse
import importlib.util
import inspect
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

APP_ROOT = Path("app")
PATTERNS = {
    "detail=str(exc)": "detail=str(exc)",
    "message=str(exc)": "message=str(exc)",
    "str(exc)": "str(exc)",
    "except Exception as exc": "except Exception as exc",
    "raise HTTPException": "raise HTTPException",
    "record_action": "record_action(",
}
ROUTE_RE = re.compile(r"@router\.(get|post|put|patch|delete)\(")
MUTATING_METHODS = {"post", "put", "patch", "delete"}
IGNORED_METHODS = {"HEAD", "OPTIONS"}
# FastAPI lazy router inclusion (0.14x): include_router appends _IncludedRouter
# branches whose effective_candidates() flatten to _EffectiveRouteContext entries.
_INCLUDED_ROUTER = "_IncludedRouter"
_EFFECTIVE_ROUTE = "_EffectiveRouteContext"


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8", errors="ignore").splitlines())


def _tracked_python_files(root: Path) -> list[Path] | None:
    """Tracked sources only; None when git is unavailable."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--", "."],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    files = []
    for rel in result.stdout.decode("utf-8", "ignore").split("\0"):
        if not rel.endswith(".py"):
            continue
        candidate = root / rel
        if candidate.is_file():
            files.append(candidate)
    return sorted(files)


def _python_files(root: Path) -> list[Path]:
    tracked = _tracked_python_files(root)
    if tracked is not None:
        return tracked
    return sorted(path for path in root.rglob("*.py") if path.is_file())


def _top_level_counts(app_root: Path) -> list[tuple[str, int, int]]:
    grouped: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for path in _python_files(app_root):
        rel = path.relative_to(app_root)
        top_level = rel.parts[0] if len(rel.parts) > 1 else rel.name
        grouped[top_level][0] += 1
        grouped[top_level][1] += _line_count(path)
    return sorted(
        ((name, counts[0], counts[1]) for name, counts in grouped.items()),
        key=lambda row: (-row[2], row[0]),
    )


def _largest_files(app_root: Path, *, limit: int) -> list[tuple[int, Path]]:
    return sorted(
        ((_line_count(path), path) for path in _python_files(app_root)),
        key=lambda row: (-row[0], str(row[1])),
    )[:limit]


def _pattern_counts(app_root: Path) -> list[tuple[str, int, int, list[tuple[int, Path]]]]:
    rows: list[tuple[str, int, int, list[tuple[int, Path]]]] = []
    for label, pattern in PATTERNS.items():
        per_file: list[tuple[int, Path]] = []
        for path in _python_files(app_root):
            count = path.read_text(encoding="utf-8", errors="ignore").count(pattern)
            if count:
                per_file.append((count, path))
        rows.append((label, sum(count for count, _ in per_file), len(per_file), sorted(per_file, reverse=True)[:10]))
    return rows


def _db_api_overlaps(app_root: Path) -> list[str]:
    db_dir = app_root / "db"
    models_dir = app_root / "models"
    stems: dict[str, set[str]] = defaultdict(set)
    for base, label in ((db_dir, "db"), (models_dir, "models")):
        if not base.exists():
            continue
        for path in sorted(base.glob("*.py")):
            if path.name == "__init__.py":
                continue
            stems[path.stem].add(label)
    return [stem for stem, labels in sorted(stems.items()) if labels == {"db", "models"}]


def _source_label(endpoint: object, backend_root: Path) -> str:
    try:
        source = Path(inspect.getfile(endpoint)).resolve()
        return str(source.relative_to(backend_root))
    except (TypeError, ValueError, OSError):
        return str(getattr(endpoint, "__module__", "unknown") or "unknown")


def _mounted_route_inventory(backend_root: Path) -> dict | None:
    """Count the operations the FastAPI app actually mounts.

    Lazy router inclusion is flattened so secondary routers (for example
    ``bootstrap_router``, ``workspace_access_router``, ``managed_access_router``)
    and nested includes are attributed to their source file. Returns None when
    the application cannot be imported in this environment.
    """
    try:
        backend_str = str(backend_root)
        if backend_str not in sys.path:
            sys.path.insert(0, backend_str)
        import app.main as main_module

        app_routes = list(main_module.app.routes)
    except Exception:
        return None

    per_file: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    method_totals: Counter[str] = Counter()

    def record(path_value: object, methods: object, endpoint: object) -> None:
        if not isinstance(path_value, str) or not path_value:
            return
        usable = {
            method
            for method in (methods or set())
            if str(method).upper() not in IGNORED_METHODS
        }
        if not usable:
            return
        label = _source_label(endpoint, backend_root)
        for method in usable:
            upper = str(method).upper()
            method_totals[upper] += 1
            per_file[label][0] += 1
            if upper in {"POST", "PUT", "PATCH", "DELETE"}:
                per_file[label][1] += 1

    def walk(routes: list) -> None:
        for route in routes:
            name = type(route).__name__
            if name == _INCLUDED_ROUTER:
                walk(route.effective_candidates())
            elif name == _EFFECTIVE_ROUTE:
                endpoint = getattr(route, "endpoint", None)
                if endpoint is None:
                    endpoint = getattr(getattr(route, "original_route", None), "endpoint", None)
                record(getattr(route, "path", None), getattr(route, "methods", None), endpoint)
            elif name == "APIRoute":
                record(route.path, route.methods, route.endpoint)
            # Plain starlette routes are the FastAPI docs surface; mounts and
            # websockets are not API operations.

    try:
        walk(app_routes)
    except Exception:
        return None

    return {
        "per_file": sorted(
            ((label, counts[0], counts[1]) for label, counts in per_file.items()),
            key=lambda row: (-row[2], -row[1], row[0]),
        ),
        "method_totals": dict(method_totals),
        "total": sum(method_totals.values()),
    }


def _lexical_route_matrix(app_root: Path) -> list[tuple[Path, int, int, int]]:
    rows: list[tuple[Path, int, int, int]] = []
    routers_dir = app_root / "routers"
    for path in _python_files(routers_dir):
        text = path.read_text(encoding="utf-8", errors="ignore")
        methods = ROUTE_RE.findall(text)
        if not methods:
            continue
        mutating = sum(1 for method in methods if method in MUTATING_METHODS)
        rows.append((path, len(methods), mutating, text.count("record_action(")))
    return sorted(rows, key=lambda row: (-row[2], -row[1], str(row[0])))


def _sensitive_contract_summary(backend_root: Path) -> str:
    """Reuse the CI-enforced Admin guard contract instead of recounting it."""
    try:
        matrix_path = Path(__file__).resolve().parent / "backend_sensitive_route_matrix.py"
        spec = importlib.util.spec_from_file_location("backend_sensitive_route_matrix", matrix_path)
        if spec is None or spec.loader is None:
            raise ImportError("cannot load backend_sensitive_route_matrix")
        matrix = importlib.util.module_from_spec(spec)
        # Register before exec: the matrix module defines a dataclass whose
        # field resolution looks the module up in sys.modules.
        sys.modules[spec.name] = matrix
        spec.loader.exec_module(matrix)
        rows = matrix.collect_rows(backend_root)
        errors = matrix.validation_errors(backend_root, rows)
        return (
            f"- Admin sensitive-route contract: {len(rows)} Admin mutating routes, "
            f"{len(errors)} contract errors "
            "(authoritative source: `backend_sensitive_route_matrix.py --check`, enforced in CI)."
        )
    except Exception:
        return (
            "- Admin sensitive-route contract: see "
            "`backend/scripts/backend_sensitive_route_matrix.py --check` (CI-enforced)."
        )


def render_markdown(backend_root: Path, *, largest_limit: int) -> str:
    app_root = backend_root / APP_ROOT
    app_files = _python_files(app_root)
    total_lines = sum(_line_count(path) for path in app_files)
    tracked = _tracked_python_files(app_root) is not None
    lines: list[str] = [
        "# Backend refactor inventory",
        "",
        f"- Backend root: `{backend_root}`",
        f"- File enumeration: {'git-tracked files' if tracked else 'filesystem walk (fallback; git unavailable)'}",
        f"- Python files under `app`: {len(app_files)}",
        f"- Lines under `app`: {total_lines}",
        "",
        "## Top-level size",
        "",
        "| Area | Files | Lines |",
        "| --- | ---: | ---: |",
    ]
    for area, file_count, line_count in _top_level_counts(app_root):
        lines.append(f"| `{area}` | {file_count} | {line_count} |")

    lines.extend(["", "## Largest files", "", "| Lines | File |", "| ---: | --- |"])
    for line_count, path in _largest_files(app_root, limit=largest_limit):
        lines.append(f"| {line_count} | `{path.relative_to(backend_root)}` |")

    lines.extend(
        [
            "",
            "## Refactor and hardening signals",
            "",
            "_Purely lexical string counters over the tracked sources; indicative for",
            "planning, not an audit or contract measurement._",
            "",
            "| Signal | Occurrences | Files | Top files |",
            "| --- | ---: | ---: | --- |",
        ]
    )
    for label, total, file_count, top_files in _pattern_counts(app_root):
        top = ", ".join(f"`{path.relative_to(backend_root)}` ({count})" for count, path in top_files[:5])
        lines.append(f"| `{label}` | {total} | {file_count} | {top} |")

    overlaps = _db_api_overlaps(app_root)
    lines.extend(
        [
            "",
            "## DB/API model filename overlaps",
            "",
            f"- Count: {len(overlaps)}",
            f"- Names: {', '.join(f'`{name}`' for name in overlaps) if overlaps else 'none'}",
            "",
            "## Router mutation/audit matrix",
            "",
        ]
    )
    lines.append(_sensitive_contract_summary(backend_root))
    lines.append("")

    mounted = _mounted_route_inventory(backend_root)
    if mounted is None:
        lines.extend(
            [
                "Mounted-route enumeration unavailable in this environment; the lexical",
                "table below is indicative and misses secondary routers.",
                "",
            ]
        )
    else:
        method_summary = " · ".join(
            f"{method} {count}" for method, count in sorted(mounted["method_totals"].items())
        )
        lines.extend(
            [
                "### Mounted FastAPI operations (authoritative)",
                "",
                f"- Mounted API operations: {mounted['total']} ({method_summary})",
                "- Lazy router inclusion flattened; secondary routers and nested includes",
                "  are attributed to their source file. The FastAPI docs surface is excluded.",
                "",
                "| File | Mounted routes | Mutating |",
                "| --- | ---: | ---: |",
            ]
        )
        for label, route_count, mutating_count in mounted["per_file"][:40]:
            lines.append(f"| `{label}` | {route_count} | {mutating_count} |")
        lines.append("")

    lines.extend(
        [
            "### Lexical `@router.<method>` decorators (indicative)",
            "",
            "_Misses decorators on secondary routers (for example `bootstrap_router`);",
            "the mounted table above is the authoritative count. `record_action` counts",
            "are lexical and miss shared audit helpers._",
            "",
            "| File | Routes | Mutating routes | `record_action` calls |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for path, route_count, mutating_count, audit_count in _lexical_route_matrix(app_root)[:40]:
        lines.append(f"| `{path.relative_to(backend_root)}` | {route_count} | {mutating_count} | {audit_count} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Print a Markdown inventory for backend refactor planning.")
    parser.add_argument("--backend-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--largest-limit", type=int, default=20)
    args = parser.parse_args()
    print(render_markdown(args.backend_root.resolve(), largest_limit=args.largest_limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())