"""Register map parsing and static validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

VALID_ACCESS = ("RW", "RO", "WO", "W1C")
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_BITS_RANGE_RE = re.compile(r"^\s*(\d+)\s*:\s*(\d+)\s*$")
_BITS_SINGLE_RE = re.compile(r"^\s*(\d+)\s*$")


class ValidationError(ValueError):
    """Raised when a register specification fails schema or semantic checks."""


@dataclass(frozen=True)
class FieldSpec:
    name: str
    msb: int
    lsb: int
    access: str
    reset: int = 0
    desc: str = ""

    @property
    def width(self) -> int:
        return self.msb - self.lsb + 1

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lsb

    @property
    def bits_label(self) -> str:
        return f"{self.msb}" if self.msb == self.lsb else f"{self.msb}:{self.lsb}"


@dataclass(frozen=True)
class RegisterSpec:
    name: str
    offset: int
    fields: tuple[FieldSpec, ...]
    desc: str = ""

    @property
    def reset_value(self) -> int:
        value = 0
        for field in self.fields:
            value |= (field.reset & ((1 << field.width) - 1)) << field.lsb
        return value


@dataclass(frozen=True)
class ModuleSpec:
    module: str
    base_addr: int
    data_width: int
    registers: tuple[RegisterSpec, ...]


def _parse_int(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise ValidationError(f"{label} must be an integer, got boolean {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip(), 0)
        except ValueError as exc:
            raise ValidationError(f"{label} is not a valid integer: {value!r}") from exc
    raise ValidationError(f"{label} must be an integer or hex string, got {type(value).__name__}")


def _validate_ident(name: Any, label: str) -> str:
    if not isinstance(name, str) or not _IDENT_RE.match(name):
        raise ValidationError(
            f"{label} must match ^[A-Za-z_][A-Za-z0-9_]*$, got {name!r}"
        )
    return name


def _parse_bits(raw_bits: Any, label: str) -> tuple[int, int]:
    if isinstance(raw_bits, int) and not isinstance(raw_bits, bool):
        return raw_bits, raw_bits
    if isinstance(raw_bits, list):
        if len(raw_bits) == 1:
            bit = _parse_int(raw_bits[0], label)
            return bit, bit
        if len(raw_bits) == 2:
            msb = _parse_int(raw_bits[0], f"{label}[0]")
            lsb = _parse_int(raw_bits[1], f"{label}[1]")
            return msb, lsb
        raise ValidationError(f"{label} list must have 1 or 2 elements, got {raw_bits!r}")
    if isinstance(raw_bits, str):
        m_range = _BITS_RANGE_RE.match(raw_bits)
        if m_range:
            return int(m_range.group(1)), int(m_range.group(2))
        m_single = _BITS_SINGLE_RE.match(raw_bits)
        if m_single:
            bit = int(m_single.group(1))
            return bit, bit
    raise ValidationError(f"{label} must be 'msb:lsb', 'bit', or [msb, lsb], got {raw_bits!r}")


def parse_spec_dict(data: Any) -> ModuleSpec:
    """Parse and validate a raw dictionary loaded from JSON or TOML."""
    if not isinstance(data, dict):
        raise ValidationError("Top-level specification must be an object/table")

    module_name = _validate_ident(data.get("module"), "module")
    data_width = _parse_int(data.get("data_width", 32), "data_width")
    if data_width != 32:
        raise ValidationError(f"Only 32-bit data_width is supported in MVP, got {data_width}")

    base_addr = _parse_int(data.get("base_addr", 0), "base_addr")
    if base_addr < 0 or base_addr % 4 != 0:
        raise ValidationError(f"base_addr must be non-negative and 4-byte aligned, got {hex(base_addr)}")

    raw_regs = data.get("registers")
    if not isinstance(raw_regs, list) or not raw_regs:
        raise ValidationError("registers must be a non-empty list")

    seen_reg_names: set[str] = set()
    seen_offsets: dict[int, str] = {}
    registers: list[RegisterSpec] = []

    for idx, raw_reg in enumerate(raw_regs):
        if not isinstance(raw_reg, dict):
            raise ValidationError(f"registers[{idx}] must be an object/table")

        reg_name = _validate_ident(raw_reg.get("name"), f"registers[{idx}].name")
        reg_key = reg_name.lower()
        if reg_key in seen_reg_names:
            raise ValidationError(f"Duplicate register name (case-insensitive): {reg_name}")
        seen_reg_names.add(reg_key)

        if "offset" not in raw_reg:
            raise ValidationError(f"Register {reg_name!r} is missing required 'offset'")
        offset = _parse_int(raw_reg["offset"], f"{reg_name}.offset")
        if offset < 0 or offset % 4 != 0:
            raise ValidationError(
                f"Register {reg_name!r} offset must be non-negative and 4-byte aligned, got {hex(offset)}"
            )
        if offset in seen_offsets:
            raise ValidationError(
                f"Address offset conflict at {hex(offset)} between {seen_offsets[offset]!r} and {reg_name!r}"
            )
        seen_offsets[offset] = reg_name

        raw_fields = raw_reg.get("fields")
        if not isinstance(raw_fields, list) or not raw_fields:
            raise ValidationError(f"Register {reg_name!r} must define a non-empty 'fields' list")

        seen_field_names: set[str] = set()
        used_bits: dict[int, str] = {}
        fields: list[FieldSpec] = []

        for f_idx, raw_field in enumerate(raw_fields):
            if not isinstance(raw_field, dict):
                raise ValidationError(f"{reg_name}.fields[{f_idx}] must be an object/table")

            field_name = _validate_ident(raw_field.get("name"), f"{reg_name}.fields[{f_idx}].name")
            field_key = field_name.lower()
            if field_key in seen_field_names:
                raise ValidationError(
                    f"Duplicate field name {field_name!r} in register {reg_name!r}"
                )
            seen_field_names.add(field_key)

            if "bits" not in raw_field:
                raise ValidationError(f"Field {reg_name}.{field_name} is missing 'bits'")
            msb, lsb = _parse_bits(raw_field["bits"], f"{reg_name}.{field_name}.bits")
            if lsb < 0 or msb >= data_width or msb < lsb:
                raise ValidationError(
                    f"Invalid bit range [{msb}:{lsb}] for {reg_name}.{field_name} (data_width={data_width})"
                )

            for bit in range(lsb, msb + 1):
                if bit in used_bits:
                    raise ValidationError(
                        f"Bit {bit} overlap in register {reg_name!r} between "
                        f"{used_bits[bit]!r} and {field_name!r}"
                    )
                used_bits[bit] = field_name

            raw_access = raw_field.get("access", "RW")
            if not isinstance(raw_access, str):
                raise ValidationError(f"{reg_name}.{field_name}.access must be a string")
            access = raw_access.strip().upper()
            if access not in VALID_ACCESS:
                raise ValidationError(
                    f"Invalid access {raw_access!r} for {reg_name}.{field_name}; expected one of {VALID_ACCESS}"
                )

            width = msb - lsb + 1
            reset = _parse_int(raw_field.get("reset", 0), f"{reg_name}.{field_name}.reset")
            if reset < 0 or reset >= (1 << width):
                raise ValidationError(
                    f"Reset value {reset} out of range for {width}-bit field {reg_name}.{field_name}"
                )

            desc = raw_field.get("desc", "")
            if not isinstance(desc, str):
                raise ValidationError(f"{reg_name}.{field_name}.desc must be a string")

            fields.append(
                FieldSpec(
                    name=field_name,
                    msb=msb,
                    lsb=lsb,
                    access=access,
                    reset=reset,
                    desc=desc,
                )
            )

        fields.sort(key=lambda f: f.msb, reverse=True)
        reg_desc = raw_reg.get("desc", "")
        if not isinstance(reg_desc, str):
            raise ValidationError(f"{reg_name}.desc must be a string")

        registers.append(
            RegisterSpec(
                name=reg_name,
                offset=offset,
                fields=tuple(fields),
                desc=reg_desc,
            )
        )

    registers.sort(key=lambda r: r.offset)
    return ModuleSpec(
        module=module_name,
        base_addr=base_addr,
        data_width=data_width,
        registers=tuple(registers),
    )


def load_spec(path: Path) -> ModuleSpec:
    """Load and validate a JSON or TOML register specification file."""
    if not path.exists():
        raise ValidationError(f"Specification file not found: {path}")

    suffix = path.suffix.lower()
    raw_bytes = path.read_bytes()

    if suffix == ".json":
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"Failed to parse JSON {path}: {exc}") from exc
    elif suffix == ".toml":
        if tomllib is None:
            raise ValidationError("TOML input requires Python 3.11+ (tomllib)")
        try:
            data = tomllib.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise ValidationError(f"Failed to parse TOML {path}: {exc}") from exc
    else:
        raise ValidationError(f"Unsupported spec extension {suffix!r}; use .json or .toml")

    return parse_spec_dict(data)
