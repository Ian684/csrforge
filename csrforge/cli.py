"""Command-line interface for csrforge."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .bitmap import render_module_map
from .diff import diff_specs, format_diff
from .gen_c import generate_c_header
from .gen_md import generate_markdown
from .gen_rust import generate_rust
from .gen_verilog import VALID_BUSES, generate_testbench, generate_verilog
from .schema import ModuleSpec, ValidationError, load_spec


def _cmd_check(spec_path: Path) -> int:
    spec = load_spec(spec_path)
    total_fields = sum(len(reg.fields) for reg in spec.registers)
    print(
        f"OK: {spec.module} (base=0x{spec.base_addr:08X}, "
        f"{len(spec.registers)} registers, {total_fields} fields)"
    )
    return 0


def _cmd_map(spec_path: Path) -> int:
    spec = load_spec(spec_path)
    print(render_module_map(spec), end="")
    return 0


def _cmd_diff(old_path: Path, new_path: Path, strict: bool) -> int:
    old_spec = load_spec(old_path)
    new_spec = load_spec(new_path)
    items = diff_specs(old_spec, new_spec)
    print(format_diff(items))
    if strict and any(i.severity == "BREAKING" for i in items):
        return 2
    return 0


def generate_all(
    spec: ModuleSpec,
    out_dir: Path,
    bus: str = "local",
    include_tb: bool = False,
    include_rust: bool = False,
) -> list[Path]:
    """Write selected target outputs to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    mod_lower = spec.module.lower()

    outputs: list[tuple[Path, str]] = [
        (out_dir / f"{mod_lower}_csr.v", generate_verilog(spec, bus=bus)),
        (out_dir / f"{mod_lower}_regs.h", generate_c_header(spec)),
        (out_dir / f"{mod_lower}_regs.md", generate_markdown(spec)),
    ]
    if include_tb:
        outputs.append(
            (out_dir / f"{mod_lower}_csr_tb.v", generate_testbench(spec, bus=bus))
        )
    if include_rust:
        outputs.append((out_dir / f"{mod_lower}_regs.rs", generate_rust(spec)))

    written: list[Path] = []
    for path, content in outputs:
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


def _cmd_gen(
    spec_path: Path,
    out_dir: Path,
    bus: str,
    include_tb: bool,
    include_rust: bool,
) -> int:
    spec = load_spec(spec_path)
    written = generate_all(
        spec,
        out_dir,
        bus=bus,
        include_tb=include_tb,
        include_rust=include_rust,
    )
    for path in written:
        print(f"Generated: {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="csrforge",
        description="Validate CSR specs, visualize bitfields, diff revisions, and generate RTL/C/Rust/Docs.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_check = subparsers.add_parser("check", help="Validate a CSR spec file")
    p_check.add_argument("spec", type=Path, help="Path to .json or .toml CSR spec")

    p_map = subparsers.add_parser("map", help="Render 32-bit ASCII register layout")
    p_map.add_argument("spec", type=Path, help="Path to .json or .toml CSR spec")

    p_diff = subparsers.add_parser("diff", help="Compare two CSR specs for breaking changes")
    p_diff.add_argument("old_spec", type=Path, help="Baseline CSR spec")
    p_diff.add_argument("new_spec", type=Path, help="Updated CSR spec")
    p_diff.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 2 if any breaking change is detected",
    )

    p_gen = subparsers.add_parser("gen", help="Validate and generate target files")
    p_gen.add_argument("spec", type=Path, help="Path to .json or .toml CSR spec")
    p_gen.add_argument(
        "-o",
        "--out-dir",
        type=Path,
        default=Path("build"),
        help="Output directory (default: build)",
    )
    p_gen.add_argument(
        "--bus",
        choices=VALID_BUSES,
        default="local",
        help="RTL bus protocol: local, apb (APB3), or axil (AXI4-Lite)",
    )
    p_gen.add_argument(
        "--tb",
        action="store_true",
        help="Also generate a self-checking Verilog testbench (<module>_csr_tb.v)",
    )
    p_gen.add_argument(
        "--rust",
        action="store_true",
        help="Also generate a Rust MMIO header (<module>_regs.rs)",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return _cmd_check(args.spec)
        if args.command == "map":
            return _cmd_map(args.spec)
        if args.command == "diff":
            return _cmd_diff(args.old_spec, args.new_spec, args.strict)
        if args.command == "gen":
            return _cmd_gen(args.spec, args.out_dir, args.bus, args.tb, args.rust)
    except ValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
