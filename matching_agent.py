"""matching_agent.py - the resume matching agent, built with LangGraph (Milestone 3).

    python matching_agent.py                                             # interactive chat
    python matching_agent.py --jd data/jds/senior_fullstack_react.txt    # start from a job description
    python matching_agent.py --query "Find me candidates with React and 3+ years experience"
    add --show-reasoning to print what every node did

START -> parse_jd -> extract_requirements -> search_resumes -> rank_candidates -> deep_analysis
      -> final_recommendation -> generate_report -> human_feedback -> (loop, or END)
"""
from __future__ import annotations

import argparse
import json
import operator
import re
import sys
import uuid
from pathlib import Path
from typing import Annotated, Iterator, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt

import matching
from agent_tools import Workspace, build_tools
from llm import Summaries, UNTRUSTED, Understanding
from resume_parser import parse_resume
from skills import find_skills

POOL_SIZE, SHORTLIST_SIZE = 40, 10


# ================================================================ 1. state
class AgentState(TypedDict, total=False):
    # conversation history
    messages: Annotated[list[AnyMessage], add_messages]
    # understanding of the job
    jd_text: str
    requirements: dict
    history: list[dict]            # earlier versions of the requirements, used by "undo" and "reset"
    changes: list[str]             # what the last refinement changed
    # candidates and the reasoning about them
    relevance: dict[str, float]    # RAG relevance of every resume
    pool: list[str]                # resumes that go into round 1
    screened: list[dict]           # round 1: top 10 with quick scores
    shortlist: list[dict]          # rounds 2 and 3: evidence, strengths, gaps, recommendation
    previous: list[dict]           # shortlist before the last refinement
    change_note: str               # explanation of what moved
    report_path: str
    version: int
    # control
    understanding: dict            # intent, people and edits found in the last message
    trace: Annotated[list[dict], operator.add]   # step-by-step reasoning log


def step(node: str, *lines: str) -> list[dict]:
    return [{"node": node, "detail": x} for x in lines if x]


# ================================================================ 2. understanding a chat message (rules)
def rule_understanding(text: str, has_requirements: bool) -> dict:
    t = text.strip()
    low = t.lower()
    out = {"intent": "ask", "candidates": [], "top_n": 0, "edits": [], "by": "rules"}
    m = re.search(r"\btop[\s-]*(\d+|two|three|four|five|ten)\b", low)
    if m:
        out["top_n"] = int(m.group(1)) if m.group(1).isdigit() else {"two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}[m.group(1)]

    def is_(rx):
        return re.search(rx, low) is not None

    if re.fullmatch(r"(?:exit|quit|done|bye|stop|finish|end|q)[.!]?|(?:ok(?:ay)?[, ]*)?(?:thanks|thank you)[,.! ]*(?:that'?s all|bye|done|i'?m done)?[.!]*|that'?s all[.!]?", low):
        out["intent"] = "done"
    elif len(t) > 250 and "\n" in t or is_(r"^(?:please )?(?:find|search|look(?:ing)? for|get|show|give)\b.*\b(?:candidates?|developers?|engineers?|people|resumes?|someone|analysts?|testers?)\b.*\b(?:with|who|having|in|for|experienced?|skilled)\b") and find_skills(t) and not is_(r"\btop\b") or is_(r"^new (?:search|role|job)\b"):
        out["intent"] = "new_search"
    elif is_(r"\bwhat (?:has )?(?:changed|moved)\b|\bwhy did the ranking change\b|\bexplain the changes?\b"):
        out["intent"] = "changes"
    elif is_(r"\binterview|\bscreening questions?\b|\bquestions? (?:for|to ask)\b"):
        out["intent"] = "interview"
    elif is_(r"\bcompare\b|\bside[- ]by[- ]side\b|\bversus\b|\bvs\.?\b|\bhead[- ]to[- ]head\b|\bdifference between\b"):
        out["intent"] = "compare"
    elif is_(r"\bwhy\b|\b(?:rank|score)(?:ed|s)? (?:higher|lower|above|below)\b|\bhow come\b"):
        out["intent"] = "why"
    elif is_(r"\btell me (?:more )?about\b|\bstrengths?\b|\bgaps?\b|\bweakness|\bimprove|\bprofile of\b|\bdetails?\b|\bmatch report\b|\bshould (?:we|i) hire\b"):
        out["intent"] = "profile"
    else:
        question = is_(r"^(?:who|which|how many|does|do|is|are|what|when|where|has|have)\b") or t.endswith("?") and not is_(r"^(?:can|could|would|please)\b")
        out["edits"] = [] if question or not has_requirements else matching.parse_edits(t)
        if out["edits"]:
            out["intent"] = "refine"
        elif is_(r"\b(?:shortlist|ranking|results|list again|top)\b") and not question:
            out["intent"] = "shortlist"
        elif not has_requirements and not question:
            out["intent"] = "new_search"
    return out


# ================================================================ 3. the agent
class MatchingAgent:
    def __init__(self, workspace: Workspace | None = None):
        self.ws = workspace or Workspace()
        self.graph = self._build()
        self.new_conversation()

    # ------------------------------------------------ graph
    def _build(self):
        g = StateGraph(AgentState)
        for node in (self.parse_jd, self.extract_requirements, self.search_resumes, self.rank_candidates, self.deep_analysis, self.final_recommendation,
                     self.generate_report, self.human_feedback, self.understand_feedback, self.refine_requirements, self.answer_question):
            g.add_node(node.__name__, node)
        g.add_edge(START, "parse_jd")
        g.add_edge("parse_jd", "extract_requirements")
        g.add_conditional_edges("extract_requirements", self.route_after_extract, {"requirements found": "search_resumes", "unclear request": "human_feedback"})
        g.add_conditional_edges("search_resumes", self.route_after_search, {"resumes found": "rank_candidates", "no match": "human_feedback"})
        g.add_edge("rank_candidates", "deep_analysis")
        g.add_edge("deep_analysis", "final_recommendation")
        g.add_edge("final_recommendation", "generate_report")
        g.add_edge("generate_report", "human_feedback")
        g.add_edge("human_feedback", "understand_feedback")
        g.add_conditional_edges("understand_feedback", self.route_feedback,
                                {"refine": "refine_requirements", "question": "answer_question", "new search": "parse_jd", "done": END})
        g.add_conditional_edges("refine_requirements", self.route_after_refine, {"re-rank": "search_resumes", "nothing changed": "human_feedback"})
        g.add_edge("answer_question", "human_feedback")
        return g.compile(checkpointer=InMemorySaver())

    # ------------------------------------------------ routing
    @staticmethod
    def route_after_extract(s: AgentState) -> str:
        return "unclear request" if matching.is_empty(s["requirements"]) else "requirements found"

    @staticmethod
    def route_after_search(s: AgentState) -> str:
        return "resumes found" if s["pool"] else "no match"

    @staticmethod
    def route_feedback(s: AgentState) -> str:
        return {"refine": "refine", "new_search": "new search", "done": "done"}.get(s["understanding"]["intent"], "question")

    @staticmethod
    def route_after_refine(s: AgentState) -> str:
        return "re-rank" if s["changes"] else "nothing changed"

    # ------------------------------------------------ nodes: main path
    def parse_jd(self, s: AgentState) -> dict:
        text = s["messages"][-1].content.strip()
        kind = "job description" if len(text) > 250 or text.count("\n") > 2 else "short request"
        return {"jd_text": text, "requirements": matching.empty_requirements(), "history": [], "changes": [], "previous": [], "shortlist": [], "screened": [],
                "change_note": "", "version": 0, "trace": step("parse_jd", f"Read a {kind} of {len(text.split())} words")}

    def extract_requirements(self, s: AgentState) -> dict:
        got = self._tools(s)["extract_requirements"].invoke({"jd": s["jd_text"]})
        req = got["requirements"]
        lines = [f"Tool extract_requirements, read by {got['extracted_by']}", f"Must have: {', '.join(r['name'] for r in req['must']) or 'none'}",
                 f"Nice to have: {', '.join(r['name'] for r in req['nice']) or 'none'}", f"Minimum experience: {req['min_years']} years" if req["min_years"] else ""]
        out = {"requirements": req, "trace": step("extract_requirements", *lines)}
        if matching.is_empty(req):
            out["messages"] = [AIMessage("I could not find any skill, experience level or location in that. Paste a job description, or try: "
                                         "\"Find me candidates with React and 3+ years experience\".")]
        return out

    def search_resumes(self, s: AgentState) -> dict:
        """RAG over all resumes, one query per requirement, fused into one relevance value per candidate."""
        req, tools = s["requirements"], self._tools(s)
        files = tools["list_files"].invoke({"directory": str(self.ws.resume_dir)})
        queries = [r["name"].replace(" or ", " ") for r in req["must"] for _ in range(r["weight"])] + ([" ".join(r["name"] for r in req["nice"])] if req["nice"] else [])
        relevance = self.ws.index.search_many(queries or [req["title"]])
        everyone = {i: relevance.get(i, 0.0) for i in self.ws.profiles}
        ranked = sorted(everyone, key=lambda i: (-everyone[i], i))
        inside = [i for i in ranked if not req["location"] or self.ws.profiles[i]["location"] == req["location"]]
        pool = inside[:POOL_SIZE]
        lines = [f"Tool list_files: {len(files)} files, {len(self.ws.profiles)} readable resumes", f"RAG search with {len(queries) or 1} queries: {', '.join(dict.fromkeys(queries)) or req['title']}",
                 f"Location filter {req['location']} kept {len(inside)} resumes" if req["location"] else "", f"{len(pool)} most relevant resumes go to round 1"]
        out = {"relevance": everyone, "pool": pool, "trace": step("search_resumes", *lines)}
        if not pool:
            out.update(shortlist=[], messages=[AIMessage(f"No resume matches the location filter **{req['location']}**. Say \"any location\" to remove it.")])
        return out

    def rank_candidates(self, s: AgentState) -> dict:
        """Round 1: quick screen. Are the skills there at all, and are there enough years?"""
        quick = matching.order([matching.score(self.ws.profiles[i], s["requirements"], s["relevance"][i], deep=False) for i in s["pool"]])
        top = quick[:SHORTLIST_SIZE]
        cut = quick[SHORTLIST_SIZE]["score"] if len(quick) > SHORTLIST_SIZE else None
        return {"screened": [{"id": c["id"], "name": c["name"], "score": c["score"]} for c in top],
                "trace": step("rank_candidates", f"Round 1: scored {len(quick)} resumes on skills present, experience and relevance", f"Kept the top {len(top)}: {', '.join(c['name'] for c in top)}",
                              f"First one left out scored {cut}" if cut is not None else "")}

    def deep_analysis(self, s: AgentState) -> dict:
        """Round 2: reread the resumes of the top 10 and weigh the evidence behind every skill."""
        tools, found, notes = self._tools(s), [], []
        for c in s["screened"]:
            doc = tools["read_file"].invoke({"filepath": self.ws.profiles[c["id"]]["file"]})
            if doc["success"]:
                self.ws.profiles[c["id"]].update({**parse_resume(doc["content"], self.ws.profiles[c["id"]]["file"]), "id": c["id"]})
            else:
                notes.append(f"{c['name']}: {doc['error']}, using the copy read at start-up")
            found.append(matching.score(self.ws.profiles[c["id"]], s["requirements"], s["relevance"][c["id"]]))
        found = matching.order(found)
        was = {c["id"]: i for i, c in enumerate(s["screened"], 1)}
        for i, c in enumerate(found, 1):
            weak = [m["name"] for m in c["must"] if m["status"] == "listed"]
            notes.append(f"{c['name']}: {c['score']} (round 1 place {was[c['id']]}, now {i})" + (f"; no work example for {', '.join(weak)}" if weak else ""))
        flags = [f"Flagged {c['name']}: resume text aimed at an AI screener was ignored" for c in found if c["flag"]]
        return {"shortlist": found, "trace": step("deep_analysis", f"Round 2: tool read_file on {len(found)} resumes, skills weighed by work evidence, years and recency", *notes, *flags)}

    def final_recommendation(self, s: AgentState) -> dict:
        """Round 3: hire or no-hire, strengths, gaps, and suggestions for near misses."""
        done = [matching.recommend(c, s["requirements"]) for c in s["shortlist"]]
        lines = []
        if self.ws.llm.on:
            facts = [{k: c[k] for k in ("id", "title", "years", "score", "decision", "why", "strengths", "gaps")} for c in done]
            got = self.ws.llm.structured(Summaries, "For each candidate write two plain sentences for a recruiter. Use only the given facts, do not change the decision, and do not use names.", json.dumps(facts))
            texts = {x.candidate_id: x.summary for x in got.items} if got else {}
            for c in done:
                c["summary"] = texts.get(c["id"], "")
            lines.append(f"LLM wrote {sum(bool(c['summary']) for c in done)} summaries" if got else f"LLM summaries skipped: {self.ws.llm.last_error}")
        count = {d: sum(c["decision"] == d for c in done) for d in ("HIRE", "NO HIRE (borderline)", "NO HIRE")}
        return {"shortlist": done, "trace": step("final_recommendation", "Round 3: " + ", ".join(f"{n} {d}" for d, n in count.items()), *[f"{c['name']}: {c['decision']}, {c['why']}" for c in done], *lines)}

    def generate_report(self, s: AgentState) -> dict:
        req, short, version = s["requirements"], s["shortlist"], s.get("version", 0) + 1
        note = ""
        if s.get("previous"):
            everyone = {c["id"]: matching.score(self.ws.profiles[c["id"]], req, s["relevance"][c["id"]]) for c in s["previous"]
                        if not req["location"] or self.ws.profiles[c["id"]]["location"] == req["location"]}
            note = matching.explain_changes(s["previous"], short, everyone, s["changes"])
        funnel = f"{len(self.ws.profiles)} resumes → {len(s['pool'])} found by search → top {len(short)} analysed in depth → {sum(c['decision'] == 'HIRE' for c in short)} recommended"
        body = [f"# Match report: {req['title']}", f"Version {version}. {funnel}.", "", "## Requirements", matching.describe(req), "", "## Shortlist", matching.shortlist_table(short)]
        if note:
            body += ["", "## What changed", f"Requirements: {'; '.join(s['changes'])}.", "", note]
        body += ["", "## Candidate reports"] + [matching.match_report(c, i) + "\n" for i, c in enumerate(short, 1)]
        body += ["## How scores work", f"Points: must-haves {matching.WEIGHTS['must']}, experience {matching.WEIGHTS['experience']}, nice-to-haves {matching.WEIGHTS['nice']}, search relevance {matching.WEIGHTS['relevance']}, "
                 f"education {matching.WEIGHTS['degree']}, rescaled to 100 when a part is not asked for. HIRE needs {matching.HIRE_SCORE} points, every must-have and the experience level. "
                 "Names, contact details and location do not affect the score. A person should make the final decision."]
        slug = re.sub(r"\W+", "_", req["title"].lower()).strip("_")[:50] or "report"
        path = self.ws.report_dir / f"{slug}_{self.thread[:4]}_v{version}.md"
        saved = self._tools(s)["write_file"].invoke({"filepath": str(path), "content": "\n".join(body)})
        intro = f"Requirements updated: {'; '.join(s['changes'])}.\n\n" if s.get("changes") else f"**{req['title']}**\n\n{matching.describe(req)}\n\n"
        reply = intro + f"{funnel}.\n\n{matching.shortlist_table(short)}" + (f"\n\n**What moved and why**\n{note}" if note else "")
        flagged = [c["name"] for c in short if c["flag"]]
        if flagged:
            reply += f"\n\n⚠️ {', '.join(flagged)}: the resume contains text aimed at an AI screener. It was ignored; check it by hand."
        return {"version": version, "change_note": note, "report_path": saved.get("path", ""), "messages": [AIMessage(reply)],
                "trace": step("generate_report", f"Tool write_file: {Path(saved['path']).name}" if saved["success"] else f"Report not saved: {saved['error']}")}

    # ------------------------------------------------ nodes: human feedback loop
    def human_feedback(self, s: AgentState) -> dict:
        """interrupt() pauses the graph here. It continues when the person sends the next message."""
        text = interrupt("Waiting for your message")
        return {"messages": [HumanMessage(str(text))]}

    def understand_feedback(self, s: AgentState) -> dict:
        text, u, why = s["messages"][-1].content, None, ""
        if self.ws.llm.on:
            names = ", ".join(f"#{i} {c['name']}" for i, c in enumerate(s.get("shortlist", []), 1)) or "none yet"
            recent = "\n".join(f"{m.type}: {str(m.content)[:200]}" for m in s["messages"][-5:-1])
            got = self.ws.llm.structured(Understanding, f"You route messages in a resume screening chat. Current requirements:\n{matching.describe(s['requirements'])}\nShortlist: {names}\nRecent messages:\n{recent}", text)
            if got:
                u = {**got.model_dump(), "by": "LLM"}
                if u["intent"] == "refine" and not u["edits"]:
                    u = None                                   # unusable answer, let the rules try
            why = f" (LLM failed: {self.ws.llm.last_error})" if self.ws.llm.last_error else ""
        u = u or rule_understanding(text, not matching.is_empty(s["requirements"]))
        if u["intent"] == "refine" and not s.get("shortlist") and matching.is_empty(s["requirements"]):
            u["intent"] = "new_search"
        out = {"understanding": u, "trace": step("understand_feedback", f"Intent: {u['intent']}, decided by {u['by']}{why}")}
        if u["intent"] == "done":
            where = f" The latest report is {Path(s['report_path']).name}." if s.get("report_path") else ""
            out["messages"] = [AIMessage("Finished." + where)]
        return out

    def refine_requirements(self, s: AgentState) -> dict:
        req, edits, history = s["requirements"], s["understanding"]["edits"], s.get("history", [])
        special = next((e["action"] for e in edits if e["action"] in ("undo", "reset")), None)
        if special:
            if not history:
                return {"changes": [], "messages": [AIMessage("The requirements have not been changed yet, so there is nothing to undo.")], "trace": step("refine_requirements", "Nothing to undo")}
            new, history = (history[-1], history[:-1]) if special == "undo" else (history[0], [])
            done, skipped = ["went back one step" if special == "undo" else "back to the original requirements"], []
        else:
            new, done, skipped = matching.apply_edits(req, edits)
            history = history + [req] if done else history
            if done and matching.is_empty(new):
                return {"changes": [], "messages": [AIMessage("That would remove the last requirement. Add another one first.")], "trace": step("refine_requirements", "Refused to empty the requirements")}
        out = {"requirements": new, "history": history, "changes": done + skipped if done else [], "previous": s.get("shortlist", []), "trace": step("refine_requirements", *done, *skipped)}
        if not done:
            out["messages"] = [AIMessage("Nothing to change: " + ("; ".join(skipped) or "I did not recognise a skill, a number of years or a city") + ".")]
        return out

    def answer_question(self, s: AgentState) -> dict:
        u, text = s["understanding"], s["messages"][-1].content
        intent, short, log = u["intent"], s.get("shortlist", []), []
        if not short and intent != "ask":
            return {"messages": [AIMessage("There is no shortlist yet. Paste a job description or describe who you need.")], "trace": step("answer_question", "No shortlist yet")}
        if intent == "shortlist":
            n = u["top_n"] or len(short)
            return {"messages": [AIMessage(matching.shortlist_table(short[:n]))], "trace": step("answer_question", f"Showed the top {min(n, len(short))}")}
        if intent == "changes":
            return {"messages": [AIMessage(s.get("change_note") or "The requirements have not been changed yet, so nothing moved.")], "trace": step("answer_question", "Explained the last re-ranking")}
        ids, unclear = self._people(s, text, u)
        if unclear:
            return {"messages": [AIMessage(unclear)], "trace": step("answer_question", "Asked which person was meant")}
        tools = self._tools(s)
        if intent == "compare":
            if len(ids) < 2:
                ids = (ids + [c["id"] for c in short if c["id"] not in ids])[:max(2, u["top_n"] or (2 if ids else 3))]
            got = tools["compare_candidates"].invoke({"candidate_ids": ids})
            reply, log = got.get("table") or got["error"], [f"Tool compare_candidates({', '.join(ids)})"]
        elif intent == "why":
            reply, log = self._why(s, ids, text)
        elif intent == "interview":
            reply = []
            for cid in ids[:3] or [short[0]["id"]]:
                got = tools["generate_interview_questions"].invoke({"candidate_id": cid})
                log.append(f"Tool generate_interview_questions({cid}), written by {got['written_by']}")
                reply.append(f"**Screening questions for {got['candidate']}**\n\n" + "\n".join(f"{i}. **{q['topic']}:** {q['question']}  \n   *{q['why']}*" for i, q in enumerate(got["questions"], 1)))
            reply = "\n\n".join(reply)
        elif intent == "profile":
            ids = ids[:3] or [short[0]["id"]]
            rank = {c["id"]: i for i, c in enumerate(short, 1)}
            reply, log = "\n\n".join(matching.match_report(self._judge(s, i), rank.get(i)) for i in ids), [f"Match report for {', '.join(ids)}"]
        else:
            reply, log = self._open_question(s, text, ids)
        return {"messages": [AIMessage(reply)], "trace": step("answer_question", *log)}

    # ------------------------------------------------ helpers
    def _tools(self, s: AgentState) -> dict:
        return build_tools(self.ws, s.get("requirements"), s.get("relevance"))

    def _judge(self, s: AgentState, cid: str) -> dict:
        kept = next((c for c in s.get("shortlist", []) if c["id"] == cid), None)
        return kept or matching.recommend(matching.score(self.ws.profiles[cid], s["requirements"], s.get("relevance", {}).get(cid, 0)), s["requirements"])

    def _people(self, s: AgentState, text: str, u: dict) -> tuple[list[str], str]:
        """Turns 'John', 'Jane Smith', '#2' or 'the top 3' into candidate ids, in the order they were mentioned."""
        short, hits = [c["id"] for c in s.get("shortlist", [])], []
        source = text + " " + " ".join(c for c in u["candidates"] if c.lower() not in text.lower())
        low = source.lower()
        for m in re.finditer(r"#\s?(\d{1,2})\b|\b(?:rank|number|candidate)\s+(\d{1,2})\b", low):
            n = int(m.group(1) or m.group(2))
            if 1 <= n <= len(short):
                hits.append((m.start(), short[n - 1]))
        for m in re.finditer(r"\b(?:top|best|first|strongest)\s+(?:candidate|match|person|one)\b", low):
            if short:
                hits.append((m.start(), short[0]))
        taken = []
        for cid, p in self.ws.profiles.items():
            m = re.search(rf"\b{re.escape(p['name'].lower())}\b", low)
            if m:
                hits.append((m.start(), cid)); taken.append(m.span())
        by_first: dict[str, list[str]] = {}
        for cid, p in self.ws.profiles.items():
            by_first.setdefault(p["name"].split()[0].lower(), []).append(cid)
        for first, ids in by_first.items():
            for m in re.finditer(rf"(?<!\w){re.escape(first)}(?!\w)", source, re.I):
                if any(a <= m.start() < b for a, b in taken) or not m.group()[0].isupper() and len(first) < 4:
                    continue                               # 'chen' or 'wei' in lower case could be an ordinary word
                near = [i for i in ids if i in short] or ids
                if len(near) > 1:
                    return [], f"I have {len(near)} people called {first.title()}: {', '.join(self.ws.profiles[i]['name'] for i in near[:12])}. Which one do you mean?"
                hits.append((m.start(), near[0]))
                break
        out = list(dict.fromkeys(cid for _, cid in sorted(hits)))
        if not out and u["top_n"]:
            out = short[:u["top_n"]]
        return out, ""

    def _why(self, s: AgentState, ids: list[str], text: str) -> tuple[str, list[str]]:
        short = s["shortlist"]
        place = {c["id"]: i for i, c in enumerate(short, 1)}
        if not ids:
            ids = [short[0]["id"]] + ([short[1]["id"]] if len(short) > 1 else [])
        if len(ids) == 1:                                  # 'Why is Jane only #6?' -> compare with the nearest useful person
            me = place.get(ids[0])
            other = short[-1]["id"] if me is None else short[me - 2]["id"] if me > 1 else short[1]["id"] if len(short) > 1 else None
            if other is None:
                return matching.match_report(self._judge(s, ids[0]), me), ["Only one person on the shortlist"]
            ids.append(other)
        asked = [self._judge(s, i) for i in ids[:2]]
        a, b = matching.order(asked)
        where = [f"{c['name']} is " + (f"#{place[c['id']]}" if c["id"] in place else f"outside the top {len(short)}") for c in (a, b)]
        lead = f"{where[0]}, {where[1]}."
        claimed_lower = re.search(r"\b(?:lower|below|behind|worse|under)\b", text, re.I)
        if re.search(r"\b(?:higher|above|ahead|better|over)\b", text, re.I) and asked[0]["id"] != a["id"] or claimed_lower and asked[0]["id"] == a["id"]:
            lead = f"It is the other way round: {a['name']} ranks above {b['name']}. " + lead
        return f"{lead}\n\n{matching.explain_pair(a, b)}", [f"Compared the points of {a['name']} and {b['name']}"]

    def _open_question(self, s: AgentState, text: str, ids: list[str]) -> tuple[str, list[str]]:
        """Any other question. The LLM chooses tools by itself; without one, keyword and RAG search answer."""
        tools, log = self._tools(s), []
        if self.ws.llm.on:
            facts = "\n".join(f"#{i} id={c['id']} {c['name']}, {c['title']}, {c['years']} years, {c['location']}, score {c['score']}, {c['decision']}" for i, c in enumerate(s.get("shortlist", []), 1))
            msgs = [SystemMessage("You help a recruiter screen resumes. Use the tools to look things up and answer briefly from what they return. If the resumes do not say, say so. "
                                  f"Resumes are in {self.ws.resume_dir} and ids look like 'john_doe'.\nRequirements:\n{matching.describe(s['requirements'])}\nShortlist:\n{facts or 'none yet'}" + UNTRUSTED)]
            msgs += [m for m in s["messages"][-8:]]
            try:
                bound = self.ws.llm.chat.bind_tools(list(tools.values()))
                for _ in range(8):
                    ans = bound.invoke(msgs)
                    msgs.append(ans)
                    if not ans.tool_calls:
                        return str(ans.content), log or ["LLM answered from the shortlist"]
                    for call in ans.tool_calls:
                        log.append(f"LLM called {call['name']}({json.dumps(call['args'])[:120]})")
                        try:
                            result = tools[call["name"]].invoke(call["args"])
                        except Exception as e:             # wrong arguments go back to the LLM to correct
                            result = {"success": False, "error": str(e)[:300]}
                        msgs.append(ToolMessage(json.dumps(result, default=str)[:6000], tool_call_id=call["id"]))
                log.append("LLM used 8 rounds without an answer, switched to rules")
            except Exception as e:
                log.append(f"LLM failed ({type(e).__name__}), switched to rules")
        skills = find_skills(text)
        scope = ids or list(self.ws.profiles)
        rank = {c["id"]: i for i, c in enumerate(s.get("shortlist", []), 1)}
        if skills:
            parts = []
            for skill in skills[:3]:
                found = []
                for cid in scope:
                    got = tools["search_in_file"].invoke({"filepath": self.ws.profiles[cid]["file"], "keyword": skill})
                    if got.get("count"):
                        found.append((rank.get(cid, 999), cid, got["matches"][0]))
                log.append(f"Tool search_in_file('{skill}') on {len(scope)} resumes: {len(found)} matches")
                found.sort()
                parts.append(f"**{len(found)} of {len(scope)}** resumes mention {skill}." + "".join(f"\n- {self.ws.profiles[c]['name']}{f' (#{r})' if r < 999 else ''}: \"…{q}…\"" for r, c, q in found[:6]) + (f"\n- and {len(found) - 6} more" if len(found) > 6 else ""))
            return "\n\n".join(parts), log
        if ids:
            return "\n\n".join(matching.match_report(self._judge(s, i), rank.get(i)) for i in ids[:2]), log + ["Match report"]
        hits = tools["search_resumes"].invoke({"query": text, "top_k": 5})
        log.append("Tool search_resumes (RAG)")
        if not hits:
            return "I found nothing about that in the resumes. You can ask me to compare people, explain a ranking, change a requirement or write interview questions.", log
        return "The closest passages in the resumes:\n" + "\n".join(f"- **{h['name']}** ({h['section']}): {h['text'][:180]}" for h in hits), log

    # ------------------------------------------------ running it
    def new_conversation(self):
        self.thread = uuid.uuid4().hex
        self.config = {"configurable": {"thread_id": self.thread}, "recursion_limit": 50}

    @property
    def state(self) -> dict:
        return self.graph.get_state(self.config).values

    def stream(self, text: str) -> Iterator[tuple[str, dict]]:
        """Send a message and receive (node name, update) as the graph moves."""
        waiting = bool(self.graph.get_state(self.config).next)
        if not waiting:
            if self.state:
                self.new_conversation()                    # the last conversation reached END
        payload = Command(resume=text) if waiting else {"messages": [HumanMessage(text)], "trace": []}
        for event in self.graph.stream(payload, self.config, stream_mode="updates"):
            for node, update in event.items():
                if node != "__interrupt__":
                    yield node, update or {}

    def send(self, text: str) -> dict:
        """Send a message and wait. Returns the reply, the nodes visited and the reasoning log."""
        reply, path, trace = [], [], []
        for node, update in self.stream(text):
            path.append(node)
            trace += update.get("trace", [])
            reply += [m.content for m in update.get("messages", []) if isinstance(m, AIMessage)]
        return {"reply": "\n\n".join(reply), "path": path, "trace": trace}

    @property
    def finished(self) -> bool:
        return bool(self.state) and not self.graph.get_state(self.config).next


# ================================================================ 4. command line chat
def plain(text: str) -> str:
    """Markdown to terminal text: no asterisks, and table columns lined up."""
    out, table = [], []
    for line in text.replace("**", "").splitlines() + [""]:
        if line.startswith("|"):
            table.append([c.strip() for c in line.strip("|").split("|")])
            continue
        if table:
            width = [max(len(r[i]) for r in table if not set(r[i]) <= {"-"}) for i in range(len(table[0]))]
            out += ["  ".join("-" * w if set(c) == {"-"} else c.ljust(w) for c, w in zip(r, width)).rstrip() for r in table]
            table = []
        out.append(line)
    return "\n".join(out).rstrip()


HELP = """Try:
  Find me candidates with React and 3+ years experience
  Compare the top 3 matches side by side
  Why did John rank higher than Jane?
  Add AWS as a must-have and drop GraphQL
  What are the gaps for #4?
  Generate interview questions for #1
  undo | shortlist | help | exit"""


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")   # Windows consoles default to cp1252
    ap = argparse.ArgumentParser(description="Resume matching agent")
    ap.add_argument("--jd", help="path to a job description (PDF, DOCX, TXT)")
    ap.add_argument("--query", help="first message")
    ap.add_argument("--resumes", default=None, help="folder with resumes")
    ap.add_argument("--show-reasoning", action="store_true")
    args = ap.parse_args()
    print("Loading resumes...")
    agent = MatchingAgent(Workspace(args.resumes) if args.resumes else Workspace())
    print(f"{len(agent.ws.profiles)} resumes ready. Language model: {agent.ws.llm.model_name}")
    for problem in agent.ws.problems:
        print("  skipped:", problem)
    first = args.query
    if args.jd:
        import fs_tools
        doc = fs_tools.read_file(args.jd)
        if not doc["success"]:
            raise SystemExit(doc["error"])
        first = doc["content"]
    if not first:
        print(HELP)
    while True:
        try:
            text = first or input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        first = None
        if not text:
            continue
        if text.lower() == "help":
            print(HELP); continue
        out = agent.send(text)
        if args.show_reasoning:
            print("\n  path: " + " -> ".join(out["path"]))
            for t in out["trace"]:
                print(f"  [{t['node']}] {t['detail']}")
        print("\nAgent: " + plain(out["reply"]))
        if agent.finished:
            break


if __name__ == "__main__":
    main()
