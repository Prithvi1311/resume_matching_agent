"""agent_tools.py - every tool the agent can call.

Milestone 1: list_files, read_file, write_file, search_in_file
Milestone 2: search_resumes (hybrid RAG)
Milestone 3: extract_requirements, compare_candidates, generate_interview_questions
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from langchain_core.tools import tool

import fs_tools
import matching
from llm import LLM, JobRequirements, Questions
from rag_search import ResumeIndex
from resume_parser import load_resumes
from skills import canonical, find_skills, pattern_for

ROOT = Path(__file__).resolve().parent


class Workspace:
    """The resumes, the search index and the LLM. Loaded once and shared by every conversation."""

    def __init__(self, resume_dir: str | Path = ROOT / "data" / "resumes", report_dir: str | Path = ROOT / "reports", llm: LLM | None = None):
        self.resume_dir, self.report_dir = Path(resume_dir).resolve(), Path(report_dir).resolve()
        self.llm = llm or LLM()
        self.profiles, self.problems = load_resumes(str(self.resume_dir))
        if not self.profiles:
            raise SystemExit(f"No readable resumes in {self.resume_dir}. Run: python scripts/make_dataset.py")
        self.index = ResumeIndex(self.profiles)

    def allowed(self, path: str, write: bool = False) -> Path | None:
        """The LLM may read resumes, job descriptions and reports, and may write only inside reports/."""
        p = Path(path)
        options = [p] if p.is_absolute() else [ROOT / p, self.resume_dir / p, self.report_dir / p]
        roots = [self.report_dir] if write else [self.resume_dir, self.report_dir, ROOT / "data"]
        good = [o.resolve() for o in options if any(o.resolve() == r or r in o.resolve().parents for r in roots)]
        return next((o for o in good if o.exists()), good[-1] if good else None)


def extract_with_llm(llm: LLM, jd: str) -> tuple[dict, str]:
    """LLM first, rules as a fallback. Skills that do not occur in the text are dropped as invented."""
    rules = matching.parse_requirements(jd)
    got = llm.structured(JobRequirements, "Extract hiring requirements from the text. Put a skill in must_have only if the text requires it. Do not add skills the text does not name.", jd)
    if got is None:
        return rules, f"rules ({llm.last_error})" if llm.last_error else "rules"
    req, dropped, seen = matching.empty_requirements(got.title or rules["title"]), [], set()
    for tier, items in (("must", got.must_have), ("nice", got.nice_to_have)):
        for item in items:
            # 'React.js or Vue' may arrive as one string, so split it into dictionary skills first
            names = [n for s in item.skills for n in (find_skills(s) or [canonical(s)])]
            kept = [n for n in dict.fromkeys(names) if n and pattern_for(n).search(jd) and n not in seen]
            dropped += [n for n in names if n and not pattern_for(n).search(jd)]
            if kept:
                seen.update(kept)
                req[tier].append(matching.requirement(*kept, min_years=max(0, item.min_years)))
    req.update(min_years=max(0, got.min_years), degree=got.degree, location=rules["location"])
    if req["min_years"] and not rules["min_years"] and not re.search(r"\d|" + "|".join(matching._WORDNUM), jd, re.I):
        req["min_years"] = 0
    if matching.is_empty(req):
        return rules, "rules (the LLM returned nothing usable)"
    return req, "LLM" + (f", ignored skills not in the text: {', '.join(dict.fromkeys(dropped))}" if dropped else "")


def build_tools(ws: Workspace, req: dict | None = None, relevance: dict | None = None) -> dict:
    """Tools bound to the current requirements, so compare_candidates(ids) needs nothing else."""
    req, relevance = req or matching.empty_requirements(), relevance or {}

    def judged(cid: str) -> dict:
        return matching.recommend(matching.score(ws.profiles[cid], req, relevance.get(cid, 0)), req)

    @tool
    def list_files(directory: str = "data/resumes", extension: str = "") -> list:
        """List files in a folder (data/resumes, data/jds or reports), optionally by extension such as '.pdf'."""
        p = ws.allowed(directory)
        return fs_tools.list_files(str(p), extension or None) if p else [{"success": False, "error": "That folder is outside the project data"}]

    @tool
    def read_file(filepath: str) -> dict:
        """Read one resume, job description or report (PDF, DOCX, TXT, MD)."""
        p = ws.allowed(filepath)
        return fs_tools.read_file(str(p)) if p else {"success": False, "error": "That file is outside the project data"}

    @tool
    def write_file(filepath: str, content: str) -> dict:
        """Save text to a file inside the reports folder, e.g. 'reports/summary.md'."""
        p = ws.allowed(filepath, write=True)
        return fs_tools.write_file(str(p), content) if p else {"success": False, "error": "Files can only be written inside the reports folder"}

    @tool
    def search_in_file(filepath: str, keyword: str) -> dict:
        """Find a keyword in one file and return the matches with surrounding text."""
        p = ws.allowed(filepath)
        return fs_tools.search_in_file(str(p), keyword) if p else {"success": False, "error": "That file is outside the project data"}

    @tool
    def search_resumes(query: str, top_k: int = 5) -> list:
        """Search all resumes by meaning and by keyword. Returns the best passage for each candidate."""
        return ws.index.search(query, max(1, min(top_k, 25)))

    @tool
    def extract_requirements(jd: str) -> dict:
        """Read a job description and separate must-have from nice-to-have requirements."""
        found, how = extract_with_llm(ws.llm, jd)
        return {"requirements": found, "extracted_by": how}

    @tool
    def compare_candidates(candidate_ids: list) -> dict:
        """Head-to-head comparison of candidates (ids such as 'john_doe') against the current requirements."""
        ids = [i for i in dict.fromkeys(candidate_ids) if i in ws.profiles]
        if len(ids) < 2:
            return {"success": False, "error": "Give at least two valid candidate ids"}
        cands = matching.order([judged(i) for i in ids])
        return {"success": True, "table": matching.comparison(cands, req), "order": [c["id"] for c in cands]}

    @tool
    def generate_interview_questions(candidate_id: str) -> dict:
        """Screening questions for one candidate, based on their strengths and gaps."""
        if candidate_id not in ws.profiles:
            return {"success": False, "error": f"Unknown candidate id: {candidate_id}"}
        c = judged(candidate_id)
        qs, by = matching.interview_questions(c, req), "rules"
        if ws.llm.on:
            facts = {"requirements": matching.describe(req), "strengths": c["strengths"], "gaps": c["gaps"], "draft_questions": qs}
            got = ws.llm.structured(Questions, "Write 6 to 8 screening questions for this candidate. Improve the drafts and make them specific to the facts. Cover strengths and gaps. "
                                    "Ask only about job skills, never about age, family, health, religion or nationality.", json.dumps(facts))
            if got and got.items:
                qs, by = [q.model_dump() for q in got.items], "LLM"
        return {"success": True, "candidate": c["name"], "written_by": by, "questions": qs}

    return {t.name: t for t in (list_files, read_file, write_file, search_in_file, search_resumes, extract_requirements, compare_candidates, generate_interview_questions)}
