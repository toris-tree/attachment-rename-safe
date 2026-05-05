#!/usr/bin/env python3
from __future__ import annotations
import json, os, tempfile, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "extreme_golden_list.py"

def row(**kw):
    base = {
        "ticker":"TEST", "final_state":"EXTREME_GOLDEN", "actionable":True, "suppressed":False, "blockers":[],
        "score":99, "confidence":0.996, "regime_score":95, "risk_score":5, "labels":["extreme_golden"],
        "regime":"supportive", "negative_evidence_scan":True,
        "thesis":{"written_thesis":"x","base_case":"base","invalidation_condition":"bad news","time_horizon":"60 days"},
        "evidence":[
            {"category":"earnings","ts":"2099-01-01T00:00:00Z"}, {"category":"guidance","ts":"2099-01-01T00:00:00Z"},
            {"category":"demand","ts":"2099-01-01T00:00:00Z"}, {"category":"analyst","ts":"2099-01-01T00:00:00Z"},
            {"category":"regime","ts":"2099-01-01T00:00:00Z"}
        ]
    }
    base.update(kw); return base

def run_scan(rows):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(rows, f); p=f.name
    out = subprocess.check_output([sys.executable, str(SCRIPT), "scan", p], text=True, env=ENV)
    return json.loads(out)

def assert_true(name, cond):
    if not cond: raise AssertionError(name)

with tempfile.TemporaryDirectory() as data_dir:
    ENV = os.environ | {"MSA_EXTREME_GOLDEN_DATA_DIR": data_dir}
    res = run_scan([row()]); assert_true("valid extreme adds", len(res["added"]) == 1)
    res = run_scan([row()]); assert_true("duplicate open candidate deduped", len(res["deduped"]) == 1)
    res = run_scan([row(final_state="WATCH")]); assert_true("watch rejected", len(res["added"]) == 0)
    res = run_scan([row(labels=["extreme_golden","liquidity_risk"])]); assert_true("blocked label rejected", len(res["added"]) == 0)
    res = run_scan([row(evidence=row()["evidence"][:2])]); assert_true("weak evidence rejected", len(res["added"]) == 0)
    brief = subprocess.check_output([sys.executable, str(SCRIPT), "morning-brief"], text=True, env=ENV); assert_true("morning brief emits", "Extreme Golden" in brief)
print("PASS 6/6 extreme golden revised tests")
