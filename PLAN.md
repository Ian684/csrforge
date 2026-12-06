# `csrforge` 開發規劃書

> **定位**：零外部依賴的 FPGA / SoC 暫存器映射（CSR）靜態檢查與多目標程式碼產生器（Python 3.10+）。

## 1. 為什麼選這個工具？

在 FPGA 與 SoC（例如 RISC-V 控制邏輯、周邊 IP 核）開發中，控制與狀態暫存器（CSR）通常需要同時維護三份東西：
1. **Verilog RTL 暫存器介面**
2. **韌體 C Header（位址偏移、Bit Mask / Shift）**
3. **Markdown 暫存器規格文件**

手動同步極易出現 **bit 區間重疊、位址對齊錯誤、Mask 算錯、RTL 與文件不一致** 等低級錯誤。`csrforge` 延續「**純標準函式庫、離線執行、可單步驗證**」的輕量 CLI 設計，用一份單一事實來源（Single Source of Truth）自動檢查並生成三者，規模小且日常開發最常用。

---

## 2. 功能範圍（MVP）

### 2.1 規格輸入格式
支援 `.json`（全版本 Python 通用）及 `.toml`（Python 3.11+ 內建 `tomllib`）：
- **模組層級**：`module` 名稱、`base_addr`（預設 `0x0`）、`data_width`（MVP 固定支援 `32`）
- **暫存器清單（`registers`）**：`name`、`offset`（支援十六進位字串如 `"0x04"` 或整數）、`desc`、`fields`
- **欄位清單（`fields`）**：
  - `name`：欄位名稱
  - `bits`：支援 `"7:0"` 或單 bit `"0"`（或 `[msb, lsb]`）
  - `access`：`RW`（讀寫）、`RO`（唯讀，由硬體輸入）、`WO`（唯寫）、`W1C`（寫 1 清除，適合中斷旗標）
  - `reset`：預設值（預設 `0`）
  - `desc`：欄位說明

### 2.2 靜態檢查（`check`）
在生成任何檔案前，自動抓出規格錯誤（回傳非零 exit code）：
- 模組或暫存器 / 欄位名稱重複、不符 C/Verilog 識別字規範
- `offset` 重複或未 4-byte 對齊（`offset % 4 != 0`）
- `bits` 格式無效、`msb < lsb` 或超出 `[31:0]`
- 同一暫存器內不同欄位的 bit 區間重疊
- `reset` 值超出該欄位的最大可表示範圍（`reset >= (1 << width)`）
- `access` 不在 `{RW, RO, WO, W1C}` 內

### 2.3 多目標產生器（`gen`）
1. **Verilog-2001 模組（`<module>_csr.v`）**
   - 採用簡潔、可直接接上 Wishbone / APB / 簡單 local bus 的同步匯流排介面：
     - `clk`, `rst_n`, `wr_en`, `rd_en`, `addr`, `wdata`, `rdata`
   - 依欄位權限產生對應硬體接線：
     - `RW` / `WO`：輸出暫存器值 `<reg>_<field>_q`（可選寫入脈衝）
     - `RO`：接收外部硬體訊號 `<reg>_<field>_in`
     - `W1C`：接收硬體置位脈衝 `<reg>_<field>_set`，並支援軟體寫 1 清除，輸出 `<reg>_<field>_q`
   - 讀取時對未定義位元回傳 `0`
2. **C Header（`<module>_regs.h`）**
   - 包含 include guard
   - `<MODULE>_BASE_ADDR` 與各暫存器位址偏移 `<MODULE>_<REG>_OFFSET`
   - 每個欄位的 `<MODULE>_<REG>_<FIELD>_SHIFT` 與 `_MASK` 巨集
   - 完整保留欄位說明註解
3. **Markdown 規格文件（`<module>_regs.md`）**
   - 總表（Offset、Register、Reset、Description）
   - 各暫存器的 Bit-field 詳細表格（Bits、Field、Access、Reset、Description）

### 2.4 CLI 指令設計
```bash
# 1. 僅檢查規格是否有 bit 衝突 / 位址錯誤
python -m csrforge check examples/uart_csr.json

# 2. 檢查並輸出 Verilog / C Header / Markdown 到指定目錄
python -m csrforge gen examples/uart_csr.json -o build/
```

---

## 3. 專案結構（精簡、低耦合）

```text
csrforge/
├── PLAN.md                 # 本規劃文件
├── pyproject.toml          # 套件設定（console_scripts: csrforge）
├── README.md               # 快速上手說明與範例
├── examples/
│   └── uart_csr.json       # UART 周邊範例規格
├── csrforge/
│   ├── __init__.py
│   ├── __main__.py
│   ├── schema.py           # 規格解析與靜態驗證邏輯
│   ├── gen_verilog.py      # Verilog-2001 RTL 產生器
│   ├── gen_c.py            # C Header 產生器
│   ├── gen_md.py           # Markdown 表格產生器
│   └── cli.py              # argparse 命令列介面
└── tests/
    └── test_csrforge.py    # 完整單元測試（含正常案例與各種錯誤偵測）
```

---

## 4. 實作與驗證計畫

1. **Step 1**：建立 `schema.py` 與 `examples/uart_csr.json`，完成所有 bit 重疊、位址衝突、reset 溢位檢查。
2. **Step 2**：實作 `gen_verilog.py`、`gen_c.py`、`gen_md.py` 與 `cli.py`。
3. **Step 3**：撰寫 `tests/test_csrforge.py`（使用內建 `unittest`），驗證：
   - 各種錯誤規格能正確報錯
   - 生成的 Verilog 含正確 reset、addr 解碼、W1C/RO/RW 邏輯
   - 生成的 C Header `SHIFT` / `MASK` 與偏移值精確無誤
   - 生成的 Markdown 欄位齊全
   - （若環境有 `iverilog`，額外執行語法編譯驗證）
4. **Step 4**：實測 `python -m csrforge gen examples/uart_csr.json -o ...` 並確認全部測試通過。

---

## 5. 後續可擴充方向（MVP 完成後再考慮）
- 支援 AXI4-Lite Wrapper 模板選項
- 支援產生 Rust `tock-registers` 或 `mmio` 結構
- 支援產生基本 Verilog Self-checking Testbench
