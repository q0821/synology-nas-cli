# Issue #4：Webhook secret 不得跟隨 HTTP 轉址

GitHub Issue：`q0821/synology-nas-cli#4`

規劃基準：`main` commit `fe5c88284f8efbd1cf63196df18032330f324f54`

目前分支：`fix/issue-4-webhook-no-redirect`

## 問題

`alert._post()` 使用 `urllib.request.urlopen()` 傳送 webhook。標準 library 預設會處理 HTTP 轉址；若 webhook endpoint 被入侵、設定錯誤或回傳惡意 `Location`，自訂 `Authorization` 或其他秘密 header 可能被帶到第二個目的地。

資料流為：webhook 設定檔的 `header` → `_post()` 建立 `Request` → 預設 redirect handler 建立第二個 request → 第二個目的地可能收到秘密。

## 目標

1. Webhook POST 不得自動跟隨任何 HTTP 3xx 轉址。
2. 原始設定 endpoint 仍收到原始 POST 與秘密 header。
3. 轉址目的地不得收到 GET、POST 或秘密 header。
4. `_post()` 對轉址回傳簡短的 `HTTP 3xx`，不得包含 secret 或 `Location`。
5. 正常 HTTP 200 與既有 HTTP 錯誤處理維持不變。

## 範圍

- `nas/alert.py`
- `tests/push_check.py`
- 本規格與驗證紀錄

## 不處理項目

- 不允許任何 same-origin redirect 例外。Webhook URL 是秘密傳送目的地的明確 allowlist，轉址後即使 host 相同也應由使用者更新設定。
- 不修改 webhook URL 的既有 HTTPS／loopback HTTP 驗證。
- 不修改 DSM 自己的通知 webhook、其他 HTTP client、proxy 行為、retry／dedupe state 或 header 設定格式。
- 不在測試中連線真實 webhook 服務或使用真實 secret。

## 安全性不變條件

- `_post()` 使用不會產生 redirect request 的 opener。
- 300 至 399 都必須回傳對應 `HTTP <code>`，且第二個 server 的 request count 為 0；301、302、303 是修改前主要會跟隨 POST 的 RED 證據，307、308 與其他代碼是完整 control。
- 測試目的 server 同時接受 GET 與 POST，以免只因 method 改寫而產生假陰性。
- 原始 redirect server 必須觀察到測試 secret，證明第一個 request 確實完成。
- 正常 200 繼續回傳 `None`；500 等 HTTP error 繼續回傳 `HTTP <code>`。
- 回傳值、例外與 log 不得包含 header value、request body 中的秘密或 redirect `Location`。
- 不新增執行期第三方套件。

## 決策與理由

選擇自訂 `HTTPRedirectHandler.redirect_request()` 固定回傳 `None`，並用該 handler 建立 webhook 專用 opener。理由是這是 `urllib` 原生、零相依且最接近 redirect 決策的共同邊界；handler 拒絕建立第二個 request 後，既有 `HTTPError` 路徑會把 3xx 正規化為 `HTTP <code>`。

否決在轉址後比較 host 再移除 secret header。理由是第二個 request 已進入較複雜的 redirect 流程，且 Issue 要求禁止所有轉址，不需要建立 same-origin／cross-origin 的例外政策。

否決只對 `Authorization` 做特殊處理。設定允許任意一個自訂 header，任何 header value 都可能是 secret，安全邊界應禁止整個 redirect request。

否決只測 302。`urllib` 對 301、302、303、307、308 的 method 與 redirect 行為可能不同，測試必須讓 300 至 399 全部走過來源與目的 server；修改前 RED 以預設確實會跟隨 POST 的 301、302、303 為主，不宣稱每個 3xx 原本都會洩漏。

## TDD seam

1. `_post()` 加上兩個本機 HTTP server：redirect 來源與同時接受 GET／POST 的目的 sink。
2. 來源 server 記錄 secret 與狀態碼，sink 記錄所有 request 與 header。
3. 既有 `push_check.py` 完整流程守住 HTTP 200、HTTP 500、dedupe、retry 與 heartbeat 行為。

使用者已於 2026-12-14 授權後續內部計畫由 agent 自行確認，本 Issue 的上述 seam 一併確認。

## 實作計畫

### 階段 1：建立 RED

1. 保留修改前 `python3 -E -s -B tests/push_check.py` 通過的 baseline。
2. 新增 redirect 來源與 sink server，先用 302 證明目前會產生第二個 request。
3. 將修正後案例擴充至 300 至 399，來源必須收到 secret，sink 必須收到 0 個 request，且回傳精確的 `HTTP <code>`。
4. 執行聚焦測試並保存 RED 證據。

**狀態**：完成。修改前完整 push baseline 通過；新增 302 案例後 `_post()` 回傳 `None`，證明它跟隨轉址並接受 sink 的 200。來源已收到測試 secret，RED 可抵達真正 redirect 邊界。

### 階段 2：禁止 redirect request

1. 在 `nas/alert.py` 加入只供 webhook 使用的 no-redirect handler。
2. 將 `_post()` 改用明確 opener，保留 timeout、body、header 與錯誤字串行為。
3. 不修改 `_post()` 以外的 push state、retry 或 failure notification 流程。

**狀態**：完成。Webhook 專用 opener 已使用無條件拒絕 redirect request 的 handler，既有 request、timeout 與錯誤字串行為不變。

### 階段 3：驗證與 review

1. 執行 `python3 -E -s -B tests/push_check.py`。
2. 執行 `python3 -m compileall -q nas tests` 與 `git diff --check`。
3. 執行 `tests/run_offline.sh`，將既有失敗與本次回歸分開記錄。
4. 對真實 diff 執行 Standards、Spec 與安全對抗 review。
5. 建立含 AI 協作及 `Human-Review: 僅下指令` 的本機 commit。
6. PR 前貼出完整 push 與 PR 內容取得確認，不自行 merge。

**狀態**：實作、聚焦測試與三軸 review 已完成。本文件將由本階段的本機 commit 收錄；push 與 PR 必須另經使用者確認。

## 驗收條件

1. Redirect 來源收到原始 request 與測試 secret。
2. 300 至 399 的目的 server 都完全收不到 request。
3. `_post()` 回傳對應 `HTTP 3xx`。
4. 正常 HTTP 200、HTTP 500、retry 與 push state 測試維持通過。
5. `push_check.py` 通過。

## 候選修正的處理

整合分支 `fix/security-review-20261213` 的 commit `790556d` 只作為候選參考，不直接 cherry-pick。候選使用 no-redirect handler 並驗證 302，方向正確；本計畫另要求覆蓋完整 300 至 399，並明確反驗 sink 同時接受 GET 與 POST，避免 method 差異造成測試假陰性。

## 計畫 review 結果

工程 review 與對抗 review 均確認 `_post()` 是共同安全邊界，no-redirect handler 會取代預設 redirect handler，且既有 200、500、retry 與 state 行為可由同一份測試守住。

Review 指出修改前 Python `urllib` 對 POST 的 301、302、303 會自動跟隨，但 307、308 可能原本就回傳 `HTTPError`。計畫因此把 RED 證據限定為實際命中的代碼，修正後則驗證完整 300 至 399，不誇大修改前影響範圍。

專案支援 Python 3.8，但目前環境沒有 `python3.8` 可執行檔；本輪將在 Python 3.14 跑實際測試，Python 3.8 執行期相容性列為未驗證，並以不使用新語法或新 API 的靜態檢視補充。

## 實作與驗證結果

日期：2026-12-14（Asia/Taipei）

- 【已驗證】修改前 `python3 -E -s -B tests/push_check.py` 通過，建立 HTTP 200、HTTP 500、retry、dedupe 與 state baseline。
- 【已驗證】302 RED 中 `_post()` 回傳 `None`，來源 server 收到測試 secret，且預設 opener 跟隨轉址取得 sink 的 200。
- 【已驗證】修正後 cross-origin 300 至 399 均回傳精確 `HTTP <code>`；每個來源 request 都帶有測試 secret，sink 同時監看 GET／POST 且 request count 始終為 0。
- 【已驗證】Same-origin 302 使用同一 server 與相對 `Location: /collect`；來源收到獨立測試 secret，GET／POST sink 均為 0 request。
- 【已驗證】`python3 -E -s -B tests/push_check.py`、`python3 -m compileall -q nas tests` 與 `git diff --check` 通過。
- 【已驗證】`tests/run_offline.sh` 的其餘檢查通過；`discover_check.py` 在 Python 3.14.7 因 `TimeoutError` 與小寫 `timeout` 的既有大小寫斷言失敗。本 Issue 未修改該檔案。
- 【已驗證】Standards review 無 blocker；100 個 loopback 3xx request 直接對應「所有 3xx」規格，不屬於無意義重複。
- 【已驗證】Spec review 發現 same-origin 政策缺少直接測試；新增 fixture 後複核通過，沒有新的 spec mismatch。
- 【已驗證】安全對抗 review 未發現 redirect bypass；自訂 handler 不依 origin、scheme、method、相對／絕對 Location 或狀態碼分支。
- 【未驗證】目前環境沒有 Python 3.8，未執行 Python 3.8 runtime 測試；新增程式只使用 Python 3.8 已存在的 `HTTPRedirectHandler`、`build_opener` 與既有語法，已完成靜態相容性檢視。
- 【未驗證】未連線真實 webhook 服務或使用真實 secret。
