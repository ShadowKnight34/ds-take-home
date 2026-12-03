"""Turn a raw company record into verified facts and risk flags. Everything downstream (summaries, eval) uses this."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AS_OF = date(2025, 12, 31)


def load() -> list[dict]:
    return [json.loads(line) for line in (ROOT / "data" / "companies.jsonl").read_text().splitlines() if line.strip()]


def rm(x: float) -> str:
    a = abs(x)
    s = f"RM{a / 1e6:.1f}m" if a >= 1e6 else f"RM{a / 1e3:.0f}k"
    return f"-{s}" if x < 0 else s


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _flag(sev: str, code: str, text: str) -> dict:
    return {"severity": sev, "code": code, "text": text}  # sev: high | medium | low | positive


def build_facts(rec: dict) -> dict:
    p, rel, lit = rec["profile"], rec["relationships"], rec["litigation"]["cases"]
    ys = sorted(rec["financials"]["years"], key=lambda y: y["financialYear"])
    flags: list[dict] = []
    inc = date.fromisoformat(p["incorporationDate"])
    age = (AS_OF - inc).days / 365.25
    f: dict = {
        "id": rec["registrationNumber"], "name": p["companyName"], "status": p["status"], "industry": p["industry"],
        "state": p["state"], "business": p["natureOfBusiness"], "age_years": round(age, 1), "inc_year": inc.year,
        "share_capital": p["shareCapital"], "former_names": [n["name"] for n in p["formerNames"]],
    }

    # --- status / audit
    if p["status"] != "Active":
        flags.append(_flag("high", "status", f"Company status is '{p['status']}'"))
    for y in ys:
        op = y["audit"]["opinion"]
        if op != "Unqualified":
            sev = "high" if "Disclaimer" in op or "going concern" in op else "medium"
            flags.append(_flag(sev, "audit", f"FY{y['financialYear']} audit opinion: {op}"))
    firms = {y["audit"]["firm"] for y in ys}
    if len(ys) >= 2 and len(firms) > 1:
        flags.append(_flag("low", "auditor_change", f"Auditor changed over the period ({len(firms)} firms)"))

    # --- financials
    f["n_years"] = len(ys)
    f["years"] = []
    for y in ys:
        s, r = y["statements"], y["ratiosAndMetrics"]
        f["years"].append({
            "fy": y["financialYear"], "revenue": s["revenue"], "pat": s["profitAfterTax"], "equity": s["totalEquity"],
            "net_margin": r["profitability"]["netProfitMargin"], "ocf": s["operatingCashFlow"],
            "leverage": r["capitalStructure"]["leverageRatio"], "icr": r["capitalStructure"]["interestCoverageRatio"],
            "quick": r["liquidityAndCashFlow"]["quickRatio"], "dso": r["operationalEfficiency"]["daysSalesOutstanding"],
            "borrowings": s["borrowings"], "cash": s["cash"],
        })
    if not ys:
        flags.append(_flag("high", "no_financials", "No financial statements on file"))
    else:
        last, first = f["years"][-1], f["years"][0]
        f["latest_fy"] = last["fy"]
        if len(ys) < 3:
            flags.append(_flag("low", "thin_financials", f"Only {len(ys)} year(s) of financials"))
        if last["equity"] < 0:
            flags.append(_flag("high", "neg_equity", f"Negative equity in FY{last['fy']} ({rm(last['equity'])})"))
        if last["pat"] < 0:
            n_loss = sum(1 for y in f["years"] if y["pat"] < 0)
            sev = "high" if n_loss >= 2 or last["net_margin"] < -0.1 else "medium"
            flags.append(_flag(sev, "loss", f"Loss-making in FY{last['fy']} ({rm(last['pat'])}, margin {pct(last['net_margin'])}); {n_loss} of {len(ys)} years in loss"))
        if last["icr"] is not None and last["icr"] < 1.5 and last["borrowings"] > 0:
            flags.append(_flag("high" if last["icr"] < 1 else "medium", "icr", f"Interest cover {last['icr']:.1f}x in FY{last['fy']}"))
        if last["leverage"] is not None and last["leverage"] > 2.5 and last["equity"] > 0:
            flags.append(_flag("medium", "leverage", f"High leverage: liabilities {last['leverage']:.1f}x equity in FY{last['fy']}"))
        if last["quick"] is not None and last["quick"] < 0.9:
            flags.append(_flag("medium", "liquidity", f"Weak liquidity: quick ratio {last['quick']:.2f} in FY{last['fy']}"))
        if last["ocf"] < 0:
            flags.append(_flag("medium", "ocf", f"Negative operating cash flow in FY{last['fy']} ({rm(last['ocf'])})"))
        if len(ys) >= 2 and first["revenue"] > 0:
            chg = last["revenue"] / first["revenue"] - 1
            f["revenue_change"] = round(chg, 4)
            if chg <= -0.15:
                flags.append(_flag("medium", "rev_decline", f"Revenue fell {pct(-chg)} from FY{first['fy']} to FY{last['fy']}"))
            elif chg >= 0.2:
                flags.append(_flag("positive", "rev_growth", f"Revenue grew {pct(chg)} from FY{first['fy']} to FY{last['fy']}"))
        if p["status"] == "Active" and last["pat"] > 0 and last["icr"] is not None and last["icr"] >= 3 and last["ocf"] > 0 and last["equity"] > 0 and last["quick"] >= 1:
            flags.append(_flag("positive", "solid", f"Profitable, positive cash flow, interest cover {last['icr']:.1f}x, quick ratio {last['quick']:.2f}"))
        f["financials_stale_months"] = round((AS_OF - date.fromisoformat(ys[-1]["financialYearEnd"])).days / 30.4)
        if f["financials_stale_months"] > 24:
            flags.append(_flag("low", "stale", f"Latest financials are FY{last['fy']}, ~{f['financials_stale_months']} months old"))

    # --- litigation
    pend_def = [c for c in lit if c["role"] == "defendant" and c["status"] in ("Pending", "Judgment entered")]
    pend_def_amt = sum(c["claimAmount"] for c in pend_def)
    f["lit"] = {"total": len(lit), "as_defendant": sum(c["role"] == "defendant" for c in lit),
                "pending": sum(c["status"] == "Pending" for c in lit), "judgments": sum(c["status"] == "Judgment entered" for c in lit),
                "open_def_exposure": pend_def_amt}
    wu = [c for c in lit if c["caseType"] == "Winding-up petition"]
    if wu:
        live = [c for c in wu if c["status"] in ("Pending", "Judgment entered")]
        flags.append(_flag("high" if live else "medium", "winding_up_petition",
                           f"{len(wu)} winding-up petition(s), {len(live)} unresolved" ))
    if pend_def:
        sev = "high" if (pend_def_amt > 1_000_000 or len(pend_def) >= 3) else "medium"
        flags.append(_flag(sev, "open_cases", f"{len(pend_def)} unresolved case(s) as defendant totalling {rm(pend_def_amt)}"))
    if len(lit) >= 5:
        flags.append(_flag("medium", "litigious", f"{len(lit)} court cases in record ({f['lit']['as_defendant']} as defendant)"))
    if ys and pend_def_amt > 0:
        f["open_exposure_vs_equity"] = round(pend_def_amt / max(abs(f["years"][-1]["equity"]), 1), 2)
        if pend_def_amt > 0.5 * max(f["years"][-1]["equity"], 0) and f["years"][-1]["equity"] > 0:
            flags.append(_flag("high", "exposure_vs_equity", f"Open defendant claims ({rm(pend_def_amt)}) exceed half of equity ({rm(f['years'][-1]['equity'])})"))

    # --- people / ownership
    dirs, shs = rel["directors"], rel["shareholders"]
    f["n_directors"], f["n_shareholders"] = len(dirs), len(shs)
    if shs:
        top = max(shs, key=lambda s: s["percentage"])
        f["top_holder"] = {"name": top["name"], "pct": top["percentage"], "type": top["type"]}
        if top["percentage"] >= 75:
            flags.append(_flag("low", "concentrated", f"Single holder controls {top['percentage']:.0f}%"))
    corp = [s for s in shs if s["type"] == "company"]
    if corp:
        flags.append(_flag("low", "corp_holder", f"{len(corp)} corporate shareholder(s) ({sum(s['percentage'] for s in corp):.0f}% combined); ultimate owner not visible"))
    recent = [d for d in dirs if (AS_OF - date.fromisoformat(d["appointedOn"])).days <= 180]
    if len(recent) >= 2:
        flags.append(_flag("medium", "board_churn", f"{len(recent)} of {len(dirs)} directors appointed in the last 6 months"))
    dir_names = {d["name"] for d in dirs}
    if not dirs:
        flags.append(_flag("medium", "no_directors", "No directors recorded"))
    f["holders_not_directors"] = sum(s["name"] not in dir_names and s["type"] == "individual" for s in shs)
    if p["formerNames"]:
        flags.append(_flag("low", "renamed", f"Renamed: formerly {', '.join(n['name'] for n in p['formerNames'])} (changed {max(n['changedOn'] for n in p['formerNames'])})"))
    if age < 3:
        flags.append(_flag("low", "young", f"Incorporated only {age:.1f} years ago"))

    order = {"high": 0, "medium": 1, "low": 2, "positive": 3}
    flags.sort(key=lambda x: order[x["severity"]])
    f["flags"] = flags
    highs = sum(x["severity"] == "high" for x in flags)
    meds = sum(x["severity"] == "medium" for x in flags)
    f["triage"] = "Concerns" if highs >= 1 else ("Mixed" if meds >= 2 else ("Mixed" if meds == 1 else "Looks clean"))
    if not ys and f["triage"] == "Looks clean":
        f["triage"] = "Mixed"
    return f
