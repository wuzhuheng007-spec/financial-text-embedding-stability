# Weekly research update · November 24–30, 2026

I spent this week on a question that comes before testing a return forecast. When a post mentions QQQ, can we tell whether the author is expressing a view on the ETF itself? A ticker can appear in an ad, a list of stocks, or a post whose actual argument is about another asset.

## Completed this week

- Collected an English-language historical sample from X across a ten-year window using prespecified trading days and time slots. The collection preserves empty searches, incomplete pages, and duplicate matches so we can reconstruct which periods were observed. The historical data are sampled rather than continuous.
- Added a two-year view to the research dashboard. It shows the monthly share of authors taking a bearish position, its change in percentage points, and the QQQ closing price on separate axes. Each point exposes its numerator and denominator. The current view uses a monthly sample. [Chart implementation](https://github.com/wuzhuheng007-spec/financial-text-embedding-stability/commit/943d8495e91f540839690b9ed3dc7d3b9751bf16)
- Built and exercised a resumable GPU classification workflow. Each batch is checked against its input and model version. The analysis code tracks whether both collection and labeling are complete before counting a day as eligible. [Classification and analysis workflow](https://github.com/wuzhuheng007-spec/financial-text-embedding-stability/commit/693e32a6265dfabb050b7d9e87ad629998e3aea8)
- Finished a Chinese and Japanese collection on the same sampled hours as the recent English series. The coverage check separates posts that mention the ETF, the index, and other instruments. Those distinctions matter before comparing sentiment across languages. [Matched-hour collection](https://github.com/wuzhuheng007-spec/financial-text-embedding-stability/commit/ef4e4ab4bb4bc314bbe11572dfdb8c2087834c2b)
- Made the research page reuse an unchanged queue summary and verified the market-data feed at the first expected quote after a market closure. [Dashboard read path](https://github.com/wuzhuheng007-spec/financial-text-embedding-stability/commit/a148e9a9d0a308f7fd0bfe2af9f3cd6815468b62) · [Feed acceptance](https://github.com/wuzhuheng007-spec/financial-text-embedding-stability/commit/0bea4cd1fdf6b78ffe64e11c859f79b1a50b10da)

## In progress

- The full English GPU labeling run is underway. I started reviewing original posts by hand. I am checking cases where a bearish or neutral post gets labeled bullish, and where a rule for removing promotions could also discard a genuine directional view. An independent second review is still pending. [Filtering and comparison code](https://github.com/wuzhuheng007-spec/financial-text-embedding-stability/commit/940e6c4fa3dcb952458ca3b851c80124400dd8c1)
- Once the validated labels are merged, I can build weekly author shares, show gaps where a week lacks eligible observations, and compare the full monthly series with the smaller sample currently on the dashboard. Chinese and Japanese direction labels are a separate validation step.

## Next research question

I will compare subsequent ten-trading-day returns for different levels of bearish sentiment within range-bound, drawdown, and rebound periods. The benchmark is the usual up rate in the same market regime. I will report the number of eligible dates and separate market episodes, and check whether any difference holds in a later period. Likes and follower counts observed at collection time can be examined separately as retrospective descriptors. Return-prediction results are still pending.
