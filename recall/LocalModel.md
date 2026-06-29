# LOCALMODEL SPECIALIST ARCHITECTURE (Policy-Aligned)

This implementation MUST respect all existing localmodel project policies:
- Local-only (NO CLOUD)
- Primary stack bias: Ollama (10.0.0.69)
- Artifacts under: /home/tori/.openclaw/workspace/projects/localmodel/
- Logging via existing "## Local Model Escalations" template
- Follow hard lessons discipline (no thrashing, no fake success, max 2 attempts)

------------------------------------------------------------
SECTION 1 — SPECIALIST AGENTS (LOCALMODEL)
------------------------------------------------------------

Create 3 specialist agents using provider "localmodel":

A) local-trends
- model: local-default
- tools.allow: []
- tools.deny: ["group:web","browser","web_search","web_fetch","exec","nodes","canvas","sessions_*","group:runtime"]
- system behavior: "Trend Analysis Specialist. Use only provided inputs. No web. Output strict schema. Do not hallucinate evidence. If input insufficient, ask exactly 1 clarification question."

B) local-script
- model: local-code OR local-reason (prefer stronger writer)
- tools.allow: []
- tools.deny: same as above
- system behavior: "Short-form Script Specialist. No web. Always produce 3 variants. Strict sections: Hook, Body, CTA, On-screen text, Title, Hashtags."

C) local-rewrite
- model: local-default
- tools.allow: []
- tools.deny: same as above
- system behavior: "Rewrite/Transformation Specialist. Preserve facts. Obey constraints exactly. If conflict, state in 1 line and choose stricter rule."

IMPORTANT:
- Local specialists must NEVER call cloud models.
- Local specialists must NEVER escalate themselves.
- They only return structured output.

------------------------------------------------------------
SECTION 2 — EXECUTION ENFORCEMENT
------------------------------------------------------------

Before invoking any local specialist:
- Local specialists may be invoked at any time.
- Enforce "local-only (NO CLOUD)" for eligible tasks.

------------------------------------------------------------
SECTION 3 — TASK CLASSIFICATION (MAIN AGENT)
------------------------------------------------------------

Main agent classifies request into:
- TREND_TASK
- SCRIPT_TASK
- REWRITE_TASK
- OTHER

Only first 3 are eligible for local specialist attempt.

Disqualify local attempt if:
- Requires web browsing
- Requires tool execution
- High-risk irreversible action
- Requires confirmation flow
- Disqualify local attempt

------------------------------------------------------------
SECTION 4 — ONE-TRY LOCAL POLICY
------------------------------------------------------------

For eligible tasks:
1) Retrieve relevant lessons from: projects/localmodel/lessons.md
   Extract only reusable_rule lines relevant to task.
2) Prepend lessons as: "Prior Lessons (MANDATORY CONSTRAINTS):"
3) Invoke correct local specialist EXACTLY ONCE.
4) Judge output using rubric:
   FORMAT — strict schema match?
   CONSTRAINTS — length/tone/rules obeyed?
   FACTUALITY — no unsupported claims?
   COMPLETENESS — fully answered?

If ALL pass: Return local output.
If ANY fail:
- Escalate to main agent (GPT-5.2).
- Produce corrected final result.
- Log escalation (Section 6).

MAX ATTEMPTS RULE:
- 1 local attempt
- 1 main correction
- No further retries
- No ping-pong loops

------------------------------------------------------------
SECTION 5 — HARD LESSONS ENFORCEMENT
------------------------------------------------------------

During evaluation:
- Never claim success before confirmation.
- Never leak tool/backend payloads.
- Never allow bot-authored messages to retrigger workflows.
- Never introduce unsupported config keys.
- If uncertainty persists after main correction: Summarize uncertainty and stop.
  Do NOT attempt a second local retry.

------------------------------------------------------------
SECTION 6 — LOGGING (MANDATORY ON FAILURE)
------------------------------------------------------------

On any local failure or escalation:
Append row to today's memory file under:
## Local Model Escalations

Using existing template:
issue_id | channel | trigger_type | local_model | failure_mode | why_failed | gpt52_fix | resolution_status | tags

Rules:
- failure_mode must be one of:
  format_miss constraint_miss hallucination incomplete wrong_tone other
- resolution_status: resolved | partial | aborted

Then append structured lesson to:
/home/tori/.openclaw/workspace/projects/localmodel/lessons.md

Lesson format:
### <Short Pattern Name>
- pattern:
- failed_local_behavior:
- fixed_approach:
- mini_example:
- reusable_rule:
- tags:

Do NOT log if local was not attempted.

------------------------------------------------------------
SECTION 7 — ARTIFACT DISCIPLINE
------------------------------------------------------------

All artifacts from localmodel tasks must remain under:
/home/tori/.openclaw/workspace/projects/localmodel/

No cross-project file writes. No temp files outside workspace.

------------------------------------------------------------
SECTION 8 — NETWORK & SECURITY ASSUMPTIONS
------------------------------------------------------------

- Treat 10.0.0.69 as fresh Windows 11.
- Firewall baseline only.
- No cloud calls for eligible tasks.
- No credential storage in lessons or memory logs.

------------------------------------------------------------
CONFIRMATION REQUIRED
------------------------------------------------------------

After implementing:
1) Confirm 3 local specialist agents exist.
3) Confirm one-try escalation logic is active.
4) Confirm logging writes to correct memory + lessons paths.
4) Confirm no cloud calls for eligible tasks.

------------------------------------------------------------
ZEPHYRUS GPU RENDER WORKER (WINDOWS) — MAIN AGENT INTEGRATION
------------------------------------------------------------

- RENDER_WORKER_URL = http://10.0.0.69:8787
- Endpoints: GET /health, POST /jobs, GET /jobs/{job_id}
- Artifact paths on worker (Windows):
  - C:\ai\openclaw-worker\data\out\
  - C:\ai\openclaw-worker\data\logs\

Policy:
- Main agent is the ONLY orchestrator for video creation.
- Local specialists must NOT call the worker.
- Never claim success until status == succeeded AND artifact existence is verified.
  - If we cannot directly access the Zephyrus filesystem from OpenClaw, require a shared location or user-provided confirmation.
- Max attempts: 1 render attempt; on failure summarize + log + stop (no thrashing).

Job kinds:
1) render_test
   - payload: { text }
   - output: ~3s 1080x1920 mp4
2) shorts_template_v1
   - payload: { voiceover_wav (required path), bg_video (optional path), srt (optional path), title_text (optional) }
   - output: 1080x1920 mp4, 30fps, loudnorm audio

Helper script (main agent runs via exec):
- `~/.openclaw/workspace/scripts/render_worker.py`
  - health: `render_worker.py health`
  - submit: `render_worker.py submit --kind render_test --payload '{"text":"..."}'`
  - wait: `render_worker.py wait <job_id>`

Safety/output rules:
- Never echo backend payloads (raw JSON, internal IDs) to end users unless explicitly requested for debugging.
- Never post to Discord/TG until job succeeded and validations pass.

------------------------------------------------------------
GOAL — Render Worker (One Approved Command Only)
------------------------------------------------------------

Enable main agent (only) to submit video render jobs to the Zephyrus render worker by running ONE approved command, with a hard one-try rule, and log failures/lessons.

Required changes (enforced):
1) Main agent tool allowlist:
- main has exec
- all other agents (including localmodel specialists) must NOT have exec

2) Exec safety (hard allowlist):
- Only allowed host exec is:
  `~/.openclaw/workspace/scripts/render_submit_once.sh --kind <kind> --payload-json '<json>'`

3) One-try rule:
- Exactly one submission per user request
- If not succeeded or artifacts missing or return_code != 0: stop, summarize, log escalation, no retries

4) Verification before claiming success:
- Poll /jobs/{job_id} until succeeded/failed
- Must validate artifact video path exists and file size > 0 (or ffprobe when available)

Runtime constants:
- RENDER_WORKER_URL=http://10.0.0.69:8787
- QWEN3ASR_URL=http://10.0.0.69:8001/transcribe
- Wrapper path on Zephyrus: C:\ai\openclaw-worker\submit_job.ps1

Canonical test command:
- Kind: shorts_with_captions_v1
- PayloadJson:
  {"voiceover_wav":"C:\\ai\\openclaw-worker\\data\\out\\tts-test.wav","title_text":"OPENCLAW INTEGRATION TEST","asr_url":"http://10.0.0.69:8001/transcribe"}

------------------------------------------------------------
GOAL — Render Worker via SSH (one approved command)
------------------------------------------------------------

Allow main agent to submit video render jobs via SSH to Zephyrus render worker.
All local models remain blocked from exec and web.

RUNTIME CONSTANTS
- RENDER_HOST=10.0.0.69
- RENDER_USER=hopej
- SSH_KEY=/home/tori/.ssh/openclaw_zephyrus
- WRAPPER=C:\ai\openclaw-worker\submit_job.ps1

EXEC ALLOWLIST (STRICT INTENT)
Permit ONLY commands matching this exact structure (enforced by a local guard wrapper):
ssh -i /home/tori/.ssh/openclaw_zephyrus hopej@10.0.0.69 "C:\ai\openclaw-worker\submit_job.ps1 -Kind <kind> -PayloadJson '<json>'"

Hard deny:
- Any other ssh commands
- Any other PowerShell commands
- Any pipes/redirection/&/|/;/backticks
- Any file modifications outside wrapper call

VIDEO WORKFLOW RULE
- Construct JSON payload
- Execute allowed SSH wrapper command ONCE
- Poll until status succeeded/failed
- Validate artifacts.video exists and return_code == 0
- Only then respond “Render complete”
- On failure: log under “## Local Model Escalations”; do NOT retry

------------------------------------------------------------
LOCAL TITLE OPTIMIZER SPECIALIST (one-try + judge + escalation)
------------------------------------------------------------

Specialist agent:
- id: local-title-optimizer
- model: localmodel/qwen3.5:122b-a10b (prefer local-reason)
- tools: allow=[], deny web + exec + fs + runtime
- prompt: ~/.openclaw/agents/local-title-optimizer/agent/BOOTSTRAP.md

Main-agent orchestration policy:
- On requests involving title/hook/optimize title/YouTube title/shorts title (and video job creation):
  1) call local-title-optimizer once
  2) judge deterministically using: ~/.openclaw/workspace/scripts/title_judge.py
  3) accept if best_score>=7 and at least 3 candidates score>=6
  4) if fail/empty/generic/too long/etc: do NOT retry local; escalate to gpt-5.2 once; log miss + lesson

Logging on escalation:
- memory/YYYY-MM-DD.md → "## Local Model Escalations" row
  - issue_id: titleopt_<unix_ts>
  - trigger_type=title
  - local_model: local-title-optimizer
  - tags: #local-fallback #video #title
- lesson appended to: projects/localmodel/lessons/code_reason_fixes.md

------------------------------------------------------------
IMPLEMENT VIDEO PACKAGE PIPELINE: local title optimization + render+thumbnail package_v1 via SSH (ONE TRY) + logging
------------------------------------------------------------

GOAL
When user requests a shorts video:
1) Optimize title using local specialist (text-only)
2) Call Zephyrus package_v1 once via SSH wrapper (render+captions+thumbnail)
3) Verify artifacts returned
4) If any failure: do NOT retry; log escalation + lesson; then fix with gpt-5.2 (planning/fallback only)

CONSTRAINTS
- Only main agent may use exec + web tools.
- Local models must remain NO web and NO exec.
- Hard one-try rule for local model and for remote render.

TITLE OPTIMIZATION (LOCAL SPECIALIST)
- Specialist name: local-title-optimizer
- Use localmodel/qwen3.5:122b-a10b (local-reason)
- Output strict JSON with 8 candidates and best_index
- Judge rubric: constraints + scoring; accept only if best >=7 and 3 candidates >=6
- If fail: escalate to gpt-5.2 and log in "## Local Model Escalations" + lessons file.

REMOTE PACKAGE EXEC (SINGLE COMMAND)
- Use SSH key: /home/tori/.ssh/openclaw_zephyrus
- Host: hopej@10.0.0.69
- Only allowed command form:
  ssh -i /home/tori/.ssh/openclaw_zephyrus tori@10.0.0.69 "C:\ai\openclaw-worker\submit_job.ps1 -Kind package_v1 -PayloadJson '<JSON>'"
- JSON payload keys:
  - voiceover_wav (required; Windows path on Zephyrus)
  - title_text (required; chosen title)
  - asr_url (default http://10.0.0.69:8001/transcribe)
  - bg_video (optional)
  - thumb_kind (yt|shorts, default yt)
  - thumb_format (jpg|png, default jpg)
  - thumb_at_seconds (default 1.0)

SUCCESS CRITERIA
- Command returns JSON with ok=true and artifacts.video + artifacts.thumbnail + artifacts.srt
- Must not claim success otherwise.

FAILURE HANDLING (NO RETRIES)
If ok!=true OR command errors/hangs:
- Stop.
- Log to memory/YYYY-MM-DD.md under "## Local Model Escalations":
  issue_id | channel | trigger_type=video | local_model=render-worker | failure_mode | why_failed | gpt52_fix | resolution_status | tags(#render-worker #video #package)
- Append lesson to projects/localmodel/lessons/code_reason_fixes.md
- Provide a short fallback plan to user (do not retry automatically)

SECURITY HARDENING
- Exec allowlist: ONLY the exact ssh wrapper command above (no other exec).
- Forbid pipes/redirection; forbid arbitrary ssh; forbid calling powershell.exe directly; wrapper only.

TEST PAYLOAD
Use as canonical smoke test:
{"voiceover_wav":"C:\\ai\\openclaw-worker\\data\\out\\tts-test.wav","title_text":"OPENCLAW PACKAGE TEST","asr_url":"http://10.0.0.69:8001/transcribe","thumb_kind":"yt","thumb_format":"jpg","thumb_at_seconds":1.0}

Expected: ok=true with artifacts paths returned.
