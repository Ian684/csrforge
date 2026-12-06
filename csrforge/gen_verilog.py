"""Synthesizable Verilog-2001 CSR module and self-checking testbench generator."""

from __future__ import annotations

from .schema import FieldSpec, ModuleSpec, RegisterSpec

VALID_BUSES = ("local", "apb", "axil")


def _port_range(width: int) -> str:
    return f"[{width - 1}:0] " if width > 1 else ""


def _signal_name(reg_name: str, field_name: str, suffix: str) -> str:
    return f"{reg_name.lower()}_{field_name.lower()}_{suffix}"


def _addr_width(spec: ModuleSpec) -> int:
    max_offset = max(reg.offset for reg in spec.registers)
    return max(12, max_offset.bit_length())


def _format_hex_literal(width: int, value: int) -> str:
    hex_digits = (width + 3) // 4
    return f"{width}'h{value:0{hex_digits}x}"


def _slice_expr(bus_sig: str, field: FieldSpec) -> str:
    if field.width == 1:
        return f"{bus_sig}[{field.lsb}]"
    return f"{bus_sig}[{field.msb}:{field.lsb}]"


def _hw_ports(spec: ModuleSpec) -> list[str]:
    ports: list[str] = []
    for reg in spec.registers:
        for field in reg.fields:
            rng = _port_range(field.width)
            if field.access == "RW":
                ports.append(f"    output reg  {rng}{_signal_name(reg.name, field.name, 'q')}")
            elif field.access == "WO":
                ports.append(f"    output reg  {rng}{_signal_name(reg.name, field.name, 'q')}")
                ports.append(f"    output wire {_signal_name(reg.name, field.name, 'we')}")
            elif field.access == "RO":
                ports.append(f"    input  wire {rng}{_signal_name(reg.name, field.name, 'in')}")
            elif field.access == "W1C":
                ports.append(f"    input  wire {rng}{_signal_name(reg.name, field.name, 'set')}")
                ports.append(f"    output reg  {rng}{_signal_name(reg.name, field.name, 'q')}")
    return ports


def _bus_ports(bus: str) -> list[str]:
    if bus == "local":
        return [
            "    input  wire                  clk,",
            "    input  wire                  rst_n,",
            "    input  wire                  wr_en,",
            "    input  wire                  rd_en,",
            "    input  wire [ADDR_WIDTH-1:0] addr,",
            "    input  wire [31:0]           wdata,",
            "    output reg  [31:0]           rdata,",
        ]
    if bus == "apb":
        return [
            "    input  wire                  pclk,",
            "    input  wire                  presetn,",
            "    input  wire                  psel,",
            "    input  wire                  penable,",
            "    input  wire                  pwrite,",
            "    input  wire [ADDR_WIDTH-1:0] paddr,",
            "    input  wire [31:0]           pwdata,",
            "    output reg  [31:0]           prdata,",
            "    output wire                  pready,",
            "    output wire                  pslverr,",
        ]
    if bus == "axil":
        return [
            "    input  wire                  aclk,",
            "    input  wire                  aresetn,",
            "    input  wire [ADDR_WIDTH-1:0] s_axi_awaddr,",
            "    input  wire                  s_axi_awvalid,",
            "    output wire                  s_axi_awready,",
            "    input  wire [31:0]           s_axi_wdata,",
            "    input  wire [3:0]            s_axi_wstrb,",
            "    input  wire                  s_axi_wvalid,",
            "    output wire                  s_axi_wready,",
            "    output reg  [1:0]            s_axi_bresp,",
            "    output reg                   s_axi_bvalid,",
            "    input  wire                  s_axi_bready,",
            "    input  wire [ADDR_WIDTH-1:0] s_axi_araddr,",
            "    input  wire                  s_axi_arvalid,",
            "    output wire                  s_axi_arready,",
            "    output reg  [31:0]           s_axi_rdata,",
            "    output reg  [1:0]            s_axi_rresp,",
            "    output reg                   s_axi_rvalid,",
            "    input  wire                  s_axi_rready,",
        ]
    raise ValueError(f"Unsupported bus type: {bus!r}")


def _emit_core_logic(
    spec: ModuleSpec,
    clk_sig: str,
    rst_sig: str,
    wr_cond_fn,
    wdata_sig: str,
    use_wstrb: bool,
    read_addr_sig: str,
    rdata_sig: str,
    rd_cond: str,
    registered_read: bool,
) -> list[str]:
    lines: list[str] = []

    # WO write strobes
    wo_assigns: list[str] = []
    for reg in spec.registers:
        for field in reg.fields:
            if field.access == "WO":
                we_sig = _signal_name(reg.name, field.name, "we")
                wo_assigns.append(f"    assign {we_sig} = {wr_cond_fn(reg)};")
    if wo_assigns:
        lines.extend(wo_assigns)
        lines.append("")

    # Sequential register write / reset / W1C
    has_seq = any(
        field.access in ("RW", "WO", "W1C")
        for reg in spec.registers
        for field in reg.fields
    )
    if has_seq:
        lines.append(f"    always @(posedge {clk_sig} or negedge {rst_sig}) begin")
        lines.append(f"        if (!{rst_sig}) begin")
        for reg in spec.registers:
            for field in reg.fields:
                if field.access in ("RW", "WO", "W1C"):
                    q_sig = _signal_name(reg.name, field.name, "q")
                    lines.append(
                        f"            {q_sig} <= {_format_hex_literal(field.width, field.reset)};"
                    )
        lines.append("        end else begin")
        for reg in spec.registers:
            wr_hit = wr_cond_fn(reg)
            for field in reg.fields:
                q_sig = _signal_name(reg.name, field.name, "q")
                if field.access in ("RW", "WO"):
                    lines.append(f"            if ({wr_hit}) begin")
                    if use_wstrb:
                        for b in range(field.lsb, field.msb + 1):
                            byte_idx = b // 8
                            lines.append(
                                f"                if (s_axi_wstrb[{byte_idx}]) "
                                f"{q_sig if field.width == 1 else f'{q_sig}[{b - field.lsb}]'} <= {wdata_sig}[{b}];"
                            )
                    else:
                        lines.append(f"                {q_sig} <= {_slice_expr(wdata_sig, field)};")
                    lines.append("            end")
                elif field.access == "W1C":
                    set_sig = _signal_name(reg.name, field.name, "set")
                    zero_lit = _format_hex_literal(field.width, 0)
                    if use_wstrb:
                        clr_terms: list[str] = []
                        for b in range(field.lsb, field.msb + 1):
                            byte_idx = b // 8
                            clr_terms.append(f"(s_axi_wstrb[{byte_idx}] & {wdata_sig}[{b}])")
                        clr_expr = (
                            clr_terms[0]
                            if len(clr_terms) == 1
                            else "{" + ", ".join(reversed(clr_terms)) + "}"
                        )
                    else:
                        clr_expr = _slice_expr(wdata_sig, field)
                    lines.append(
                        f"            {q_sig} <= ({q_sig} & ~(({wr_hit}) ? "
                        f"{clr_expr} : {zero_lit})) | {set_sig};"
                    )
        lines.append("        end")
        lines.append("    end")
        lines.append("")

    # Readback mux
    if registered_read:
        lines.append(f"    always @(*) begin")
        lines.append(f"        {rdata_sig} = 32'h00000000;")
        lines.append(f"        if ({rd_cond}) begin")
        lines.append(f"            case ({read_addr_sig})")
    else:
        lines.append("    always @(*) begin")
        lines.append(f"        {rdata_sig} = 32'h00000000;")
        lines.append(f"        if ({rd_cond}) begin")
        lines.append(f"            case ({read_addr_sig})")

    for reg in spec.registers:
        readable = [f for f in reg.fields if f.access in ("RW", "RO", "W1C")]
        if not readable:
            continue
        lines.append(f"                ADDR_{reg.name.upper()}: begin")
        for field in readable:
            src_suffix = "in" if field.access == "RO" else "q"
            src_sig = _signal_name(reg.name, field.name, src_suffix)
            lines.append(f"                    {_slice_expr(rdata_sig, field)} = {src_sig};")
        lines.append("                end")
    lines.append(f"                default: {rdata_sig} = 32'h00000000;")
    lines.append("            endcase")
    lines.append("        end")
    lines.append("    end")
    return lines


def generate_verilog(spec: ModuleSpec, bus: str = "local") -> str:
    """Render a synthesizable Verilog-2001 CSR slave module."""
    if bus not in VALID_BUSES:
        raise ValueError(f"Unsupported bus {bus!r}; expected one of {VALID_BUSES}")

    addr_w = _addr_width(spec)
    mod_name = f"{spec.module.lower()}_csr"
    lines: list[str] = [
        "// Auto-generated by csrforge. Do not edit manually.",
        f"// Module: {spec.module} | Bus: {bus.upper()} | Base: 0x{spec.base_addr:08X}",
        "",
        f"module {mod_name} #(",
        f"    parameter ADDR_WIDTH = {addr_w}",
        ") (",
    ]
    lines.extend(_bus_ports(bus))

    hw_ports = _hw_ports(spec)
    for i, port in enumerate(hw_ports):
        comma = "," if i < len(hw_ports) - 1 else ""
        lines.append(f"{port}{comma}")

    lines.append(");")
    lines.append("")

    for reg in spec.registers:
        lines.append(
            f"    localparam [ADDR_WIDTH-1:0] ADDR_{reg.name.upper()} = "
            f"{_format_hex_literal(addr_w, reg.offset)};"
        )
    lines.append("")

    if bus == "local":
        lines.extend(
            _emit_core_logic(
                spec=spec,
                clk_sig="clk",
                rst_sig="rst_n",
                wr_cond_fn=lambda r: f"wr_en && (addr == ADDR_{r.name.upper()})",
                wdata_sig="wdata",
                use_wstrb=False,
                read_addr_sig="addr",
                rdata_sig="rdata",
                rd_cond="rd_en",
                registered_read=False,
            )
        )
    elif bus == "apb":
        lines.extend(
            [
                "    wire apb_write = psel && penable && pwrite;",
                "    wire apb_read  = psel && !pwrite;",
                "    assign pready  = 1'b1;",
                "    assign pslverr = 1'b0;",
                "",
            ]
        )
        lines.extend(
            _emit_core_logic(
                spec=spec,
                clk_sig="pclk",
                rst_sig="presetn",
                wr_cond_fn=lambda r: f"apb_write && (paddr == ADDR_{r.name.upper()})",
                wdata_sig="pwdata",
                use_wstrb=False,
                read_addr_sig="paddr",
                rdata_sig="prdata",
                rd_cond="apb_read",
                registered_read=False,
            )
        )
    elif bus == "axil":
        lines.extend(
            [
                "    wire axi_wr_fire = s_axi_awvalid && s_axi_wvalid && !s_axi_bvalid;",
                "    wire axi_rd_fire = s_axi_arvalid && !s_axi_rvalid;",
                "    reg [31:0] rdata_mux;",
                "",
                "    assign s_axi_awready = axi_wr_fire;",
                "    assign s_axi_wready  = axi_wr_fire;",
                "    assign s_axi_arready = axi_rd_fire;",
                "",
                "    always @(posedge aclk or negedge aresetn) begin",
                "        if (!aresetn) begin",
                "            s_axi_bvalid <= 1'b0;",
                "            s_axi_bresp  <= 2'b00;",
                "            s_axi_rvalid <= 1'b0;",
                "            s_axi_rresp  <= 2'b00;",
                "            s_axi_rdata  <= 32'h00000000;",
                "        end else begin",
                "            if (axi_wr_fire) begin",
                "                s_axi_bvalid <= 1'b1;",
                "                s_axi_bresp  <= 2'b00;",
                "            end else if (s_axi_bvalid && s_axi_bready) begin",
                "                s_axi_bvalid <= 1'b0;",
                "            end",
                "            if (axi_rd_fire) begin",
                "                s_axi_rvalid <= 1'b1;",
                "                s_axi_rresp  <= 2'b00;",
                "                s_axi_rdata  <= rdata_mux;",
                "            end else if (s_axi_rvalid && s_axi_rready) begin",
                "                s_axi_rvalid <= 1'b0;",
                "            end",
                "        end",
                "    end",
                "",
            ]
        )
        lines.extend(
            _emit_core_logic(
                spec=spec,
                clk_sig="aclk",
                rst_sig="aresetn",
                wr_cond_fn=lambda r: f"axi_wr_fire && (s_axi_awaddr == ADDR_{r.name.upper()})",
                wdata_sig="s_axi_wdata",
                use_wstrb=True,
                read_addr_sig="s_axi_araddr",
                rdata_sig="rdata_mux",
                rd_cond="axi_rd_fire",
                registered_read=False,
            )
        )

    lines.append("")
    lines.append("endmodule")
    lines.append("")
    return "\n".join(lines)


def generate_testbench(spec: ModuleSpec, bus: str = "local") -> str:
    """Generate a self-checking Verilog-2001 testbench for the CSR module."""
    if bus not in VALID_BUSES:
        raise ValueError(f"Unsupported bus {bus!r}; expected one of {VALID_BUSES}")

    addr_w = _addr_width(spec)
    mod_name = f"{spec.module.lower()}_csr"
    tb_name = f"{mod_name}_tb"

    lines: list[str] = [
        "`timescale 1ns/1ps",
        "// Auto-generated self-checking testbench by csrforge.",
        "",
        f"module {tb_name};",
        f"    localparam ADDR_WIDTH = {addr_w};",
        "    reg clk;",
        "    reg rst_n;",
        "    integer errors;",
        "",
    ]

    if bus == "local":
        lines.extend(
            [
                "    reg wr_en, rd_en;",
                "    reg [ADDR_WIDTH-1:0] addr;",
                "    reg [31:0] wdata;",
                "    wire [31:0] rdata;",
            ]
        )
    elif bus == "apb":
        lines.extend(
            [
                "    reg psel, penable, pwrite;",
                "    reg [ADDR_WIDTH-1:0] paddr;",
                "    reg [31:0] pwdata;",
                "    wire [31:0] prdata;",
                "    wire pready, pslverr;",
            ]
        )
    elif bus == "axil":
        lines.extend(
            [
                "    reg [ADDR_WIDTH-1:0] awaddr, araddr;",
                "    reg awvalid, wvalid, bready, arvalid, rready;",
                "    reg [31:0] wdata;",
                "    reg [3:0] wstrb;",
                "    wire awready, wready, bvalid, arready, rvalid;",
                "    wire [1:0] bresp, rresp;",
                "    wire [31:0] rdata;",
            ]
        )

    # Declare wires/regs for hardware ports
    port_conns: list[str] = []
    for reg in spec.registers:
        for field in reg.fields:
            rng = _port_range(field.width)
            if field.access == "RW":
                sig = _signal_name(reg.name, field.name, "q")
                lines.append(f"    wire {rng}{sig};")
                port_conns.append(f"        .{sig}({sig})")
            elif field.access == "WO":
                q_sig = _signal_name(reg.name, field.name, "q")
                we_sig = _signal_name(reg.name, field.name, "we")
                lines.append(f"    wire {rng}{q_sig};")
                lines.append(f"    wire {we_sig};")
                port_conns.append(f"        .{q_sig}({q_sig})")
                port_conns.append(f"        .{we_sig}({we_sig})")
            elif field.access == "RO":
                sig = _signal_name(reg.name, field.name, "in")
                lines.append(f"    reg  {rng}{sig};")
                port_conns.append(f"        .{sig}({sig})")
            elif field.access == "W1C":
                set_sig = _signal_name(reg.name, field.name, "set")
                q_sig = _signal_name(reg.name, field.name, "q")
                lines.append(f"    reg  {rng}{set_sig};")
                lines.append(f"    wire {rng}{q_sig};")
                port_conns.append(f"        .{set_sig}({set_sig})")
                port_conns.append(f"        .{q_sig}({q_sig})")

    lines.extend(["", f"    {mod_name} #(.ADDR_WIDTH(ADDR_WIDTH)) dut ("])
    if bus == "local":
        bus_conns = [
            "        .clk(clk)",
            "        .rst_n(rst_n)",
            "        .wr_en(wr_en)",
            "        .rd_en(rd_en)",
            "        .addr(addr)",
            "        .wdata(wdata)",
            "        .rdata(rdata)",
        ]
    elif bus == "apb":
        bus_conns = [
            "        .pclk(clk)",
            "        .presetn(rst_n)",
            "        .psel(psel)",
            "        .penable(penable)",
            "        .pwrite(pwrite)",
            "        .paddr(paddr)",
            "        .pwdata(pwdata)",
            "        .prdata(prdata)",
            "        .pready(pready)",
            "        .pslverr(pslverr)",
        ]
    else:
        bus_conns = [
            "        .aclk(clk)",
            "        .aresetn(rst_n)",
            "        .s_axi_awaddr(awaddr)",
            "        .s_axi_awvalid(awvalid)",
            "        .s_axi_awready(awready)",
            "        .s_axi_wdata(wdata)",
            "        .s_axi_wstrb(wstrb)",
            "        .s_axi_wvalid(wvalid)",
            "        .s_axi_wready(wready)",
            "        .s_axi_bresp(bresp)",
            "        .s_axi_bvalid(bvalid)",
            "        .s_axi_bready(bready)",
            "        .s_axi_araddr(araddr)",
            "        .s_axi_arvalid(arvalid)",
            "        .s_axi_arready(arready)",
            "        .s_axi_rdata(rdata)",
            "        .s_axi_rresp(rresp)",
            "        .s_axi_rvalid(rvalid)",
            "        .s_axi_rready(rready)",
        ]

    all_conns = bus_conns + port_conns
    for i, conn in enumerate(all_conns):
        comma = "," if i < len(all_conns) - 1 else ""
        lines.append(f"{conn}{comma}")
    lines.append("    );")
    lines.append("")
    lines.append("    initial clk = 1'b0;")
    lines.append("    always #5 clk = ~clk;")
    lines.append("")

    # Bus write / read tasks
    if bus == "local":
        lines.extend(
            [
                "    task write_reg(input [ADDR_WIDTH-1:0] a, input [31:0] d);",
                "        begin",
                "            @(negedge clk);",
                "            addr = a; wdata = d; wr_en = 1'b1;",
                "            @(posedge clk); #1; wr_en = 1'b0;",
                "        end",
                "    endtask",
                "",
                "    task check_reg(input [ADDR_WIDTH-1:0] a, input [31:0] exp);",
                "        begin",
                "            addr = a; rd_en = 1'b1; #1;",
                "            if (rdata !== exp) begin",
                '                $display("FAIL @0x%h: got 0x%h expected 0x%h", a, rdata, exp);',
                "                errors = errors + 1;",
                "            end",
                "            rd_en = 1'b0;",
                "        end",
                "    endtask",
            ]
        )
    elif bus == "apb":
        lines.extend(
            [
                "    task write_reg(input [ADDR_WIDTH-1:0] a, input [31:0] d);",
                "        begin",
                "            @(negedge clk); paddr = a; pwdata = d; pwrite = 1'b1; psel = 1'b1; penable = 1'b0;",
                "            @(negedge clk); penable = 1'b1;",
                "            @(posedge clk); #1; psel = 1'b0; penable = 1'b0; pwrite = 1'b0;",
                "        end",
                "    endtask",
                "",
                "    task check_reg(input [ADDR_WIDTH-1:0] a, input [31:0] exp);",
                "        begin",
                "            @(negedge clk); paddr = a; pwrite = 1'b0; psel = 1'b1; penable = 1'b0;",
                "            @(negedge clk); penable = 1'b1; #1;",
                "            if (prdata !== exp) begin",
                '                $display("FAIL @0x%h: got 0x%h expected 0x%h", a, prdata, exp);',
                "                errors = errors + 1;",
                "            end",
                "            @(posedge clk); #1; psel = 1'b0; penable = 1'b0;",
                "        end",
                "    endtask",
            ]
        )
    else:
        lines.extend(
            [
                "    task write_reg(input [ADDR_WIDTH-1:0] a, input [31:0] d);",
                "        begin",
                "            @(negedge clk); awaddr = a; wdata = d; wstrb = 4'hF; awvalid = 1'b1; wvalid = 1'b1; bready = 1'b1;",
                "            @(posedge clk); while (!(awready && wready)) @(posedge clk);",
                "            #1; awvalid = 1'b0; wvalid = 1'b0;",
                "            while (!bvalid) @(posedge clk); #1; bready = 1'b0;",
                "        end",
                "    endtask",
                "",
                "    task check_reg(input [ADDR_WIDTH-1:0] a, input [31:0] exp);",
                "        begin",
                "            @(negedge clk); araddr = a; arvalid = 1'b1; rready = 1'b1;",
                "            @(posedge clk); while (!arready) @(posedge clk);",
                "            #1; arvalid = 1'b0;",
                "            while (!rvalid) @(posedge clk); #1;",
                "            if (rdata !== exp) begin",
                '                $display("FAIL @0x%h: got 0x%h expected 0x%h", a, rdata, exp);',
                "                errors = errors + 1;",
                "            end",
                "            rready = 1'b0;",
                "        end",
                "    endtask",
            ]
        )

    lines.extend(["", "    initial begin", "        errors = 0;", "        rst_n = 1'b0;"])
    if bus == "local":
        lines.append("        wr_en = 1'b0; rd_en = 1'b0; addr = 0; wdata = 0;")
    elif bus == "apb":
        lines.append("        psel = 1'b0; penable = 1'b0; pwrite = 1'b0; paddr = 0; pwdata = 0;")
    else:
        lines.append("        awaddr = 0; araddr = 0; awvalid = 0; wvalid = 0; bready = 0; arvalid = 0; rready = 0; wdata = 0; wstrb = 4'hF;")

    for reg in spec.registers:
        for field in reg.fields:
            if field.access == "RO":
                lines.append(f"        {_signal_name(reg.name, field.name, 'in')} = 0;")
            elif field.access == "W1C":
                lines.append(f"        {_signal_name(reg.name, field.name, 'set')} = 0;")

    lines.extend(["        repeat (3) @(posedge clk);", "        #1; rst_n = 1'b1;", "        @(posedge clk);"])

    # Verify reset values for readable registers
    for reg in spec.registers:
        readable_reset = 0
        has_readable = False
        for field in reg.fields:
            if field.access in ("RW", "W1C"):
                has_readable = True
                readable_reset |= (field.reset & ((1 << field.width) - 1)) << field.lsb
            elif field.access == "RO":
                has_readable = True
        if has_readable:
            lines.append(
                f"        check_reg({_format_hex_literal(addr_w, reg.offset)}, 32'h{readable_reset:08x});"
            )

    # Exercise RW write/readback on first register with RW fields
    for reg in spec.registers:
        rw_mask = 0
        for field in reg.fields:
            if field.access == "RW":
                rw_mask |= field.mask
        if rw_mask:
            test_val = 0xA5A5A5A5 & rw_mask
            ro_or_w1c = [f for f in reg.fields if f.access in ("RO", "W1C")]
            if not ro_or_w1c:
                lines.append(
                    f"        write_reg({_format_hex_literal(addr_w, reg.offset)}, 32'h{test_val:08x});"
                )
                lines.append(
                    f"        check_reg({_format_hex_literal(addr_w, reg.offset)}, 32'h{test_val:08x});"
                )
            break

    # Exercise W1C set & clear if present
    for reg in spec.registers:
        w1c_fields = [f for f in reg.fields if f.access == "W1C"]
        if w1c_fields:
            f0 = w1c_fields[0]
            set_sig = _signal_name(reg.name, f0.name, "set")
            one_lit = _format_hex_literal(f0.width, 1)
            zero_lit = _format_hex_literal(f0.width, 0)
            lines.extend(
                [
                    f"        @(negedge clk); {set_sig} = {one_lit};",
                    f"        @(posedge clk); #1; {set_sig} = {zero_lit};",
                    f"        check_reg({_format_hex_literal(addr_w, reg.offset)}, 32'h{1 << f0.lsb:08x});",
                    f"        write_reg({_format_hex_literal(addr_w, reg.offset)}, 32'h{1 << f0.lsb:08x});",
                    f"        check_reg({_format_hex_literal(addr_w, reg.offset)}, 32'h00000000);",
                ]
            )
            break

    lines.extend(
        [
            "        if (errors == 0) begin",
            '            $display("PASS: all CSR self-checks passed");',
            "        end else begin",
            '            $fatal(1, "FAIL: %0d CSR check errors", errors);',
            "        end",
            "        $finish;",
            "    end",
            "endmodule",
            "",
        ]
    )
    return "\n".join(lines)
