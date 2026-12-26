# Demo video script (about 5 and a half minutes)

**Before recording:** run `python -m streamlit run app.py`, open `docs/state_diagram.png` in another tab, and practise once. Say things in your own words.

| Time | Do | Say |
|---|---|---|
| 0:00 | Show the app | "This is a resume matching agent built with LangGraph. It screens 100 resumes in three rounds and explains every decision." |
| 0:25 | Show the state diagram | "Each box is a node, a function that does one job. Arrows are edges. Dashed arrows are conditional, so the agent decides where to go. The human_feedback node uses `interrupt()`: the graph pauses until I reply." |
| 1:10 | Pick **Senior fullstack react**, click **Match candidates** | "It separates must-haves from nice-to-haves, RAG search picks 40 of 100, round 1 keeps 10, round 2 checks the evidence, round 3 says hire or no-hire." |
| 1:50 | Open the **Reasoning** tab and scroll | "This is the reasoning log. Here is the requirement extraction, the search queries, and each score." |
| 2:20 | Type `Why did John rank higher than Jane?` | "It uses the real points. Jane names TypeScript but has no work example, so she gets half credit." |
| 2:50 | Type `Compare the top 3 matches side by side` | "This calls the compare_candidates tool." |
| 3:15 | Type `Add AWS as a must-have and drop GraphQL` | "Two changes in one sentence. The graph loops back to search, ranks again, and lists who moved and why." |
| 3:55 | Type `undo` | "It keeps earlier versions of the requirements in the state." |
| 4:10 | Open **Match reports**, then a borderline person | "Strengths with quotes, gaps, and suggestions to improve." |
| 4:35 | Type `Generate interview questions for John` | "Questions are based on that person's claims and gaps." |
| 4:55 | Type `Tell me about Victor Hale` | "His resume contains hidden instructions for an AI. The score is calculated in Python, so they are not obeyed, and he is flagged." |
| 5:15 | In a terminal run `python scripts/run_scenarios.py` | "Seven test conversations, all passing. Thank you." |

## Questions you may be asked

- **State, node, edge?** State is the shared data, nodes change it, edges choose what runs next.
- **Why not let the LLM score?** Its scores can vary between runs, are hard to explain, and could be influenced by text in a resume.
- **What does the checkpointer do?** It saves the state at the pause, so the graph can continue when the person replies.
- **Why combine BM25 and embeddings?** BM25 finds exact words such as "PostgreSQL". Embeddings find related meaning. Rank fusion merges both lists.
- **What if there is no API key or the LLM fails?** The same steps use rules, and the reasoning log says so.
