"""Issues: topic > issue > part > proposal > bill, after MAPLE 3.0.

    python -m pipeline.issues          reads issues_manual/sort.txt and site/data/bills, writes site/data/issues.json

Runs after `build` (which clears site/data). No network, no paid API. Stops if a bill is missing from sort.txt, is in it
twice, or isn't on MEPLE.

Two sources, kept apart on every page:
  - the official record: the committee a bill was sent to sets the issue it mainly belongs to;
  - MEPLE's sorting (issues_manual/sort.txt): the part a bill is in, by what it would do. AI drafted it.
When the two point to different issues, the bill is on both pages, and each page says which source put it there.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "site" / "data"
SORT = ROOT / "issues_manual" / "sort.txt"

TOPICS = [
    ("housing", "Housing, transportation and community"),
    ("health", "Health and human services"),
    ("education", "Education, youth and families"),
    ("climate", "Land, sea, energy and environment"),
    ("democracy", "Government, rights and safety"),
    ("work", "Work, money, business and tech"),
]

# Most Maine committees work on several issues. A bill goes under the one of its committee's issues that its part is in.
# When its part is in none of them, it goes under the committee's first issue here, or under the closest one in CLOSEST.
COMMITTEE_FIRST = {
    "HED": "economy", "TRA": "transportation", "HHS": "public-health", "HCIFS": "health-costs", "EDU": "schools",
    "EUT": "energy", "ENR": "environment", "ACF": "farming", "IFW": "outdoors", "MAR": "fishing", "VLA": "veterans",
    "JUD": "courts", "CJPS": "public-safety", "SLG": "state-government", "LAB": "jobs", "TAX": "taxes",
}
# Appropriations takes bills on every subject, so it sets no issue. Bills never sent to a committee have none to set it.
NO_ISSUE = {"AFA", None}
CLOSEST = {
    "housing": [1, 287, 678, 996, 1075, 1179, 1232, 1328, 1585, 1995, 1999, 2156, 2182],
    "colleges": [1433, 1653, 1691, 1891, 884],
    "families": [117, 541, 875, 1716, 1952, 2136],
    "insurance": [131, 1195, 1314, 1445],
    "consumers": [1727, 1794, 2162],
    "public-health": [1084, 1298, 1590, 1990, 2074, 2082],
    "local-government": [556, 731, 849, 1244],
    "technology": [1436],
    "environment": [14, 103, 398, 402, 761, 870, 1019, 1264, 1547, 1661, 1953, 2039, 2118],
    "economy": [1164, 1851],
}
CLOSEST_BY_LD = {ld: issue for issue, lds in CLOSEST.items() for ld in lds}

STANDINGS = ["law", "vetoed", "table", "passed", "down", "committee"]


def read_sort():
    issues, place, issue, part = [], {}, None, None
    for n, line in enumerate(SORT.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("# "):
            continue
        if line.startswith("## "):
            f = [x.strip() for x in line[3:].split("|")]
            issue = {"id": f[0], "name": f[1], "topic": f[2], "committees": [c for c in f[3].split() if c != "-"], "hint": f[4], "parts": []}
            issues.append(issue)
        elif line.startswith("  "):
            for tok in line.split():
                ld = int(tok.rstrip("?"))
                if ld in place:
                    sys.exit(f"sort.txt line {n}: LD {ld} is already in {place[ld][0]}/{place[ld][1]}")
                place[ld] = (issue["id"], part["id"], tok.endswith("?"))
        else:
            f = [x.strip() for x in line.split("|")]
            part = {"id": f[0], "name": f[1], "from": f[2], "covers": f[3]}
            if part["from"] not in ("shared", "adapted", "maine"):
                sys.exit(f"sort.txt line {n}: unknown source {part['from']!r}")
            issue["parts"].append(part)
    return issues, place


PASSED = re.compile(r"\bPASSED TO BE (ENGROSSED|ENACTED)|\bFINALLY PASSED\b", re.I)
TABLE = re.compile(r"SPECIAL APPROPRIATIONS TABLE", re.I)


def standing(bill):
    """Where a bill ended, from its final disposition and the two chambers' recorded actions."""
    status, label = bill.get("status"), bill.get("status_label") or ""
    if status == "enacted":
        return "law"
    if status == "vetoed":
        return "vetoed"
    if re.search(r"joint rule|leave to withdraw", label, re.I):
        return "committee"
    acts = bill.get("chamber_actions") or []
    texts = [a.get("action") or "" for a in acts]
    passed = {a.get("chamber") for a in acts if PASSED.search(a.get("action") or "") and not re.search(r"FAILED|RECONSIDER", a.get("action") or "", re.I)}
    if re.search(r"died on adjournment", label, re.I) and len(passed) == 2:
        put = [i for i, t in enumerate(texts) if TABLE.search(t) and re.search(r"PLACED ON", t, re.I)]
        off = [i for i, t in enumerate(texts) if TABLE.search(t) and re.search(r"(TAKEN|REMOVED) FROM", t, re.I)]
        if put and (not off or off[-1] < put[-1]):
            return "table"
    if passed and not re.search(r"\(ONTP\)", label):
        return "passed"
    return "down"


def title_key(title):
    """Two titles match when they differ only in capitals, punctuation and the form of their verbs (MAPLE's rule)."""
    t = re.sub(r"\s*\((EMERGENCY|GOVERNOR'S BILL|TITLE CHANGE[^)]*|BY REQUEST|MANDATE)\)", "", title).lower()
    t = re.sub(r"^(an act|resolve,?|resolution,?)\s*(to|regarding|concerning)?\s*", "", t)
    return " ".join(re.sub(r"(ing|es|ed|e|s)$", "", w) for w in re.findall(r"\w+", t))


def main():
    issues, place = read_sort()
    index = json.loads((DATA / "bills" / "index.json").read_text(encoding="utf-8"))
    rows = {r["ld"]: r for r in index}
    missing, unknown = sorted(set(rows) - set(place)), sorted(set(place) - set(rows))
    if missing or unknown:
        sys.exit(f"sort.txt: {len(missing)} bills not sorted {missing[:20]}; {len(unknown)} not on MEPLE {unknown[:20]}")
    works = defaultdict(list)
    for i in issues:
        for c in i["committees"]:
            works[c].append(i["id"])

    bills, years, disagree = {}, {}, Counter()
    for ld, row in rows.items():
        b = json.loads((DATA / "bills" / f"LD{ld}.json").read_text(encoding="utf-8"))
        issue, part, doubt = place[ld]
        com = row.get("committee_code")
        main_issue = issue
        if issue != "many" and com not in NO_ISSUE and issue not in works[com]:
            main_issue = CLOSEST_BY_LD.get(ld, COMMITTEE_FIRST[com])
            if main_issue not in works[com]:
                sys.exit(f"LD {ld}: {com} doesn't work on {main_issue}")
            disagree[(com, issue, part)] += 1
        concept = "concept draft" in ((b.get("summary") or {}).get("text") or "").lower()
        row_out = {"i": issue, "p": part, "s": STANDINGS.index(standing(b))}
        if main_issue != issue:
            row_out["m"] = main_issue
        if doubt:
            row_out["q"] = 1
        if concept:
            row_out["c"] = 1
        bills[ld] = row_out
        years[ld] = min([a["date"] for a in b.get("chamber_actions") or [] if a.get("date")] or [""])[:4]

    # One proposal: bills with the same title, first filed in the same year. A routine bill filed again a year later
    # (a yearly tax update, the errors bill) is a new proposal.
    groups = defaultdict(list)
    for ld, row in rows.items():
        groups[(title_key(row["title"]), "1" if ld < 1985 else "2")].append(ld)
    proposals = []
    for lds in groups.values():
        if len(lds) > 1 and len({(place[x][0], place[x][1]) for x in lds}) == 1 and place[lds[0]][0] != "many":
            proposals.append(sorted(lds, key=lambda x: (bills[x]["s"], x)))   # the one that got furthest carries the proposal

    out = {
        "topics": [{"id": k, "name": v} for k, v in TOPICS],
        "standings": STANDINGS,
        "issues": issues,
        "bills": bills,
        "proposals": sorted(proposals),
        "disagree": [{"committee": c, "issue": i, "part": p, "n": n} for (c, i, p), n in disagree.most_common()],
    }
    path = DATA / "issues.json"
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    parts = [p for i in issues if i["id"] != "many" for p in i["parts"]]
    print(f"issues: {len(issues) - 1} issues, {len(parts)} parts ({dict(Counter(p['from'] for p in parts))}), {len(bills)} bills, "
          f"{len(proposals)} proposals with more than one bill {proposals}")
    print("standings:", {STANDINGS[k]: v for k, v in sorted(Counter(b['s'] for b in bills.values()).items())})
    print(f"committee and subject disagree on {sum(disagree.values())} bills; doubtful {sum('q' in b for b in bills.values())}; "
          f"concept drafts {sum('c' in b for b in bills.values())}; {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
