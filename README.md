# SNS-Bot

一個基於 [py-cord](https://github.com/Pycord-Development/pycord) 開發的 Discord 社群媒體工具機器人，提供多平台貼文預覽、社群帳號訂閱管理、Melon 音樂榜單查詢與實用工具指令。

---

## 功能一覽

### 1. 社群連結預覽 (`/preview`)
支援一次輸入單一或多個連結，**全平台統一使用 Discord Components V2 卡片呈現**，並共用 `sns-core`（`sns_core.clients.discord_cards`）的平台設定、色條、圖示與元件輔助工具：

- 預設完整顯示所有圖片、影片與長文附件（依原貼文圖影順序排列），並提供 `spoiler`（加上防雷遮罩）選項；Threads 原貼文標記防雷時亦會自動套用。
- 自動處理 HEIC/HEIF 圖片轉 JPG，並針對 Meta CDN（Instagram／Threads）以附件上傳避免阻擋 Discord Proxy。
- **平台圖示（Application Emoji）**：依當前 Bot 動態查詢 `sns_*` 名稱（`sns_x`、`sns_instagram`、`sns_threads`、`sns_weverse`、`sns_berriz`、`sns_bstage`、`sns_pluschat`），若該 Bot 尚未建立會自動從官方圖示上傳；有圖示時卡片底部僅顯示 `<emoji> • <t:...:s>`，無圖示時退回顯示平台名稱。
- **多張卡片合併與回覆續接**：同一篇貼文在 Discord 上限內（4000 字元、10 個上傳檔、伺服器上傳容量上限、40 個元件）會將多張卡片合併於**同一則訊息**；當被迫拆成第 2 則以上訊息時（例如 IG／Threads 超過 10 張需重傳圖片，或影片超過上傳上限），後續訊息會以 `followup` **回覆第 1 張卡片**，確保仍能一眼辨識屬於同一篇貼文。

| 平台 | 支援特色 |
| --- | --- |
| **Threads** (`threads.com`) | 支援 `/share/` 短連結、回覆串原貼文上下文合併、文字附件（Text Attachment）完整分段、原貼文防雷自動套用、圖影原順序內嵌播放與引用貼文 |
| **Instagram** (`instagram.com`) | 支援 `p` / `reel` / `reels` / `stories` 與 `/share/` 短連結解析、圖影原順序內嵌，失敗時自動降級替代預覽連結 |
| **X / Twitter** (`x.com`, `twitter.com`) | 支援推文文字、多圖與 `video.twimg.com` MP4 影片直接內嵌 MediaGallery（非直連影片超限時才退回 `fixvx.com`） |
| **Weverse** (`weverse.io`) | 支援貼文內容、照片與公開影片原順序內嵌（與 `YouTube-Bot` 共用 `sns_core.clients.weverse`） |
| **Berriz** (`link.berriz.in`, `berriz.in`) | 支援貼文內容與媒體預覽 |
| **b.stage / Plus Chat** (`*.bstage.in`, `artist.mnetplus.world`, `story/feed`) | 支援貼文內容與媒體預覽 |

### 2. 帳號訂閱管理（Firestore）
搭配 `sns-core` 的 `FirestoreSubscriptionStore` 管理各頻道的訂閱清單，取消訂閱指令支援即時自動補完（Autocomplete）：

- `/bstage_subscribe`、`/bstage_unsubscribe`：訂閱／取消訂閱 **b.stage** 與 **Mnet Plus（Plus Chat）** 帳號
- `/youtube_subscribe`、`/youtube_unsubscribe`：訂閱／取消訂閱 **YouTube** 頻道（追蹤一般影片、Shorts 與直播）
- `/berriz_subscribe`、`/berriz_unsubscribe`：訂閱／取消訂閱 **Berriz** 帳號
- `/weverse_subscribe`、`/weverse_unsubscribe`：訂閱時輸入藝人關鍵字（例如 `QWER`），必須從自動補完清單選擇社群，不能直接輸入數字 ID 或未選取的名稱。搜尋無結果或服務失敗時請稍後重試；新增前會再次搜尋並驗證社群，失敗不會建立訂閱。取消訂閱的補完限於目前 Discord 頻道；清單最多顯示 25 筆。重複訂閱不會重設進度。

Weverse 訂閱資料使用 Firestore `Weverse` collection，文件 ID 透過 `sns_core.clients.weverse.artist_document_id` 安全化（例如 `Weverse/QWER`），並保留 `artist_name`、`community_id`、`discord_channel_id` 和游標。每個社群全域只能訂閱一個 Discord 頻道；建立前依社群 ID 查詢，因此改名後也不會重新訂閱。Weverse 訂閱只建立 Firestore 紀錄，實際輪詢由 `YouTube-Bot` 的 `weverse.scheduled` worker 負責。

### 3. Melon 音樂榜單 (`/melon_chart`)
查詢韓國 Melon 即時與各週期榜單：`TOP100`、`HOT100`、`日榜`、`周榜`、`月榜`。

### 4. 實用工具與互動
- `/hammertime`：輸入台灣時間，例如 `2026/12/25 19:30` 或 `2026-12-25 19:30`；秒數可省略，只輸入日期則預設為當日 00:00。回覆完整日期時間（`:F`）、簡短日期時間（`:f`）和相對時間（`:R`）預覽及可複製的時間戳語法。
- **安全刪文**：回覆機器人發送的訊息並輸入 `@機器人 delete`，會跳出含 30 秒逾時保護的確認按鈕

---

## 專案結構

```text
SNS-Bot/
├── main.py                         # Bot 進入點、Firebase 初始化與刪文確認互動
├── commands/
│   ├── utility_commands.py         # /preview, /hammertime
│   ├── subscription_commands.py    # b.stage / YouTube / Berriz / Weverse 訂閱指令
│   └── chart_commands.py           # /melon_chart 榜單查詢指令
├── services/
│   └── preview_service.py          # 預覽核心服務（Components V2 卡片、媒體下載、防雷與自動上傳 emoji）
├── utils/
│   └── url_utils.py                # 縮網址工具（da.gd / TinyURL / spoo.me 多重容錯）
├── threads_crawler.py              # Threads 爬蟲（HTML / GraphQL、回覆串與文字附件解析）
├── instagram_crawler.py            # Instagram GraphQL / Embed 爬蟲
├── twitter_crawler.py              # X / Twitter 爬蟲
├── weverse_crawler.py              # Weverse 爬蟲（透過 sns-core 共用客戶端）
├── berriz_crawler.py               # Berriz 爬蟲
├── bstage_crawler.py               # b.stage / Plus Chat 爬蟲
├── youtube_crawler.py              # YouTube Data API 爬蟲
├── melon_chart.py                  # Melon 榜單爬蟲
├── song.py                         # 榜單歌曲資料結構
├── tests/                          # 單元測試套件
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
| `DISCORD_CARD_COLOR_<PLATFORM>` | 選填 | 覆寫指定平台卡片色條（來自 `sns-core`） |
| `DISCORD_CARD_EMOJI_<PLATFORM>` | 選填 | 覆寫指定平台 Application Emoji 名稱（來自 `sns-core`） |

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
