"""Draws docs/state_diagram.svg / .png / .mmd.

    python scripts/draw_graph.py

The layout is fixed by hand for readability, but the script compares it with the compiled graph and
stops if a node or edge differs, so the picture cannot go out of date.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent_tools import Workspace  # noqa: E402
from llm import LLM  # noqa: E402
from matching_agent import MatchingAgent  # noqa: E402

W, H, GAP = 290, 54, 94
MAIN = ["__start__", "parse_jd", "extract_requirements", "search_resumes", "rank_candidates", "deep_analysis", "final_recommendation", "generate_report", "human_feedback", "understand_feedback"]
POS = {n: (550, 45 + i * GAP) for i, n in enumerate(MAIN)}
POS.update({"refine_requirements": (225, 45 + 10.3 * GAP), "answer_question": (875, 45 + 10.3 * GAP), "__end__": (550, 45 + 10.3 * GAP)})
NOTE = {"parse_jd": "read the text, reset the state", "extract_requirements": "must-have, nice-to-have, years", "search_resumes": "hybrid RAG search: 100 → 40",
        "rank_candidates": "round 1, quick screen: 40 → 10", "deep_analysis": "round 2: evidence, years, recency", "final_recommendation": "round 3: hire or no-hire",
        "generate_report": "match report saved to a file", "human_feedback": "interrupt(): waits for the person", "understand_feedback": "finds intent, people and edits",
        "refine_requirements": "add, drop, re-weight, undo", "answer_question": "compare, why, interview, ask"}
Y = {n: p[1] for n, p in POS.items()}
L, R = 550 - W / 2, 550 + W / 2
u, h = Y["understand_feedback"], Y["human_feedback"]
low = Y["refine_requirements"] - H / 2
ROUTES = {  # corner points, then the label and where it goes
    ("extract_requirements", "human_feedback"): ([(R, Y["extract_requirements"]), (810, Y["extract_requirements"]), (810, h - 3), (R, h - 3)], "unclear request", (818, Y["rank_candidates"]), "start"),
    ("search_resumes", "human_feedback"): ([(R, Y["search_resumes"]), (745, Y["search_resumes"]), (745, h - 17), (R, h - 17)], "no match", (737, Y["deep_analysis"] + 47), "end"),
    ("understand_feedback", "parse_jd"): ([(R, u - 10), (1050, u - 10), (1050, Y["parse_jd"]), (R, Y["parse_jd"])], "new search", (1042, Y["rank_candidates"]), "end"),
    ("understand_feedback", "refine_requirements"): ([(L, u), (270, u), (270, low)], "refine", (278, u + 40), "start"),
    ("understand_feedback", "answer_question"): ([(R, u + 10), (830, u + 10), (830, low)], "question", (822, u + 40), "end"),
    ("understand_feedback", "__end__"): ([(550, u + H / 2), (550, Y["__end__"] - 22)], "done", (558, u + 60), "start"),
    ("answer_question", "human_feedback"): ([(935, low), (935, h + 12), (R, h + 12)], "", None, ""),
    ("refine_requirements", "human_feedback"): ([(170, low), (170, h), (L, h)], "nothing changed", (178, h - 9), "start"),
    ("refine_requirements", "search_resumes"): ([(225 - W / 2, Y["refine_requirements"]), (45, Y["refine_requirements"]), (45, Y["search_resumes"]), (L, Y["search_resumes"])], "re-rank", (53, Y["final_recommendation"]), "start"),
}
for a, b in zip(MAIN, MAIN[1:]):
    label = {"extract_requirements": "requirements found", "search_resumes": "resumes found"}.get(a, "")
    ROUTES[(a, b)] = ([(550, Y[a] + (22 if a == "__start__" else H / 2)), (550, Y[b] - H / 2)], label, (558, (Y[a] + Y[b]) / 2 + 4), "start")

graph = MatchingAgent(Workspace(llm=LLM(enabled=False))).graph.get_graph()
edges = {(e.source, e.target): e for e in graph.edges}
if set(edges) != set(ROUTES) or set(graph.nodes) != set(POS):
    sys.exit(f"The drawing does not match the code. Edges: {set(edges) ^ set(ROUTES)}. Nodes: {set(graph.nodes) ^ set(POS)}")

svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1100 {int(Y["__end__"]) + 75}" font-family="Helvetica, Arial, sans-serif"><rect width="100%" height="100%" fill="#fff"/>',
       '<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0 10 5 0 10z" fill="#4A5B70"/></marker></defs>']
for key, (pts, label, at, anchor) in ROUTES.items():
    dash = ' stroke-dasharray="6 5"' if edges[key].conditional else ""
    svg.append(f'<polyline points="{" ".join(f"{x},{y}" for x, y in pts)}" fill="none" stroke="#4A5B70" stroke-width="1.7" stroke-linejoin="round"{dash} marker-end="url(#a)"/>')
    if label:
        assert label == edges[key].data, f"Label of {key} differs from the code"
        svg.append(f'<text x="{at[0]}" y="{at[1]}" font-size="14" fill="#2C3A4D" text-anchor="{anchor}">{label}</text>')
for n, (x, y) in POS.items():
    if n.startswith("__"):
        svg.append(f'<rect x="{x - 55}" y="{y - 22}" width="110" height="44" rx="22" fill="#22324A"/><text x="{x}" y="{y + 5}" font-size="15" fill="#fff" text-anchor="middle">{n.strip("_").upper()}</text>')
    else:
        fill = "#FFE9BD" if n in ("human_feedback", "understand_feedback") else "#DCE9FF" if n in ("refine_requirements", "answer_question") else "#E1F2E6"
        svg.append(f'<rect x="{x - W / 2}" y="{y - H / 2}" width="{W}" height="{H}" rx="10" fill="{fill}" stroke="#4A5B70"/><text x="{x}" y="{y - 4}" font-size="16" font-weight="bold" fill="#1B2736" text-anchor="middle">{n}</text>'
                   f'<text x="{x}" y="{y + 16}" font-size="13" fill="#2C3A4D" text-anchor="middle">{NOTE[n]}</text>')
foot = Y["__end__"] + 60
for x, fill, text in ((80, "#E1F2E6", "screening steps"), (270, "#FFE9BD", "human feedback loop"), (490, "#DCE9FF", "actions after feedback")):
    svg.append(f'<rect x="{x}" y="{foot - 13}" width="18" height="16" rx="3" fill="{fill}" stroke="#4A5B70"/><text x="{x + 26}" y="{foot}" font-size="13" fill="#2C3A4D">{text}</text>')
svg.append(f'<line x1="720" x2="765" y1="{foot - 5}" y2="{foot - 5}" stroke="#4A5B70" stroke-width="1.7" stroke-dasharray="6 5"/><text x="773" y="{foot}" font-size="13" fill="#2C3A4D">conditional edge (the agent decides)</text></svg>')

docs = ROOT / "docs"
docs.mkdir(exist_ok=True)
(docs / "state_diagram.svg").write_text("\n".join(svg), encoding="utf-8")
(docs / "state_diagram.mmd").write_text(graph.draw_mermaid(), encoding="utf-8")
if shutil.which("rsvg-convert"):
    subprocess.run(["rsvg-convert", "-w", "1650", "-o", str(docs / "state_diagram.png"), str(docs / "state_diagram.svg")], check=True)
print("The diagram matches the code. Wrote docs/state_diagram.svg and .mmd" + (" and .png" if shutil.which("rsvg-convert") else ""))
