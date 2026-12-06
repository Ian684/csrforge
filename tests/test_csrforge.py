"""Unit tests for csrforge."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from csrforge.bitmap import render_module_map, render_register_bitmap
from csrforge.cli import main
from csrforge.diff import diff_specs
from csrforge.gen_c import generate_c_header
from csrforge.gen_md import generate_markdown
from csrforge.gen_rust import generate_rust
from csrforge.gen_verilog import generate_testbench, generate_verilog
from csrforge.schema import ValidationError, load_spec, parse_spec_dict

EXAMPLE_JSON = Path(__file__).resolve().parent.parent / "examples" / "uart_csr.json"


def _minimal_spec(**overrides) -> dict:
    base = {
        "module": "demo",
        "base_addr": "0x1000",
        "registers": [
            {
                "name": "CFG",
                "offset": "0x00",
                "fields": [
                    {"name": "en", "bits": "0", "access": "RW", "reset": 1},
                ],
            }
        ],
    }
    base.update(overrides)
    return base


class SchemaValidationTests(unittest.TestCase):
    def test_load_example_json(self) -> None:
        spec = load_spec(EXAMPLE_JSON)
        self.assertEqual(spec.module, "uart")
        self.assertEqual(spec.base_addr, 0x40000000)
        self.assertEqual(len(spec.registers), 4)
        ctrl = spec.registers[0]
        self.assertEqual(ctrl.name, "CTRL")
        self.assertEqual(ctrl.reset_value, (27 << 8) | (1 << 2) | (1 << 1))

    def test_load_toml_spec(self) -> None:
        toml_text = """
module = "timer"
base_addr = "0x20000000"

[[registers]]
name = "CTRL"
offset = "0x00"
desc = "Timer control"

[[registers.fields]]
name = "enable"
bits = "0"
access = "RW"
reset = 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timer.toml"
            path.write_text(toml_text, encoding="utf-8")
            if sys.version_info >= (3, 11):
                spec = load_spec(path)
                self.assertEqual(spec.module, "timer")
                self.assertEqual(spec.registers[0].fields[0].name, "enable")
            else:
                with self.assertRaisesRegex(ValidationError, "Python 3.11"):
                    load_spec(path)

    def test_rejects_bit_overlap(self) -> None:
        raw = _minimal_spec(
            registers=[
                {
                    "name": "CFG",
                    "offset": "0x00",
                    "fields": [
                        {"name": "a", "bits": "3:0", "access": "RW"},
                        {"name": "b", "bits": "5:3", "access": "RW"},
                    ],
                }
            ]
        )
        with self.assertRaisesRegex(ValidationError, "Bit 3 overlap"):
            parse_spec_dict(raw)

    def test_rejects_unaligned_offset(self) -> None:
        raw = _minimal_spec(
            registers=[
                {
                    "name": "CFG",
                    "offset": "0x02",
                    "fields": [{"name": "en", "bits": "0", "access": "RW"}],
                }
            ]
        )
        with self.assertRaisesRegex(ValidationError, "4-byte aligned"):
            parse_spec_dict(raw)

    def test_rejects_duplicate_offset(self) -> None:
        raw = _minimal_spec(
            registers=[
                {
                    "name": "A",
                    "offset": "0x00",
                    "fields": [{"name": "x", "bits": "0", "access": "RW"}],
                },
                {
                    "name": "B",
                    "offset": 0,
                    "fields": [{"name": "y", "bits": "0", "access": "RW"}],
                },
            ]
        )
        with self.assertRaisesRegex(ValidationError, "offset conflict"):
            parse_spec_dict(raw)

    def test_rejects_reset_overflow(self) -> None:
        raw = _minimal_spec(
            registers=[
                {
                    "name": "CFG",
                    "offset": "0x00",
                    "fields": [
                        {"name": "mode", "bits": "1:0", "access": "RW", "reset": 4}
                    ],
                }
            ]
        )
        with self.assertRaisesRegex(ValidationError, "out of range"):
            parse_spec_dict(raw)

    def test_rejects_invalid_access_and_bits(self) -> None:
        bad_access = _minimal_spec(
            registers=[
                {
                    "name": "CFG",
                    "offset": "0x00",
                    "fields": [{"name": "en", "bits": "0", "access": "RWC"}],
                }
            ]
        )
        with self.assertRaisesRegex(ValidationError, "Invalid access"):
            parse_spec_dict(bad_access)

        bad_bits = _minimal_spec(
            registers=[
                {
                    "name": "CFG",
                    "offset": "0x00",
                    "fields": [{"name": "en", "bits": "2:5", "access": "RW"}],
                }
            ]
        )
        with self.assertRaisesRegex(ValidationError, "Invalid bit range"):
            parse_spec_dict(bad_bits)


class GeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = load_spec(EXAMPLE_JSON)

    def test_generate_verilog_local(self) -> None:
        v_src = generate_verilog(self.spec, bus="local")
        self.assertIn("module uart_csr #(", v_src)
        self.assertIn("localparam [ADDR_WIDTH-1:0] ADDR_CTRL = 12'h000;", v_src)
        self.assertIn("output reg  [7:0] ctrl_baud_div_q", v_src)
        self.assertIn("ctrl_baud_div_q <= 8'h1b;", v_src)
        self.assertIn("input  wire status_tx_busy_in", v_src)
        self.assertIn("output wire txdata_data_we", v_src)
        self.assertIn("input  wire irq_stat_tx_done_set", v_src)
        self.assertNotIn("ADDR_TXDATA:", v_src.split("case (addr)")[1])

    def test_generate_verilog_apb_and_axil(self) -> None:
        apb_src = generate_verilog(self.spec, bus="apb")
        self.assertIn("input  wire                  psel,", apb_src)
        self.assertIn("output reg  [31:0]           prdata,", apb_src)
        self.assertIn("wire apb_write = psel && penable && pwrite;", apb_src)

        axil_src = generate_verilog(self.spec, bus="axil")
        self.assertIn("input  wire [3:0]            s_axi_wstrb,", axil_src)
        self.assertIn("if (s_axi_wstrb[1]) ctrl_baud_div_q[0] <= s_axi_wdata[8];", axil_src)
        self.assertIn("s_axi_wstrb[0] & s_axi_wdata[0]", axil_src)

    def test_generate_testbench_all_buses(self) -> None:
        for bus in ("local", "apb", "axil"):
            tb_src = generate_testbench(self.spec, bus=bus)
            self.assertIn("module uart_csr_tb;", tb_src)
            self.assertIn("PASS: all CSR self-checks passed", tb_src)
            self.assertIn("irq_stat_tx_done_set", tb_src)

    def test_generate_c_and_rust(self) -> None:
        c_src = generate_c_header(self.spec)
        self.assertIn("#ifndef UART_REGS_H", c_src)
        self.assertIn("#define UART_BASE_ADDR 0x40000000UL", c_src)
        self.assertIn("#define UART_CTRL_BAUD_DIV_SHIFT 8U", c_src)
        self.assertIn("#define UART_CTRL_BAUD_DIV_MASK  0x0000FF00UL", c_src)

        rs_src = generate_rust(self.spec)
        self.assertIn("pub const UART_BASE_ADDR: usize = 0x40000000;", rs_src)
        self.assertIn("pub const fn get_baud_div(reg: u32) -> u32", rs_src)
        self.assertIn("pub const fn put_baud_div(reg: u32, val: u32) -> u32", rs_src)

    def test_generate_markdown_and_bitmap(self) -> None:
        md_src = generate_markdown(self.spec)
        self.assertIn("# `uart` Register Map", md_src)
        self.assertIn("| `0x0000` | [`CTRL`](#ctrl) | `0x00001B06` |", md_src)
        self.assertIn("baud_div (RW)", md_src)
        self.assertIn("RSVD", render_register_bitmap(self.spec.registers[0]))
        self.assertIn("Bit Utilization:", render_module_map(self.spec))


class DiffAndCliTests(unittest.TestCase):
    def test_diff_detects_breaking_and_non_breaking(self) -> None:
        old = parse_spec_dict(_minimal_spec())
        new = parse_spec_dict(
            {
                "module": "demo",
                "base_addr": "0x1000",
                "registers": [
                    {
                        "name": "CFG",
                        "offset": "0x04",
                        "fields": [
                            {"name": "en", "bits": "0", "access": "RO", "reset": 1},
                            {"name": "irq_en", "bits": "1", "access": "RW", "reset": 0},
                        ],
                    }
                ],
            }
        )
        items = diff_specs(old, new)
        severities = {i.severity for i in items}
        self.assertEqual(severities, {"BREAKING", "NON_BREAKING"})
        messages = "\n".join(i.message for i in items)
        self.assertIn("offset changed", messages)
        self.assertIn("access changed", messages)
        self.assertIn("added", messages)

    def test_cli_commands(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["check", str(EXAMPLE_JSON)]), 0)
            self.assertEqual(main(["map", str(EXAMPLE_JSON)]), 0)
        self.assertIn("OK: uart", buf.getvalue())
        self.assertIn("Bit Utilization:", buf.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_dir = tmp_path / "out"
            rc = main(
                [
                    "gen",
                    str(EXAMPLE_JSON),
                    "-o",
                    str(out_dir),
                    "--bus",
                    "axil",
                    "--tb",
                    "--rust",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "uart_csr.v").is_file())
            self.assertTrue((out_dir / "uart_csr_tb.v").is_file())
            self.assertTrue((out_dir / "uart_regs.h").is_file())
            self.assertTrue((out_dir / "uart_regs.rs").is_file())
            self.assertTrue((out_dir / "uart_regs.md").is_file())

            old_p = tmp_path / "old.json"
            new_p = tmp_path / "new.json"
            old_p.write_text(EXAMPLE_JSON.read_text(encoding="utf-8"), encoding="utf-8")
            new_p.write_text(
                EXAMPLE_JSON.read_text(encoding="utf-8").replace('"0x04"', '"0x10"'),
                encoding="utf-8",
            )
            diff_buf = io.StringIO()
            with redirect_stdout(diff_buf):
                strict_rc = main(["diff", str(old_p), str(new_p), "--strict"])
            self.assertEqual(strict_rc, 2)
            self.assertIn("[BREAKING]", diff_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
