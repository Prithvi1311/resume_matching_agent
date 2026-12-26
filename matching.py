"""matching.py - the rules behind the agent: read requirements, score candidates, explain results.

Scores are calculated here in plain Python, never by the LLM. The same resume and requirements always
give the same score, every point can be explained, and text hidden in a resume cannot change it.
"""
from __future__ import annotations

import copy
import re

from resume_parser import skill_evidence
from skills import IMPLIES, RELATED, canonical, find_spans

WEIGHTS = {"must": 50, "experience": 20, "nice": 15, "relevance": 10, "degree": 5}
HIRE_SCORE, BORDERLINE_SCORE = 75, 55
RECENT_MONTHS = 36
DEGREES = ["None found", "Bachelor's", "Master's", "Doctorate"]
CITIES = "Bangalore Bengaluru Hyderabad Pune Chennai Mumbai Delhi Kochi Noida Gurgaon Kolkata Remote".split()

# ---------------------------------------------------------------- reading requirements
_MUST = r"(?:minimum |basic |key )?(?:requirements?|qualifications)|must[- ]haves?(?: skills)?|required(?: skills| qualifications| experience)?|skills required|what (?:you(?:'ll)? (?:need|bring)|we(?:'re| are) looking for)"
_NICE = r"nice[- ]to[- ]haves?|good[- ]to[- ]haves?|preferred(?: skills| qualifications)?|bonus(?: points| skills)?|desirable(?: skills)?|pluses"
_OTHER = r"about .*|(?:key )?responsibilities|what you(?:'ll| will) do|the role|role overview|benefits|what we offer|perks|location|company|job (?:title|description|summary)|title|salary|how to apply|equal opportunity.*"
_HEADS = [(k, re.compile(rf"^\W*(?:{p})\s*(?::\s*(?P<rest>.*)|\W*$)", re.I)) for k, p in (("must", _MUST), ("nice", _NICE), ("other", _OTHER))]
_NICE_AFTER = re.compile(r"\b(?:preferably|ideally|nice[- ]to[- ]have|good[- ]to[- ]have|bonus(?: points)?(?: for| if)?|optionally)\b", re.I)
_NICE_CLAUSE = re.compile(r"\b(?:(?:is |are |would be )?(?:a |an )?(?:plus|bonus|advantage|nice[- ]to[- ]haves?|optional|preferred|desirable)|would be (?:nice|good|great))\b", re.I)
_YEARS = re.compile(r"(\d{1,2})(?:\.\d)?\s*(?:\+|plus|(?:-|–|to)\s*\d{1,2})?\s*(?:years?|yrs?)(?:['’]s?)?", re.I)
_WORDNUM = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}


def empty_requirements(title="") -> dict:
    return {"title": title, "must": [], "nice": [], "min_years": 0, "degree": "", "location": ""}


def requirement(*names, weight=1, min_years=0) -> dict:
    names = list(dict.fromkeys(names))
    return {"name": " or ".join(names), "any_of": names, "weight": weight, "min_years": min_years}


def group_skills(text: str) -> list[list[str]]:
    """'React, AWS or GCP' -> [['React'], ['AWS', 'GCP']]. Alternatives stay together."""
    groups, run, spans = [], [], find_spans(text)
    for i, (a, b, name) in enumerate(spans):
        run.append(name)
        gap = text[b:spans[i + 1][0]] if i + 1 < len(spans) else None
        if gap is not None and re.fullmatch(r"\s*,?\s*(?:or|/|\|)\s*", gap, re.I):
            continue                                    # the next skill is an alternative to this one
        while len(run) > 1 and groups and re.fullmatch(r"\s*,\s*", text[spans[i - len(run)][1]:spans[i - len(run) + 1][0]]) and all(r in RELATED.get(groups[-1][-1], ()) for r in run):
            run = groups.pop() + run                    # 'AWS, GCP or Azure': three clouds, one requirement
        groups.append(run); run = []
    return groups


def _numbers(text: str) -> str:
    return re.sub(r"\b(" + "|".join(_WORDNUM) + r")(?=\+?\s*(?:years?|yrs?))", lambda m: _WORDNUM[m.group(1).lower()], text, flags=re.I)


def find_years(text: str) -> tuple[int, dict[str, int]]:
    """Returns total years and years tied to a skill ('3 years of React' versus '3 years of experience')."""
    total, per_skill = 0, {}
    text = _numbers(text)
    for m in _YEARS.finditer(text):
        n, rest = int(m.group(1)), text[m.end():]
        lead = re.match(r"\s*(?:of\s+|in\s+|with\s+|using\s+)?(?:hands-on\s+|professional\s+|solid\s+|strong\s+)?", rest)
        spans = find_spans(rest)
        if spans and spans[0][0] == lead.end():
            for g in group_skills(rest):
                per_skill[g[0]] = n
                break
        else:
            total = max(total, n)
    return total, per_skill


def find_location(text: str) -> str:
    m = re.search(r"\b(?:in|from|near|at|to)\s+(" + "|".join(CITIES) + r")\b", text, re.I) or re.search(r"\b(" + "|".join(CITIES) + r")(?:[- ]based| only| candidates)\b", text, re.I) or re.search(r"\b(remote)\b", text, re.I)
    city = m.group(1).title() if m else ""
    return "Bangalore" if city == "Bengaluru" else city


def parse_requirements(text: str) -> dict:
    """Rule-based reading of a job description or of a one-line request."""
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    req = empty_requirements()
    buckets: dict[str, list[str]] = {"must": [], "nice": [], "other": []}
    has_heads, current = False, "other"
    for line in lines:
        for kind, rx in _HEADS:
            m = rx.match(line)
            if m:
                rest = (m.group("rest") or "").strip()
                if re.match(r"^\W*(?:job )?title", line, re.I) and rest:
                    req["title"] = rest
                current, has_heads = kind, has_heads or kind != "other"
                if rest:
                    buckets[kind].append(rest)
                break
        else:
            buckets[current].append(line)
    if not has_heads:
        buckets = {"must": lines, "nice": [], "other": []}
    must, nice = [], []
    for line in buckets["must"]:
        for sent in re.split(r"(?<=[^\s.])\.\s+|;", line):
            after = _NICE_AFTER.search(sent)
            head, tail = (sent[:after.start()], sent[after.end():]) if after else (sent, "")
            nice += group_skills(tail)
            for clause in ([head] if has_heads else re.split(r",|\bbut\b", head) if _NICE_CLAUSE.search(head) else [head]):
                (nice if _NICE_CLAUSE.search(clause) else must).extend(group_skills(clause))
    for line in buckets["nice"]:
        nice += group_skills(line)
    total, per_skill = find_years("\n".join(buckets["must"]))
    seen: set[str] = set()
    for tier, groups in (("must", must), ("nice", nice)):
        for g in groups:
            g = [s for s in g if s not in seen]
            if g:
                seen.update(g)
                req[tier].append(requirement(*g, min_years=max((per_skill.get(s, 0) for s in g), default=0)))
    req["min_years"] = total
    whole = "\n".join(buckets["must"] + buckets["nice"])
    for name, rx in (("Doctorate", r"\bph\.?d|doctorate"), ("Master's", r"\bmaster'?s|\bm\.?tech"), ("Bachelor's", r"\bbachelor|\bb\.?tech|\bb\.?e\b\.?|\bdegree\b")):
        if re.search(rx, whole, re.I):
            req["degree"] = name                       # the lowest degree mentioned is the minimum
    if not has_heads and len(text) < 300:              # "React developers in Pune" is a filter, a JD's address is not
        req["location"] = find_location(text)
    if not req["title"]:
        first = lines[0] if lines else ""
        role = re.search(r"((?:senior |junior |lead )?(?:[\w./+#]+ ){0,2}(?:developer|engineer|analyst|scientist|architect|tester))s?\b", text, re.I)
        req["title"] = first if has_heads and len(first) < 80 else (role.group(1).strip().capitalize() if role else "Candidate search")
    return req


def is_empty(req: dict) -> bool:
    return not (req["must"] or req["nice"] or req["min_years"] or req["degree"] or req["location"])


def describe(req: dict) -> str:
    def one(r):
        extra = [f"{r['min_years']}+ years"] if r["min_years"] else []
        extra += ["high priority"] if r["weight"] > 1 else []
        return r["name"] + (f" ({', '.join(extra)})" if extra else "")
    rows = [f"- **Must have:** {', '.join(map(one, req['must'])) or 'none'}", f"- **Nice to have:** {', '.join(map(one, req['nice'])) or 'none'}"]
    if req["min_years"]: rows.append(f"- **Experience:** {req['min_years']}+ years")
    if req["degree"]: rows.append(f"- **Education:** {req['degree']} or higher")
    if req["location"]: rows.append(f"- **Location filter:** {req['location']}")
    return "\n".join(rows)


# ---------------------------------------------------------------- changing requirements
_ACTIONS = [
    ("remove", r"\b(?:remove|drop|forget|ignore|exclude|delete|without|don'?t (?:need|want|care)|no longer|not (?:needed|required|necessary)|get rid)\b"),
    ("nice", r"\b(?:nice[- ]to[- ]haves?|good[- ]to[- ]haves?|optional|not (?:mandatory|a must|essential)|a (?:plus|bonus)|preferred|less important)\b"),
    ("prioritize", r"\b(?:prioriti[sz]e|more important|most important|focus on|emphasi[sz]e|higher weight|more weight|top priority|matters? (?:more|most))\b"),
    ("must", r"\b(?:add|require[sd]?|must|need(?:s|ed)?|mandatory|essential|include|also|should (?:have|know)|want|make)\b"),
]


def parse_edits(text: str) -> list[dict]:
    """'Add AWS as a must-have and drop GraphQL' -> [{must AWS}, {remove GraphQL}]"""
    text, edits, action = _numbers(text), [], None
    if re.search(r"\bundo\b|\bgo back to the previous\b", text, re.I):
        return [{"action": "undo", "skill": "", "value": 0}]
    if re.search(r"\breset\b|\boriginal requirements\b", text, re.I):
        return [{"action": "reset", "skill": "", "value": 0}]
    swap = re.search(r"\b(?:replace|swap)\b(.+?)\b(?:with|for|by)\b(.+)", text, re.I) or re.search(r"(.+?)\binstead of\b(.+)", text, re.I)
    if swap:
        old, new = swap.group(1), swap.group(2)
        if "instead of" in text.lower():
            old, new = new, old
        olds, news = [s for *_, s in find_spans(old)], [s for *_, s in find_spans(new)]
        if olds and news:
            return [{"action": "remove", "skill": s, "value": 0} for s in olds] + [{"action": "must", "skill": s, "value": 0} for s in news]
    verbs = r"(?:add|remove|drop|make|prioriti[sz]e|require|increase|raise|lower|reduce|set|ignore|forget|only|also|don'?t|change)"
    for clause in re.split(rf"[;,]|\.\s|\bbut\b|\bthen\b|\band\b(?=\s+{verbs}\b)", text, flags=re.I):
        found = next((a for a, rx in _ACTIONS if re.search(rx, clause, re.I)), None)
        action = found or action
        total, per_skill = find_years(clause)
        if total:
            edits.append({"action": "min_years", "skill": "", "value": total})
        elif found == "remove" and re.search(r"\b(?:experience|years?)\b", clause, re.I) and not find_spans(clause):
            edits.append({"action": "min_years", "skill": "", "value": 0})
        if re.search(r"\b(?:any location|anywhere|all locations)\b", clause, re.I) or found == "remove" and re.search(r"\blocation\b", clause, re.I):
            edits.append({"action": "location", "skill": "", "value": 0})
        elif find_location(clause):
            edits.append({"action": "location", "skill": find_location(clause), "value": 0})
        groups = group_skills(clause)
        for g in groups:
            if action or g[0] in per_skill:
                edits.append({"action": action if action and g[0] not in per_skill else "must", "skill": " or ".join(g), "value": per_skill.get(g[0], 0)})
        if not groups and found == "must" and not edits:      # a skill the dictionary does not know, such as COBOL
            m = re.search(r"\b(?:add|require|need|include|must (?:have|know))\s+(?:experience (?:in|with)\s+|knowledge of\s+)?([A-Z][\w+#.]*(?:\s[A-Z][\w+#.]*)?)", clause)
            if m:
                edits.append({"action": "must", "skill": m.group(1), "value": 0})
    return edits


def apply_edits(req: dict, edits: list[dict]) -> tuple[dict, list[str], list[str]]:
    """Returns new requirements, what changed, and what could not be changed."""
    new, done, skipped = copy.deepcopy(req), [], []
    for e in edits:
        act, value = e["action"], int(e.get("value") or 0)
        if act == "min_years":
            if value == new["min_years"]:
                skipped.append(f"minimum experience is already {value} years"); continue
            done.append(f"minimum experience changed from {new['min_years']} to {value} years"); new["min_years"] = value; continue
        if act == "location":
            loc = e.get("skill", "").strip().title()
            if loc == new["location"]:
                skipped.append(f"the location filter is already {loc or 'off'}"); continue
            new["location"] = loc; done.append(f"location filter set to {loc}" if loc else "location filter removed"); continue
        names = [canonical(s) for s in re.split(r"\s+or\s+|/", e.get("skill", "")) if s.strip()] if "ci/cd" not in e.get("skill", "").lower() else ["CI/CD"]
        if not names:
            continue
        label, hit = " or ".join(names), None
        for tier in ("must", "nice"):
            for r in new[tier]:
                if set(names) & set(r["any_of"]):
                    hit = hit or (tier, r)
        if act == "remove":
            if not hit:
                skipped.append(f"{label} was not in the requirements"); continue
            tier, r = hit
            left = [s for s in r["any_of"] if s not in names]
            if left:
                r.update(any_of=left, name=" or ".join(left))
            else:
                new[tier].remove(r)
            done.append(f"{label} removed" + (f" ({' or '.join(left)} stays)" if left else ""))
        elif act == "prioritize":
            if hit and hit[1]["weight"] > 1:
                skipped.append(f"{label} is already high priority"); continue
            if hit:
                hit[1]["weight"] = 2
            else:
                new["must"].append(requirement(*names, weight=2))
            done.append(f"{label} now counts double" + ("" if hit else " and is a must-have"))
        else:
            tier = "nice" if act == "nice" else "must"
            word = "must-have" if tier == "must" else "nice-to-have"
            if hit and hit[0] == tier and hit[1]["any_of"] == names and (not value or value == hit[1]["min_years"]):
                skipped.append(f"{label} is already a {word}"); continue
            weight = hit[1]["weight"] if hit else 1
            for t in ("must", "nice"):
                new[t] = [r for r in new[t] if not set(names) & set(r["any_of"])]
            new[tier].append(requirement(*names, weight=weight, min_years=value))
            done.append(f"{label} {'moved to' if hit else 'added as'} {word}" + (f" with {value}+ years" if value else ""))
    return new, done, skipped


# ---------------------------------------------------------------- scoring
def check_skill(profile: dict, r: dict, deep: bool) -> dict:
    """How well one requirement is met: credit 0..1 plus a sentence a recruiter can read."""
    best = None
    for skill in r["any_of"]:
        ev = skill_evidence(profile, skill)
        credit, note, status = 0.0, f"{skill}: not found in the resume", "missing"
        if ev["status"] == "demonstrated":
            old = ev["last_used_months_ago"] > RECENT_MONTHS
            depth = (.8 + .2 * min(1, ev["years"] / 2)) * (.8 if old else 1)     # full credit from two years of recent use
            credit, status = (depth if deep else 1.0), "demonstrated"
            note = f"{skill}: used at work for {ev['years']} years" + (f", last used {ev['last_used_months_ago'] // 12} years ago" if old else "")
        elif ev["status"] == "listed":
            credit, status, note = (.5 if deep else .6), "listed", f"{skill}: named in the resume, no work example"
        else:
            for other in profile["skills"]:
                if skill in IMPLIES.get(other, []):
                    credit, status, note = .55, "implied", f"{skill}: implied by {other}, not named directly"
                    break
            else:
                near = [s for s in profile["skills"] if s in RELATED.get(skill, ())]
                if near:
                    credit, status, note = .3, "related", f"{skill}: not found, but knows {near[0]}, which is similar"
        if r["min_years"] and credit and ev["years"] < r["min_years"]:
            credit *= max(.4, ev["years"] / r["min_years"])
            note += f" ({r['min_years']}+ years asked)"
        if best is None or credit > best["credit"]:
            best = {"name": r["name"], "credit": round(credit, 2), "status": status, "note": note, "quote": ev["quote"], "where": ev["where"], "years": ev["years"]}
    best["met"] = best["credit"] >= .5
    return best


def score(profile: dict, req: dict, relevance: float, deep: bool = True) -> dict:
    """Round 1 (deep=False) checks where a skill appears. Round 2 (deep=True) also weighs how long and how recently it was used."""
    weights = WEIGHTS
    checks = {t: [check_skill(profile, r, deep) for r in req[t]] for t in ("must", "nice")}
    parts = []                                         # (kind, label, credit, weight)
    for tier in ("must", "nice"):
        if req[tier]:
            total = sum(r["weight"] for r in req[tier])
            parts += [(tier, c["name"], c["credit"], weights[tier] * r["weight"] / total) for r, c in zip(req[tier], checks[tier])]
    if req["min_years"]:
        parts.append(("experience", "Total experience", min(1, profile["years"] / req["min_years"]) ** 2, weights["experience"]))
    if req["degree"]:
        parts.append(("degree", "Education", float(DEGREES.index(profile["degree"]) >= DEGREES.index(req["degree"])), weights["degree"]))
    parts.append(("relevance", "Resume relevance (RAG)", relevance, weights["relevance"]))
    scale = 100 / sum(p[3] for p in parts)
    points = [{"kind": k, "label": l, "earned": round(c * w * scale, 2), "possible": round(w * scale, 2)} for k, l, c, w in parts]
    return {"id": profile["id"], "name": profile["name"], "title": profile["title"], "years": profile["years"], "degree": profile["degree"], "location": profile["location"],
            "score": round(sum(p["earned"] for p in points), 1), "points": points, "must": checks["must"], "nice": checks["nice"], "relevance": relevance, "flag": profile["flag"]}


def recommend(c: dict, req: dict) -> dict:
    """Round 3: HIRE or NO HIRE. Near misses are marked borderline and get improvement suggestions."""
    missing = [m for m in c["must"] if not m["met"]]
    short = bool(req["min_years"]) and c["years"] < req["min_years"]
    if c["score"] >= HIRE_SCORE and not missing and not short:
        decision, why = "HIRE", "meets every must-have" + (" and the experience level" if req["min_years"] else "")
        weak = [m["name"] for m in c["must"] if m["status"] == "listed"]
        if weak:
            why += f"; verify {', '.join(weak)} in the interview"
    else:
        reasons = [f"no solid evidence of {', '.join(m['name'] for m in missing)}"] if missing else []
        reasons += [f"{c['years']} years of experience against {req['min_years']} asked"] if short else []
        reasons = reasons or [f"score {c['score']} is under the hire line of {HIRE_SCORE}, mostly because skills are named without work examples"]
        near = c["score"] >= BORDERLINE_SCORE and len(missing) <= 1 and (not short or c["years"] >= .6 * req["min_years"])
        decision, why = ("NO HIRE (borderline)" if near else "NO HIRE"), "; ".join(reasons)
    return {**c, "decision": decision, "why": why, "strengths": strengths(c, req), "gaps": gaps(c, req), "suggestions": suggestions(c, req) if decision != "HIRE" else []}


def strengths(c: dict, req: dict) -> list[str]:
    out = [m["note"] + (f' ("{m["quote"]}", {m["where"]})' if m["quote"] else "") for m in c["must"] + c["nice"] if m["status"] == "demonstrated" and m["met"]]
    if req["min_years"] and c["years"] >= req["min_years"]:
        out.append(f"{c['years']} years of experience, {req['min_years']} asked")
    return out


def gaps(c: dict, req: dict) -> list[str]:
    out = [f"Must-have {m['note']}" for m in c["must"] if m["credit"] < .8]
    if req["min_years"] and c["years"] < req["min_years"]:
        out.append(f"{c['years']} years of experience, {req['min_years']} asked")
    if req["degree"] and DEGREES.index(c["degree"]) < DEGREES.index(req["degree"]):
        out.append(f"{req['degree']} asked, {c['degree'].lower()} on the resume")
    return out + [f"Nice-to-have {m['note']}" for m in c["nice"] if m["credit"] < .5]


def suggestions(c: dict, req: dict) -> list[str]:
    out = []
    for m in c["must"] + [n for n in c["nice"] if n["status"] == "listed"]:
        if m["status"] == "listed":
            out.append(f"{m['name']}: add a work or project example with what was built and the result.")
        elif m["status"] == "implied":
            out.append(f"{m['name']}: name it on the resume and give an example.")
        elif m["status"] == "related":
            out.append(f"{m['name']}: {m['note'].split('knows ')[-1].split(',')[0]} is a good base; complete a project in {m['name']}.")
        elif m["status"] == "missing":
            out.append(f"{m['name']}: build and publish a small project that uses it.")
        elif m["credit"] < .8:
            out.append(f"{m['name']}: show more depth, since the years of use fall short.")
    if req["min_years"] and c["years"] < req["min_years"]:
        out.append(f"Experience is {round(req['min_years'] - c['years'], 1)} years short; consider for a more junior opening.")
    return out


def order(cands: list[dict]) -> list[dict]:
    return sorted(cands, key=lambda c: (-c["score"], -c["relevance"], c["id"]))


# ---------------------------------------------------------------- explaining
def shortlist_table(cands: list[dict]) -> str:
    rows = ["| # | Candidate | Score | Years | Must-haves met | Recommendation |", "|---|---|---|---|---|---|"]
    for i, c in enumerate(cands, 1):
        rows.append(f"| {i} | {c['name']}{' ⚠️' if c['flag'] else ''} | {c['score']} | {c['years']} | {sum(m['met'] for m in c['must'])}/{len(c['must'])} | {c['decision']} |")
    return "\n".join(rows)


def comparison(cands: list[dict], req: dict) -> str:
    """Side-by-side table for any number of candidates."""
    icon = {"demonstrated": "✅", "listed": "🟡", "implied": "🟡", "related": "🟠", "missing": "❌"}
    head = "| | " + " | ".join(c["name"] for c in cands) + " |"
    rows = [head, "|---" * (len(cands) + 1) + "|", "| **Score** | " + " | ".join(f"**{c['score']}**" for c in cands) + " |",
            "| Recommendation | " + " | ".join(c["decision"] for c in cands) + " |", "| Current role | " + " | ".join(c["title"] for c in cands) + " |",
            "| Experience | " + " | ".join(f"{c['years']} years" for c in cands) + " |", "| Location | " + " | ".join(c["location"] for c in cands) + " |"]
    for tier, word in (("must", "must"), ("nice", "nice")):
        for i, r in enumerate(req[tier]):
            rows.append(f"| {r['name']} ({word}) | " + " | ".join(f"{icon[c[tier][i]['status']]} {_short(c[tier][i])}" for c in cands) + " |")
    best = max(cands, key=lambda c: c["score"])
    tops = [f"- **{c['name']}**: {c['why']}." for c in cands]
    return "\n".join(rows) + "\n\n✅ used at work · 🟡 named or implied only · 🟠 similar skill · ❌ missing\n\n" + "\n".join(tops) + f"\n\n**Strongest match: {best['name']}** ({best['score']})."


def _short(m: dict) -> str:
    return {"demonstrated": f"{m['years']} yrs", "listed": "listed", "implied": "implied", "related": "related", "missing": "missing"}[m["status"]]


def explain_pair(a: dict, b: dict) -> str:
    """Why a is ahead of b, using the exact points behind both scores."""
    note = {}
    for c in (a, b):
        note[c["id"]] = {m["name"]: m["note"].split(": ", 1)[-1] for m in c["must"] + c["nice"]}
        note[c["id"]]["Total experience"] = f"{c['years']} years"
        note[c["id"]]["Education"] = c["degree"]
    rows = []
    for pa, pb in zip(a["points"], b["points"]):
        d = round(pa["earned"] - pb["earned"], 1)
        if abs(d) >= .1:
            rows.append((abs(d), f"| {pa['label']} | {pa['earned']:.1f} / {pa['possible']:.1f} | {pb['earned']:.1f} / {pb['possible']:.1f} | {d:+.1f} |", pa["label"], d))
    rows.sort(key=lambda r: -r[0])
    out = [f"**{a['name']}** scores {a['score']} and **{b['name']}** scores {b['score']}, a gap of {round(a['score'] - b['score'], 1)} points."]
    for _, _, label, d in [r for r in rows if r[2] in note[a["id"]]][:3]:
        hi, lo = (a, b) if d > 0 else (b, a)
        out.append(f"- **{label}** ({abs(d):.1f} points to {hi['name'].split()[0]}): {hi['name'].split()[0]} has \"{note[hi['id']][label]}\"; {lo['name'].split()[0]} has \"{note[lo['id']][label]}\".")
    if rows:
        out += ["", f"| Points | {a['name']} | {b['name']} | Difference |", "|---|---|---|---|"] + [r[1] for r in rows]
    return "\n".join(out)


def explain_changes(old: list[dict], new: list[dict], everyone: dict[str, dict], changes: list[str]) -> str:
    """What moved after the requirements changed, and which requirement moved it."""
    before, after = {c["id"]: i for i, c in enumerate(old, 1)}, {c["id"]: i for i, c in enumerate(new, 1)}
    prev = {c["id"]: c for c in old}
    if changes and all("location" in c for c in changes):   # nobody's score moved, only who is allowed in
        came, left = [c["name"] for c in new if c["id"] not in before], [c["name"] for c in old if c["id"] not in after]
        return "Scores stayed the same; the location filter changed who is considered.\n" + f"- Joined: {', '.join(came) or 'nobody'}\n- Left: {', '.join(left) or 'nobody'}"
    out = []
    for c in new:
        was = before.get(c["id"])
        if was == after[c["id"]]:
            continue
        move = f"new at #{after[c['id']]}" if was is None else f"#{was} → #{after[c['id']]}"
        up_anyway = was is not None and after[c["id"]] < was and c["score"] < prev[c["id"]]["score"]
        out.append(f"- **{c['name']}** {'🆕' if was is None else '⬆️' if after[c['id']] < was else '⬇️'} {move}: {_reason(prev.get(c['id']), c)}" + (", but others lost more" if up_anyway else ""))
    for c in old:
        if c["id"] not in after:
            now = everyone.get(c["id"])
            out.append(f"- **{c['name']}** ❌ left the top {len(new)} (was #{before[c['id']]}): " + (_reason(c, now) + (", cut in the round 1 screen" if now["score"] > new[-1]["score"] else "") if now else "outside the location filter"))
    return "\n".join(out) or "The order did not change."


def _reason(old: dict | None, new: dict) -> str:
    was = {m["name"]: m["credit"] for m in old["must"]} if old else {}
    nice = {m["name"] for m in old["nice"]} if old else set()
    delta = f"score {old['score']} → {new['score']}" if old else f"score {new['score']}"
    fresh = [m for m in new["must"] if m["name"] not in was]
    if old and fresh:
        return delta + "; " + "; ".join(m["note"] for m in fresh[:2])
    if not old:
        good = [m["name"] for m in new["must"] if m["status"] == "demonstrated"]
        return delta + (f"; work evidence for {', '.join(good[:4])}" if good else "")
    diffs = []
    pos = {p["label"]: p for p in old["points"]}
    for p in new["points"]:
        q = pos.get(p["label"])
        if q:
            diffs.append((p["earned"] / (p["possible"] or 1) - q["earned"] / (q["possible"] or 1), p["label"]))
    big = max(diffs, key=lambda d: abs(d[0]), default=(0, ""))
    if abs(big[0]) >= .1 and big[1] != "Resume relevance (RAG)":
        return f"{delta}; {big[1].lower()} now counts {'in favour' if big[0] > 0 else 'against'} ({new['years']} years)" if big[1] == "Total experience" else f"{delta}; {big[1]}"
    gone = [n for n in was if n not in {m["name"] for m in new["must"]}] + [n for n in nice if n not in {m["name"] for m in new["must"] + new["nice"]}]
    return delta + (f"; {', '.join(gone)} no longer counts the same way" if gone else "; other candidates moved around them")


def match_report(c: dict, rank: int | None = None) -> str:
    out = [f"### {f'#{rank} ' if rank else ''}{c['name']}: {c['decision']}", f"{c['title']} · {c['years']} years · {c['location']} · score **{c['score']}/100**", "", f"**Verdict:** {c['why']}."]
    if c.get("summary"):
        out += ["", c["summary"]]
    out += ["", "**Strengths**"] + [f"- {s}" for s in c["strengths"][:7] or ["No requirement is backed by a work example"]]
    out += ["", "**Gaps**"] + [f"- {g}" for g in c["gaps"] or ["None against these requirements"]]
    if c["suggestions"]:
        out += ["", "**How this candidate could improve the match**"] + [f"- {s}" for s in c["suggestions"]]
    if c["flag"]:
        out += ["", f"⚠️ **Check by hand:** the resume contains text aimed at an AI screener (\"{c['flag']}\"). The instruction was not followed."]
    return "\n".join(out)


# ---------------------------------------------------------------- interview questions
BANK = {
    "React": "How do you find and fix unnecessary re-renders in a React screen that feels slow?", "TypeScript": "When would you use a generic instead of a union type? Give an example from your code.",
    "Node.js": "What happens to other requests when a Node.js handler runs a CPU-heavy loop, and how would you fix it?", "REST APIs": "How would you version a public REST API without breaking existing clients?",
    "PostgreSQL": "A query became slow after the table grew ten times. Walk me through how you would investigate it.", "MySQL": "How do you decide which columns belong in a composite index, and in what order?",
    "AWS": "Which AWS services would you pick for an API with unpredictable traffic, and why?", "Docker": "How would you make a large Docker image smaller and faster to build?", "Kubernetes": "A pod keeps restarting. What do you check, in order?",
    "Java": "Explain a concurrency bug you met in Java and how you proved the fix worked.", "Spring Boot": "How does Spring Boot decide which beans to auto-configure, and how do you override one?", "Microservices": "How do you keep data consistent when one business action touches two services?",
    "Python": "What does the GIL limit, and how have you worked around it?", "Django": "How do you detect and remove N+1 queries in Django?", "Machine Learning": "Your offline metric improved but the live metric dropped. What could explain it?",
    "PyTorch": "Your training loss is flat from the first epoch. What do you check?", "LLMs": "How do you measure whether a prompt change made an LLM feature better?", "RAG": "A RAG system gives a wrong answer. How do you tell whether search or generation failed?",
    "LangChain": "How do you stop a tool-calling agent from looping or calling the wrong tool?", "Selenium": "How do you make a flaky Selenium test reliable without adding sleeps?", "Postman": "What do you check in an API response besides the status code?",
    "Kafka": "How do you handle a message that a Kafka consumer processes twice?", "Terraform": "Two people ran Terraform at the same time. What can go wrong and how do you prevent it?", "SQL": "What is the difference between filtering in WHERE and in HAVING?", "GraphQL": "How do you protect a GraphQL API from very expensive queries?",
}


def interview_questions(c: dict, req: dict) -> list[dict]:
    out = []
    for m in [m for m in c["must"] if m["status"] == "demonstrated" and m["quote"]][:3]:
        out.append({"topic": m["name"], "why": "Checks the depth behind a claim", "question": f"At {m['where']} your resume says \"{m['quote']}\". What was your own part, and what would you do differently now?"})
    for m in c["must"]:
        skill = next((s for s in m["name"].split(" or ") if s in BANK), None)
        if skill and m["status"] != "missing":
            out.append({"topic": skill, "why": "Named without a work example, so verify it" if m["status"] == "listed" else "Core must-have", "question": BANK[skill]})
    for m in c["must"]:
        if m["credit"] < .5:
            out.append({"topic": m["name"], "why": "Gap against a must-have", "question": f"This role uses {m['name']} every week. Tell me about the closest thing you have done, and how you would get productive in the first month."})
    if req["min_years"] and c["years"] < req["min_years"]:
        out.append({"topic": "Experience", "why": f"{c['years']} years against {req['min_years']} asked", "question": "Describe the largest piece of work you owned from design to production. Who relied on it?"})
    out.append({"topic": "Collaboration", "why": "Same question for every candidate, so answers can be compared", "question": "Tell me about a technical disagreement in your team and how it was settled."})
    gaps_first = [q for q in out if "Gap" in q["why"] or "verify" in q["why"]]
    return (out if len(out) <= 8 else list({q["question"]: q for q in out[:3] + gaps_first + out[3:]}.values())[:8])
