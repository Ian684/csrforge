<!-- banner:start -->
<p align="center"><img src="docs/images/banner.png" alt="csrforge" width="100%"></p>
<!-- banner:end -->

# csrforge

`csrforge` is a zero-dependency Python CLI for FPGA and SoC register map (CSR) engineering. From a single `.json` or `.toml` specification, it validates address alignment and bit-field boundaries, renders 32-bit visual bit-lane maps, audits revisions for breaking ABI changes, and generates synchronized hardware, firmware, and documentation targets.

## At a glance

![csrforge terminal demo](docs/images/demo.gif)

### Quick start

```sh
git clone https://github.com/Ian684/csrforge.git
cd csrforge

# 1. Validate spec (conflicts, alignment, reset overflow)
python -m csrforge check examples/uart_csr.json

# 2. Render 32-bit ASCII register layout & utilization
python -m csrforge map examples/uart_csr.json

# 3. Generate AXI4-Lite RTL + self-checking TB + C + Rust + Markdown
python -m csrforge gen examples/uart_csr.json -o build --bus axil --tb --rust

# 4. Audit spec revisions for breaking ABI changes (exit 2 on breaking)
python -m csrforge diff old_csr.json new_csr.json --strict
```

## Features

- **Strict static validation (`check`)**
  - Detects bit-range overlaps, out-of-bounds slices (`[31:0]`), duplicate/unaligned (`% 4 != 0`) offsets, invalid identifiers, and reset value overflows.
- **32-bit bit-lane visualizer (`map`)**
  - Prints ASCII bit-field boxes with reserved (`RSVD`) gaps, access modes, reset values, and overall bit utilization.
- **Multi-bus Verilog-2001 generator (`gen --bus local|apb|axil`)**
  - `local`: lightweight synchronous `wr_en` / `rd_en` slave
  - `apb`: AMBA APB3 slave (`psel`, `penable`, `pwrite`, `pready`, `pslverr`)
  - `axil`: AXI4-Lite slave with byte-strobe (`s_axi_wstrb`) support
  - Supports `RW`, `RO`, `WO` (with write-enable pulse `_we`), and `W1C` (write-1-to-clear with hardware `_set`).
- **Self-checking Verilog testbench (`--tb`)**
  - Generates `<module>_csr_tb.v` matching the selected bus protocol to verify reset values, `RW` write/readback, and `W1C` set/clear behavior.
- **Firmware & documentation targets**
  - C/C++ header (`<module>_regs.h`) with base address, offsets, shifts, masks, and reset macros.
  - Rust MMIO module (`<module>_regs.rs` via `--rust`) with `const fn get_*` / `put_*` bitfield helpers.
  - Markdown datasheet (`<module>_regs.md`) with summary table, ASCII bit-lane diagrams, and field tables.
- **Breaking-change diff auditor (`diff`)**
  - Flags removed registers/fields, offset shifts, bit-range moves, and access changes as `[BREAKING]` (returns exit code `2` with `--strict` for CI gating).

## Development

Requires Python 3.10 or later; the implementation uses only the Python standard library.

```sh
python -m unittest discover -s tests -v
python -m compileall -q csrforge tests
```

## License

Copyright © 2026 Ian684. Licensed under the MIT License; see [LICENSE](LICENSE).
