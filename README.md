# Drone Security Analyst

Independent prototype for the FlytBase Agentic AI Engineer assignment.

Live app: https://drone-security-analyst-shreyash.streamlit.app/

## Current capabilities

The app processes simulated text frames and telemetry, extracts objects and
activities with Gemini/Groq or a deterministic text baseline, tracks context,
raises evidence-backed security and safety alerts, and indexes received frames
in SQLite. AI summaries and conversational questions use only that saved history.
Real drone connectivity, image/video recognition, and automatic interventions
are outside the implemented prototype.

## Review the upgraded app

1. Select **AI extraction** and **Frame by frame** in the sidebar.
2. Click **Process next frame**. Only that first frame is analysed and saved.
3. Advance to frame four: no security alert. At frame five the gate rule fires;
   at frame six the restricted-zone rule fires. Inspect Events & alerts.
4. Ask questions after an early frame: the assistant has no future-frame input.
5. **Run patrol** plays the remaining frames in sequence. **Restart replay**
   starts a new isolated replay. Preview controls browse the planned input only.
6. Switch to **Text rules** to compare with the original keyword extractor.
7. Use **Complete patrol** to process the whole selected scenario at once.
8. Search truck, person, location, or time in Saved history & search.
9. Open Evaluation to inspect the recorded labelled comparison. **Run fresh AI
   comparison** makes one new provider request and displays that run in your session.

Three source scenarios are included: nighttime gate activity (six observations,
two alerts), normal delivery (two observations, no alerts), and low battery
(three frames, one warning). AI extraction may vary; provider failure is visible
and does not silently switch extraction to the text baseline.

## Architecture

Simulated JSON frames and telemetry -> chronological replay -> validated object
extraction -> explicit context and alert rules -> transactional SQLite snapshot.
The dashboard queries the saved index. Summary/question requests retrieve the
received evidence and call Gemini, falling back to Groq when needed.

Replay persists each received prefix. Its run ID is unique to the browser
session and analysis selection, so concurrent replays do not replace each
other. If extraction fails, that frame is not received and the last successful
snapshot stays intact. The next-frame control does not advance on failure.
The rule engine recomputes the small received prefix, using cached prior AI
extractions; this favours simplicity over production streaming throughput.

## Extraction and rules

AI extraction supports person, truck and car types, colour and entering/leaving/
parked/remaining/observed activities. Output JSON, source IDs, types, activities
and uniqueness are validated before rule evaluation. Negation is scoped to the
object; synonyms and per-object activity are resolved by the model. At most one
observation per type per frame is stored. Mixed colours are null; mixed
activities are observed. Counts and individual visual identities are not inferred.

Simulation actor IDs are supplied ground truth. Clothing alone never links two
people. Without an actor ID, person observations are not merged for loitering.

- Night gate loitering: the same actor at the gate for **more than** 120 seconds
  during 22:00-06:00 IST, with gaps no larger than 120 seconds. Identity changes,
  leaving, absence, movement elsewhere, daytime or excessive gaps reset the track.
  Presence between sparse observations is assumed, not proven from video.
- Restricted-zone presence: a person is described inside the zone. This does not
  establish whether access is authorised. Tracked episodes are deduplicated.
- Low battery: strictly below 20%, once until recovery to at least 20%.

Rows and alert IDs prevent duplication. Reprocessing replaces only the selected
run in one transaction. Legacy raw-only imports invalidate old derived results.
Time queries use numeric timestamps and include their boundaries across midnight.

## Actual extraction comparison

`data/evaluation_cases.json` contains 20 explicitly labelled synthetic descriptions.
The batch sent to AI contains only frame IDs and descriptions, never gold labels.
`data/evaluation_report.json` records predictions, labels, timestamp, provider,
model, latency and metrics. The original text baseline is retained unchanged.

Recorded run: Groq `openai/gpt-oss-20b`, 20 cases.

| Metric | Text rules | AI extraction |
| --- | --- | --- |
| Object precision | 92.3% | 100% |
| Object recall | 63.2% | 100% |
| Object F1 | 75.0% | 100% |
| Exact frame match including colour and activity | 8 / 20 | 20 / 20 |
| Whole batch latency | 0.0016 seconds | 3.80 seconds |

Object scores are micro scores over (frame ID, type). This is a small synthetic
**development set**, with labels authored during AI-assisted development, prompt-aware definitions, no independent annotation, and no held-out split. It is not a
real-video benchmark or a measurement of alert precision, production latency,
or generalisation. The AI latency includes network/fallback overhead for one
batch. Individual replay request latency is a different workload.

Run a fresh reference comparison from a local checkout:

```powershell
python tools/run_evaluation.py --secrets .streamlit/secrets.toml
```

## AI configuration

Real credentials belong in the ignored `.streamlit/secrets.toml`, using
`GEMINI_API_KEYS` and `GROQ_API_KEYS` (comma-separated strings or TOML arrays).
Environment variables override the file. The example file has no real keys.
Defaults: `gemini-3.5-flash-lite` and `openai/gpt-oss-20b`.

Gemini is primary; Groq is fallback. Rejected credentials can advance to a spare
key. A quota error ends that provider's attempts and activates a cooldown,
rather than cycling keys to bypass quotas. Unusable JSON or evidence references,
network errors and service errors can fall back. If both fail, show an error.
Provider metadata is visible; credential values and raw remote errors are not.
No provider calls happen on page load. AI extraction runs only on processing;
summaries/questions and fresh comparisons require explicit button actions.

Extraction results are cached by description, source frame ID and prompt
version. Identity and telemetry are attached from the current simulation input.
Summary/question caching also includes received evidence and recent conversation.
References are checked for existence; this does not prove semantic correctness.
The assistant limits context to 60,000 characters. Larger histories need retrieval.
Public use consumes the configured account quota; a global request limit has
not been implemented.

## Run and test

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
python -m unittest discover -s tests -v
```

The tests use temporary databases and mocked providers. They cover storage,
midnight, tracking, rules, rollback, extraction validation, no future-frame
leakage, replay failures and isolation, label exclusion, metric calculations,
AI fallback, conversations, dashboard controls and source-only packaging.
GitHub Actions runs the same suite without real keys.

## Deployment and storage

Streamlit Community Cloud deploys this repository's `main` branch and `app.py`
with Python 3.13. Real keys are configured in host Secrets, never GitHub.
The public URL was verified during deployment, including a live Gemini summary
and follow-up with supporting frame IDs.

SQLite is instance-local. A host restart or rebuild can reset its files; sample
JSON can rebuild the demo. `PATROL_DB_PATH` can point to a persistent mounted
disk on a host that provides one. Production/multiple instances need durable
shared storage, queues and retention policies. Old session replays currently
remain on disk until hosting storage is reset.

Build a source-only ZIP:

```powershell
python tools/package_release.py release/drone-security-analyst.zip
```

The allowlist excludes real keys, databases, caches and the assignment PDF.

## Development and submission

The project was built with Codex through review milestones: input preview,
storage and search, alert rules, AI integration, deployment, and documentation.
Later changes added automatic saving, sequential replay and a measured extraction
comparison. Codex produced the implementation and tests under the candidate's
direction. Fixes included resetting a track when an actor moves away and keeping
the selected tab stable after processing.

A report and recording guide are prepared separately. The report must be shared
as a viewable Drive link. The user will record the required 5-8 minute walkthrough
in their own voice later. The three submission links are the deployed app, report
and narrated video; the repository is optional supporting material.
