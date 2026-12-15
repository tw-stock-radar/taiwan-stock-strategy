# 台股多策略觀測（GitHub 組織公開版）

盤後更新的台股觀測網站：盤後總覽、自選股、類股資金流向、多策略篩選器
（老王技術面、爆量突破、投信認養、土洋同買、三率三升、低基期高殖利率）
與自訂條件交集、個股技術／籌碼／營收／估值／股利五維評分卡與支撐壓力。

## 部署架構與公開性（先看這段）

- **GitHub 組織**：`tw-stock-radar`（中性名稱）。
- **公開程式庫**：`tw-stock-radar/taiwan-stock-strategy`。
- **網站**：GitHub Pages 公開唯讀，預計網址
  <https://tw-stock-radar.github.io/taiwan-stock-strategy/>。
  網址只顯示組織名稱，不顯示個人 GitHub 帳號。
- 因為程式庫公開，**程式碼、更新流程、盤後資料與 6 檔自選股
  （2330、2308、3090、3030、2303、2317）任何人都能查看**。
- 公開組織成員、提交作者與提交紀錄仍可能讓人追溯到個人帳號；中性組織名
  只能避免網址直接揭露帳號，不能保證完全匿名。
- 不要把個人資料、Token 或私人文件放進 repo；Token 只能放 GitHub Secrets。

## 本機執行

```bash
python3 scripts/update_data.py          # 抓盤後資料，產生 data/latest.json
python3 scripts/build_site.py           # 只組裝公開檔案到 _site/
python3 -m http.server 8000 --directory _site
# 開 http://localhost:8000
```

更新程式只用 Python 標準函式庫，不需安裝套件。可選環境變數：

- `FINMIND_TOKEN`：FinMind token（提高額度）。無 token 也可跑，但額度較低。
  Token 只能放環境變數／GitHub Secrets，**不要寫進 repo**。
- `MAX_TECH_STOCKS`（預設 150）：計算技術指標的成交金額前 N 名股票數。
- `MAX_FIN_STOCKS`（預設 70）：計算三率三升的候選股數。

## 部署：GitHub 組織 + GitHub Pages

1. 建立中性名稱組織 `tw-stock-radar`，並在組織下建立 **public** repo
   `taiwan-stock-strategy`，把本專案內容推上 `main` 分支。
2. Repo Settings → Pages → Build and deployment → Source 選
   **GitHub Actions**。
3. （可選）Settings → Secrets and variables → Actions 新增
   `FINMIND_TOKEN`。
4. Actions workflow **Update data and deploy GitHub Pages** 會在以下情況執行：
   - 平日**台灣時間 18:30**（UTC 10:30，cron `30 10 * * 1-5`）排程；
   - 手動 `workflow_dispatch`；
   - push 到 `main`（忽略 `data/**` 與 `README.md`）。
5. workflow 先執行 `scripts/update_data.py`，把更新後的
   `data/latest.json` 以 `[skip ci]` 提交回 repo 防止迴圈，再執行
   `scripts/build_site.py` 組裝 `_site/` 並部署 GitHub Pages。

`build_site.py` 只複製 `index.html`、`manifest.webmanifest`、`sw.js`、
`assets/`、`data/latest.json` 與 `config/watchlist.json` 到 `_site/`；
`scripts/`、`tests/`、README 與 `.github/` 不會成為網站檔案，但因程式庫
公開，它們仍可在 GitHub 上被查看。

### 更新與失敗行為

- GitHub 排程在高負載時可能延遲，網站會顯示實際資料日期。
- 核心資料來源失敗時，更新程式以非零代碼結束、workflow 停止且不提交、
  不部署，GitHub Pages 繼續提供上一版資料，不會用假資料覆蓋。
- 若資料沒有變化，workflow 不建立空提交，但仍會部署目前版本。
- 公開 repo 長期沒有活動時，GitHub 可能停用 scheduled workflow；屆時需到
  Actions 頁面重新啟用。

## 改自選股

編輯公開 repo 的 `config/watchlist.json`（代號、名稱、市場）；提交到
`main` 後 workflow 會重新部署，下一次資料更新也會納入新清單；自選股
一定會納入技術指標與歷年股利計算。請注意自選股清單本身是公開的。

## 資料來源

| 資料 | 來源 |
|---|---|
| 上市日成交、本益比／殖利率／股價淨值比、月營收、綜合損益表、加權指數 | TWSE OpenAPI（openapi.twse.com.tw） |
| 上櫃行情、估值、三大法人、月營收 | TPEx OpenAPI（www.tpex.org.tw/openapi） |
| 上市三大法人買賣超（含近 6 個交易日算投信連買） | TWSE 三大法人買賣超日報 T86 |
| 千張大戶／散戶持股比例 | TDCC 集保戶股權分散表開放資料 |
| 個股歷史價格（均線／KD／MACD／量比）、單季財報三率、自選股歷年股利 | FinMind API（finmindtrade.com） |

授權提醒：公開部署前請自行確認各來源的授權與再散布條件（政府資料開放
授權、證交所／櫃買中心／集保中心使用條款、FinMind 服務條款），並保留
來源標示。本專案在頁面與 `data/latest.json` 的 `meta.sources` 都標示來源
與資料日期；抓不到的資料一律標示「未取得」，不用假資料補齊。

## 策略與分數定義（固定規則）

- **老王技術面**：收盤站上 20MA、MA5 > MA10 > MA20、KD 的 K > D。
- **爆量突破**：量比（對前 5 日均量）≥ 1.5、收盤突破前 20 日高點且當日上漲。
- **投信認養**：投信連續買超 ≥ 3 個交易日（目前僅上市，T86 近 6 日計算）。
- **土洋同買**：外資與投信同日買超。
- **三率三升**：單季毛利率、營業利益率、淨利率較前一季上升，且營業利益率 > 0、
  月營收年增 > 0（涵蓋候選股前 N 名與自選股）。
- **低基期高殖利率**：殖利率 ≥ 4%、本益比 0–15、股價淨值比 ≤ 1.5。
- **五維分數**（0–100）：技術（均線位置／排列、KD、MACD、乖離過熱扣分）、
  籌碼（法人買賣超方向、投信連買、大戶持股）、營收（年增與累計年增）、
  估值（本益比與股價淨值比）、股利（殖利率）。缺資料維度不計分，
  綜合分為可用維度平均。

## 已知限制

- 技術指標僅涵蓋成交金額前 150 名與自選股（FinMind 額度考量），其餘標示未取得。
- 上櫃法人僅最新一日，無投信連買天數；上櫃財報三率未串接官方檔，
  僅候選股經 FinMind 計算三率趨勢。
- 上市財報三率為年初累計期間；金融等特殊業別不在一般業損益表內。
- 分點主力集中度、景氣燈號、台指期夜盤、融資維持率、台積電 ADR 溢價：
  未串接免費公開來源，頁面明示，不顯示假資料。
- PWA 僅基本支援（manifest + service worker）；資料與頁面採 network-first，
  離線時顯示最後一次快取。

## 免責聲明

本網站整理公開盤後資料並以固定規則計算指標與分數，僅供研究與資訊參考，
不構成投資建議、要約或保證獲利。資料可能延遲、缺漏或因來源修正而變動；
投資決策請自行查核原始來源並評估風險。
