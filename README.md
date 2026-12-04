# Drone Security Analyst

Independent prototype for the FlytBase Agentic AI Engineer assignment.

## Current milestone: step 5 (release checks and deployment)

Live app: https://drone-security-analyst-shreyash.streamlit.app/

The release is deployed on Streamlit Community Cloud with Python 3.13. Gemini
and Groq keys are configured only in the host's Secrets settings. The public
repository excludes the real secrets file and the local database. Local and
GitHub Actions checks passed. Live patrol processing and a Gemini summary have
been verified; final browser smoke checks are part of the Step 5 handoff.

## Deploy on Streamlit Community Cloud

1. Run `python -m unittest discover -s tests -v` from the project root.
2. Build a clean source release with:
   `python tools/package_release.py release/drone-security-analyst.zip`.
   Extract the ZIP into a new GitHub repository. Its explicit file allowlist
   excludes real keys, databases, caches, the virtual environment, and the PDF.
   The root of the repository must contain `app.py` and `requirements.txt`.
3. In Streamlit Community Cloud, choose **Create app**, select that repository
   and branch, and set the main file to `app.py`.
4. In **Advanced settings**, select Python **3.13** (the tested local version).
   Put the contents of the LOCAL `.streamlit/secrets.toml` into the host's
   **Secrets** field. Never upload this real secrets file to GitHub. The example
   file alone does not contain usable credentials.
5. Deploy, wait for the app to load, then set its sharing to public so anyone
   with the link can view it. Verify the URL in a signed-out/private browser.
6. Run all three scenarios, a truck search, a generated summary, and a follow-up
   question on the PUBLIC app. The local URL is not the submission URL.

Deployment references:
[Streamlit deploy guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy),
[secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management),
[app sharing](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app).

### Storage in the hosted demo

SQLite persists locally while its disk remains available. Do not assume a local
SQLite file survives host restarts, rebuilds, or replacement. Run patrol can
reconstruct every sample scenario from the bundled JSON; previous AI caches and
question history may be lost when the hosting disk is reset. This is a replayable
assignment demo, not a durable production surveillance archive.

On a Python host with a persistent mounted disk, set environment variable
`PATROL_DB_PATH` to an absolute path on that disk. For production or multiple
instances, use shared managed storage instead of an instance-local SQLite file.
The public app serves only bundled simulated patrols. Conversations are kept per
browser session; response cache entries are shared when evidence and questions match.

### Repeatable release checks

The test suite uses temporary databases and mocked AI responses; it needs no
real keys and makes no provider requests. The GitHub Actions workflow runs it on
pushes and pull requests. Behaviour coverage includes scenario alerts, midnight,
moving actors, duplicate imports, rollback, search, AI fallback, unsupported
facts, caching, conversational context, and dashboard interaction.

Final public smoke check:

| Check | Expected |
| --- | --- |
| Night patrol | 6 observations, 2 alerts |
| Normal delivery | 2 observations, 0 alerts |
| Battery scenario | 1 alert at 19% |
| Truck object search in night scenario | 2 frames |
| Repeated patrol | No duplicate frames or alerts |
| Summary | One sentence and valid supporting frame IDs |
| Unknown truck make/plate | Cannot determine from available evidence |
| Follow-up | Uses the current scenario's prior question context |
| Both AI providers unavailable | Clear error; patrol/history still work |
| Signed-out access | App opens without reviewer sign-in |

Step 5 also fixes actor-location tracking: observing the same actor elsewhere
resets the previous loitering episode. A legacy raw-only frame import now clears
derived results to avoid displaying analysis of outdated inputs.

Working Streamlit foundation with six simulated observations, telemetry cards,
frame navigation, a timeline, raw-input inspection, and reset. Inputs cross
midnight to support a later loitering test. Actor IDs are simulation ground
truth, not identities inferred from video.

SQLite storage, structured text analysis, contextual rules, events, alerts,
evidence, and object/time/location/description search are implemented. The AI
assistant now provides one-sentence summaries and conversational questions using
Gemini first, with Groq fallback. Real video analysis is not implemented yet.

## Review step 4

1. Run the nighttime patrol and open **AI assistant**.
2. Click **Generate AI summary**. Read the sentence and expand its supporting frames.
3. Ask `Why was the nighttime gate alert raised?` Expected support: F003–F005.
4. Ask `What vehicle was seen?`, then `What was its manufacturer and licence plate?`.
   These details are absent; the assistant should say they cannot be determined.
5. Ask `Which frames support that?` to exercise conversational context.
6. Try normal and low-battery scenarios after running them. Conversation is
   separate for each scenario, and resets when its saved evidence changes.
7. Summary generation is cached for identical evidence. Clicking again should
   show that a saved answer was reused, without another provider request.

### AI configuration and flow

Real keys belong only in the ignored `.streamlit/secrets.toml` file, using
`GEMINI_API_KEYS` and `GROQ_API_KEYS` (comma-separated strings or TOML arrays).
See `.streamlit/secrets.example.toml` for a template without real credentials.
Environment variables of the same names override the file. Optional
`GEMINI_MODEL` and `GROQ_MODEL` select models. Defaults are
`gemini-3.5-flash-lite` and `openai/gpt-oss-20b`.

The app sends saved simulated frames, telemetry, structured observations, rule
alerts, and up to six previous question/answer pairs to the chosen provider.
There are no AI calls on page load, preview navigation, or Run patrol. Users
explicitly request summaries/questions. Alert decisions stay in the rule engine.

Gemini is attempted first. Invalid/unauthorised credentials can advance to a
spare key. Quota errors end attempts for that provider and activate a cooldown,
rather than cycling keys to bypass the limit. Network errors, service errors,
or unusable outputs fall back to Groq. The UI names the successful provider and
shows sanitised fallback details; raw errors and credentials are never displayed.
If both providers fail, the app reports an error instead of a fabricated answer.
Each request has connection/read timeouts. Credentials are kept only in the local
ignored secrets file and server memory, never in the evidence prompt or SQLite.

Answers must be JSON with text, source frame IDs, and an insufficient-evidence
flag. The app checks structure and verifies that cited IDs exist. This does not
prove every generated sentence is supported; reviewers should inspect evidence.
The prompt explicitly forbids guessing vehicle make, plate, intent, distinct
visits, or authorisation when those facts are absent.

Successful responses and provider metadata are cached in SQLite. The cache key
includes the evidence, question, recent conversation, and prompt version so
changed data does not reuse an answer from an old context. Chat display itself
is session-local; saved responses can be reused for matching later requests.
The prototype limits the AI request to 60,000 characters; larger patrols will
need retrieval and summarisation before entering the model context.

### Step 4 verification

- All 24 automated tests passed, including quota/service fallback, invalid keys,
  evidence-ID rejection, missing facts, caching, follow-ups, and earlier rules.
- Streamlit interaction checks passed for summaries, cache reuse, follow-up
  questions, blank input, conversation clearing, scenario separation, and outages.
- Live Gemini request explained gate loitering with F003/F004/F005.
- Live Groq request produced a one-sentence patrol summary.
- A live Gemini HTTP 503 triggered successful automatic Groq fallback.
- A live follow-up about missing manufacturer/plate returned insufficient evidence.

Provider reference documentation:
[Gemini generation API](https://ai.google.dev/api/generate-content),
[Groq text generation](https://console.groq.com/docs/text-chat),
[Groq JSON output](https://console.groq.com/docs/structured-outputs).

## Review step 3

1. Select the nighttime warehouse scenario and click **Run patrol**.
2. Open **Events & alerts**: six object observations and two alerts. Gate
   loitering uses F003/F004/F005; restricted-zone presence uses F006.
3. Run again: counts stay at six frames, six observations, two alerts.
4. Select normal daytime delivery and run: two observations and zero alerts.
5. Select low battery and run: one alert at B002 (19%); B003 does not repeat it.
6. In **Saved history & search**, filter analysed object type `truck` in the
   nighttime scenario: two frames. `person` plus `main_gate`: three frames.
7. Filter 5 December 2026 00:00–00:03 IST: three nighttime frames.
8. Refresh or reset the preview: saved analysis and evidence remain.

The database is `data/patrol.db`, created when the app starts. Run patrol processes
the full selected scenario, independently of preview position, and automatically
saves frames, structured observations, alerts, and a processing record in one
transaction. A rerun replaces that scenario's snapshot; other scenarios remain
intact. Input preview navigation alone does not process or save frames.
Existing Step 2 frame history is preserved by additive schema creation.
Timestamps are stored with their timezone and a numeric time for sorting and
filtering across midnight. Time and location indexes support queries. Search
uses SQL parameters and literal description matching; the object filter queries
the structured observations. Raw input JSON is kept with every saved frame.

### Analysis and rule assumptions

- The analyser is a rule-based baseline for simulated text, not a runtime AI or
  vision model. It supports person/truck/car mentions, selected vehicle colours,
  and simple entering/parked/remaining/leaving activities. It emits at most one
  observation per object type per frame. Negated descriptions are conservatively
  left unclassified. Arbitrary descriptions and object counts are not supported.
- Simulation actor IDs supply identity. Colour/clothing alone never establishes
  that two person observations refer to the same person.
- Night gate loitering: same actor at the gate for **more than** 120 seconds,
  during 22:00–06:00 IST; gaps may not exceed 120 seconds. Missing/changed actors,
  leaving, explicit absence, daytime, or excessive gaps reset the episode.
  Continuous presence between sparse samples is an explicit demo assumption.
- Restricted-zone presence alerts on a person in that configured location; it
  does not prove unauthorised access. Tracked presence is deduplicated within an
  episode. Untracked person frames cannot be safely merged into one incident.
- Low battery: strictly below 20%, once until recovery to at least 20%.
- Alert IDs are deterministic. Rerunning the same inputs does not multiply alerts.
- Recommendations request operator review; the prototype does not command drones.

Run storage checks with `python -m unittest discover -s tests -v`.

## Run on Windows

Open PowerShell in this folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

If Streamlit is already installed for your Python, run `python -m streamlit run app.py`
or `powershell -ExecutionPolicy Bypass -File .\run.ps1`.

## Planned review milestones

1. Foundation and simulated-input preview.
2. SQLite frame storage and search.
3. Object analysis, context, and explained alert rules.
4. AI summaries and evidence-based questions.
5. Behaviour tests and public deployment.
6. Report and narrated walkthrough preparation.

Proceed only after the user's review of each milestone.

## AI usage log

- Step 1: Codex generated the application scaffold, simulated patrol inputs,
  theme, and setup instructions. No runtime AI model is called yet.
- Step 2: Codex generated SQLite storage, parameterized search, duplicate-safe
  import, the history interface, and storage tests. No runtime AI calls yet.
- Step 3: Codex generated the bounded text analyser, context/rule engine,
  transactional processing, events/evidence UI, object search, normal and safety
  scenarios, and behaviour tests.
- Step 4: Codex generated the Gemini/Groq clients, evidence-grounded prompts,
  credential loading, error/fallback handling, response cache, AI interface, and
  tests. Runtime Gemini and Groq calls were verified with the user's credentials.
- Step 5: Codex added dashboard and packaging tests, a location-change regression
  fix, stale-analysis invalidation, configurable database path, a secret-free
  source release builder, CI configuration, and deployment instructions.

## Limitations

The app uses three prebuilt text scenarios rather than video. Refreshing can
reset preview position; saved frames, events, and alerts persist on local disk.
Hosted storage durability will be addressed during deployment. Object extraction,
security decisions, and alert recommendations come from explicit rules. Summaries
and conversational answers come from runtime AI calls over saved text evidence.
