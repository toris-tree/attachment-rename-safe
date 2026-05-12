# MSA golden calibration — 2026-05-12

## Why this change happened
Sam clarified that `golden` is reserved only for rare, truly actionable setups with near-elite expected earnings potential.

Recent audit findings:
- Morning radar was overstating momentum names as golden-like.
- Internal `ACTIONABLE_GOLDEN` history over the last ~12 days concentrated almost entirely in two names (`RKLB`, `BILL`) with many repeated scans rather than distinct opportunities.
- Some actionable labels were still appearing with weak context for Sam's standard, including:
  - non-ideal regime (`CHOP` / `TRANSITION` history)
  - elevated risk
  - merely acceptable execution
  - extension warnings like `extended_but_expanding`
- The live engine currently scans only `watchlist + active holdings`, so absence of gold cannot be interpreted as absence across the broader market.

## Changes applied
1. `candidate_radar.py`
   - Removed morning-report golden labels.
   - Morning radar now uses watchlist-only wording.

2. `live/state_machine.py`
   - `GOLDEN` now requires:
     - bullish trend
     - volume z-score >= 3
     - strong relative strength
     - `execution_state == CLEAN`
     - `distance_from_ma20_atr <= 1.5`
   - This blocks extended breakout names from being labeled golden.

3. `config/state_priority_matrix.json`
   - `ACTIONABLE_GOLDEN` now requires:
     - `setup_state == GOLDEN`
     - `regime_state == RISK_ON`
     - `risk_state == NORMAL`
     - `execution_state == CLEAN`
   - This removes `TRANSITION`, `CHOP`, `ELEVATED`, and `ACCEPTABLE` from actionable-golden eligibility.

## Intended effect
- `golden` becomes much rarer and closer to Sam's intended meaning.
- Strong but imperfect setups should fall back to `CONFIRMED`, `TRIGGERED`, or watchlist-only language.
- Repeated rescans of the same name should no longer be mistaken for a stream of distinct elite opportunities.

## Still needed
1. Broaden discovery beyond the current 11-symbol live universe.
2. Add candidate-episode tracking so one name persisting for hours is treated as one opportunity, not many.
3. Build outcome review / attribution so golden rules can be judged by follow-through, not just inputs.
4. Revisit delivery policy so true actionable-golden cases surface cleanly when desired.

## Review rule
Before loosening golden criteria again, compare any proposed rule change against this note and verify it does not reintroduce:
- CHOP/TRANSITION actionable gold
- elevated-risk actionable gold
- acceptable-only execution as gold
- extended setups being treated as gold
- morning radar using golden language for non-actionable names
