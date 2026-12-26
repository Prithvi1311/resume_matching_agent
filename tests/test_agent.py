"""python -m pytest -q       (no API key needed)"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import fs_tools  # noqa: E402
import matching  # noqa: E402
from agent_tools import Workspace, build_tools  # noqa: E402
from llm import LLM  # noqa: E402
from matching_agent import MatchingAgent, rule_understanding  # noqa: E402
from scenarios import JD, SCENARIOS  # noqa: E402


@pytest.fixture(scope="session")
def ws(tmp_path_factory):
    return Workspace(report_dir=tmp_path_factory.mktemp("reports"), llm=LLM(enabled=False))


@pytest.fixture(autouse=True)
def fixed_date(monkeypatch):
    monkeypatch.setenv("REFERENCE_DATE", "2026-12")


# ---------------------------------------------------------------- conversations
@pytest.mark.parametrize("title,about,steps", SCENARIOS, ids=[s[0][:40] for s in SCENARIOS])
def test_conversation(ws, title, about, steps):
    agent = MatchingAgent(ws)
    for text, check, proves in steps:
        out = agent.send(text)
        assert check(out, agent.state), f"{proves}\nUser: {text[:80]}\nAgent: {out['reply'][:1500]}"


# ---------------------------------------------------------------- requirements
@pytest.mark.parametrize("text,must,nice,years", [
    ("Find me candidates with React and 3+ years experience", ["React"], [], 3),
    ("Need a Python developer with Django, preferably AWS. At least four years", ["Python", "Django"], ["AWS"], 4),
    ("DevOps with AWS, GCP or Azure", ["AWS or GCP or Azure"], [], 0),
    ("React, AWS or GCP", ["React", "AWS or GCP"], [], 0),
    ("Spring Boot is required, Kafka is a plus", ["Spring Boot"], ["Kafka"], 0),
    ("JavaScript but not the same as Java", ["JavaScript", "Java"], [], 0),
])
def test_parse_requirements(text, must, nice, years):
    r = matching.parse_requirements(text)
    assert ([x["name"] for x in r["must"]], [x["name"] for x in r["nice"]], r["min_years"]) == (must, nice, years)


def test_years_for_one_skill():
    r = matching.parse_requirements("5+ years of Java and Docker")
    assert r["min_years"] == 0 and r["must"][0]["min_years"] == 5 and r["must"][1]["min_years"] == 0


@pytest.mark.parametrize("text,intent", [
    ("Why did John rank higher than Jane?", "why"), ("compare the top 2", "compare"), ("make Docker optional", "refine"), ("Which candidates know Kafka?", "ask"),
    ("thanks", "done"), ("thanks, now add Docker", "refine"), ("screening questions for John", "interview"), ("Find me engineers with Go and AWS", "new_search"), ("TypeScript matters more", "refine"),
])
def test_intent_rules(text, intent):
    assert rule_understanding(text, True)["intent"] == intent


def test_edits_report_what_was_already_true():
    req = matching.parse_requirements("React and AWS or GCP")
    _, done, skipped = matching.apply_edits(req, [{"action": "must", "skill": "React", "value": 0}, {"action": "remove", "skill": "Java", "value": 0}])
    assert done == [] and len(skipped) == 2


# ---------------------------------------------------------------- scoring
def test_points_add_up_and_stay_in_range(ws):
    req = matching.parse_requirements(JD["senior_fullstack_react"])
    for p in ws.profiles.values():
        c = matching.score(p, req, .5)
        assert 0 <= c["score"] <= 100 and abs(sum(x["earned"] for x in c["points"]) - c["score"]) < .1
        assert abs(sum(x["possible"] for x in c["points"]) - 100) < .1


def test_hire_needs_every_must_have(ws):
    req = matching.parse_requirements(JD["senior_fullstack_react"])
    for p in ws.profiles.values():
        c = matching.recommend(matching.score(p, req, .5), req)
        if c["decision"] == "HIRE":
            assert all(m["met"] for m in c["must"]) and c["years"] >= req["min_years"] and c["score"] >= matching.HIRE_SCORE


@pytest.mark.parametrize("jd", list(JD))
def test_staged_screening_matches_scoring_everyone(ws, jd):
    """Search and round 1 are shortcuts. They must not lose people whom a deep score of all 100 would pick."""
    agent = MatchingAgent(ws)
    agent.send(JD[jd])
    s = agent.state
    full = matching.order([matching.score(p, s["requirements"], s["relevance"][i]) for i, p in ws.profiles.items()])
    assert len({c["id"] for c in full[:10]} & {c["id"] for c in s["shortlist"]}) >= 9


# ---------------------------------------------------------------- tools
def test_all_eight_tools_exist_and_files_stay_inside_the_project(ws):
    tools = build_tools(ws, matching.parse_requirements("React"))
    assert set(tools) == {"list_files", "read_file", "write_file", "search_in_file", "search_resumes", "extract_requirements", "compare_candidates", "generate_interview_questions"}
    assert not tools["read_file"].invoke({"filepath": "../../etc/passwd"})["success"]
    assert not tools["write_file"].invoke({"filepath": "../data/resumes/x.txt", "content": "x"})["success"]
    assert not tools["write_file"].invoke({"filepath": str(ws.resume_dir / "x.txt"), "content": "x"})["success"]
    assert tools["write_file"].invoke({"filepath": str(ws.report_dir / "note.md"), "content": "ok"})["success"]
    assert tools["search_resumes"].invoke({"query": "LLM and RAG experience"})
    assert not tools["compare_candidates"].invoke({"candidate_ids": ["john_doe", "nobody"]})["success"]


def test_all_file_types_are_read(ws):
    assert {Path(p["file"]).suffix for p in ws.profiles.values()} == {".pdf", ".docx", ".txt"} and len(ws.profiles) == 100
    assert not fs_tools.read_file("missing.pdf")["success"]


# ---------------------------------------------------------------- LLM path, against a local stand-in for OpenRouter
class FakeOpenRouter(BaseHTTPRequestHandler):
    broken = False

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.broken:
            self.send_response(401); self.end_headers(); self.wfile.write(b'{"error":{"message":"bad key"}}'); return
        tools, last = [t["function"]["name"] for t in body["tools"]], body["messages"][-1]
        if tools == ["JobRequirements"]:
            call = (tools[0], {"title": "React role", "must_have": [{"skills": ["React.js"]}, {"skills": ["COBOL"]}], "nice_to_have": [{"skills": ["AWS", "GCP"]}], "min_years": 3})
        elif tools == ["Understanding"]:
            text = last["content"]
            call = (tools[0], {"intent": "refine", "edits": [{"action": "must", "skill": "typescript"}]} if "typed" in text else {"intent": "ask"})
        elif tools == ["Summaries"]:
            call = (tools[0], {"items": [{"candidate_id": "john_doe", "summary": "Strong fit."}]})
        elif last["role"] == "tool":
            call = None
        else:
            call = ("search_resumes", {"query": "payments", "top_k": 2})
        msg = {"role": "assistant", "content": None if call else "Two people worked on payments."}
        if call:
            msg["tool_calls"] = [{"id": "c1", "type": "function", "function": {"name": call[0], "arguments": json.dumps(call[1])}}]
        data = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "fake", "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(data)


@pytest.fixture
def llm_agent(ws, monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), FakeOpenRouter)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    import copy
    mine = copy.copy(ws)
    mine.llm = LLM(api_key="test-value")
    yield MatchingAgent(mine)
    server.shutdown()
    FakeOpenRouter.broken = False


def test_llm_reads_requirements_routes_and_calls_tools(llm_agent):
    out = llm_agent.send("We want a React.js person, 3 years, AWS or GCP would be nice")
    req = llm_agent.state["requirements"]
    assert [r["name"] for r in req["must"]] == ["React"] and [r["name"] for r in req["nice"]] == ["AWS or GCP"]
    assert "COBOL" in str(out["trace"])                                      # invented by the LLM, dropped and logged
    out = llm_agent.send("they should enjoy typed front ends")
    assert "TypeScript" in [r["name"] for r in llm_agent.state["requirements"]["must"]] and "decided by LLM" in str(out["trace"])
    out = llm_agent.send("who has worked on payments?")
    assert out["reply"] == "Two people worked on payments." and "LLM called search_resumes" in str(out["trace"])


def test_llm_failure_falls_back_to_rules(llm_agent):
    FakeOpenRouter.broken = True
    out = llm_agent.send("Find me candidates with React and 3+ years experience")
    assert len(llm_agent.state["shortlist"]) == 10 and "read by rules (" in str(out["trace"]) and "401" in str(out["trace"])
    assert "Python" in llm_agent.send("Which candidates know Python?")["reply"]
