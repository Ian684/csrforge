"""Semantic diff between two CSR specifications."""

from __future__ import annotations

from dataclasses import dataclass

from .schema import ModuleSpec, RegisterSpec


@dataclass(frozen=True)
class DiffItem:
    severity: str  # "BREAKING" | "NON_BREAKING"
    message: str


def _diff_register(old_reg: RegisterSpec, new_reg: RegisterSpec) -> list[DiffItem]:
    items: list[DiffItem] = []
    if old_reg.offset != new_reg.offset:
        items.append(
            DiffItem(
                "BREAKING",
                f"Register '{old_reg.name}' offset changed: "
                f"0x{old_reg.offset:04X} -> 0x{new_reg.offset:04X}",
            )
        )

    old_fields = {f.name: f for f in old_reg.fields}
    new_fields = {f.name: f for f in new_reg.fields}

    for name, old_f in old_fields.items():
        if name not in new_fields:
            items.append(
                DiffItem(
                    "BREAKING",
                    f"Field '{old_reg.name}.{name}' [{old_f.bits_label}] was removed",
                )
            )
            continue

        new_f = new_fields[name]
        if (old_f.msb, old_f.lsb) != (new_f.msb, new_f.lsb):
            items.append(
                DiffItem(
                    "BREAKING",
                    f"Field '{old_reg.name}.{name}' bit range moved: "
                    f"[{old_f.bits_label}] -> [{new_f.bits_label}]",
                )
            )
        if old_f.access != new_f.access:
            items.append(
                DiffItem(
                    "BREAKING",
                    f"Field '{old_reg.name}.{name}' access changed: "
                    f"{old_f.access} -> {new_f.access}",
                )
            )
        if old_f.reset != new_f.reset:
            items.append(
                DiffItem(
                    "NON_BREAKING",
                    f"Field '{old_reg.name}.{name}' reset changed: "
                    f"0x{old_f.reset:X} -> 0x{new_f.reset:X}",
                )
            )

    for name, new_f in new_fields.items():
        if name not in old_fields:
            items.append(
                DiffItem(
                    "NON_BREAKING",
                    f"Field '{new_reg.name}.{name}' [{new_f.bits_label}] ({new_f.access}) added",
                )
            )

    return items


def diff_specs(old: ModuleSpec, new: ModuleSpec) -> list[DiffItem]:
    """Compare two validated ModuleSpec objects and classify breaking vs non-breaking changes."""
    items: list[DiffItem] = []

    if old.base_addr != new.base_addr:
        items.append(
            DiffItem(
                "BREAKING",
                f"Base address changed: 0x{old.base_addr:08X} -> 0x{new.base_addr:08X}",
            )
        )

    old_regs = {r.name: r for r in old.registers}
    new_regs = {r.name: r for r in new.registers}

    for name, old_reg in old_regs.items():
        if name not in new_regs:
            items.append(
                DiffItem(
                    "BREAKING",
                    f"Register '{name}' (0x{old_reg.offset:04X}) was removed",
                )
            )
        else:
            items.extend(_diff_register(old_reg, new_regs[name]))

    for name, new_reg in new_regs.items():
        if name not in old_regs:
            items.append(
                DiffItem(
                    "NON_BREAKING",
                    f"Register '{name}' (0x{new_reg.offset:04X}) added",
                )
            )

    return items


def format_diff(items: list[DiffItem]) -> str:
    if not items:
        return "No register map changes detected."

    breaking = [i for i in items if i.severity == "BREAKING"]
    non_breaking = [i for i in items if i.severity == "NON_BREAKING"]
    lines = [
        f"Summary: {len(breaking)} breaking, {len(non_breaking)} non-breaking change(s)",
        "",
    ]
    for item in items:
        tag = "[BREAKING]" if item.severity == "BREAKING" else "[INFO]    "
        lines.append(f"  {tag} {item.message}")
    return "\n".join(lines)
