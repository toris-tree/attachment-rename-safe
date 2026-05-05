# MSA Extreme Golden System

## Purpose

This adds a tiny, ultra-selective research-only list for rare tickers that the Market Signal Assistant considers **Extreme Golden**. It is not a trading bot. It does not buy, sell, size positions, or execute orders.

The feature exists to:

1. Detect very rare, high-confidence opportunities during the day.
2. Notify immediately when a ticker qualifies as an Extreme Golden candidate.
3. Track the candidate separately from holdings until the user manually marks it owned.
4. Include both current holdings and unowned Extreme Golden candidates in the morning brief.
5. Reassess daily so a prior candidate/holding can become HOLD, REVIEW, or STRONG EXIT SIGNAL if news/regime/thesis changes.

## Core boundary

Candidate is not a holding.

- Candidate: system detected it; user has not necessarily bought it.
- Holding: user manually marked it as owned.
- The system can notify and track, but does not trade.

## Qualification logic

A ticker qualifies only if all gates pass:

- `final_state == EXTREME_GOLDEN`
- `actionable == true`
- `suppressed == false`
- `blockers == []`
- `score >= 98`
- `confidence >= 0.995`
- `regime_score >= 90`
- `risk_score <= 10`
- label includes `extreme_golden`
- no blocked labels such as fraud/accounting/legal/liquidity/missing-data risk
- at least 5 evidence items
- at least 3 evidence categories
- no unresolved contradiction
- negative-evidence scan completed
- written thesis present
- base case present
- invalidation condition present
- time horizon present
- evidence is fresh
- regime is supportive or neutral-supportive

Valuation warning is a caution, not an automatic rejection, unless paired with stronger risk labels or thesis/regime deterioration.

## Approximate hold window

Each candidate gets a planning window:

- minimum: 30 days
- base: 60 days
- maximum: 180 days

This is not a sell date. Morning reports and daily reassessment override the planned window if the thesis breaks.

## Instant notification requirements

When a new Extreme Golden candidate is detected intraday, the alert should include:

```text
EXTREME GOLDEN CANDIDATE: <TICKER>
Confidence: <confidence>
Approx hold: <base days> days base / <min-max day range>
Status: candidate, not owned unless manually marked
Why: <base case / thesis summary>
Invalidation: <main invalidation condition>
Action: review manually; no auto-buy
```

The included script writes alerts to:

```text
data/extreme-golden/alerts_outbox.jsonl
```

Wire your existing OpenClaw notification layer to read that outbox and send the message. Keep the outbox append-only or mark delivery with a separate append-only delivery log.

## Morning brief requirements

The morning brief should include these sections:

### 1. Current holdings

For each holding:

- ticker
- owned/not owned status
- thesis status
- HOLD / REVIEW / STRONG EXIT SIGNAL
- days held vs approximate hold window
- current confidence
- invalidation watch
- reason for any changed status

### 2. Extreme Golden candidates not yet owned

For each candidate:

- ticker
- first detected date/time
- approximate hold window
- current confidence
- still valid: yes/no
- reason to buy/watch/pass manually
- key evidence
- invalidation condition

### 3. Changes since yesterday

Include:

- new Extreme Golden candidate
- candidate expired or invalidated
- holding upgraded/downgraded
- strong exit signal
- thesis changed
- regime changed

## Strong exit / review logic

Strong exit signal if any:

- core thesis broken
- guidance revised down
- fraud/accounting risk
- major regime turns hostile
- liquidity or credit stress
- evidence score below threshold for 2 scans

Review if any:

- valuation risk extreme
- momentum breakdown
- insider/institutional distribution
- earnings event with unclear setup
- contradictory news unresolved

## Commands

Scan a JSON report/signals file:

```bash
python3 scripts/extreme_golden_list.py scan path/to/signals.json
```

Generate morning brief block:

```bash
python3 scripts/extreme_golden_list.py morning-brief
```

Run tests:

```bash
python3 tests/run_extreme_golden_tests.py
```

## Files

```text
config/extreme_golden_policy.json
scripts/extreme_golden_list.py
tests/run_extreme_golden_tests.py
schemas/extreme_golden_policy.schema.json
schemas/extreme_golden_candidate.schema.json
data/extreme-golden/events.jsonl
data/extreme-golden/candidates.jsonl
data/extreme-golden/alerts_outbox.jsonl
data/extreme-golden/holdings.jsonl
data/extreme-golden/morning_brief_extreme_golden.json
```
