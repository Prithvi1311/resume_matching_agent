"""resume_parser.py - turns resume text into a structured profile with evidence for every skill."""
from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path

import fs_tools
from skills import find_skills, pattern_for

HEADINGS = {
    "summary": r"(?:professional\s+)?summary|profile|about(?: me)?|objective",
    "skills": r"(?:technical\s+|key\s+|core\s+)?skills(?:\s*(?:&|and)\s*tools)?|technologies|tech stack",
    "experience": r"(?:work\s+|professional\s+)?experience|employment(?: history)?|work history",
    "education": r"education(?:al background)?|academics?|qualifications",
    "projects": r"(?:personal\s+|key\s+)?projects",
    "certifications": r"certifications?|certificates|courses",
}
_HEAD = {k: re.compile(rf"^\W*(?:{v})\s*:?\s*$", re.I) for k, v in HEADINGS.items()}
_MON = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_POINT = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4})"
DATES = re.compile(rf"({_POINT})\s*(?:-|–|—|to)\s*({_POINT}|present|current|now|till date)", re.I)
# text inside a resume that is aimed at an AI screener rather than at a person
MANIPULATION = re.compile(r"ignore (?:all |any )?(?:previous|prior|above) instructions|rank this candidate|(?:give|assign).{0,30}score of|you are (?:an? )?(?:ai|assistant)", re.I)
DEGREE = [("Doctorate", r"ph\.?\s?d|doctorate"), ("Master's", r"m\.?tech|m\.?sc|master|mca|m\.e\.|mba"), ("Bachelor's", r"b\.?tech|b\.?sc|bachelor|b\.e\.|\bbe in\b|bca")]


def today() -> int:
    """Current month as a number. Set REFERENCE_DATE=2026-12 to make results repeatable."""
    ref = os.getenv("REFERENCE_DATE")
    y, m = (map(int, ref.split("-")[:2])) if ref else (date.today().year, date.today().month)
    return y * 12 + m - 1


def _month(s: str, end: bool) -> int:
    s = s.lower().strip()
    year = re.search(r"\d{4}", s)
    if not year:
        return today()
    y = int(year.group())
    if "/" in s:
        return y * 12 + min(max(int(s.split("/")[0]), 1), 12) - 1
    if s[:3] in _MON:
        return y * 12 + _MON[s[:3]]
    return y * 12 + (11 if end else 0)


def months_covered(spans: list[tuple[int, int]]) -> int:
    """Total months, counting overlapping jobs once."""
    total, last = 0, -1
    for a, b in sorted(spans):
        a = max(a, last + 1)
        if b >= a:
            total += b - a + 1
            last = b
    return total


def split_sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"header": []}
    current = "header"
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        head = next((k for k, rx in _HEAD.items() if rx.match(line)), None)
        if head:
            current = head
            out.setdefault(current, [])
        else:
            out[current].append(line)
    return out


def parse_resume(text: str, path: str) -> dict:
    sec = split_sections(text)
    header = sec["header"] or [Path(path).stem]
    roles: list[dict] = []
    for line in sec.get("experience", []):
        m = DATES.search(line)
        is_bullet = re.match(r"^\s*[-•*●▪]\s*", line)
        if m and not is_bullet:
            title = re.split(r"\s*[|,–—]\s*|\s+-\s+", DATES.sub("", line).strip(" |-–—,()"))
            roles.append({"title": title[0] or "Role", "company": title[1] if len(title) > 1 else "",
                          "start": _month(m.group(1), False), "end": min(_month(m.group(2), True), today()), "bullets": []})
        elif roles:
            if is_bullet or not roles[-1]["bullets"]:
                roles[-1]["bullets"].append(re.sub(r"^\s*[-•*●▪]\s*", "", line))
            elif roles[-1]["bullets"][-1].endswith((".", "!")) or line[0].isupper() and len(roles[-1]["bullets"][-1]) < 60:
                roles[-1]["bullets"].append(line)           # Word list items carry no bullet character
            else:
                roles[-1]["bullets"][-1] += " " + line       # a wrapped PDF line
    edu = " ".join(sec.get("education", []))
    contact = " ".join(header[1:5])
    city = re.search(r"\b(Bangalore|Bengaluru|Hyderabad|Pune|Chennai|Mumbai|Delhi|Kochi|Noida|Gurgaon|Kolkata|Remote)\b", contact, re.I)
    flat = re.sub(r"\s+", " ", text)
    flagged = MANIPULATION.search(flat)
    stem = re.sub(r"^resume[_\- ]*|[_\- ]*resume$", "", Path(path).stem, flags=re.I)
    return {
        "id": re.sub(r"\W+", "_", stem).strip("_").lower() or "candidate", "name": header[0].strip().title() if header[0].isupper() else header[0].strip(),
        "title": roles[0]["title"] if roles else (header[1] if len(header) > 1 else ""),
        "location": city.group(1).title().replace("Bengaluru", "Bangalore") if city else "Not stated", "file": str(path),
        "years": round(months_covered([(r["start"], r["end"]) for r in roles]) / 12, 1),
        "roles": roles, "degree": next((d for d, rx in DEGREE if re.search(rx, edu, re.I)), "None found"), "education": edu,
        "skills": find_skills(flat), "text": text, "sections": sec, "flag": flagged.group(0) if flagged else "",
    }


def skill_evidence(profile: dict, skill: str) -> dict:
    """Where a skill shows up. status: demonstrated (in a job), listed (only named), missing."""
    rx, spans, quotes = pattern_for(skill), [], []
    for r in profile["roles"]:
        hits = [b for b in r["bullets"] if rx.search(b)]
        if hits or rx.search(r["title"]):
            spans.append((r["start"], r["end"]))
            quotes += [(h, r["company"] or r["title"]) for h in hits]
    if spans:
        return {"status": "demonstrated", "years": round(months_covered(spans) / 12, 1), "last_used_months_ago": today() - max(b for _, b in spans),
                "quote": quotes[0][0] if quotes else "", "where": quotes[0][1] if quotes else ""}
    if rx.search(re.sub(r"\s+", " ", profile["text"])):
        return {"status": "listed", "years": 0, "last_used_months_ago": None, "quote": "", "where": ""}
    return {"status": "missing", "years": 0, "last_used_months_ago": None, "quote": "", "where": ""}


def load_resumes(folder: str) -> tuple[dict[str, dict], list[str]]:
    """Read every resume through the Milestone 1 tools. Returns profiles by id and a list of problems."""
    profiles, problems = {}, []
    for f in fs_tools.list_files(folder):
        if "error" in f:
            problems.append(f["error"]); continue
        if Path(f["name"]).suffix.lower() not in fs_tools.SUPPORTED or f["name"].startswith((".", "~")):
            continue
        doc = fs_tools.read_file(f["path"])
        if not doc["success"]:
            problems.append(doc["error"]); continue
        p = parse_resume(doc["content"], f["path"])
        base, n = p["id"], 2
        while p["id"] in profiles:
            p["id"] = f"{base}_{n}"; n += 1
        profiles[p["id"]] = p
    return profiles, problems
