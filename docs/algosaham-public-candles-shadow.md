# Algoseham public candle source — shadow integration

## Discovery

The public advanced-chart bundle uses this endpoint:

`GET https://algosaham.ir/api/symbol/candles?insCode={insCode}&adjusted={0|1}[&interval=60]`

No login cookie or API token was required in the read-only probe performed on 2027-01-02.

Observed response schema:

- Daily: `{ insCode, adjusted, interval: "D", candles: [[YYYYMMDD, open, high, low, close, volume], ...] }`
- Hourly: `interval: "60"`; rows add a seventh field containing a Unix timestamp.
- The chart client exposes daily, hourly and other interval controls. This shadow client intentionally enables only daily and 60-minute data until the remaining intervals are independently verified.
- The chart UI disables price adjustment for intraday data. The client therefore rejects `adjusted=true` for 60-minute bars.

## Live probe (2027-01-02)

For فولاد (InsCode `46348559193224090`):

- Raw daily: 4,299 rows; latest observed session 2026-12-30.
- Adjusted daily: 4,299 rows; latest observed session 2026-12-30.
- 60-minute: 344 rows; latest observed session 2026-12-30.

These are point-in-time observations, not guaranteed permanent limits or service-level commitments.

## Shadow-only scope

`scripts/algosaham_candles.py` is a read-only fetcher and strict schema validator. It does not yet replace or supplement the production X2 candle collector, write to Cloudflare KV, or publish market files.

Before wiring it into the main collector:

1. Cross-check a sample of daily raw/adjusted OHLCV against the existing TSETMC/Mofid/BrsApi sources for multiple symbols.
2. Verify that the hourly epoch timestamps' timezone and bar-boundary semantics match the chart.
3. Verify coverage and freshness across بورس and فرابورس symbols, including IPOs, halted symbols and renamed instruments.
4. Add bounded retries, per-symbol rate control, source freshness checks and fallback rules.
5. Only then expose the feed to the stochastic shadow evaluator.

## Local probe

```bash
python scripts/algosaham_candles.py 46348559193224090
python scripts/algosaham_candles.py 46348559193224090 --adjusted
python scripts/algosaham_candles.py 46348559193224090 --interval 60
```

The probe prints metadata and the last three bars, not the full history.
