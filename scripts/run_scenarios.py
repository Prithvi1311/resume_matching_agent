"""Runs the test conversations and writes the transcripts to docs/TEST_SCENARIOS.md.

    python scripts/run_scenarios.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("REFERENCE_DATE", "2026-12")          # keeps "years of experience" the same on every run
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from agent_tools import Workspace  # noqa: E402
from llm import LLM  # noqa: E402
from matching_agent import MatchingAgent  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")
ws = Workspace(report_dir=tempfile.mkdtemp(), llm=LLM(enabled=False))
rows, body, failed = [], [], 0
for title, about, steps in SCENARIOS:
    agent, ok = MatchingAgent(ws), 0
    body += [f"\n## {title}", about]
    for text, check, proves in steps:
        out = agent.send(text)
        good = bool(check(out, agent.state))
        ok += good
        shown = text if len(text) < 200 else text.strip().splitlines()[0] + " … (full job description)"
        body += ["", f"**User:** {shown}", "", f"**Check:** {'✅ PASS' if good else '❌ FAIL'}: {proves}", "", f"**Path:** `{' → '.join(out['path'])}`", "", "<details><summary>Agent reply and reasoning</summary>", "", out["reply"], "", "Reasoning log:", ""]
        body += [f"- `{t['node']}` {t['detail']}" for t in out["trace"]] + ["", "</details>"]
    failed += len(steps) - ok
    rows.append(f"| {title} | {len(steps)} | {ok}/{len(steps)} |")
    print(f"{'PASS' if ok == len(steps) else 'FAIL'}  {title}  ({ok}/{len(steps)} checks)")
head = ["# Test scenarios", "", f"{len(SCENARIOS)} conversations, {sum(len(s[2]) for s in SCENARIOS)} checks, {failed} failed. Produced by `python scripts/run_scenarios.py` in rules mode (no API key), so anyone can repeat it.", "", "| Conversation | Messages | Checks passed |", "|---|---|---|"]
(ROOT / "docs" / "TEST_SCENARIOS.md").write_text("\n".join(head + rows + body) + "\n", encoding="utf-8")
sys.exit(1 if failed else 0)
