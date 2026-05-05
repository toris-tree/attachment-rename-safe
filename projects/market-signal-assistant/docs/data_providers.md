# Market Signal Assistant free data providers

MSA is observe-only. This layer fetches research context only; it does not place trades, connect to brokers, or auto-apply changes.

## Safety model

- `config/data_providers.json` controls all external calls.
- `external_calls_enabled=false` blocks network calls.
- `fail_closed=true` means stale/missing provider data marks context unavailable.
- Cache lives under `state/provider_cache/` with timestamps.
- Stale cache is not silently usable for research or golden promotion.
- `ok_to_auto_apply` remains false.

## No-key sources

- Yahoo chart endpoint: price/volume candles and SPY/QQQ/VIX regime proxies.
- Stooq CSV: price fallback.
- SEC submissions/companyfacts: filings, events, fundamentals by CIK.
- GDELT: broad news/event mentions, low-confidence label.

## Optional keyed sources

These are disabled by default and only work if enabled plus env var exists:

```bash
export FRED_API_KEY="..."
export FMP_API_KEY="..."
export ALPHA_VANTAGE_API_KEY="..."
export FINNHUB_API_KEY="..."
```

SEC should use a real contact user agent:

```bash
export MSA_SEC_USER_AGENT="MarketSignalAssistant contact@example.com"
```

## Enable/disable

Edit `config/data_providers.json`:

```json
{
  "external_calls_enabled": true,
  "providers": {
    "yahoo_chart": {"enabled": true}
  }
}
```

Check status:

```bash
python3 live/cli.py data-status
```

## Limitations

Yahoo, Stooq, and GDELT are free/public endpoints and can change or rate-limit. When unavailable, MSA marks context unavailable instead of fabricating context. Treasury CSV is disabled until a stable endpoint/shape is selected.

## Research-context additions

- SEC filings context is implemented through `sec_submissions` and official EDGAR filing text classification, but remains disabled until `MSA_SEC_USER_AGENT` is set. It classifies recent 8-K/10-Q/10-K text for earnings, guidance, dilution/offering, merger, bankruptcy, and auditor-change flags.
- Treasury yield-curve context uses the no-key Treasury daily rates CSV for 3M, 2Y, 10Y, and 30Y. It adds curve inversion/rate-stress flags to macro context.
- VIX term structure uses Yahoo chart symbols `^VIX9D`, `^VIX`, and `^VIX3M` when available.
- Earnings/corporate-action risk uses Yahoo chart events for earnings, splits, and dividends. Earnings within the configured block window and split events block golden setups; dividends are warnings.
- Provider health is tracked in `state/provider_health.json` and included in provider consensus. Repeated provider failures degrade provider health and can set provider conflict.

All additions remain observe-only and fail-closed. Missing/stale provider data becomes `DATA_BLOCKED`/unavailable context rather than a false clean signal.
