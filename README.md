# CPU／GPU 效能排行

CPU、GPU 的跑分、功耗和比較頁位於專案根目錄。在這裡執行 `python -m http.server 8000`，即可開啟 [效能比較頁](http://localhost:8000/)或[效能與能耗比較頁](http://localhost:8000/2.html)。

## JSON 資料

| 檔案 | 整理時筆數 | 格式 |
| --- | ---: | --- |
| [`cpus.json`](cpus.json) | 6,081 | 每筆為一個單路 CPU 型號 |
| [`gpus.json`](gpus.json) | 3,055 | 每筆為一個 GPU 型號 |
| [`cpu_detail_cache.json`](cpu_detail_cache.json) | 4,581 | 以 PassMark CPU ID 為索引，記錄 `threads` 和 `tdp_up` |

CPU 和 GPU 都有 `name`（型號）、`brand`（品牌）與 `category`（平台分類）。缺少的分數或規格用 `null` 表示。

| 資料 | 欄位 |
| --- | --- |
| CPU 規格 | `cores` 為實體核心數，`threads` 為執行緒數 |
| CPU 跑分 | `multi_score` 為 PassMark CPU Mark，`single_score` 為單執行緒評分 |
| CPU 功耗與效能 | `tdp` 為典型 TDP（W），`tdp_up` 為 TDP Up（W）。`power_perf_tdp` 與 `power_perf_tdp_up` 分別為多核分數除以對應瓦數 |
| GPU 跑分與規格 | `g3d_mark` 為 PassMark G3D Mark，`vram_mb` 為顯示記憶體（MB） |
| GPU 功耗與效能 | `tdp` 為典型 TDP（W），`power_perf` 為 G3D Mark 除以典型 TDP |

CPU 首筆是 AMD Ryzen Threadripper PRO 9995WX，96 核心、192 執行緒、多核 171059 分。GPU 首筆是 GeForce RTX 5090 D，G3D Mark 42507 分、顯示記憶體 32768 MB。

## 根目錄舊資料

| 已移除的檔案 | 取樣結果 |
| --- | --- |
| `cpu-rank.csv`、`gpu-rank.csv` | 第一列是來源網址，第二列有 `name`、`score`、`percentage` 欄名。資料列以名次開頭，例如 CPU 的 `1,AMD EPYC 7763,87767,100,` 和 GPU 的 `1,GeForce RTX 3080 Ti,26658,100,` |
| `cpu_data220905_4227_cpu.bmcx.com.json` | 4,228 筆，欄位為 `id`、`pai_ming`（名次）、`ming_cheng`（名稱）、`shu_zhi`（分數）、`bai_fen_bi`（百分比） |
| `cpu_data_4410_tools.miku.ac.json` | 帶跳脫引號的匯出檔，解開後 `data` 有 4,410 筆，每筆有 `name`、`score`、`percentage` |
| `tools.miku.ac-gpu.har` | 舊 GPU 排行的瀏覽器網路封存 |

原始檔案可從 Git 歷史查閱。

## 每週自動更新

[`update-cpu-gpu.yml`](.github/workflows/update-cpu-gpu.yml) 每週一台北時間 **09:23** 執行，也能在 GitHub 的 **Actions → Update CPU and GPU rankings → Run workflow** 手動執行。將工作流程放到預設分支，並在 **Settings → Secrets and variables → Actions** 設定以下兩個 repository secrets。資料來源須允許在此儲存庫保存與發布跑分，且跑分尺度須與現有 PassMark 資料相容。

| Secret | JSON 回應格式 |
| --- | --- |
| `CPU_DATA_URL` | `{"data": [...]}`，每筆須有 `name` 和 `cpumark`。可附 `thread`、`cpuCount`、`cores`、`secondaryCores`、`logicals`、`secondaryLogicals`、`tdp`、`cat` 和 PassMark `id` |
| `GPU_DATA_URL` | `{"data": [...]}`，每筆須有 `name` 和 `g3d`。可附 `memSize`（如 `8 GB`）、`tdp`、`cat` |

工作流程下載並驗證兩份總表，比對型號時忽略大小寫並合併多餘空白。每個新型號只追加一次，既有分數和規格會保留。有新增才會提交兩個排行檔的變更。HTTP 錯誤、空回應或資料格式錯誤會使工作流程失敗並保留原始資料。GitHub 可能延遲排程，公開儲存庫連續 60 天無活動時，排程可能被停用。[GitHub Actions 排程說明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

原腳本使用 PassMark 榜單背後的網站端點。本次測試中，榜單回傳 HTTP 403，直接讀取端點只取得空清單。PassMark 的正式資料服務採授權訂閱，也限制公開轉載。[PassMark 資料授權說明](https://www.passmark.com/services/market-analysis.php)

## 本機更新

在環境變數設好資料來源後，於專案根目錄執行：

```sh
python -m pip install "requests>=2.32,<3"
python passmark_mega_scraper.py --no-detail
```

`--no-detail` 只抓兩份總表並沿用既有 CPU 詳情快取。預設寫入腳本所在的專案根目錄，也可用 `--outdir` 指定其他資料目錄。未設定來源的本機執行會使用原有 PassMark 網站端點。
