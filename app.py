"""app.py - Streamlit chat for the resume matching agent.    Run:  python -m streamlit run app.py"""
import copy
from pathlib import Path

import pandas as pd
import streamlit as st

import fs_tools
from agent_tools import ROOT, Workspace
from llm import LLM
from matching import describe, match_report
from matching_agent import MatchingAgent

st.set_page_config(page_title="Resume Matching Agent", page_icon="🧭", layout="wide")
LABEL = {"parse_jd": "Reading the request", "extract_requirements": "Extracting requirements", "search_resumes": "Searching resumes", "rank_candidates": "Round 1: quick screen",
         "deep_analysis": "Round 2: deep analysis", "final_recommendation": "Round 3: hire or no-hire", "generate_report": "Writing the report", "human_feedback": "Got your message",
         "understand_feedback": "Understanding it", "refine_requirements": "Updating requirements", "answer_question": "Answering"}


@st.cache_resource(show_spinner="Loading resumes...")
def load_workspace():
    return Workspace(llm=LLM(enabled=False))


def new_agent(api_key: str = "") -> MatchingAgent:
    ws = copy.copy(load_workspace())             # resumes and index are shared, the LLM key is not
    ws.llm = LLM(api_key=api_key or None)
    return MatchingAgent(ws)


ss = st.session_state
if "agent" not in ss:
    ss.agent, ss.chat, ss.trace, ss.key = new_agent(), [], [], ""

# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("🧭 Resume Matching Agent")
    st.caption(f"{len(ss.agent.ws.profiles)} resumes loaded")
    st.subheader("Start from a job description")
    samples = {p.stem.replace("_", " ").capitalize(): p for p in sorted((ROOT / "data" / "jds").glob("*.txt"))}
    pick = st.selectbox("Sample", list(samples), index=None, placeholder="Choose a sample")
    upload = st.file_uploader("Or upload your own", type=["pdf", "docx", "txt"])
    if st.button("Match candidates", type="primary", width="stretch", disabled=not (pick or upload)):
        if upload:
            tmp = ROOT / "data" / "uploads" / Path(upload.name).name
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(upload.getvalue())
            doc = fs_tools.read_file(str(tmp))
        else:
            doc = fs_tools.read_file(str(samples[pick]))
        if doc["success"]:
            ss.agent, ss.chat, ss.trace = new_agent(ss.key), [], []
            ss.pending = doc["content"]
        else:
            st.error(doc["error"])
    if st.button("New conversation", width="stretch"):
        ss.agent, ss.chat, ss.trace = new_agent(ss.key), [], []
        st.rerun()
    with st.expander("Language model"):
        key = st.text_input("OpenRouter API key", type="password", help="Kept only in this browser session. You can also set OPENROUTER_API_KEY before starting.")
        if key != ss.key:
            ss.key, ss.agent.ws.llm = key, LLM(api_key=key or None)
        st.caption(f"In use: {ss.agent.ws.llm.model_name}")
    with st.expander("State machine"):
        if (ROOT / "docs" / "state_diagram.png").exists():
            st.image(str(ROOT / "docs" / "state_diagram.png"))

left, right = st.columns([3, 2], gap="large")

# ------------------------------------------------------------------ chat
with left:
    window = st.container(height=600, border=False)     # the chat scrolls on its own, the panel on the right stays visible
    ideas = st.container()
with window:
    if not ss.chat and "pending" not in ss:
        st.subheader("Who are you looking for?")
        st.write("Describe the role below, or pick a job description on the left.")
        if st.button("Find me candidates with React and 3+ years experience"):
            ss.pending = "Find me candidates with React and 3+ years experience"
            st.rerun()
    for who, text in ss.chat:
        with st.chat_message(who):
            st.markdown(text)
    slot = st.container()
with ideas:
    if ss.chat and ss.agent.state.get("shortlist") and "pending" not in ss:
        ready = {"Compare top 3": "Compare the top 3 matches side by side", "Why #1 over #2?": "Why is #1 ranked higher than #2?", "Interview #1": "Generate interview questions for #1"}
        for col, (label, q) in zip(st.columns(3), ready.items()):
            if col.button(label, help=q, width="stretch"):
                ss.pending = q
                st.rerun()

typed = st.chat_input("Ask, compare, or change a requirement")
message = typed or ss.pop("pending", None)
if message:
    shown = message if len(message) < 250 else f"**Job description:** {message.strip().splitlines()[0]}\n\n" + " · ".join(x.strip("- ") for x in message.splitlines()[1:] if x.strip().startswith("-"))
    with slot:
        with st.chat_message("user"):
            st.markdown(shown)
        ss.chat.append(("user", shown))
        with st.chat_message("assistant"):
            reply, trace = [], []
            with st.status("Thinking...", expanded=True) as status:
                for node, update in ss.agent.stream(message):
                    status.update(label=LABEL.get(node, node))
                    st.write(f"**{LABEL.get(node, node)}**")
                    for t in update.get("trace", [])[:3]:
                        st.caption(t["detail"])
                    trace += update.get("trace", [])
                    reply += [m.content for m in update.get("messages", []) if m.type == "ai"]
                status.update(label="Done", state="complete", expanded=False)
    ss.trace.append((message, trace))
    ss.chat.append(("assistant", "\n\n".join(reply)))
    st.rerun()

# ------------------------------------------------------------------ what the agent knows
state = ss.agent.state
with right:
    tab1, tab2, tab3, tab4 = st.tabs(["Shortlist", "Match reports", "Requirements", "Reasoning"])
    short = state.get("shortlist", [])
    with tab1:
        if short:
            st.dataframe(pd.DataFrame([{"#": i, "Candidate": c["name"], "Score": c["score"], "Years": c["years"], "Recommendation": c["decision"]} for i, c in enumerate(short, 1)]),
                         hide_index=True, width="stretch", column_config={"Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f")})
            path = Path(state.get("report_path") or "missing")
            if path.exists():
                st.download_button("Download full report", path.read_text(encoding="utf-8"), file_name=path.name, mime="text/markdown")
        else:
            st.caption("The shortlist appears here after the first search.")
    with tab2, st.container(height=600, border=False):
        for i, c in enumerate(short, 1):
            with st.expander(f"#{i} {c['name']} · {c['score']} · {c['decision']}"):
                st.markdown(match_report(c, i))
        if not short:
            st.caption("Strengths, gaps and suggestions for each candidate appear here.")
    with tab3:
        if state.get("requirements"):
            st.markdown(describe(state["requirements"]))
            st.caption(f"Changed {len(state.get('history', []))} times in this conversation")
        else:
            st.caption("The requirements the agent understood appear here.")
    with tab4, st.container(height=600, border=False):
        for n, (msg, trace) in reversed(list(enumerate(ss.trace, 1))):
            with st.expander(f"{n}. {msg[:60]}", expanded=n == len(ss.trace)):
                last = None
                for t in trace:
                    if t["node"] != last:
                        st.markdown(f"**{LABEL.get(t['node'], t['node'])}** `{t['node']}`")
                        last = t["node"]
                    st.caption(t["detail"])
        if not ss.trace:
            st.caption("Every step the agent takes is listed here.")
