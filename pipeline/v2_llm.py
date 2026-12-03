"""v2: LLM writes the summary from the *verified facts pack* (not the raw 2,000-token record).

Works with any OpenAI-compatible free API. Set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, e.g.
  Groq:    https://api.groq.com/openai/v1      llama-3.3-70b-versatile
  Gemini:  https://generativelanguage.googleapis.com/v1beta/openai/   gemini-2.5-flash
  OpenRouter: https://openrouter.ai/api/v1      (a ':free' model)
Every raw response is cached in cache/<model>/<id>.json so evals can be re-run with zero calls.
Usage: uv run python pipeline/v2_llm.py [--limit N]
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from facts import ROOT, build_facts, load, pct, rm

SYSTEM = """You write a 'read this first' summary of a Malaysian company for a team deciding whether to look closer
at it as a supplier or project partner. Use ONLY the facts given. Never invent numbers, names or events.
Format (Markdown, 70-130 words):
1. First line: bold verdict word exactly as given in TRIAGE, then one sentence on what the company is and its size.
2. '**Check first**' bullets: the risks, most serious first, each with the specific number. Skip minor items.
3. One line on strengths only if the facts list any. 
4. If data is missing (no financials, thin history) say so plainly. If there are no court cases, say so.
Do not give a recommendation to reject or approve; say what to check. Plain words, no hype."""


def facts_pack(rec: dict) -> str:
    f = build_facts(rec)
    lines = [f"TRIAGE: {f['triage']}", f"Company: {f['name']} | {f['industry']} | {f['state']} | {f['business']} | status {f['status']} | age {f['age_years']}y"]
    for y in f["years"]:
        lines.append(f"FY{y['fy']}: revenue {rm(y['revenue'])}, PAT {rm(y['pat'])}, equity {rm(y['equity'])}, OCF {rm(y['ocf'])}, "
                     f"liabilities/equity {y['leverage']}, interest cover {y['icr']}, quick {y['quick']}")
    if not f["years"]:
        lines.append("Financials: NONE ON FILE")
    L = f["lit"]
    lines.append(f"Litigation: {L['total']} cases, {L['as_defendant']} as defendant, {L['pending']} pending, {L['judgments']} judgments, open defendant exposure {rm(L['open_def_exposure'])}")
    if "top_holder" in f:
        lines.append(f"Top shareholder holds {f['top_holder']['pct']}% ({f['top_holder']['type']})")
    lines.append("FLAGS (severity: text):")
    lines += [f"- {x['severity']}: {x['text']}" for x in f["flags"]]
    return "\n".join(lines)


def call(prompt: str) -> str:
    body = {"model": os.environ["LLM_MODEL"], "temperature": 0.2,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    req = urllib.request.Request(os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ['LLM_API_KEY']}"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
                return json.load(r)["choices"][0]["message"]["content"].strip()
        except Exception:  # noqa: BLE001  free tiers rate-limit; back off
            time.sleep(5 * 2**attempt)
    raise RuntimeError("LLM call failed")


if __name__ == "__main__":
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    cache = ROOT / "cache" / os.environ["LLM_MODEL"].replace("/", "_")
    cache.mkdir(parents=True, exist_ok=True)
    out = ROOT / "summaries" / "v2_llm.jsonl"
    with out.open("w") as fh:
        for rec in load()[:limit]:
            cf = cache / f"{rec['registrationNumber']}.json"
            if not cf.exists():
                cf.write_text(json.dumps({"text": call(facts_pack(rec))}))
                time.sleep(2)
            fh.write(json.dumps({"registrationNumber": rec["registrationNumber"], "summary": json.loads(cf.read_text())["text"]}) + "\n")
    print("wrote", out)
