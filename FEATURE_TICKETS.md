# PHOENIX V1 Feature Ticket List

Statuses: `TODO`, `IN_PROGRESS`, `BLOCKED`, `DONE`.

## Phase 0 — Foundation
- PHX-001 Repository bootstrap — DONE
- PHX-002 FastAPI backend foundation — DONE
- PHX-003 Tauri + React desktop foundation — DONE
- PHX-004 Configuration system — DONE
- PHX-005 SQLite/SQLAlchemy/Alembic foundation — DONE
- PHX-006 Event bus foundation — DONE
- PHX-007 Hardware scanner/BLAZE-6 — DONE
- PHX-008 Repository line-ending policy — DONE

## Phase 1 — Model Runtime
- PHX-010 ModelProvider interface — DONE
- PHX-011 Ollama provider — DONE
- PHX-012 Model capability registry — DONE
- PHX-013 Model lifecycle manager — DONE
- PHX-014 EmbeddingGemma integration — DONE
- PHX-015 Colibri provider adapter — DONE
- PHX-016 Local model benchmark harness — DONE
- PHX-017 Ollama thinking control — DONE

## Phase 2 — Orchestration
- PHX-020 Agent registry — DONE
- PHX-021 PHOENIX orchestrator — DONE
- PHX-022 AIZEN planner — DONE
- PHX-023 Agent/model router — DONE
- PHX-024 Task graph/state machine — DONE
- PHX-025 Structured agent handoffs — DONE
- PHX-026 LEVI verification — DONE
- PHX-027 MAHORAGA recovery — DONE
- PHX-028 KAIDO fail-safe — DONE
- PHX-029 Model-backed orchestration runtime — DONE

## Phase 3 — Memory & RAG
- PHX-030 Memory schema — DONE
- PHX-031 PUDDING memory service — DONE
- PHX-032 Document ingestion — DONE
- PHX-033 VectorStore/sqlite adapter — DONE
- PHX-034 Retrieval/context assembly — DONE
- PHX-035 Provenance/citations — DONE

## Phase 4 — Tools, Permissions & Security
- PHX-040 ToolRegistry — DONE
- PHX-041 PermissionEngine P0-P5 — DONE
- PHX-042 Audit trail — DONE
- PHX-043 Filesystem tool — DONE
- PHX-044 Terminal tool — DONE
- PHX-045 Secrets boundary — DONE
- PHX-046 Permissioned tool steps in mission runtime — DONE
- PHX-047 Grounded document verification — DONE
- PHX-048 FilesystemTool root hardening — DONE

## Phase 5 — Computer & Web
- PHX-050 Playwright browser tool — DONE
- PHX-051 Windows UI automation — DONE
- PHX-052 Screenshot/vision loop — DONE
- PHX-053 Search provider abstraction — DONE
- PHX-054 URAHARA research flow — DONE
- PHX-055 Prompt-injection defenses — DONE

Phase 5 status: COMPLETE.

## Phase 6 — Voice
- PHX-060 Wake-word provider — DONE
- PHX-061 VAD — DONE
- PHX-062 STT provider — DONE
- PHX-063 TTS provider — DONE
- PHX-064 Voice conversation/barge-in — DONE
- PHX-065 Rise-Phoenix startup health sequence — DONE

Phase 6 status: COMPLETE.

## Phase 7 — Media & Documents
- PHX-070 Spotify integration — DONE
- PHX-071 YouTube integration — DONE
- PHX-072 Upload/parser routing — DONE
- PHX-073 PDF/DOCX/Markdown generation — DONE

Phase 7 status: COMPLETE.

## Phase 8 — Frontend
- PHX-080 App shell/navigation — DONE
- PHX-081 Chat/voice UI — DONE
- PHX-082 Agent network — DONE
- PHX-083 Task graph — DONE
- PHX-084 Permission center — DONE
- PHX-085 Memory/files workspace — DONE
- PHX-086 Models/voice/settings — DONE
- PHX-087 Observability/developer view — DONE
- PHX-088 Native WebView2 keyboard focus wrap — DONE

Phase 8 status: COMPLETE — native WebView2 acceptance finished on 2026-10-14 (ADR-077): 67 PASS / 0 FAIL / 0 NOT VERIFIED / 1 CONDITIONAL_NOT_REACHABLE (A4, ruled satisfied by the owner). Live backend integration is not implemented; the frontend remains presentation-only by design.

## Phase 9 — Validation & Release
- PHX-090 Automated test matrix — DONE
- PHX-091 FYP benchmark suite — DONE (configuration 1 GPU baselines; configuration 2 measured live, triage and forced COMPLEX); configuration 3 runnable behind the PHX-116 gate
- PHX-092 Packaging/install workflow — DONE (unsigned per-user NSIS installer with the bundled backend; ADR-125 to ADR-129)
- PHX-093 Final demo scenarios — IN_PROGRESS (docs/DEMOS.md, demos/fixtures, scripts/demo_rehearsal.py; offline-tested, ADR-175; the live rehearsal and recordings await the owner)
- PHX-094 Release evidence package — IN_PROGRESS (docs/release/RELEASE_CHECKLIST.md and RELEASE_EVIDENCE_2026-10-22.md written; PENDING cells for the Colibri gate re-run, control smoke re-run and demo rehearsal)

## Phase 10 — Product Integration
- PHX-100 Backend composition root and entrypoint — DONE
- PHX-101 Local API security — DONE
- PHX-102 Mission persistence and runner — DONE
- PHX-103 Runtime events and WS — DONE
- PHX-104 REST API v1 — DONE
- PHX-105 Request triage — DONE
- PHX-106 Tauri backend sidecar — DONE (R1–R12 confirmed by the owner 2026-10-18)
- PHX-107 Frontend port adapters — DONE (R1–R11 confirmed by the owner 2026-10-18)
- PHX-108 Settings and onboarding — DONE (ADR-110–114; late Ollama start fixed; owner review in the PR)
- PHX-109 MAHORAGA/KAIDO in missions — DONE (MAHORAGA bounded recovery, ADR-093; KAIDO deferred)
- PHX-110 Memory and RAG in missions — DONE (knowledge steps with cited, LEVI-checked answers, ADR-130–134; v5 text approved and integrated by PHX-120; live smoke pending)
- PHX-111 Web research — DONE (offline acceptance, ADR-135 to ADR-139; v5 text approved and integrated by PHX-120; live smoke awaits the owner)
- PHX-112 Computer control steps — IN_PROGRESS (implemented and tested on a local branch; control prompts approved and browser/Windows UI control enabled in the backend with display-only approval summaries; awaiting PR review and the owner's live smoke, ADR-150–154)
- PHX-113 Media and documents steps — DONE (ADR-140–144; prompts approved into v5 and backend wired by PHX-120; Spotify wiring and live smoke await owner setup)
- PHX-114 Voice pipeline — DONE (backend: wake, STT, TTS, barge-in, /voice API, ADR-105–109; desktop mic toggle is a follow-up)
- PHX-115 Observability — DONE (structured JSON logs, `GET /metrics`, Observability view live; ADR-145–148; R1–R10 applied under the owner's "recommended options" instruction, pending review)
- PHX-116 Colibri deep tier — IN_PROGRESS (engine and model installed, gate and configuration (3) runner ready; live gate awaits a free GPU)
- PHX-117 Metric datasets — DONE (datasets, scorers and runner; verification catch rate and intervention count measured in scripted CI; memory/research/computer control NOT RUNNABLE until PHX-110/111/112)
- PHX-118 LEVI final-verifier reliability — DONE (deterministic grounding pre-check, ADR-100; PHX-118b narrowed it to label values the request names, 2026-10-21; proposed v5 prompt text awaits owner approval)
- PHX-119 KAIDO fail-safe in missions — DONE (ADR-155–ADR-158; owner reviews R1–R14 and the KAIDO prompt text)
- PHX-120 Capability integration — DONE (PHX-110/111/113 on one `phoenix-prompts-v5`, backend wiring, capability flags; ADR-160–164; live acceptance pending)
- PHX-121 Combined planner — IN_PROGRESS (one v6 planner for two or more enabled capability families, ADR-166; tested offline; v6 prompt text awaits owner approval)
- PHX-122 Desktop capability UI — IN_PROGRESS (voice toggle, files and memory, KAIDO banner, approval summaries, web research status; ADR-170–174; implemented and tested on a local branch, awaiting PR review and the owner's live check)
- PHX-123 Security review fixes — DONE (SR-01–SR-04 and cheap Lows from the 2026-10-22 review; ADR-180–189; merged in PR #108, main CI test-matrix run 39708451150 green)
- PHX-124 Live acceptance bug fixes — DONE (real Playwright handler registration, control smoke DB cleanup, Colibri gate tokenizer throughput and explicit VRAM reporting; ADR-190; merged in PR #109, real Chromium verified; the Colibri gate re-run is tracked under PHX-116)
- PHX-125 Mission reliability fixes — IN_PROGRESS (part A code-only safety: no pass for an unwritten file, repeated JSON keys rejected, disallowed domain retried once; ADR-195–197; part B model-visible inputs, `phoenix-prompts-v7`, ADR-198–199, approved by the owner 2026-10-22)
- PHX-126 Demo flow fixes — IN_PROGRESS (live rehearsal root causes; desktop documents step maps a read_document proposal for a plain-text file to PHOENIX's own read_text, ADR-200; model-only causes and prompt proposals recorded in the ticket)
- PHX-128 Performed-action guard — DONE (code only: a control step or control-mission answer asking for a click, fill, invoke, window close or terminal run fails LEVI unless a matching control call was allowed, attempted, succeeded and applied its effect; ADR-210; awaiting PR review)
- PHX-129 Always allow for read-only requests — DONE (desktop: P1 requests offer Allow this session / Always allow; Settings lists and removes remembered grants via the existing revoke route; proxy 31 → 32 routes; ADR-215–217; local, not pushed)
- PHX-130 Quick commands — DONE (open browser/YouTube/Google and YouTube/Google search, typed or spoken, open the default browser before triage with no model call; P1 `desktop.open_link` with an "always" grant; startup model warm-up and Ollama keep_alive 30m; ADR-220–222; local branch, not pushed)
- PHX-131 Faster chat — DONE (deterministic pre-triage rule sends clearly simple requests DIRECT with no triage generation; triage_outcome `rule`; migration 0010; ADR-225–227; local branch, not pushed)

- PHX-132 Streaming answers — DONE (DIRECT replies stream word by word to Chat over agent.started answer deltas; voice speaks the first sentence early; ADR-230–234; local branch, not pushed)
- PHX-134 4B planner — DONE (`PHOENIX_PLANNER_TIER=4b` runs AIZEN's plan and step assignment on qwen3.5:4b; default stays 9b on live evidence: 4B faster but 2/3 vs 3/3; ADR-240–241; local branch, not pushed)
- PHX-133 More quick commands — DONE (Wikipedia/GitHub/Gmail/Maps/News links, local time/date answers, P1 `desktop.open_app` for Notepad/Calculator/File Explorer; ADR-235–239; local branch, not pushed)
- PHX-135 Voice approval and screen description — DONE (spoken "granted"/"denied" within 15 s decides the one pending request through the normal approve/deny path, P1–P4, owner override of ADR-108; "what's on my screen" captures the foreground window via P1 `screen.capture_window` and describes it with local gemma3:4b; ADR-245–249; local branch, not pushed)
- PHX-136 Play on YouTube, open anything — DONE (play X / play some music opens a YouTube video, no API key; "open <app>" via Start-menu shortcuts and "open <site>" home pages, one wide P1 scope each; ADR-250–254; local branch, not pushed)
- PHX-137 Store apps and app-or-site fallback — DONE (Get-StartApps Store/UWP apps join the Start-menu index, launched via shell:AppsFolder + AppID under the same shortcut scope; "open spotify/whatsapp/youtube music/discord" opens the website when no app is installed; ADR-255–257; local branch, not pushed)
- PHX-138 YouTube video summary — DONE ("summarize this youtube video <URL>", "what is <URL> about", "summarize the youtube video about X"; `web.youtube_transcript` P1 reads captions via yt-dlp after ALLOWED; guarded DIRECT-model summary; ADR-258–260; local branch, not pushed)
- PHX-140 Smarter chat — DONE (DIRECT/KAIDO see the last 6 turns and top 3 saved memories as guarded data; "next song", "summarise that video"; web research on by default with opt-out and a research rule for current questions; ADR-264–268; local branch, not pushed)
- PHX-142 Planner bracket repair — DONE (plan replies with dropped closing brackets are repaired after strict parsing fails, reusing the site designer helper; parse-only, no prompt change; ADR-323; local branch, not pushed)
- PHX-146 CPU-only model runtime warning — DONE (readiness `prerequisites.model_compute` from Ollama's `/api/ps` placement, one WARNING log line, HUD banner; warn only, no restart; ADR-326; branch `claude/phx-146-gpu-warning-5bd185`, PR after #121 merges)
