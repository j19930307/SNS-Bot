# SNS-Bot

一個基於 [py-cord](https://github.com/Pycord-Development/pycord) 開發的 Discord 社群媒體工具機器人，提供多平台貼文預覽、社群帳號訂閱管理、Melon 音樂榜單查詢與實用工具指令。

---

## 功能一覽

### 1. 社群連結預覽 (`/preview`)
支援一次輸入單一或多個連結，預設完整顯示所有圖片、影片與長文附件（超過單張卡片上限時自動續接），並提供 `spoiler`（加上防雷遮罩）選項；自動處理 HEIC/HEIF 圖片轉 JPG，並針對 Meta CDN 以附件上傳避免阻擋 Discord Proxy。

| 平台 | 支援特色 |
| --- | --- |
| **Threads** (`threads.com`) | 使用 **Discord Components V2** 卡片呈現，支援 `/share/` 短連結、回覆串原貼文上下文合併、文字附件（Text Attachment）、圖片與影片（≤ 9.5 MB）直接內嵌卡片播放、引用貼文與內嵌 Instagram 連結解析 |
| **Instagram** (`instagram.com`) | 支援 `p` / `reel` / `reels` / `stories` 與 `/share/` 短連結解析，失敗時自動降級替代預覽連結 |
| **X / Twitter** (`x.com`, `twitter.com`) | 支援推文文字、多圖與影片預覽（單一影片自動改用 `fixvx.com`） |
| **Weverse** (`weverse.io`) | 支援貼文內容與媒體預覽 |
| **Berriz** (`link.berriz.in`) | 支援貼文內容與媒體預覽 |
| **B.stage** (`story/feed`) | 支援貼文內容與媒體預覽 |

### 2. 帳號訂閱管理（Firestore）
搭配 `sns-core` 的 `FirestoreSubscriptionStore` 管理各頻道的訂閱清單，取消訂閱指令支援即時自動補完（Autocomplete）：

- `/bstage_subscribe`、`/bstage_unsubscribe`：訂閱／取消訂閱 **B.stage** 與 **Mnet Plus** 帳號
- `/youtube_subscribe`、`/youtube_unsubscribe`：訂閱／取消訂閱 **YouTube** 頻道（追蹤一般影片、Shorts 與直播）
- `/berriz_subscribe`、`/berriz_unsubscribe`：訂閱／取消訂閱 **Berriz** 帳號
- `/weverse_subscribe`、`/weverse_unsubscribe`：訂閱時輸入藝人關鍵字（例如 `QWER`），必須從自動補完清單選擇社群，不能直接輸入數字 ID 或未選取的名稱。搜尋無結果或服務失敗時請稍後重試；新增前會再次搜尋並驗證社群，失敗不會建立訂閱。取消訂閱的補完限於目前 Discord 頻道；清單最多顯示 25 筆。重複訂閱不會重設進度。

Weverse 訂閱資料使用 Firestore `Weverse` collection，文件 ID 為安全化的藝人名稱（例如 `Weverse/QWER`），並保留 `artist_name`、`community_id`、`discord_channel_id` 和游標。每個社群全域只能訂閱一個 Discord 頻道；建立前依社群 ID 查詢，因此改名後也不會重新訂閱。名稱中的 `/` 會替換為 `_`，無效或保留名稱及超過 Firestore 長度限制的名稱會安全化；若安全化後與其他社群的名稱衝突，會拒絕新增並提示使用者。相同文件 ID 的並發建立受 Firestore create 保護，但同社群以不同名稱同時建立仍可能重複。取消訂閱以藝人名稱選擇，僅列出當前頻道的訂閱；過長名稱若截斷後無法區分，會拒絕取消。不會自動遷移或刪除舊資料。

Weverse 訂閱只建立 Firestore 紀錄，不會由本機器人自行輪詢；需要另行部署相容的 worker。worker 首次輪詢必須以 `subscribed_at` 建立基準並處理訂閱後、首次輪詢前的貼文，不能直接跳到當時的最新貼文。

### 3. Melon 音樂榜單 (`/melon_chart`)
查詢韓國 Melon 即時與各週期榜單：`TOP100`、`HOT100`、`日榜`、`周榜`、`月榜`。

### 4. 實用工具與互動
- `/hammertime`：輸入台灣時間（`YYYY/MM/DD HH:MM:SS`），產生 Discord 動態時間戳格式（`:F`、`:f`、`:R`）
- **安全刪文**：回覆機器人發送的訊息並輸入 `@機器人 delete`，會跳出含 30 秒逾時保護的確認按鈕

---

## 專案結構

```text
SNS-Bot/
├── main.py                         # Bot 進入點、Firebase 初始化與刪文確認互動
├── commands/
│   ├── utility_commands.py         # /preview, /hammertime
│   ├── subscription_commands.py    # B.stage / YouTube / Berriz 訂閱指令
│   └── chart_commands.py           # /melon_chart 榜單查詢指令
├── services/
│   └── preview_service.py          # 預覽核心服務（Embed、Components V2、媒體下載與防雷）
├── utils/
│   └── url_utils.py                # 縮網址工具（da.gd / TinyURL / spoo.me 多重容錯）
├── threads_crawler.py              # Threads 爬蟲（HTML / GraphQL、回覆串與文字附件解析）
├── instagram_crawler.py            # Instagram GraphQL 爬蟲
├── twitter_crawler.py              # X / Twitter 爬蟲
├── weverse_crawler.py              # Weverse 爬蟲
├── berriz_crawler.py               # Berriz 爬蟲
├── bstage_crawler.py               # B.stage 爬蟲
├── youtube_crawler.py              # YouTube Data API 爬蟲
├── melon_chart.py                  # Melon 榜單爬蟲
├── song.py                         # 榜單歌曲資料結構
├── requirements.txt                # Python 相依套件
└── .github/workflows/
    └── github-actions.yml          # GitHub Actions 持續運行與自動接棒設定
```

---

## 本地開發與執行

### 環境需求
- Python **3.12+**
- Discord Bot Token（需啟用 Slash Commands 權限）
- Firebase Admin 金鑰（Base64 編碼後的 JSON）

### 安裝步驟

```bash
# 1. 建立並啟用虛擬環境
python -m venv .venv
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

# 2. 安裝相依套件
pip install -r requirements.txt

# 3. 安裝 Playwright 瀏覽器（部分爬蟲需要）
playwright install chromium
```

### 設定環境變數

在專案根目錄建立 `.env` 檔案：

| 變數名稱 | 必填 | 說明 |
| --- | :---: | --- |
| `BOT_TOKEN` | 是 | Discord Bot Token |
| `FIREBASE_ADMIN_KEY` | 是 | Base64 編碼的 Firebase Service Account JSON |
| `YOUTUBE_DATA_API_KEY` | 選填 | YouTube Data API v3 金鑰（使用 YouTube 訂閱功能時必填） |
| `MELON_TOP100_CHART_URL` | 選填 | Melon TOP100 榜單網址 |
| `MELON_HOT100_CHART_URL` | 選填 | Melon HOT100 榜單網址 |
| `MELON_DAILY_CHART_URL` | 選填 | Melon 日榜網址 |
| `MELON_WEEKLY_CHART_URL` | 選填 | Melon 周榜網址 |
| `MELON_MONTHLY_CHART_URL` | 選填 | Melon 月榜網址 |

### 啟動機器人

```bash
python main.py
```

### 執行自動化測試

```bash
python -m unittest discover -s tests -v
```

- 開立 PR 時由 [.github/workflows/tests.yml](.github/workflows/tests.yml) 自動執行單元測試。
- 推送至 `main` 部署時，[.github/workflows/github-actions.yml](.github/workflows/github-actions.yml) 也會在啟動 Bot 前先執行單元測試把關。

---

## GitHub Actions 部署

專案內建 [.github/workflows/github-actions.yml](.github/workflows/github-actions.yml) 讓 Bot 可透過 GitHub Actions 持續運行：

- **觸發方式**：推送至 `main`（忽略純 Markdown 變更）、手動 `workflow_dispatch`，以及每 6 小時保底排程（`17 */6 * * *`）
- **自動接棒機制**：單次 Job 最多執行 355 分鐘，於第 5 小時 20 分自動透過 `gh workflow run` 觸發下一次接棒執行，並以 `concurrency` 避免重複實例同時上線
- **需設定的 GitHub 設定**：
  - **Repository Secrets**：`BOT_TOKEN`、`FIREBASE_ADMIN_KEY`、`YOUTUBE_DATA_API_KEY`
  - **Repository Variables**：`MELON_TOP100_CHART_URL`、`MELON_HOT100_CHART_URL`、`MELON_DAILY_CHART_URL`、`MELON_WEEKLY_CHART_URL`、`MELON_MONTHLY_CHART_URL`
