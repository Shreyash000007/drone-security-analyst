"""Drone Security Analyst: simulated patrols, alerts, search, and AI explanations."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st
from ai_client import AIClient, AIUnavailable, settings
from assistant import ask_patrol, context_digest, evidence_context
from storage import initialize, process_patrol, read_results, search_frames

ROOT = Path(__file__).resolve().parent


def load_patrol(filename="sample_patrol.json"):
    return json.loads((ROOT / "data" / filename).read_text(encoding="utf-8"))


def saved_history(patrol):
    st.subheader("Saved frame index")
    st.write("Run patrol automatically analyses and saves the selected scenario. Search that saved history here; no separate Save action is needed.")
    saved = search_frames(patrol["patrol_id"])
    st.metric("Frames saved for this patrol", len(saved))
    st.caption("Saved in the app database. Resetting the preview keeps history. If hosting storage is reset, Run patrol rebuilds this sample's results.")
    if not saved:
        st.info("No frames saved for this scenario yet. Click Run patrol above to process and save it.")
        return

    ist = timezone(timedelta(hours=5, minutes=30))
    first = datetime.fromisoformat(saved[0]["timestamp"]).astimezone(ist)
    last = datetime.fromisoformat(saved[-1]["timestamp"]).astimezone(ist)
    with st.form(f"search_history_{patrol['patrol_id']}"):
        keyword = st.text_input("Description contains", placeholder="Try truck or person", help="Literal text search of supplied descriptions.")
        object_type = st.selectbox("Analysed object type", ["All objects", "truck", "person", "car"], help="Uses structured results from the text-simulation analyser. Run patrol first to generate them.")
        location = st.selectbox("Location", ["All locations"] + sorted({row["location"] for row in saved}))
        use_time = st.checkbox("Filter by time range (IST)")
        left, right = st.columns(2)
        with left:
            start_date = st.date_input("Start date (IST)", first.date())
            start_time = st.time_input("Start time (IST)", first.time(), step=60)
        with right:
            end_date = st.date_input("End date (IST)", last.date())
            end_time = st.time_input("End time (IST)", last.time(), step=60)
        st.form_submit_button("Search saved frames", type="primary")

    start = datetime.combine(start_date, start_time, tzinfo=ist).timestamp() if use_time else None
    end = datetime.combine(end_date, end_time, tzinfo=ist).timestamp() if use_time else None
    if use_time and start > end:
        st.error("The start must be before or equal to the end. Check both dates when searching across midnight.")
        return
    results = search_frames(patrol["patrol_id"], keyword, None if location == "All locations" else location, start, end,
                            object_type=None if object_type == "All objects" else object_type)
    st.write(f"**{len(results)} matching frames**")
    if not results:
        st.info("No saved observations match these filters. Try another word or a wider time range.")
        return
    st.dataframe([{"Frame": row["frame_id"], "Time (IST)": datetime.fromisoformat(row["timestamp"]).astimezone(ist).strftime("%d %b %Y %H:%M:%S"),
                   "Location": row["location"].replace("_", " "), "Description": row["description"]}
                  for row in results], hide_index=True, use_container_width=True)
    selected = st.selectbox("Inspect a saved frame", [row["frame_id"] for row in results])
    st.json(json.loads(next(row["raw_json"] for row in results if row["frame_id"] == selected)))


def analysis_results(patrol):
    result = read_results(patrol["patrol_id"])
    if not result["run"]:
        st.info("Click Run patrol to analyse this scenario and generate its event log and alerts.")
        return
    events, alerts = result["events"], result["alerts"]
    a, b, c = st.columns(3)
    a.metric("Processed frames", result["run"]["frame_count"])
    b.metric("Object observations", len(events))
    c.metric("Security / safety alerts", len(alerts))
    st.caption("Results are saved in SQLite. Rerunning replaces this scenario's results without creating duplicates.")
    st.subheader("Event log")
    if events:
        st.dataframe([{"Frame": e["frame_id"], "Time (IST)": datetime.fromisoformat(e["timestamp"]).astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %H:%M:%S"),
                       "Object": e["object_type"], "Colour": e["color"] or "unspecified", "Activity": e["activity"],
                       "Location": e["location"].replace("_", " "), "Simulation actor": e["actor_id"] or "not tracked"}
                      for e in events], hide_index=True, use_container_width=True)
    else:
        st.info("No supported object types were extracted from this scenario's descriptions.")
    st.subheader("Alerts and evidence")
    if not alerts:
        st.success("Patrol processed. No configured security or safety rules were triggered.")
    evidence = {row["frame_id"]: row for row in search_frames(patrol["patrol_id"])}
    titles = {"night_gate_loitering": "Person lingering at gate during night hours", "restricted_zone_presence": "Person observed in restricted zone", "low_battery": "Drone battery below threshold"}
    for alert in alerts:
        stamp = datetime.fromisoformat(alert["timestamp"]).astimezone(timezone(timedelta(hours=5, minutes=30)))
        with st.expander(f"{titles[alert['rule']]} · {stamp.strftime('%d %b %H:%M:%S')} IST", expanded=True):
            st.warning(alert["reason"])
            st.write(f"**Suggested action:** {alert['recommendation']}")
            st.caption(f"Rule: {alert['rule']} · Alert ID: {alert['alert_id']}")
            for frame_id in alert["evidence_frame_ids"]:
                row = evidence[frame_id]
                st.write(f"**{frame_id}** · {row['timestamp']} — {row['description']}")


def ai_response_view(response, evidence):
    st.write(response["answer"])
    source = f"{response['provider']} · {response['model']}"
    if response["fallback_used"]:
        source += " · fallback provider"
    if response.get("cached"):
        source += " · saved answer reused"
    st.caption(source)
    if response["insufficient_evidence"]:
        st.info("The saved observations do not establish the requested fact.")
    if response["evidence_frame_ids"]:
        with st.expander("View supporting frames"):
            for frame_id in response["evidence_frame_ids"]:
                frame = evidence[frame_id]
                st.write(f"**{frame_id}** · {frame['timestamp']} · {frame['location'].replace('_', ' ')}")
                st.write(frame["description"])
                st.caption(f"Battery {frame['telemetry']['battery_pct']}% · Altitude {frame['telemetry']['altitude_m']} m")
    if response.get("attempts"):
        with st.expander("Provider fallback details"):
            for attempt in response["attempts"]:
                st.caption(attempt)


def ai_panel(patrol):
    st.subheader("AI patrol assistant")
    st.write("Get a one-sentence summary or ask follow-up questions about this scenario's saved evidence.")
    st.caption("AI requests send this patrol's simulated observations, telemetry, rule results, and recent questions to Gemini or Groq. Keys stay on the server.")
    try:
        config = settings()
        context = evidence_context(patrol["patrol_id"])
    except AIUnavailable as error:
        st.info(str(error))
        return
    with st.expander("AI connection"):
        for provider in config:
            st.write(f"**{provider.name}** · {provider.model} · {'configured' if provider.keys else 'no keys configured'}")
        st.caption("Gemini is primary; Groq is fallback. Answers are generated only when you click a summary or question button.")
    if not any(provider.keys for provider in config):
        st.warning("Add provider keys to the local .streamlit/secrets.toml file, then restart the app.")
        return
    if st.session_state.get("_ai_config") != config:
        st.session_state._ai_config = config
        st.session_state._ai_client = AIClient(config)
    client = st.session_state._ai_client
    threads = st.session_state.setdefault("ai_threads", {})
    digest = context_digest(context)
    thread = threads.get(patrol["patrol_id"])
    if not thread or thread["digest"] != digest:
        thread = {"digest": digest, "summary": None, "messages": []}
        threads[patrol["patrol_id"]] = thread
    evidence = {f["frame_id"]: f for f in context["frames"]}
    if st.button("Generate AI summary", type="primary"):
        with st.spinner("Reading saved patrol evidence…"):
            try:
                thread["summary"] = ask_patrol(patrol["patrol_id"], "summary", "", client)
            except AIUnavailable as error:
                st.error(str(error))
    if thread["summary"]:
        st.markdown("**Patrol summary**")
        ai_response_view(thread["summary"], evidence)
    st.markdown("**Ask a question**")
    st.caption('Try “What objects appeared?”, “Why was the gate alert raised?”, or “What brand was the truck?” Then ask a follow-up such as “Which frames support that?”')
    with st.form(f"ai_question_{patrol['patrol_id']}", clear_on_submit=True):
        question = st.text_input("Question about this patrol", max_chars=1200)
        submitted = st.form_submit_button("Ask AI", type="primary")
    if submitted:
        history = [{"question": m["question"], "answer": m["response"]["answer"], "evidence_frame_ids": m["response"]["evidence_frame_ids"]} for m in thread["messages"][-6:]]
        with st.spinner("Checking the evidence and preparing an answer…"):
            try:
                response = ask_patrol(patrol["patrol_id"], "question", question, client, history)
                thread["messages"].append({"question": question.strip(), "response": response})
                thread["messages"] = thread["messages"][-10:]
            except AIUnavailable as error:
                st.error(str(error))
    if st.button("Clear conversation"):
        thread["messages"] = []
    for message in thread["messages"]:
        with st.chat_message("user"):
            st.write(message["question"])
        with st.chat_message("assistant"):
            ai_response_view(message["response"], evidence)
    st.caption("Evidence IDs are checked against saved frames. Generated wording can still be wrong; inspect the supporting observations. Alert rules remain independent of the AI.")


def main():
    st.set_page_config(page_title="Drone Security Analyst", page_icon="🚁", layout="wide")
    st.markdown("""<style>
    .stApp {background: #0b1120;}
    .block-container {padding-top: 2rem; max-width: 1320px;}
    [data-testid="stMetric"] {background:#151f33; padding:18px; border:1px solid #2b3a55; border-radius:12px;}
    h1 {letter-spacing:-0.035em;}
    </style>""", unsafe_allow_html=True)
    initialize()
    with st.sidebar:
        st.title("Patrol console")
        st.caption("FLYTBASE HIRING ASSIGNMENT · PROTOTYPE")
        filename = st.selectbox("Demo scenario", ["sample_patrol.json", "normal_patrol.json", "battery_patrol.json"], format_func=lambda name: load_patrol(name)["name"])
        st.info("Simulated observations. No real drone or camera is connected.")
        st.markdown("**Build progress**")
        st.markdown("1. Foundation and input preview ✓\n2. Storage and search ✓\n3. Analysis and alert rules ✓\n4. AI summaries and questions ✓\n5. Tests and deployment ← current\n6. Report and walkthrough")

    patrol = load_patrol(filename)
    frames = patrol["frames"]
    if st.session_state.get("current_patrol") != patrol["patrol_id"]:
        st.session_state.current_patrol = patrol["patrol_id"]
        st.session_state.frame_index = 0

    st.caption("WAREHOUSE SECURITY / SAMPLE PATROL")
    st.title("Drone Security Analyst")
    st.write("Review a drone patrol, understand activity, and investigate events.")
    st.info("Simulated patrol analysis, security alerts, searchable history, and AI answers with source-frame evidence.")
    run_requested = st.button("Run patrol", type="primary")
    # Reserve one slot on every rerun so the tabs keep a stable element path.
    run_notice = st.empty()
    if run_requested:
        try:
            result = process_patrol(patrol)
            run_notice.success(f"Patrol complete: {result['frame_count']} frames processed and saved automatically, {len(result['events'])} object observations, {len(result['alerts'])} alerts. {result['new_frames']} new frame IDs.")
        except (ValueError, KeyError) as error:
            run_notice.error(f"Could not process patrol: {error}")
    st.caption("Run patrol processes the complete selected scenario in timestamp order. Preview controls only browse the input; they do not run analysis.")
    with st.expander("Analysis method and configured rules"):
        st.write("Text-rule baseline: extracts person, truck, and car mentions, selected vehicle colours, and simple activities from supplied descriptions. This is not image recognition or a runtime AI model.")
        st.write("• Gate loitering: the same simulated person observed for more than 2 minutes during 22:00–06:00 IST, with gaps no larger than 2 minutes.\n• Restricted zone: a person described inside the restricted zone.\n• Battery: below 20%, once per low-battery episode.")
        st.caption("Actor IDs come from the simulation. Without an actor ID, the app does not assume two person observations are the same individual. Sparse observations do not prove continuous presence. Negated descriptions are left unclassified; this baseline does not understand arbitrary prose.")
    preview, events_tab, history, ai_tab, roadmap = st.tabs(["Patrol preview", "Events & alerts", "Saved history & search", "AI assistant", "What we are building"])
    with preview:
        previous, advance, reset, _ = st.columns([1, 1, 1, 4])
        if previous.button("Previous frame", disabled=st.session_state.frame_index == 0, use_container_width=True):
            st.session_state.frame_index -= 1
            st.rerun()
        if advance.button("Next frame", type="primary", disabled=st.session_state.frame_index >= len(frames) - 1, use_container_width=True):
            st.session_state.frame_index += 1
            st.rerun()
        if reset.button("Reset preview", use_container_width=True):
            st.session_state.frame_index = 0
            st.rerun()

        frame = frames[st.session_state.frame_index]
        stamp = datetime.fromisoformat(frame["timestamp"])
        a, b, c, d = st.columns(4)
        a.metric("Frame", f"{st.session_state.frame_index + 1} / {len(frames)}")
        b.metric("Local time · IST", stamp.strftime("%H:%M:%S"))
        c.metric("Altitude", f"{frame['telemetry']['altitude_m']} m")
        d.metric("Battery", f"{frame['telemetry']['battery_pct']}%")
        st.progress((st.session_state.frame_index + 1) / len(frames))
        left, right = st.columns([3, 2], gap="large")
        with left:
            st.subheader("Current observation")
            st.caption(f"{stamp.strftime('%d %b %Y')} · {frame['location'].replace('_', ' ').title()}")
            st.info(frame["description"])
            st.caption("This text stands in for a video frame, as permitted by the assignment.")
            st.subheader("Patrol timeline")
            st.dataframe([
                {"Frame": f["frame_id"], "Time (IST)": datetime.fromisoformat(f["timestamp"]).strftime("%d %b %H:%M:%S"),
                 "Location": f["location"].replace("_", " "), "Observation": f["description"]}
                for f in frames[:st.session_state.frame_index + 1]
            ], hide_index=True, use_container_width=True)
        with right:
            st.subheader("Raw input")
            st.json(frame, expanded=True)
            st.caption("Coordinates, altitude, battery, and timestamps are simulated inputs.")
    with history:
        saved_history(patrol)
    with events_tab:
        analysis_results(patrol)
    with ai_tab:
        ai_panel(patrol)
    with roadmap:
        st.subheader("From observation to evidence")
        st.code("Drone input → analysis → frame index → context and rules → alerts and search", language=None)
        st.write("Run patrol extracts structured observations and saves rule-based alerts. The AI assistant uses the saved evidence to summarise activity and answer follow-up questions, trying Gemini before Groq. Deployment preparation and final behaviour checks are part of Step 5.")
        st.write("For the finished submission: a working deployed app, a short report, and a 5–8 minute walkthrough in your own voice.")
        st.caption("This is an independent hiring-assignment prototype, not an official FlytBase product.")


if __name__ == "__main__":
    main()
