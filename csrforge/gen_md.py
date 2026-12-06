"""Markdown register specification generator."""

from __future__ import annotations

from .bitmap import render_register_bitmap
from .schema import ModuleSpec


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def generate_markdown(spec: ModuleSpec) -> str:
    """Render a Markdown register map reference document with bit-lane diagrams."""
    lines: list[str] = [
        f"# `{spec.module}` Register Map",
        "",
        f"- **Base Address**: `0x{spec.base_addr:08X}`",
        f"- **Data Width**: `{spec.data_width}`-bit",
        "",
        "## Register Summary",
        "",
        "| Offset | Register | Reset | Description |",
        "| --- | --- | --- | --- |",
    ]

    for reg in spec.registers:
        desc = _escape_md(reg.desc) if reg.desc else "—"
        lines.append(
            f"| `0x{reg.offset:04X}` | [`{reg.name}`](#{reg.name.lower()}) | "
            f"`0x{reg.reset_value:08X}` | {desc} |"
        )

    lines.append("")
    lines.append("## Register Details")
    lines.append("")

    for reg in spec.registers:
        lines.append(f"### {reg.name}")
        lines.append("")
        lines.append(f"- **Offset**: `0x{reg.offset:04X}`")
        lines.append(f"- **Reset Value**: `0x{reg.reset_value:08X}`")
        if reg.desc:
            lines.append(f"- **Description**: {_escape_md(reg.desc)}")
        lines.append("")
        lines.append("```text")
        lines.append(render_register_bitmap(reg, spec.data_width))
        lines.append("```")
        lines.append("")
        lines.append("| Bits | Field | Access | Reset | Description |")
        lines.append("| --- | --- | --- | --- | --- |")
        for field in reg.fields:
            f_desc = _escape_md(field.desc) if field.desc else "—"
            lines.append(
                f"| `{field.bits_label}` | `{field.name}` | `{field.access}` | "
                f"`0x{field.reset:X}` | {f_desc} |"
            )
        lines.append("")

    return "\n".join(lines)
