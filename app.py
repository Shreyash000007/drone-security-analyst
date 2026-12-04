"""Drone Security Analyst: simulated patrols, alerts, search, and AI explanations."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st
from ai_client import AIClient, AIUnavailable, settings
from assistant import ask_patrol, context_digest, evidence_context
from storage import initialize, process_patrol, read_results, search_frames
from extraction import AIFrameExtractor
from replay import replay_step
from evaluation import run_evaluation

ROOT = Path(__file__).resolve().parent


def load_patrol(filename="sample_patrol.json"):
    return json.loads((ROOT / "data" / filename).read_text(encoding="utf-8"))


def get_ai_client():
    config = settings()
    if not any(p.keys for p in config):
        raise AIUnavailable("AI keys are not configured. Select Text rules to run without an AI provider.")
    if st.session_state.get("_ai_config") != config:
        st.session_state._ai_config = config
        st.session_state._ai_client = AIClient(config)
    return st.session_state._ai_client


def evaluation_panel():
    st.subheader("AI extraction compared with text rules")
    st.write("A labelled set of 20 synthetic descriptions checks object presence, colour and activity. Gold labels are not included in the AI request.")
    st.caption("This is a development comparison on text, not a held-out video benchmark. It does not measure security-alert accuracy.")
    if st.button("Run fresh AI comparison"):
        with st.spinner("Extracting the 20 descriptions in one AI batch…"):
            try:
                st.session_state.evaluation_result = run_evaluation(get_ai_client())
            except AIUnavailable as error:
                st.error(str(error))
    result = st.session_state.get("evaluation_result")
    reference = ROOT / "data" / "evaluation_report.json"
    if not result and reference.exists():
        result = json.loads(reference.read_text(encoding="utf-8"))
    if not result:
        st.info("Run the comparison to generate measured results.")
        return
    st.caption(f"Recorded run: {result['generated_at']} · {result['provider']} · {result['model']} · {result['case_count']} cases")
    st.dataframe([{"Extractor": title, "Object precision": f"{result[key]['object_precision']:.1%}",
                   "Object recall": f"{result[key]['object_recall']:.1%}", "Object F1": f"{result[key]['object_f1']:.1%}",
                   "Exact frames": f"{result[key]['exact_frames']} / {result['case_count']}",
                   "Batch seconds": round(result[key]['batch_seconds'], 3)} for title, key in (("Text rules", "baseline"), ("AI extraction", "ai"))],
                 hide_index=True, use_container_width=True)
    st.write(result["method"])
    st.info(result["limitation"])
    with st.expander("Inspect labels and predictions"):
        for case in result["cases"]:
            st.markdown(f"**{case['frame_id']}** · {case['description']}")
            st.json({"expected": case["expected"], "text_rules": case["baseline"], "ai": case["ai"],
                     "text_rules_exact": case["baseline_exact"], "ai_exact": case["ai_exact"]})


def saved_history(patrol):
    st.subheader("Saved frame index")
    st.write("Search the frames received by this run. Replay history contains only frames processed so far; no separate Save action is needed.")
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
                       "Location": e["location"].replace("_", " "), "Simulation actor": e["actor_id"] or "not tracked", "Extraction": e["method"]}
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
    client = get_ai_client()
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
        st.caption("WAREHOUSE PATROL DEMO")
        filename = st.selectbox("Demo scenario", ["sample_patrol.json", "normal_patrol.json", "battery_patrol.json"], format_func=lambda name: load_patrol(name)["name"])
        extraction_mode = st.selectbox("Object analysis", ["AI extraction", "Text rules"])
        playback = st.selectbox("Playback", ["Frame by frame", "Complete patrol"])
        st.info("Simulated observations. No real drone or camera is connected.")
        st.caption("AI extraction uses Gemini with Groq fallback. Text rules provide the original comparison baseline.")

    patrol = load_patrol(filename)
    frames = patrol["frames"]
    selection = (filename, extraction_mode, playback)
    if st.session_state.get("patrol_selection") != selection:
        st.session_state.patrol_selection = selection
        st.session_state.frame_index = 0
        st.session_state.replay_count = 0
        st.session_state.replay_token = uuid.uuid4().hex[:12]
        st.session_state.pop("patrol_notice", None)
    if extraction_mode == "AI extraction":
        patrol["patrol_id"] += "-ai"
    if playback == "Frame by frame":
        patrol["patrol_id"] += "-replay-" + st.session_state.replay_token

    st.caption("WAREHOUSE SECURITY / SAMPLE PATROL")
    st.title("Drone Security Analyst")
    st.write("Review a drone patrol, understand activity, and investigate events.")
    st.info("Process simulated observations as they arrive, investigate alerts, and compare AI extraction with text rules.")
    run_col, next_col, reset_col = st.columns(3)
    run_requested = run_col.button("Run patrol", type="primary", help="In replay mode, play all remaining frames in sequence.")
    next_requested = next_col.button("Process next frame", disabled=playback != "Frame by frame" or st.session_state.replay_count >= len(frames))
    restart = reset_col.button("Restart replay", disabled=playback != "Frame by frame")
    if restart:
        st.session_state.replay_count = 0
        st.session_state.replay_token = uuid.uuid4().hex[:12]
        st.session_state.frame_index = 0
        st.session_state.pop("patrol_notice", None)
        st.rerun()
    # Reserve one slot on every rerun so the tabs keep a stable element path.
    run_notice = st.empty()
    if st.session_state.get("patrol_notice"):
        kind, text = st.session_state.patrol_notice
        getattr(run_notice, kind)(text)
    complete_run = read_results(patrol["patrol_id"])["run"]
    live_progress = st.progress(st.session_state.replay_count / len(frames) if playback == "Frame by frame" else (1.0 if complete_run else 0.0))
    if run_requested or next_requested:
        try:
            extractor = AIFrameExtractor(get_ai_client()) if extraction_mode == "AI extraction" else None
            if playback == "Frame by frame":
                target = len(frames) if run_requested else st.session_state.replay_count + 1
                result = None
                while st.session_state.replay_count < target:
                    run_notice.info(f"Receiving frame {st.session_state.replay_count + 1} of {len(frames)}…")
                    result = replay_step(patrol, st.session_state.replay_count, extractor=extractor)
                    st.session_state.replay_count = result["received"]
                    st.session_state.frame_index = result["received"] - 1
                    live_progress.progress(result["received"] / len(frames))
                    for alert in result["new_alerts"]:
                        st.toast(alert["reason"], icon="⚠️")
                if result:
                    st.session_state.patrol_notice = ("success", f"Received {result['received']} / {len(frames)} frames. {len(result['events'])} object observations and {len(result['alerts'])} alerts saved. {len(result['new_alerts'])} new alerts on the latest frame.")
                else:
                    st.session_state.patrol_notice = ("info", "Replay is complete. Restart replay to begin a new run.")
            else:
                result = process_patrol(patrol, extractor=extractor)
                live_progress.progress(1.0)
                st.session_state.patrol_notice = ("success", f"Patrol complete: {result['frame_count']} frames processed and saved automatically, {len(result['events'])} object observations, {len(result['alerts'])} alerts. {result['new_frames']} new frame IDs.")
        except (ValueError, KeyError, AIUnavailable) as error:
            st.session_state.patrol_notice = ("error", f"Could not process patrol: {error}")
        st.rerun()
    st.caption("Process next frame receives one observation; Run patrol plays the remaining frames. Replay writes each received prefix immediately. Future input frames are excluded from saved history and AI context. Preview navigation only browses the planned input.")
    with st.expander("Analysis method and configured rules"):
        st.write("AI extraction reads descriptions with Gemini/Groq and validates object type, colour and activity before applying the security rules. Text rules are the original keyword baseline. Both operate on simulated text, not actual images.")
        st.write("• Gate loitering: the same simulated person observed for more than 2 minutes during 22:00–06:00 IST, with gaps no larger than 2 minutes.\n• Restricted zone: a person described inside the restricted zone.\n• Battery: below 20%, once per low-battery episode.")
        st.caption("Actor IDs come from the simulation. Without an actor ID, the app does not assume two person observations are the same individual. Sparse observations do not prove continuous presence. The Text rules baseline skips descriptions containing negation; AI extraction handles negation for each object separately.")
    preview, events_tab, history, ai_tab, evaluation_tab, roadmap = st.tabs(["Patrol preview", "Events & alerts", "Saved history & search", "AI assistant", "Evaluation", "How it works"])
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
            st.caption("Each description represents one simulated video frame.")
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
    with evaluation_tab:
        evaluation_panel()
    with roadmap:
        st.subheader("From observation to evidence")
        st.code("Drone input → analysis → frame index → context and rules → alerts and search", language=None)
        st.write("Replay receives frames one at a time, extracts objects using AI or the text baseline, applies context rules and saves evidence. The assistant answers only from the received history. Evaluation compares both extractors on a bundled labelled text dataset.")
        st.write("Use Process next frame to advance the replay. Use Saved history & search to find received observations by object, location or time. Open an alert to inspect the frames behind it.")
        st.caption("Demonstration with simulated inputs. No live drone connection or automatic intervention.")


if __name__ == "__main__":
    main()
