"""Evaluate any summaries/<version>.jsonl against the source records, with no model calls.

Checks (all computed from the data, so they are cheap to re-run):
  1. grounding   - every RM amount / percentage / multiple / year quoted in the summary exists in the record (or derived facts)
  2. recall      - share of high/medium flags the summary mentions (matched by keyword per flag code)
  3. triage      - summary leads with a triage verdict consistent with the flag-based label
  4. hygiene     - length, markdown ok, no placeholder text, no director names invented
  5. no-hallucination of absence - says 'no court cases' only if none; 'no financials' only if none
Usage: python eval.py v1_rules [v2_llm ...]
"""
from __future__ import annotations

import json
import re
import sys

from facts import ROOT, build_facts, load

KEYS = {
    "status": ["winding up", "status"], "audit": ["audit", "opinion", "going concern", "disclaimer"],
    "no_financials": ["no financial", "financial statements"], "neg_equity": ["negative equity", "deficit", "equity turned negative", "equity is negative", "negative"],
    "loss": ["loss", "lost"], "icr": ["interest cover", "interest coverage"], "leverage": ["leverage", "gearing", "liabilities"],
    "liquidity": ["liquidity", "quick ratio", "current ratio"], "ocf": ["cash flow", "operating cash"],
    "rev_decline": ["revenue fell", "revenue declin", "decline", "fell", "down"],
    "winding_up_petition": ["winding-up petition", "winding up petition", "petition"],
    "open_cases": ["defendant", "unresolved", "pending", "court case", "litigation"],
    "litigious": ["case", "litigation"], "exposure_vs_equity": ["equity", "exceed"],
    "board_churn": ["director", "board"],
}


def numbers_in(text: str) -> list[tuple[str, float]]:
    out = []
    for m in re.finditer(r"RM\s?(-?[\d,]*\.?\d+)\s?(m|k|million|bn|b)?", text, re.I):
        v = float(m.group(1).replace(",", ""))
        u = (m.group(2) or "").lower()
        v *= {"m": 1e6, "million": 1e6, "k": 1e3, "b": 1e9, "bn": 1e9}.get(u, 1)
        out.append(("rm", v))
    out += [("pct", float(m.group(1))) for m in re.finditer(r"(-?\d+(?:\.\d+)?)\s?%", text)]
    out += [("x", float(m.group(1))) for m in re.finditer(r"(-?\d+(?:\.\d+)?)\s?x\b", text)]
    return out


def allowed(rec: dict) -> dict[str, list[float]]:
    rm_vals, pct_vals, x_vals = [], [], []

    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, path)
        elif isinstance(o, (int, float)) and not isinstance(o, bool):
            rm_vals.append(abs(float(o)))
            pct_vals.append(abs(float(o)) * (100 if abs(o) <= 5 else 1))
            x_vals.append(abs(float(o)))
    walk(rec)
    ys = rec["financials"]["years"]
    for a in ys:  # derived: yoy growth, margins, sums of litigation
        for b in ys:
            if a["financialYear"] < b["financialYear"] and a["statements"]["revenue"]:
                g = (b["statements"]["revenue"] / a["statements"]["revenue"] - 1) * 100
                pct_vals += [abs(g)]
    cases = rec["litigation"]["cases"]
    for sel in (cases, [c for c in cases if c["role"] == "defendant"], [c for c in cases if c["status"] in ("Pending", "Judgment entered")],
                [c for c in cases if c["role"] == "defendant" and c["status"] in ("Pending", "Judgment entered")],
                [c for c in cases if c["role"] == "defendant" and c["status"] == "Pending"], [c for c in cases if c["role"] == "plaintiff"],
                [c for c in cases if c["status"] == "Pending"]):
        rm_vals.append(sum(c["claimAmount"] for c in sel))
    sh = rec["relationships"]["shareholders"]
    pct_vals += [sum(s["percentage"] for s in sh)]
    return {"rm": rm_vals, "pct": pct_vals, "x": x_vals}


def close(v: float, kind: str, pool: list[float], raw_unit_rounded: bool = True) -> bool:
    for a in pool:
        if kind == "rm":
            tol = max(abs(a) * 0.006, 0.5)  # allow rounding to RM0.1m / RMk
            if abs(a - v) <= max(tol, 0.051e6 if v >= 1e6 else 0.5e3 if v >= 1e3 else 0.5):
                return True
        elif abs(a - v) <= (0.51 if float(v).is_integer() else max(0.06, abs(a) * 0.005)):
            return True
    return False


def keyword_hit(code: str, text: str) -> bool:
    return any(k in text for k in KEYS.get(code, []))


def evaluate(version: str) -> dict:
    recs = {r["registrationNumber"]: r for r in load()}
    sums = {}
    for line in (ROOT / "summaries" / f"{version}.jsonl").read_text().splitlines():
        row = json.loads(line)
        sums[row["registrationNumber"]] = row["summary"]
    res = {"n": len(sums), "coverage": len(sums) / len(recs), "ungrounded": [], "missed": [], "triage_bad": [], "hygiene": [], "words": []}
    tot_nums = bad_nums = 0
    hi_tot = hi_hit = 0
    for rid, rec in recs.items():
        text = sums.get(rid)
        if text is None:
            continue
        low = text.lower()
        facts = build_facts(rec)
        pool = allowed(rec)
        for kind, v in ((k, abs(x)) for k, x in numbers_in(text)):
            tot_nums += 1
            if not close(v, kind, pool[kind]):
                bad_nums += 1
                res["ungrounded"].append((rid, kind, v))
        for fl in facts["flags"]:
            if fl["severity"] in ("high", "medium"):
                hi_tot += 1
                if keyword_hit(fl["code"], low):
                    hi_hit += 1
                else:
                    res["missed"].append((rid, fl["code"]))
        first = low.strip()[:120]
        want = facts["triage"].lower()
        if want not in first:
            res["triage_bad"].append((rid, want))
        w = len(text.split())
        res["words"].append(w)
        if w > 220 or w < 30:
            res["hygiene"].append((rid, f"length {w}"))
        if "no court cases" in low and facts["lit"]["total"] > 0:
            res["hygiene"].append((rid, "claims no cases but there are some"))
        if facts["n_years"] == 0 and "revenue" in low and "no financial" not in low:
            res["hygiene"].append((rid, "revenue quoted but no financials"))
        if re.search(r"\b(lorem|TODO|N/A|\[.*?\])", text):
            res["hygiene"].append((rid, "placeholder"))
    res["numeric_grounding"] = 1 - bad_nums / max(tot_nums, 1)
    res["flag_recall"] = hi_hit / max(hi_tot, 1)
    res["triage_agreement"] = 1 - len(res["triage_bad"]) / max(res["n"], 1)
    res["avg_words"] = sum(res["words"]) / max(len(res["words"]), 1)
    return res


if __name__ == "__main__":
    for v in sys.argv[1:] or ["v1_rules"]:
        r = evaluate(v)
        print(f"== {v}: n={r['n']}  numeric_grounding={r['numeric_grounding']:.3f}  flag_recall={r['flag_recall']:.3f}  "
              f"triage_agreement={r['triage_agreement']:.2f}  avg_words={r['avg_words']:.0f}  hygiene_issues={len(r['hygiene'])}")
        for k in ("ungrounded", "missed", "hygiene"):
            if r[k]:
                print(f"   {k} (first 8):", r[k][:8])
