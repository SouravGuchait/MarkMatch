#!/usr/bin/env python3
"""Render policy source files or check committed output for drift."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from policy_lib import load_params, render


class RenderArguments(argparse.Namespace):
    src: str = "data/policies/src"
    out: str = "data/policies"
    params: str = "config/policy_parameters.yaml"
    check: bool = False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", default="data/policies/src")
    parser.add_argument("--out", default="data/policies")
    parser.add_argument("--params", default="config/policy_parameters.yaml")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv, namespace=RenderArguments())
    params = load_params(Path(args.params))
    source_dir = Path(args.src)
    output_dir = Path(args.out)
    drift: list[str] = []
    for source in sorted(source_dir.glob("POL-*.md")):
        rendered = render(source.read_text(encoding="utf-8"), params)
        target = output_dir / source.name
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8") != rendered:
                drift.append(source.name)
        else:
            target.write_text(rendered, encoding="utf-8")
    if drift:
        print("DRIFT:", ", ".join(drift))
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
