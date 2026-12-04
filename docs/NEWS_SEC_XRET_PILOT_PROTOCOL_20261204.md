# News + SEC filings → next-day market-adjusted return: pilot protocol / 新闻 + SEC 财报 → 次日市场调整后收益：试点协议

Frozen config: `configs/news_sec_xret_pilot_v1.json` (committed before any label was read). Code: `scripts/news_sec_xret/`.
Tests (synthetic only): `tests/test_news_sec_xret.py`. This public file contains no real counts, prices, text or identifiers beyond public SEC CIKs.
冻结配置在读取任何标签之前提交。本文件不含真实计数、价格、原文或非公开标识。

All settings marked **PILOT_PENDING_ADVISOR** (benchmark SPY, horizon, beta window) await the advisor's confirmation.
标为“待导师确认”的设定：SPY 基准、预测期限、beta 窗口。

## 1. Row = one company × one trading day / 每家公司、每个交易日一行

| Field / 字段 | Meaning / 含义 |
|---|---|
| `row_id`, `ticker`, CIK, PERMNO | shared company key / 双方共用公司标识（CIK 为主键；PERMNO 为行情键；新闻按带日期的代码别名映射，例 FB→META 2022-06-09） |
| `cutoff_utc` | 15:30 America/New_York on day t / 预测截止时刻（收盘前） |
| `sec_accession`, `sec_published_at`, `sec_first_received_utc` | latest original 10-K/10-Q accepted by the cutoff; EDGAR acceptance time (clock read as New York time, the later of two readings) and the time this system first fetched it / 财报公开时间与系统首次收到时间分开保存 |
| `news_keys`, `news_published_at`, `news_received_at`, `news_status` | articles with available_at = max(published, received) in (previous cutoff, cutoff]; `HAS_NEWS` / `NO_NEWS` (source up, none) / `SOURCE_MISSING` (source not covering the window) / 区分“确实没有新闻”和“新闻源缺数据” |
| price features | beta and lagged excess returns, through t−1 only / 只用到 t−1 |
| `label`, `label_matures_date` | scoring only / 仅用于到期评分 |
| `data_class` | `HISTORICAL_EXPLORATION` if any input was first received by this system after the cutoff, else `FORWARD_VERIFIABLE` / 历史首次可得时间无法核验 → 历史探索数据 |

After-close news falls after the 15:30 cutoff and therefore enters the next trading day's prediction. 盘后新闻进入下一次预测。
Regression test: an article arriving 1 s after the cutoff (and one published before but received after) changes neither that day's features nor any of the four predictions, and appears in the next day's row.
回归测试：截止后才到的新闻不改变当天特征和预测。

## 2. Target (frozen before results) / 目标（先冻结再看结果）

- Primary: next-day **open-to-close** company return − β̂ₜ × SPY open-to-close return. Blocked on current inputs: the local daily price extract has no opening price.
- Pilot run (computable now): next-day **close-to-close** total return (CRSP `DlyRet`) − β̂ₜ × SPY `DlyRet`.
- β̂ₜ: OLS with intercept on the 252 trading days ending t−1, ≥126 paired observations; total-return basis (CRSP `DlyRet`, split/distribution adjusted). Future SPY return is used only at scoring.
- QQQ benchmark and multi-factor adjustment: later sensitivity checks. QQQ 或多因子调整留作后续敏感性检验。

## 3. Four groups, one comparison / 四组公平比较

A = price history; B = A + latest SEC filing; C = A + same-period news; D = A + SEC + news.
Same company-days, same ridge regression, same alpha grid and the same validation split for every group. SEC (MD&A embedding → PCA k=4 fitted on the training fold, days since filing, 10-K flag, change vs previous filing) and news (log count, title embedding PCA, source-ok flag) are encoded separately, standardized on the training fold, then concatenated.
Evaluation: expanding window, quarterly test blocks, training rows purged when their label window reaches the test block; squared error and MAE; paired loss differences D−A, D−B, D−C (plus B−A, C−A) with a moving-block bootstrap over whole trading days (block 21); per-company and leave-one-company-out; the five most extreme days removed as an event check. Daily cross-sectional rank correlation is reported only with ≥20 companies per day.

## 4. Model-stability bridge / 接上模型稳定性

Fix filing texts, news, companies, dates and retrieval scope; swap only the SEC representation cell and compare per-day company prediction ranks, errors, and the D−B / D−C advantage. Cells: MiniLM-L6-v2 @128 and @123 (chunk axis, runs now); PIT-4B-201912 / PIT-4B-202412 × 128 / 123 (year axis; same family and code bytes, pinned revisions and weight hashes in `configs/pit_sec_2020_protocol.json`; the later checkpoint differs in both training steps and corpus months, so a version difference is an observation, not an effect of the cutoff alone). A leakage control for the year axis: compare the two checkpoints on filings accepted before 2019-12 (both saw that period) versus 2020–2024 (only the later one did); a gap that appears only in the second set is the leakage signature.

## 5. Forward log (6–9 months) / 前瞻记录

`scripts/news_sec_xret/forward_log.py`: hash-chained, append-only. PREDICTION written at generation (cutoff, generation time, input snapshot hashes, model and config versions, all four groups); SCORE appended after the label matures, referencing the prediction hash; a second prediction for the same cutoff or a second score is refused, so issued values are never replaced. Open-weight models: repo, revision, weight and tokenizer sha256, precision, device. Closed APIs: vendor version string, call time, request configuration, raw response hash, and a stated reproducibility boundary (the vendor may change the model behind the same name). The scheduled daily job is **not enabled** until the advisor confirms universe, benchmark and prediction time.

## 6. Extensions, in priority order / 扩展优先级

1. Market-adjusted return (this pilot).
2. Future realized volatility. Label: sum of squared 5-minute (or 30-minute) regular-session returns over the next 1/5/21 days, log; needs intraday bars for every company. Baselines: HAR-RV (daily/weekly/monthly lags), EWMA, GARCH(1,1) on daily returns when intraday data are absent.
3. Future realized covariance across companies. Label: realized covariance matrix from synchronized intraday returns (refresh-time or 5-minute grid) over the horizon. Checks: every predicted matrix positive semi-definite (eigenvalues ≥ 0, repaired by eigenvalue clipping and reported); compared against historical sample covariance and Ledoit–Wolf shrinkage; evaluated by QLIKE / Frobenius loss and then by minimum-variance portfolio risk, turnover and cost.
Pending source: reference papers Mihai offered to share (PENDING). 待补来源：Mihai 答应分享的参考论文。

## 7. Minimal fields needed from Khalil / Khalil 需提供的最小字段表

| Field | Why |
|---|---|
| company name, CIK, ticker used, status (covered / failed / excluded) + reason | compute the real overlap with this project; failures included |
| doc_id, CIK, accession, form, section, report period, EDGAR acceptance time, retrieval time | join to the company-day panel by availability time |
| raw-bytes sha256, parsed-text sha256, token count | prove both sides encode the same text |
| model id, pinned revision, weights + tokenizer sha256, max tokens | model identity for the stability bridge |
| chunk length, overlap, pooling/aggregation, precision, normalisation, dimension | representation cell definition |
| vectors file (doc_id → vector) + file sha256, count, width | B-group features |
| time each vector was computed | separates historical reconstruction from forward-usable inputs |
| per-variant stability metrics already computed (optional) | compare with this pilot's swap |

## 8. Re-run / 复跑

```
python -m scripts.news_sec_xret.sec_fetch --config configs/news_sec_xret_pilot_v1.json --private <private dir>
python -m scripts.news_sec_xret.prices --config configs/news_sec_xret_pilot_v1.json --resolve-from <CRSP 2025 csv> --private <private dir> --segments <CRSP daily csvs in date order>
python -m scripts.news_sec_xret.sec_text --private <private dir> --model-dir <pinned MiniLM dir>
python -m scripts.news_sec_xret.run_pilot --config configs/news_sec_xret_pilot_v1.json --private <private dir>
python -m pytest -q tests/test_news_sec_xret.py
```
The live news export (`news_live_export.jsonl`) is a read-only query of the production news store; it and all prices, texts and vectors stay in the private directory.
