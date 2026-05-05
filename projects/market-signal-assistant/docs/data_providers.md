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
