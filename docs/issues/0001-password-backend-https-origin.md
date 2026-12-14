# Issue #1：Password backend 必須拒絕非 HTTPS origin

GitHub Issue：`q0821/synology-nas-cli#1`

基準版本：`fe5c88284f8efbd1cf63196df18032330f324f54`

目前分支：`fix/issue-1-https-origin`

## 問題

Password backend 會將 DSM 管理員帳密、SID 與 SynoToken 傳送到設定的 origin。基準版本只移除結尾斜線，沒有拒絕 `http://` 或解析結果有歧義的 URL，因此安全邊界依賴使用者自行輸入 HTTPS。

攻擊者能控制設定檔、`NAS_ORIGINS`、`nas setup --origin`、MCP setup 參數或直接呼叫 `PasswordBackend` 時，可能讓機密資料傳往未加密或非預期目的地。

## 目標

1. Password backend 的所有 origin 必須使用 HTTPS。
2. 在任何 DSM 連線及憑證讀取前拒絕不安全 origin。
3. `nas setup` 不得先寫入無效 origin，再於後續載入時失敗。
4. Chrome backend 不受本 Issue 影響。
5. 只有內網 IP 且使用 DSM 自簽憑證的合法情境必須保留；憑證信任流程由 Issue #2 處理。

## 範圍

- `nas/config.py`
- `nas/backends.py`
- `nas/onboard.py`
- `tests/config_check.py`
- `tests/onboard_check.py`
- `tests/tls_check.py`
- 必要的 README 說明

## 不處理項目

- 不修改首次 TLS pin 行為，該問題屬於 Issue #2。
- 不修改 Chrome backend 的 origin 規則。它使用既有 Chrome 分頁的 same-origin XHR，不接收 CLI 提供的 DSM 密碼。
- 不要求公有 CA 憑證、網域或外網連線。`https://192.168.x.x:5001` 搭配經核對的自簽憑證是合法情境。
- 不連線或修改真實 NAS。

## 安全性不變條件

- 允許具有效 host 的 `https://` URL，path 僅可為空字串或 `/`。
- 允許 IPv4、括號 IPv6、一般 hostname、`.local` hostname 與大小寫不同的 HTTPS scheme。
- 拒絕 HTTP、其他 scheme、scheme-relative URL、空 host、URL 內帳密、query、fragment、非根 path、無效 port、控制字元、空白及反斜線解析歧義。
- 設定檔與 `NAS_ORIGINS` 在一般 `config.load()` 階段拒絕。
- `nas setup` 的命令列及既有檔案值必須在寫檔前拒絕。
- 直接建立 `PasswordBackend` 時再次驗證，避免繞過設定載入層。
- 拒絕時使用既有 `ConfigError` 或 `NasError`，不得讀取或輸出密碼、SID、SynoToken。

## 決策與理由

選擇在 `nas.config` 建立共用 password origin validator，並由設定載入、setup 與 `PasswordBackend` 重複使用。理由是這三條資料流最後都會攜帶管理員憑證，共用解析規則可避免其中一條漏驗。

否決只在 `PasswordBackend.select_origin()` 檢查。雖然能阻止網路連線，但 `nas setup` 可能先把無效值寫進設定檔，錯誤也會延後到執行期。

否決把所有 `chrome_origins` 一併限制為 HTTPS。Chrome backend 的安全模型不同，擴大修改會混入另一項相容性決策。

否決要求系統 CA 驗證。內網 IP 常使用 DSM 自簽憑證，本 Issue 只要求加密傳輸；明確核對憑證身分由 Issue #2 處理。

## 實作計畫

### 階段 1：建立 Issue #1 獨立基準

**目標**：從 `main` 的乾淨基準證明不安全 origin 目前可達 Password backend。

**步驟**：

1. 在 `tests/config_check.py` 增加設定檔及 `NAS_ORIGINS` 的惡意與合法案例。
2. 在 `tests/onboard_check.py` 增加 setup 不得寫入無效 origin 的案例。
3. 在 `tests/tls_check.py` 直接建立 `PasswordBackend`，確認 HTTP 與解析歧義 URL 在修正前會被接受。
4. 執行三個聚焦測試並保存 RED 證據。

**狀態**：完成。已取得設定檔、直接建構與 setup 寫檔前防護的 RED 證據。

### 階段 2：實作共同驗證邊界

**目標**：以最小變更在所有 password origin 入口套用相同規則。

**步驟**：

1. 在 `nas/config.py` 新增 validator，使用標準函式庫解析 URL、port、IP 及 hostname。
2. 在 `config.load()` 驗證設定檔與環境變數合併後的 `origins`。
3. 在 `nas/onboard.py` 的 setup 輸入與 `_merged()` 寫檔前驗證既有設定值。
4. 在 `PasswordBackend.__init__()` 加入最後一道驗證，將 `ConfigError` 轉成 CLI 可處理的 `NasError`。
5. 不變更 `chrome_origins`。

**狀態**：完成。共同 validator 已套用至設定載入、setup 與 `PasswordBackend`。

### 階段 3：驗證與自查

**目標**：證明惡意表示被拒絕，合法的內網 IP HTTPS 與 IPv6 不受影響。

**測試**：

- `python3 tests/config_check.py`
- `python3 tests/onboard_check.py`
- `python3 tests/tls_check.py`
- `python3 -m compileall -q nas tests`
- `tests/run_offline.sh`
- `git diff --check`

完整離線套件若仍出現基準既有的 Python 3.14 `discover_check.py` 大小寫比對失敗，必須獨立列出，不得為了全綠混入本 Issue。

**狀態**：完成，但完整離線套件保留一項與本 Issue 無關的基準失敗，詳見下方驗證結果。

## 驗收條件

1. HTTP 與其他非 HTTPS scheme 在網路連線前被拒絕。
2. 無 host、含帳密、query、fragment、非根 path、無效 port、控制字元、空白或反斜線的 URL 被拒絕。
3. `nas setup` 遇到無效命令列或既有檔案 origin 時，不修改設定檔。
4. 設定檔、`NAS_ORIGINS`、setup 與直接 `PasswordBackend` 建構均有回歸測試。
5. 合法的內網 IPv4 HTTPS、括號 IPv6 HTTPS 與 hostname HTTPS 通過。
6. Chrome backend 行為與 Issue #2 的 TLS pin 行為沒有變更。
7. 不新增執行期第三方套件。

## 現有候選修正的處理

先前整合分支 `fix/security-review-20261213` 的 commit `790556d` 同時包含 9 個 Issue，只作為候選實作參考，不直接 cherry-pick，也不修改或刪除。

本 Issue 將從 `main` 建立獨立 RED 測試與最小修正。Issue #1 完成 PR 與人工合併後，Issue #2 再從更新後的 `main` 開始，避免同一檔案的交錯變更被錯誤歸屬。

## 計畫審查結果

第一輪工程自查確認，單純沿用整合 commit 的 validator 不足以完整符合「有效 host」與「setup 寫檔前拒絕」要求，因此計畫新增 hostname 解析歧義案例，並明確涵蓋 `onboard._merged()`。

第二輪對抗自查確認，不能用「內網沒有公有憑證」作為允許 HTTP 的理由。TLS 加密與公有 CA 信任是不同問題，合法內網 IP 應走 HTTPS 加 Issue #2 的自簽憑證 fingerprint pin。

實作期間的真實路徑自查另發現：`config.load()` 拒絕不安全的 `NAS_ORIGINS` 後，`setup` 與 `doctor` 會使用 `load_defaults()` 繼續處理。已在 `nas/onboard.py` 封住此 fallback，setup 在寫檔前拒絕，doctor 則只回報設定錯誤，不對被拒絕的 origin 做 TCP 探測。否決讓 fallback 繼續探測，因為那會繞過共同驗證邊界；也否決靜默改寫成 HTTPS，因為無法證明目標真的提供 TLS。

本輪未使用 subagent。理由是 Issue #1 範圍小且需要連續共享目前 Git 拆分背景；依專案規則由主 agent 分兩輪獨立檢查並明確記錄結果。

## 實作與驗證結果

### RED 證據

- `python3 -E -s -B tests/config_check.py`：失敗，基準版本接受 HTTP password origin。
- `python3 -E -s -B tests/tls_check.py`：失敗，直接建立 `PasswordBackend` 可接受 HTTP origin。
- `python3 -E -s -B tests/onboard_check.py`：失敗，setup 會先寫入無效命令列 origin。
- 新增 fallback 測試後，`tests/onboard_check.py` 再次失敗，證明不安全的 `NAS_ORIGINS` 可讓 setup 在拒絕前改寫檔案。
- 新增錯誤訊息測試後，`tests/config_check.py` 再次失敗，證明無效 port 片段會被底層 `ValueError` 帶入錯誤訊息。

### GREEN 與合法案例

- `python3 -E -s -B tests/config_check.py`：通過。
- `python3 -E -s -B tests/onboard_check.py`：通過。
- `python3 -E -s -B tests/tls_check.py`：通過。
- `python3 -m compileall -q nas tests`：通過。
- 合法內網 IPv4、括號 IPv6、`.local` hostname 與大寫 HTTPS scheme 通過。
- Chrome backend 的 HTTP `chrome_origins` 回歸案例仍通過，確認本 Issue 未改變其既有政策。
- 無效 URL 的錯誤訊息不再包含原始 port 片段，例外鏈亦不顯示底層解析訊息。

### 完整離線套件與限制

- `tests/run_offline.sh`：除 `discover_check.py` 外，其餘檢查通過；整體結束碼為 1。
- `discover_check.py` 在 Python 3.14.7 將 `TimeoutError` 與小寫 `timeout` 做區分大小寫比對，因此失敗。以 `git archive HEAD` 建立未修改基準副本後重跑同一測試，得到相同失敗，確認不是 Issue #1 造成。
- `uv python find 3.8` 顯示本機沒有 Python 3.8，因此最低支援版本的實際執行尚未驗證。實作只使用 Python 3.8 標準函式庫與相容語法。
- 未連線真實 NAS，未驗證真實 DSM、自簽憑證與實體網路環境；這些不在本 Issue 的離線驗收範圍。
