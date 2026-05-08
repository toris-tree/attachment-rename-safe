# MSA Watchlist Governance

Purpose: make MSA useful for Sam's entry/exit decisions, not just technically correct.

## Decision standard

MSA recommendations are observe-only and must help answer one of two questions:

1. **Entry:** What are the strongest tickers worth watching now?
2. **Exit:** Is any current holding showing a strong exit signal?

Everything else is noise unless it changes one of those decisions.

## Add-to-watchlist logic

A ticker can be proposed for watchlist add when it meets most of these:

- Strong entry confidence, normally >= 75.
- Bullish price structure: above 20-day trend, preferably above 50-day trend.
- Volume confirmation: abnormal volume, high relative volume, or accelerating volume.
- Relative strength vs QQQ/SPY is positive, preferably strong.
- Not too extended from the 20-day moving average; if extended, the report must label chase risk.
- No obvious hard blockers from filings/corporate events/provider conflicts.
- It is liquid enough to be realistically tradable.

Escalation format:
- ticker
- confidence
- 2-4 strongest reasons
- cautions/chase risk
- suggested action: add to watchlist, keep observing, or pass

No auto-buying. Adding to the watchlist is for monitoring only.

## Remove-from-watchlist logic

A ticker can be proposed for watchlist removal when one or more persist:

- Entry confidence drops below ~45.
- It loses bullish trend / breaks below key moving averages.
- Relative strength turns weak.
- Volume confirmation disappears for multiple checks.
- It becomes chronically noisy: repeated alerts without improving setup.
- A hard blocker appears.

Removal should usually require persistence across multiple checks unless the signal is clearly broken.

## Holdings logic

For active holdings, report only strong exit signals. Suppress routine status.

Strong exit signal examples:
- Lost 20-day trend plus weak relative strength.
- Below 50-day trend with high-volume selling.
- Confirmed negative event / filing / hard blocker.
- Multiple independent bearish signals at once.

If there is no strong exit signal, the holding section should simply say no strong exit signals.

## Ongoing usefulness review

Tori should regularly review whether MSA is too strict or too loose:

Too strict if:
- Several days pass with no actionable candidates.
- Market has obvious movers but MSA misses them.
- Top 5 are mostly below the strong-entry threshold.

Too loose if:
- Many proposed candidates quickly weaken.
- Alerts are mostly chase-risk / overextended names.
- Sam reads the report and still gets no decision help.

Adjustments Tori can make internally:
- tune confidence thresholds
- add/remove candidate-universe names
- improve scoring weights
- suppress noisy sections
- escalate only when a decision is needed

Goal: useful entry/exit decision support, not maximum alerts.

## Manager / Sentinel escalation rule

Tori is the decision brain for MSA logic improvements. Sentinel and scheduled reviews can surface anomalies, drift, missed candidates, noisy thresholds, and proposed changes, but Tori decides whether a logic change is actually useful.

Escalate to Sam via Signal when:
- a proposed change conflicts with the stated goal or risk posture
- a change could materially alter alert volume or watchlist composition
- evidence is ambiguous and human preference matters
- MSA finds a strong candidate/exit signal that needs timely human attention
- an automation/provider failure blocks useful market monitoring

Do not escalate routine “no change” reviews.

## Deterministic usefulness checks

Daily review should use these concrete signals, not vibes alone:

- **Decision yield:** Did MSA produce at least one candidate or exit item that could change Sam's action/watch plan?
- **Precision proxy:** Did yesterday's strong candidates remain above threshold or immediately collapse into removal/noise?
- **Miss check:** Did obvious high-volume movers appear outside MSA's top list? If yes, improve the front funnel/universe.
- **Noise ratio:** How many alerts/reports were read but did not change a decision? If high, suppress or tighten.
- **Coverage:** Did the scan include current watchlist, holdings, Finviz movers, and curated high-momentum names without exceeding scan caps?
- **Freshness:** Were candidates based on fresh enough data for the session?
- **Risk clarity:** Were chase risk, overextension, SEC/news blockers, and strong exit signals clearly separated from entry signals?

Weekend rule: no 15-minute market discovery or morning opening report while markets are closed. Use low-frequency SEC/news watch only.
