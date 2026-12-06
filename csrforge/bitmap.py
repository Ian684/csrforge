"""ASCII 32-bit register bit-field layout renderer."""

from __future__ import annotations

from .schema import FieldSpec, ModuleSpec, RegisterSpec


def _segments_for_register(reg: RegisterSpec, data_width: int = 32) -> list[tuple[int, int, FieldSpec | None]]:
    """Return contiguous MSB->LSB segments covering [data_width-1:0]."""
    sorted_fields = sorted(reg.fields, key=lambda f: f.msb, reverse=True)
    segments: list[tuple[int, int, FieldSpec | None]] = []
    cursor = data_width - 1

    for field in sorted_fields:
        if field.msb < cursor:
            segments.append((cursor, field.msb + 1, None))
        segments.append((field.msb, field.lsb, field))
        cursor = field.lsb - 1

    if cursor >= 0:
        segments.append((cursor, 0, None))
    return segments


def render_register_bitmap(reg: RegisterSpec, data_width: int = 32) -> str:
    """Render an ASCII box diagram showing all defined and reserved bit lanes."""
    segments = _segments_for_register(reg, data_width)
    cells: list[tuple[str, str]] = []

    for msb, lsb, field in segments:
        bit_hdr = f"{msb}" if msb == lsb else f"{msb}:{lsb}"
        if field is None:
            body = "RSVD"
        else:
            body = f"{field.name} ({field.access})"
        cell_w = max(len(bit_hdr), len(body)) + 2
        cells.append((bit_hdr.center(cell_w), body.center(cell_w)))

    border = "+" + "+".join("-" * len(hdr) for hdr, _ in cells) + "+"
    hdr_row = "|" + "|".join(hdr for hdr, _ in cells) + "|"
    body_row = "|" + "|".join(body for _, body in cells) + "|"
    return "\n".join([border, hdr_row, border, body_row, border])


def render_module_map(spec: ModuleSpec) -> str:
    """Render a full terminal-friendly register map overview for all registers."""
    total_bits = spec.data_width * len(spec.registers)
    used_bits = sum(f.width for reg in spec.registers for f in reg.fields)
    util_pct = (used_bits / total_bits) * 100.0 if total_bits else 0.0

    lines: list[str] = [
        f"Module: {spec.module} | Base: 0x{spec.base_addr:08X} | "
        f"Registers: {len(spec.registers)} | Bit Utilization: {used_bits}/{total_bits} ({util_pct:.1f}%)",
        "",
    ]
    for reg in spec.registers:
        desc = f" — {reg.desc}" if reg.desc else ""
        lines.append(
            f"[0x{reg.offset:04X}] {reg.name} (reset=0x{reg.reset_value:08X}){desc}"
        )
        lines.append(render_register_bitmap(reg, spec.data_width))
        lines.append("")
    return "\n".join(lines)
