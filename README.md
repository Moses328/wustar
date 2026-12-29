# 球探預測 Pro (`yuce`)

實時爬取 **球探體育 / 新球體育（Titan007）** 全球外圍賽事與 **香港賽馬會（HKJC 足智彩）** 開盤數據的量化足球預測系統，採用 **iOS 2026 Spatial Liquid Glass** 介面設計，並內建防未來數據洩漏的模組化 SQLite 賽果與多莊家賠率爬蟲引擎。

## 核心功能

- **模組化 `httpx` 防封鎖爬蟲 (`crawler/` + `scraper.py`)**：
  - **`crawler/fetcher.py`（抓數據）**：基於 `httpx.Client(http2=False)` HTTP/1.1 Session 連接池復用，支援 `1.5–4.0` 秒隨機延遲、遇 `403`/`429`/`5xx`/Timeout 自動指數退避重試與結構化日誌（`logs/scraper.log`），並自動偵測 UTF-8 BOM 與 GB2312/GB18030 編碼。
  - **`crawler/parser.py`（解析數據）**：自動剝離球探內嵌 HTML 標籤（如中立場 `<font>`）、精準對齊香港/北京時區（`+08:00`）ISO 開賽時間、檢查盤口封盤標記並隔離賽中滾球數據。
  - **`crawler/storage.py`（寫入 SQLite）**：於 `data/yuce_odds.db` 建立標準化 `matches` 及 `odds_snapshots` 資料表——已完場（`FT`）賽果唔重複插；賽前賠率嚴格執行 `status = 'SCHEDULED'` 且 `recorded_at < kickoff_time` 雙重防未來數據洩漏檢查；賠率僅喺數值變動或超過指定間隔先新增快照。
- **初盤 → 即時水位 1 秒級追蹤 (`server.py` + SQLite + SSE)**：自動輪詢皇冠、Bet365、澳彩、利記、立博、易勝博、韋德、10BET、盈禾、18Bet 及香港馬會賠率，即時推送至前端曲線圖與 `SQLite 防洩漏快照` 檢視器。
- **香港馬會（足智彩）專區細分**：自動識別 `HK Jockey Club (ID=432)` 開盤賽事，細分為 `全部馬會賽事`、`一級焦點聯賽`、`AI 高信心重心`、`初→即水位異動`、`入球大細精選` 及 `即場滾球 / 臨場`。
- **六因子量化預測引擎 (`predictor.py`)**：結合去水真實勝率、初即水位異動、馬會 vs 外圍防守偏差、雙變量泊松期望入球（xG & Top 5 波膽）、近期贏盤率及首發身價／傷停折損。

## 啟動方式

```bash
# 安裝輕量依賴
pip install -r requirements.txt

# 1. 啟動實時預測 Web 伺服器 (含背景自動爬蟲與 SSE 串流)
python3 server.py --port 18780

# 2. 獨立執行防封鎖禮貌爬蟲 (1.5-4.0s 隨機延遲寫入 data/yuce_odds.db)
python3 scraper.py

# 3. 檢視 SQLite 入庫統計與樣本數據
python3 scraper.py --inspect-only

# 4. 補抓指定歷史日期完場賽果 (如 20261228)
python3 scraper.py --archive-date 20261228

# 5. 執行自動化測試
pytest -v tests/
```
