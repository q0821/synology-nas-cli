# Issue #6：限制 MCP 唯讀稽核的可用模式

## 規格

MCP 的 `incident_audit` 保留一般稽核、`probe`、`hours` 與 `failed_threshold`。一般稽核只讀取 DSM 資料，`probe` 另執行既有的 TCP 連線檢查。會建立 DSM 暫存工作的 `scan` 與 `deep` 保留於 CLI。

`tools/list` 必須公布上述允許的參數，收到 `scan` 或 `deep` 時應在執行任何 DSM 呼叫前以 JSON-RPC `-32602` 拒絕。選擇同時移除 schema 欄位和指令映射，因為 schema 負責拒絕呼叫，指令映射則限制工具能組出的命令。維持原有工具名稱、回傳格式與其他工具的權限。

## 實作計畫

1. 從 fork 的 `main` 建立獨立分支。在既有 JSON-RPC pipe 測試先檢查工具 schema，再確認拒絕的呼叫沒有派送到 DSM。
2. 在 `nas/mcp.py` 移除兩項參數與映射，更新 `docs/MCP.md`。與 Issue #5 共用檔案的變更以各自的區塊提交。
3. 驗證一般稽核與 `probe` 的 DSM 呼叫仍是讀取，並使用隔離的測試替身觀察 TCP 檢查。確認 CLI 仍可解析兩個選項，執行 MCP 與離線套件並複核差異。

## 驗證與審查

- 修改前，`tools/list` 公布的參數仍含 `scan` 與 `deep`，因此 schema 驗收失敗。
- 修改後，`tests/mcp_check.py` 在 Python 3.14.7 通過。同一個 JSON-RPC 工作階段中的一般稽核與 `probe` 都有觀察到 DSM 讀取呼叫。以測試替身確認 `probe` 進入 TCP 檢查路徑。
- 兩個移除的欄位各以 true 和 false 測試，四個請求都回傳 `-32602`，且沒有新增 DSM 呼叫。CLI 仍可解析兩個旗標。
- 程式碼自審確認，schema 的未知參數驗證先於工具派送，且參數到 CLI 的映射已移除兩個旗標。
- 編譯與 `git diff --check` 通過。完整離線套件的唯一失敗為既有的 Python 3.14.7 `discover_check.py` 大小寫斷言。
- 外部 MCP 客戶端及真實 DSM 尚未驗證。
