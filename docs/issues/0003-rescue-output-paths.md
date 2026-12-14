# Issue #3：Rescue 輸出路徑不得逃出指定工作目錄

GitHub Issue：`q0821/synology-nas-cli#3`

規劃基準：`main` commit `fe5c88284f8efbd1cf63196df18032330f324f54`

目前分支：`fix/issue-3-rescue-output-paths`

## 問題

Rescue 的 File Station 目錄列舉結果來自可能已遭入侵的 NAS。回應中的檔名會形成相對路徑，並用於本機 capture pull、manifest 檔案核對、ciphertext 暫存與 decrypt output。若回應含有 `..`、絕對路徑、反斜線或指向 root 外的 symlink，直接使用 `os.path.join()` 可能把檔案寫到指定工作目錄之外，或讀取 root 外的檔案作為 manifest 核對對象。

具體資料流為：

1. `NasFiles.walk()` 讀取 File Station 回應的 `name` 與 `path`。
2. `step_pull()` 將 `rel` 接到 capture 目的目錄，開啟固定名稱的 `capture.json`，並將 manifest 內的 `regions[].file` 接到 checksum 路徑。
3. `step_sample()` 從指定的 NAS sample 路徑產生本機副本名稱。
4. `step_decrypt()` 將 `rel` 接到 ciphertext copy root 與使用者指定的 decrypt output root。
5. `NasFiles.fetch()` 或 toolkit decrypt 程式在該路徑建立檔案。

## 目標

1. 所有來自 NAS 或其 capture manifest 的相對路徑，在接到本機輸出 root 前必須通過同一個安全函式；固定名稱的 manifest 與 sample recovered output 也必須使用同一函式，避免既有 symlink 繞過。
2. 拒絕空路徑、`.`、`..`、空路徑元件、POSIX 絕對路徑、Windows drive 絕對路徑、反斜線與 NUL。
3. 確認正規化後的目的地仍位於指定 root 內。
4. 拒絕可信 output root 本身、root 以下既有父路徑元件或既有目的檔本身為 symlink。
5. 合法巢狀相對路徑繼續支援 pull、sample copy 與 decrypt output。

## 範圍

- `nas/rescue.py`
- `tests/rescue_check.py`
- 本規格與驗證紀錄

## 不處理項目

- 不修改 NAS 端 capture root script 的既有 fd-based `O_NOFOLLOW` 防護，該流程已在另一個信任邊界處理 NAS 本機 symlink。
- 不重新設計 File Station API、Rescue 工作目錄格式、resume state 或 toolkit 介面。
- 不處理有本機寫入權限的另一個攻擊者在「路徑檢查後、檔案建立前」置換目錄的競爭條件。此 Issue 的攻擊者控制 NAS 回應，不假設同時控制本機檔案系統；既有檔案建立仍使用 `O_EXCL`。
- output root 由使用者或 WorkDir 建立，視為可信 anchor；不拒絕 root 以上的系統或使用者路徑祖先 symlink。否決以 `realpath(root) != root` 全面拒絕，因為 macOS 的 `/var` 系統別名與掛載路徑會形成誤判。root 本身及 root 以下由 NAS 相對路徑選到的 symlink 仍必須拒絕。
- 不把 `%2e%2e` 或 Unicode 類似字元視為路徑穿越。這些值不會由目前檔案系統路徑層進一步 URL decode，過度拒絕會破壞合法檔名。
- 不修改由已 pin toolkit 在本機產生的 candidate key 檔名，除非實作驗證發現它能繞過本 Issue 的 NAS 路徑邊界。

## 安全性不變條件

- 不可信 `rel` 必須是非空字串，且以 `/` 分隔後每個元件都不是空字串、`.` 或 `..`；`null`、數字、陣列與物件都必須以明確 `NasError` 拒絕。
- 不可信 `rel` 不得以 `/` 或 `\\` 開頭，不得含 `\\`、NUL 或 Windows drive prefix。
- `os.path.commonpath()` 必須證明目的地仍位於正規化後的 root 內；跨 drive 或其他 `ValueError` 必須拒絕。
- 若可信 root 本身、root 以下任何已存在的中間元件或目的地本身是 symlink，必須明確失敗，不得靜默跳過或跟隨。
- 非 symlink 的既有普通目的檔仍依原本 resume 行為跳過，不覆寫。
- 合法的 `pid-202/maps/1000-2000.bin` 與 `sub/b.jpg.L0CK3D` 必須維持可用。
- 路徑錯誤只能包含路徑 metadata，不得包含解密金鑰、NAS 帳密、SID 或 SynoToken。

## 決策與理由

選擇建立單一 `safe_output_path(root, rel)`，並在 capture pull、manifest、sample 與 decrypt 的所有本機路徑 sink 使用。理由是問題類型是「不可信相對路徑接到可信 root」，共同函式能讓所有目前路徑採用同一個拒絕規則，避免只補被點名的一行。

否決只使用 `os.path.abspath()` 或 `os.path.normpath()`。這些函式會把 `..` 正規化成看似合法的 root 外路徑，但不會表達「輸入本身不得含路徑穿越元件」的安全規則。

否決只用字串 `startswith(root)`。`/safe/root2` 可能錯誤通過 `/safe/root` 的字首檢查，應使用 `os.path.commonpath()`。

選擇拒絕目的檔本身是 symlink。否決只檢查父目錄，因為 manifest checksum 會開啟目的檔讀取；若目的檔是 symlink，仍可能讀到 root 外內容，且 resume 路徑會把它誤認為既有合法輸出。

選擇拒絕 Windows drive prefix 與反斜線。理由是 Rescue 工作目錄可能位於不同平台，安全規則應採可攜的相對 POSIX 路徑語意，不能讓同一個 NAS 回應在不同作業系統得到不同結果。

## TDD seam

1. `safe_output_path(root, rel)`：用固定惡意字串與實際 symlink fixture 驗證拒絕規則，並用合法巢狀路徑作 control。
2. `step_pull()` 搭配 fake `NasFiles.walk()`／manifest：惡意路徑必須走到真正 caller 並被拒絕，root 外不得產生或讀取檔案。
3. `tests/rescue_check.py` 既有完整 `rescue()` 流程：合法 capture pull、sample 與巢狀 decrypt output 必須持續成功。

使用者已於 2026-12-14 授權後續內部計畫由 agent 自行確認，本 Issue 的上述 seam 一併確認。

## 實作計畫

### 階段 1：基準與 RED

**目標**：證明既有完整 Rescue 流程可運作，且目前缺少統一路徑拒絕邊界。

1. 執行 `python3 -E -s -B tests/rescue_check.py`，建立合法完整流程 baseline。
2. 新增固定惡意路徑案例：空字串、`.`、`..`、`../outside`、`a/../../outside`、`a//b`、POSIX 絕對路徑、Windows drive、反斜線、NUL 與非字串 JSON 值。
3. 新增 root symlink、中間 symlink 與目的檔 symlink 案例。
4. 新增 fake `NasFiles.walk()` 的惡意 `rel` 與惡意 manifest `regions[].file` caller 測試，斷言 root 外無檔案。
5. 新增固定 `capture.json` 與 sample recovered output 的 symlink 案例。
6. 新增合法巢狀路徑 control。
7. 執行聚焦測試並保存 RED 證據。

**狀態**：完成。先確認既有完整 Rescue 流程通過，再依序觀察到 helper 不存在、`step_pull()` 接受 walk traversal、manifest traversal、固定 manifest symlink、sample output symlink 與 decrypt traversal 等 RED；每個 slice 均在最小實作後轉綠。

### 階段 2：共用安全路徑邊界

**目標**：以最小共用函式關閉所有已確認的本機輸出 sink。

1. 在 `nas/rescue.py` 新增不可信相對路徑解析與安全 join 函式。
2. 將 capture pull 目的地、固定 `capture.json` 與 manifest `regions[].file` 改走共用函式。
3. 將 sample 本機副本與 recovered output 路徑改走共用函式。
4. 將 decrypt output 與 ciphertext copy 路徑改走共用函式。
5. 保留合法巢狀目錄、resume、`O_EXCL` 與 mode 行為。

**狀態**：完成。共同 helper 已套用 pull、固定 manifest、manifest region、sample copy／output 與 decrypt copy／output；File Station metadata 也會在形成 `rel` 前驗證型別與空值。

### 階段 3：驗證與 review

**目標**：確認問題類型已完整關閉，且沒有破壞救援流程。

1. 執行 `python3 -E -s -B tests/rescue_check.py`。
2. 執行 `python3 -m compileall -q nas tests` 與 `git diff --check`。
3. 執行 `tests/run_offline.sh`，將既有失敗與本次回歸分開記錄。
4. 對真實 diff 做 Standards、Spec 與對抗式 review，逐項檢查所有來源、sink、symlink 與合法 control。
5. 建立含 AI 協作及 `Human-Review: 僅下指令` 的本機 commit。
6. PR 前貼出完整 push 與 PR 內容取得確認，不自行 merge。

**狀態**：實作、聚焦測試與三軸 review 已完成。本文件將由本階段的本機 commit 收錄；push 與 PR 必須另經使用者確認。

## 驗收條件

1. 路徑穿越、POSIX／Windows 絕對路徑、反斜線、空元件與 NUL 均被拒絕。
2. root、中間元件及目的檔 symlink 均被拒絕。
3. capture pull、manifest 核對、sample copy、decrypt copy 與 decrypt output 全部使用共同安全路徑函式。
4. 合法巢狀檔案仍能下載、核對及解密。
5. `rescue_check.py` 通過。
6. 不新增執行期第三方套件。

## 候選修正的處理

整合分支 `fix/security-review-20261213` 的 commit `790556d` 只作為候選參考，不直接 cherry-pick。候選已建立共同函式並套用主要 sink，但規劃盤點發現仍需確認或補強：

- Windows drive 形式的絕對路徑。
- 目的檔本身為 symlink 時的 manifest 讀取與 resume 語意。
- 共同函式以外是否仍有 NAS 路徑可直接抵達本機讀寫 sink。

## 計畫 review 結果

工程 review 發現 helper 單元測試無法證明 caller 已接線，並指出 manifest 的 path 值可能不是字串。計畫因此新增 `step_pull()` 惡意 walk／manifest 測試與非字串 fixture。

對抗 review 發現固定 `capture.json` 本身仍可能是 symlink，且 sample recovered output 未列入候選修正。計畫因此要求兩者也使用共同安全函式，並增加 final symlink 與 sample output symlink 測試。

兩個 reviewer 都確認合法巢狀路徑、resume 與 `O_EXCL` 應保留。TOCTOU 需要同步控制本機檔案系統，超出本 Issue 明定的 NAS 回應攻擊者模型，因此維持不處理並保留理由。

## 實作與驗證結果

日期：2026-12-14（Asia/Taipei）

- 【已驗證】修改前 `python3 -E -s -B tests/rescue_check.py` 通過，建立合法完整流程 baseline。
- 【已驗證】RED 分別重現：共同 helper 不存在；惡意 `NasFiles.walk()` 讓 `step_pull()` 接受 `../escaped.bin`；manifest `regions[].file` 可讀取 per-PID 目錄外檔案；固定 `capture.json` symlink 會被跟隨；sample recovered output symlink 會讓 toolkit 寫到 root 外；decrypt traversal 同時影響 plaintext output 與 ciphertext copy。
- 【已驗證】`safe_output_path()` 拒絕空值、非字串、`.`、`..`、空元件、POSIX 絕對路徑、逐元件 Windows drive prefix、反斜線、NUL，以及可信 root 本身、root 以下父元件與 final symlink。
- 【已驗證】真實 remote `NasFiles.walk()` fixture 的 `name: null` 會明確拋出 `NasError`，不再偶然拋出 `TypeError`。
- 【已驗證】修改後 `python3 -E -s -B tests/rescue_check.py`、`python3 -m compileall -q nas tests` 與 `git diff --check` 通過。
- 【已驗證】`tests/run_offline.sh` 的其餘檢查通過；`discover_check.py` 在 Python 3.14.7 因 `TimeoutError` 與小寫 `timeout` 的既有大小寫斷言失敗。本 Issue 未修改該檔案，將此獨立相容性問題與 Rescue 結果分開記錄。
- 【已驗證】Standards review 無 blocker；保留三個 fake workdir 與 monkeypatch 的少量重複，因其各自證明不同 caller 已接線，屬低風險 judgement call。
- 【已驗證】Spec review 的 output root 祖先範圍已透過 threat model 決策結清；root 以上為可信 anchor，root 本身及其下方元件仍拒絕 symlink。
- 【已驗證】對抗 review 發現的非字串 File Station metadata 與巢狀 drive prefix 已修正，複核未發現新的可利用 bypass。
- 【未驗證】未使用真實受感染 NAS 的 capture 資料或真實解密金鑰驗收，避免對外部設備與證據造成副作用。
