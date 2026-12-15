# Issue #2：首次 TLS pin 必須經過獨立核對

GitHub Issue：`q0821/synology-nas-cli#2`

規劃基準：Issue #1 commit `14e616583b34ec790dd123fac44431ca76c6ce64`

目前分支：`fix/issue-2-explicit-tls-trust`

依賴：Issue #2 branch 以 PR #10 的 commit 為基準，PR 先以 `fix/issue-1-https-origin` 為 base，只顯示 Issue #2 差異且不得先合併。PR #10 合併後再把 base 改為 `main` 並核對 diff，避免阻塞實作或重複帶入 Issue #1。

## 問題

當 `tls.verify` 為 `false` 時，Password backend 會在第一次 TLS 握手後自動把伺服器憑證的 SHA-256 fingerprint 寫入 pin 檔案，接著傳送 DSM 管理員帳密。若第一次連線遭中間人攔截，工具會把攻擊者憑證當成可信憑證，管理員帳密、SID 與 SynoToken 可能傳給攻擊者。

攻擊者可控制首次連線路徑或 DNS／區網流量時，資料流為：不受信任的 TLS 憑證 → `PinnedHTTPSConnection.connect()` → `check_pin()` 自動寫入 → 同一連線繼續送出 HTTP request → 後續登入 request 攜帶帳密。

## 目標

1. 未知憑證只能完成 TLS 握手並回報完整 SHA-256 fingerprint，不得送出任何 HTTP request、DSM 帳密、SID 或 SynoToken。
2. 未知憑證不得自動寫入 pin 檔案。
3. 使用者必須透過 DSM 管理介面、匯出的憑證或另一條可信管道獨立核對 fingerprint，再執行明確的 `nas trust --add ORIGIN --sha256 FINGERPRINT`。
4. 既有自動 TOFU pin 不得被誤當成已獨立核對；升級後第一次使用必須重新確認。
5. 已核對且相符的 pin 可正常連線；已核對後出現不同憑證仍必須拒絕。
6. `tls.verify=true` 繼續完全交由系統 CA 驗證，不使用手動 pin。

## 範圍

- `nas/backends.py`
- `nas/cli.py`
- `nas/onboard.py`
- `nas/errors.py`
- `tests/tls_check.py`
- `tests/onboard_check.py`
- `tests/update_pack_e2e_check.py`
- `README.md`
- `docs/TROUBLESHOOTING.md`
- `docs/AGENT-RUNBOOK.md`
- `docs/EXIT-CODES.md`
- 必要的 TLS 相關文件

## 不處理項目

- 不要求內網 IP 使用公有 CA 憑證。DSM 自簽憑證仍可使用，但 fingerprint 必須獨立核對。
- 不修改 Chrome backend。Chrome 使用瀏覽器既有 TLS 與登入工作階段。
- 不建立自動接受、`--yes`、環境變數或 MCP 免確認捷徑。安全邊界必須要求明確的 fingerprint。
- 不自動從同一條未受信任連線取得 fingerprint 後立即加入 pin，因為那仍是 TOFU，沒有獨立核對。
- 不在本 Issue 修改其他憑證檔案格式錯誤或多程序寫入競爭等獨立問題，除非實作驗證證明它會繞過本 Issue 的信任邊界。

## 安全性不變條件

- `check_pin()` 在 pin 不存在、缺少人工核對標記或 fingerprint 不符時都必須在 HTTP request 寫入 socket 前停止。
- 未知憑證錯誤包含完整 64 位小寫 SHA-256 fingerprint 與明確的下一步，但不得包含帳密、SID、SynoToken 或 request body。
- `nas trust --add` 只接受 Issue #1 validator 通過的 HTTPS origin。
- fingerprint 接受 64 位十六進位格式，並可正規化常見的冒號分隔格式；其他字元、長度、演算法名稱或空值一律拒絕。
- 新 pin 紀錄必須帶有人工核對標記與時間。舊版只有 `sha256`／`first_seen` 的 TOFU 紀錄視為尚未核對。
- 舊 TOFU fingerprint 與目前憑證相同時，`trust --add` 可將該筆升級為人工核對；不同 fingerprint 不得直接覆寫，必須先 `trust --reset` 再明確加入。
- 已存在且相同的人工 pin 重複加入為冪等成功；不同 fingerprint 會拒絕並保留原紀錄。
- `nas trust --reset` 只移除指定 origin。移除後下一次連線必須再次停止並回報 fingerprint，不得恢復 TOFU。
- pin 檔案繼續使用原子寫入與 mode `0600`。
- 多 origin 設定必須逐一核對，不能用其中一個 origin 的 pin 信任另一個 origin。

## 預期 CLI 行為

### 未知或舊 TOFU 憑證

```text
the TLS certificate of https://192.168.1.10:5001 is not independently trusted
sha256 <完整 64 位 fingerprint>
Verify it in DSM or through another trusted channel, then run:
nas trust --add https://192.168.1.10:5001 --sha256 <fingerprint>
```

`nas setup --json` 另在 `tls.candidate_sha256` 回傳 fingerprint，避免自動化流程解析人類訊息。回傳 fingerprint 不代表已信任，setup 仍以 exit code 7 結束。

### 明確加入

```text
nas trust --add https://192.168.1.10:5001 --sha256 AA:BB:...:FF
```

CLI 將 fingerprint 正規化為 64 位小寫十六進位後寫入 pin 檔案。不同 fingerprint 不得覆寫現有人工 pin。

## 決策與理由

選擇「先停止，再由使用者核對完整 fingerprint 後明確加入」。理由是 TLS 握手本身不會送出 DSM 帳密，而在 `HTTPSConnection.connect()` 完成後、HTTP request 寫入前檢查，可以保留自簽憑證支援並關閉首次連線中間人風險。

否決延續 TOFU 後只顯示警告。警告出現時帳密已經送出，無法構成安全邊界。

否決把錯誤訊息中的 fingerprint 自動傳回 `trust --add`。同一條連線只能證明「對方送了這張憑證」，不能證明「這張憑證屬於 NAS」。獨立核對必須由人或另一條可信管道完成。

選擇替新 pin 加入人工核對標記，並將既有未標記的 TOFU pin 視為未核對。否決直接沿用舊 pin，因為資料格式沒有證據能證明舊 fingerprint 曾經透過獨立管道核對，直接沿用會讓升級後的安全承諾不成立。

否決允許 `trust --add` 靜默覆寫不同 fingerprint。明確輸入新 fingerprint 不等於使用者知道舊信任會被取代；要求先 reset 能保留憑證變更的第二道防線。

選擇在 JSON setup 結果提供結構化 `tls.candidate_sha256`。否決讓測試或 agent 從英文錯誤字串切割 fingerprint，因為文案調整不應破壞安全流程。

## 實作計畫

### 階段 1：建立獨立 RED 基準

**目標**：證明目前未知憑證會自動寫入並讓 HTTP request 繼續。

**測試 seam**：`check_pin()`、實際 `PasswordBackend` HTTPS 連線、`nas setup`、`nas trust` CLI 與 Update-pack 端對端路徑。

**步驟**：

1. 在 `tests/tls_check.py` 新增未知憑證不寫 pin、沒有 HTTP request、完整 fingerprint 與 exit code 7 的案例。
2. 新增舊 TOFU pin 必須重新核對、正確人工 pin 通過、不同 pin 拒絕、reset 後再次拒絕的案例。
3. 新增 `trust --add` 的 origin、fingerprint 正規化、缺少參數、冪等與禁止覆寫案例。
4. 在 `tests/onboard_check.py` 追蹤 fake DSM 收到的所有 HTTP request，證明第一次 setup 只完成 TLS 握手，沒有送出 API query 或登入資料；核對後第二次 setup 才登入。
5. 在 `tests/update_pack_e2e_check.py` 由測試持有的憑證檔獨立計算 fingerprint，再明確加入，避免測試依賴 TOFU。
6. 執行聚焦測試並保存 RED 證據。

**狀態**：完成。2026-12-14 使用者授權後續內部計畫由 agent 自行確認；測試先分別觀察到未知憑證自動接受、legacy pin 通過、不同 pin 覆寫、JSON 缺少 candidate、doctor 語意錯誤與 Update-pack 未明確信任等 RED 結果，再進入實作。

### 階段 2：實作明確信任邊界

**目標**：未知或未標記 pin 在任何 HTTP request 前停止，只有人工核對紀錄可通過。

**步驟**：

1. 在 `nas/backends.py` 新增帶 `origin` 與 `sha256` 屬性的未知憑證例外。
2. 修改 `check_pin()`：未知、舊 TOFU 與 mismatch 都只拒絕，不自動寫入；人工核對且相符才通過。
3. 確保所有拒絕路徑都會關閉 TLS socket，且 `tls.verify=true` 不進入 pin 流程。
4. 在 `nas/cli.py` 新增互斥的 `trust --add`／`--reset` 與 `--sha256` 驗證，沿用原子 pin 寫入。
5. 不同 fingerprint 不得直接覆寫現有人工 pin；相同 fingerprint 可冪等成功；舊 TOFU 同 fingerprint 可升級成已核對。
6. 在 `nas/onboard.py` 將 candidate fingerprint 放入結構化 JSON 結果，並修正 doctor 對未知 pin 的狀態與下一步，避免同時顯示「TLS ok」與「憑證未信任」。
7. 更新 `nas/errors.py` 與 CLI 說明，使 exit code 7 同時涵蓋未知、未核對與已變更憑證。

**狀態**：完成。未知、legacy 與 mismatch 都在 HTTP request 前拒絕，只有帶 `verified: true` 且 fingerprint 相符的紀錄可通過。

### 階段 3：文件、驗證與真實 diff 自查

**目標**：文件不再引導自動 TOFU，所有本機端對端測試使用明確 pin。

**步驟**：

1. 更新 README、Troubleshooting、Agent Runbook、Exit Codes 與其他搜尋到的 TOFU 文案。
2. 執行 `python3 -E -s -B tests/tls_check.py`。
3. 執行 `python3 -E -s -B tests/onboard_check.py`。
4. 執行 `python3 -E -s -B tests/update_pack_e2e_check.py`。
5. 執行 `python3 -m compileall -q nas tests`、`tests/run_offline.sh` 與 `git diff --check`。
6. 對真實 diff 進行第二輪對抗自查，逐項核對未知、legacy、match、mismatch、reset、CA verify、multi-origin 與錯誤訊息不含秘密。
7. 建立本機 commit，揭露 AI 協作與 `Human-Review: 僅下指令`。
8. PR 前貼出完整 push 與 PR 內容取得確認，不自行 merge。PR #10 未合併時以其 branch 為 base；合併後改回 `main` 並重新核對 GitHub diff。

**狀態**：實作、文件、聚焦測試與 review 已完成。本文件將由本階段的本機 commit 收錄；push 與 PR 必須另經使用者確認。

## 驗收條件

1. 未知或舊 TOFU 憑證不寫 pin、不送 HTTP request、不傳 DSM 帳密，並回報完整 fingerprint。
2. `trust --add` 只接受合法 HTTPS origin 與合法 SHA-256 fingerprint。
3. 人工核對且相符的 pin 可正常連線；不同 fingerprint 仍以 exit code 7 拒絕。
4. 既有不同人工 pin 不會被 `trust --add` 靜默覆寫。
5. reset 後不會恢復 TOFU。
6. setup 的 JSON 有結構化 candidate fingerprint，且第一次 setup 的 fake DSM request 數為零。
7. doctor 不會把未知 pin 顯示成 TLS ok。
8. `tls.verify=true` 與 Chrome backend 行為不變。
9. Update-pack 端對端測試先獨立計算並加入測試憑證 fingerprint，再執行 DSM API。
10. 不新增執行期第三方套件。

## 現有候選修正的處理

整合分支 `fix/security-review-20261213` 的 commit `790556d` 只作為候選參考，不直接 cherry-pick。候選已正確把未知憑證改成拒絕並新增 `trust --add`，但規劃審查發現仍需補強：

- 候選會把既有 TOFU pin 當成已核對，無法兌現升級後的獨立核對承諾。
- 候選允許 `trust --add` 靜默覆寫不同 pin。
- 候選測試從英文錯誤字串解析 fingerprint，缺少結構化 JSON 欄位。
- 候選 doctor 可能同時顯示未 pin 的 TLS 狀態與後續登入失敗，狀態語意不一致。
- 候選主要斷言沒有登入，但還應證明 fake DSM 完全沒有收到 HTTP request。

## 計畫審查結果

第一輪工程自查確認，共同安全邊界在 `PinnedHTTPSConnection.connect()` 內的 `check_pin()`。此位置已完成 TLS 握手、能取得 DER 憑證，但尚未把 HTTP request 寫入 socket，能同時涵蓋登入、API、下載與 Update-pack 路徑。

第二輪對抗自查以「升級使用者已存在舊 pin」為攻擊面，發現候選修正仍會信任無法證明曾獨立核對的 legacy TOFU 紀錄，因此計畫新增 pin provenance 與遷移驗收。也確認觀察到的 candidate fingerprint 與人工信任動作之間不存在 TOCTOU 接受漏洞，因為下一次連線仍會重新計算並比對當下憑證。

實作階段未使用 subagent。完成真實 diff 後，依 `code-review` skill 使用兩個同模型、唯讀且隔離的 review agent，分別檢查工程標準與 spec。這不算更高階模型、獨立安全稽核或人類 review，後續 PR 必須如實標示。

## 實作與驗證結果

日期：2026-12-14（Asia/Taipei）

- 【已驗證】`tests/tls_check.py`、`tests/onboard_check.py` 與 `tests/update_pack_e2e_check.py` 通過。未知憑證時 fake DSM 的 HTTP request 數為 0，明確加入 pin 後同一伺服器可完成請求，已用已知陽性反驗量測方法。
- 【已驗證】`python3 -m compileall -q nas tests` 與 `git diff --check` 通過。
- 【已驗證】`tests/run_offline.sh` 的其餘檢查通過；`discover_check.py` 在 Python 3.14.7 因 `TimeoutError` 與小寫 `timeout` 的既有大小寫斷言失敗。本 Issue 未修改該檔案，且 `git diff --exit-code 14e616583b34ec790dd123fac44431ca76c6ce64 -- tests/discover_check.py` 通過。此獨立相容性問題不在本 Issue 擴充處理。
- 【已驗證】標準 review 發現 trust 列表仍顯示 `first seen None`，以及 Troubleshooting mismatch 範例與實作不一致；已修正並新增列表回歸測試。
- 【已驗證】spec review 發現 changed runbook 無法直接取得完整 fingerprint、缺少 multi-origin 隔離測試與 mismatch exit code 斷言；已全部修正並重跑聚焦測試。
- 【已檢視】兩份獨立測試腳本各自保留只忽略 `ConnectionResetError` 的測試 server helper。這是少量重複，但抽成共用 helper 會擴大本 Issue 範圍，且目前不會吞掉其他伺服器例外，因此保留。
- 【未驗證】未使用真實 NAS、真實帳密或真實憑證執行連線驗收，避免在本機離線修正中觸發外部副作用。
