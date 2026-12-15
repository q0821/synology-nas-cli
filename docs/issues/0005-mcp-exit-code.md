# Issue #5：讓 MCP 正確標示非零結束碼

基準為 fork 的 `main`，commit `fe5c88284f8efbd1cf63196df18032330f324f54`。

## 規格

CLI 可能以非零結束碼回報健康檢查發現問題，或以結束碼 3 回報仍須補資料。MCP 必須以 `isError` 反映是否為非零結束碼，並保留原本的 `_meta.exit_code` 和 JSON 內容，包括 `missing` 與 `ask_user`。沒有明列結束碼的命令沿用 0。工具例外仍保留原先的錯誤文字，JSON-RPC 請求格式錯誤仍走原有回應。工具權限與參數不屬於本 Issue。

## 實作計畫

1. 在 `tests/mcp_check.py` 透過既有 JSON-RPC pipe 測試核對成功、診斷結果及 setup 的結束碼與回應內容。
2. 在 `nas/mcp.py` 的共用結果轉換處依結束碼設定 `isError`。保留原 JSON，讓呼叫端能根據診斷資訊決定下一步。
3. 更新 `docs/MCP.md` 與 MCP 初始化說明，讓客戶端知道非零結果仍可能帶有可用資料。
4. 執行 MCP、Schema、靜態檢查及離線測試，逐項複核結束碼、資料和例外行為。公開 PR 前提供完整預覽。

## 驗證與審查

- 修正前，JSON-RPC pipe 測試收到 setup 結束碼 3、`missing` 及 `ask_user`，但 `isError` 為 `false`。
- 修正後，`tests/mcp_check.py` 與 `tests/schema_check.py` 在 Python 3.14.7 通過。透過 JSON-RPC pipe 驗證 0、1、2、3，登入例外另有結束碼 4 與工作階段關閉的測試。
- `python3 -m compileall -q nas tests` 與 `git diff --check` 通過。
- 完整離線套件只有既有的 `discover_check.py` 失敗。Python 3.14.7 回傳 `TimeoutError: timed out`，測試以區分大小寫的方式比對 `timeout`。以 Git diff 核對，本分支與基準的探索程式及測試相同。
- 程式碼自審確認，共用轉換使用同一個結束碼設定錯誤標記與 metadata，保留 payload 的序列化、工具例外及 JSON-RPC 錯誤分支。工具宣告與權限規則沒有變動。
- 外部 MCP 客戶端尚未驗證。
