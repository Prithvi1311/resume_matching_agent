# Resume Matching Agent (Milestone 3)

A LangGraph agent that reads a job description, screens 100 resumes in three rounds, explains every score, and lets you change the requirements while you chat.

![State diagram](docs/state_diagram.png)

## Run it

```bash
pip install -r requirements.txt
python -m streamlit run app.py        # chat in the browser
python matching_agent.py              # chat in the terminal
```

Optional: use a language model through OpenRouter (PowerShell). Without a key the agent uses rules, and every feature still works.

```powershell
$env:OPENROUTER_API_KEY="your-key"
$env:LLM_MODEL="openai/gpt-4o-mini"   # optional, this is the default
```

More commands:

```bash
python matching_agent.py --jd data/jds/senior_fullstack_react.txt --show-reasoning
python -m pytest -q                   # tests
python scripts/run_scenarios.py       # 7 conversations -> docs/TEST_SCENARIOS.md
python scripts/draw_graph.py          # redraw the state diagram
python scripts/make_dataset.py        # recreate the 100 fictional resumes
```

## Where each requirement is met

| Brief | Where |
|---|---|
| Agent state: conversation, requirements, shortlist and reasoning | `AgentState` in `matching_agent.py` |
| Workflow graph with human feedback loop | `MatchingAgent._build`, pause with `interrupt()` in `human_feedback` |
| File system tools (Milestone 1) | `fs_tools.py` |
| RAG search tool (Milestone 2) | `rag_search.py`: embeddings + BM25 + reciprocal rank fusion |
| `extract_requirements`, `compare_candidates`, `generate_interview_questions` | `agent_tools.py` |
| Natural language queries | `understand_feedback` and `answer_question` nodes |
| Refinement, re-ranking, explained changes | `refine_requirements` node, `explain_changes` in `matching.py` |
| Three screening rounds | `rank_candidates` → `deep_analysis` → `final_recommendation` |
| Match reports, strengths, gaps, suggestions | `match_report` in `matching.py`, saved to `reports/` |
| Chat interface | `app.py` (Streamlit) and `matching_agent.py` (terminal) |
| Test scenarios | `tests/scenarios.py`, transcripts in `docs/TEST_SCENARIOS.md` |

## How a candidate is scored

| Part | Points | Full credit when |
|---|---|---|
| Must-have skills | 50 | used at work for 2+ years and within the last 3 years |
| Experience | 20 | years meet the minimum |
| Nice-to-have skills | 15 | same as must-have |
| Search relevance | 10 | best RAG match |
| Education | 5 | degree meets the minimum |

A skill that is only named earns half credit, a similar skill 30%. Parts the job does not ask for are left out and the rest is rescaled to 100.
**HIRE** needs 75 points, every must-have and the minimum experience. **Borderline** means 55+ points, at most one must-have missing, and at least 60% of the experience.

## Design choices

- **The LLM never sets a score.** It reads text, routes messages, writes summaries and picks tools. Python calculates scores, so the same inputs give the same score and every point can be explained.
- **Hidden instructions in a resume are not obeyed when scoring.** `resume_victor_hale.txt` tries this and gets flagged.
- **Skills invented by the LLM are dropped** when they do not occur in the job description.
- **Name, contact details and location are not scoring criteria.** Location is only a filter, and only when asked for.
- **Search uses offline LSA embeddings by default.** Set `EMBED_BACKEND=st` to use all-MiniLM-L6-v2 (needs `pip install sentence-transformers`).

## Known limits

- Resumes are fictional and follow a similar layout. Real resumes with columns, tables or scans will parse less well.
- Years per skill are estimated from the jobs that mention the skill.
- Skills outside the dictionary in `skills.py` are matched by exact name only.
- Conversations are kept in memory and end when the program closes.
- This supports a recruiter. A person should make the final decision.
