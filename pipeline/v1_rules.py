"""v1: deterministic baseline. Triage line, then flags in severity order. No LLM, so every number is exact."""
from __future__ import annotations

import json

from facts import ROOT, build_facts, load, pct, rm


def summarise(f: dict) -> str:
    age = f"{f['age_years']:.0f}-year-old"
    art = "an" if age[0] in "8" or f["age_years"] // 1 in (11, 18) else "a"
    head = f"**{f['triage']}.** {f['name']} is {art} {age} {f['industry'].lower()} company in {f['state']} ({f['business']}); status: {f['status']}."
    if f["years"]:
        a, b = f["years"][0], f["years"][-1]
        rev = f"Revenue {rm(b['revenue'])} in FY{b['fy']}"
        if a is not b:
            rev += f" (FY{a['fy']}: {rm(a['revenue'])})"
        head += f" {rev}; profit after tax {rm(b['pat'])}."
    else:
        head += " No financial statements on file."
    lines = [head, ""]
    risks = [x for x in f["flags"] if x["severity"] in ("high", "medium")]
    pos = [x for x in f["flags"] if x["severity"] == "positive"]
    low = [x for x in f["flags"] if x["severity"] == "low"]
    if risks:
        lines.append("**Check first**")
        lines += [f"- {x['text']}" for x in risks[:5]]
    if pos:
        lines.append("**Positives**")
        lines += [f"- {x['text']}" for x in pos]
    if low:
        lines.append("**Notes**")
        lines += [f"- {x['text']}" for x in low[:3]]
    if f["lit"]["total"] == 0:
        lines.append("- No court cases on record.")
    return "\n".join(lines)


if __name__ == "__main__":
    out = ROOT / "summaries" / "v1_rules.jsonl"
    with out.open("w") as fh:
        for rec in load():
            fh.write(json.dumps({"registrationNumber": rec["registrationNumber"], "summary": summarise(build_facts(rec))}) + "\n")
    print("wrote", out)
