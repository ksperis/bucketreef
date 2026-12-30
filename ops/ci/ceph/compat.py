#!/usr/bin/env python3
"""Resolve pinned Ceph test images from the compatibility matrix.

The CI harness and the orchestration contract tests both read
ops/ci/ceph-compat.yml through this resolver so the matrix stays a single
source of truth. Requires PyYAML (a backend test requirement).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
COMPAT_PATH = ROOT / "ops/ci/ceph-compat.yml"


def releases() -> list[dict]:
    data = yaml.safe_load(COMPAT_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("ceph-compat.yml must declare schema: 1")
    found = data.get("releases")
    if not isinstance(found, list) or not found:
        raise ValueError("ceph-compat.yml must declare at least one release")
    versions: set[str] = set()
    for release in found:
        if not isinstance(release, dict):
            raise ValueError("each ceph-compat.yml release must be a mapping")
        for key in ("version", "codename", "image", "notes"):
            value = release.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"ceph-compat.yml release {release.get('version')!r} misses {key}")
        if "@" not in release["image"] or "sha256:" not in release["image"]:
            raise ValueError(f"ceph-compat.yml release {release['version']} image must pin a sha256 digest")
        if release["version"] in versions:
            raise ValueError(f"duplicate ceph-compat.yml release {release['version']}")
        versions.add(release["version"])
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("list", "image", "check"))
    parser.add_argument("version", nargs="?", help="release version for the image/check commands")
    args = parser.parse_args(argv)
    found = releases()
    if args.command == "list":
        for release in found:
            print(release["version"])
        return 0
    if not args.version:
        parser.error("a release version is required")
    match = next((release for release in found if release["version"] == args.version), None)
    if match is None:
        raise ValueError(f"unknown Ceph release {args.version!r}; known: {', '.join(r['version'] for r in found)}")
    print(match["image"] if args.command == "image" else match["codename"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)