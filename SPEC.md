# SchoolAutomaton — Frozen Architecture Spec (v1)

> Canonical, build-ready reference. Full design detail: [docs/architecture-design.json](docs/architecture-design.json).
> Research dossiers digest: [docs/research/research-digest.json](docs/research/research-digest.json).
> **This document + the contract files it points to are the single source of truth. Implementation
> modules must import the frozen contracts and must NOT modify them.**

## 1. What it is

A student types one free-text prompt (e.g. *"I want to learn about photosynthesis at 5th grade level"*).
SchoolAutomaton **sanitizes** the prompt (hardened against prompt injection / off-task / unsafe input),
**extracts a structured intent**, then generates **either** rich visual **study materials** **or** an
interactive, playful, gamified **test** — with gamification (XP, streaks, mastery-anchored badges,
knowledge tree) and evidence-based pedagogy (retrieval practice, FSRS-6 spaced repetition, dual coding,
Bloom's taxonomy, worked examples, growth-mindset feedback) baked in throughout.

No student registration: **anonymous server profiles** with a short **resume code**. Admin behind login.
**Multilingual** (auto-detected from the prompt). **Mobile-first**, light, friendly but calm (school-age, not toddler), simple UI.

## 2. Stack (frozen)

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0 async + aiosqlite (SQLite, WAL), Pydantic v2, Alembic,
  `anthropic` (AsyncAnthropic, Claude **Opus 5.5** = `claude-opus-5-5`; sanitizer screen on **Haiku 5.5** =
  `claude-haiku-5-5`; switched from Opus 4.8 / Haiku 4.5 after the model-migration eval, 2026-10-28), `replicate`, `fsrs>=6.3.1`, `textstat`, `argon2-cffi`, `python-jose` (JWT),
  `cryptography` (Fernet), `lxml` (SVG sanitize), `slowapi`/custom rate limiter, `PyYAML`.
- **Frontend:** Vue 3.5, Vite 7, TypeScript 5.6, Tailwind 4 (CSS-first `@theme`, no config file), Pinia 3
  (+persistedstate), vue-router 4, `@vueuse/core` + `@vueuse/motion`, `gsap`, `@lottiefiles/dotlottie-vue`,
  `markdown-it` + KaTeX, `dompurify`, `vuedraggable@4`, `vue-i18n@10`, Lexend / Atkinson Hyperlegible /
  OpenDyslexic fonts. **openapi-typescript** generates `src/types/api.ts` from FastAPI's OpenAPI.
- **Deploy:** Docker Compose (backend + frontend served by nginx, shared named volume for SQLite + asset
  cache). Update/deploy scripts for Windows (PowerShell) and Linux (bash).

## 3. Core flow (one-way data flow — the central safety invariant)

```
raw prompt (untrusted)
  → Layer 0 rate-limit  → Layer 1 deterministic preprocess  → Layer 2 Haiku classifier (structured)
  → Layer 3 deterministic validate  → Decision { proceed | clarify | refuse | crisis }
  → [proceed] Generation orchestrator (Opus 5.5) — builds prompts ONLY from validated StructuredIntent,
              NEVER from raw text → Lesson (12-section skeleton) OR Quiz (typed questions)
  → persist to SQLite + content-hashed visual assets on disk → SSE progress
  → Frontend LessonReader / TestRunner → answers POSTed → deterministic/LLM grading
  → FSRS update + mastery + XP + badges + streak → Results
```

**INVARIANT (unit-tested):** no `raw_prompt` value ever reaches any generator/visual function. Generators
consume only the frozen `StructuredIntent`. See `tests/test_no_raw_leak.py`.

## 4. Resolved open decisions (locked for v1)

| # | Decision | Resolution |
|---|----------|------------|
| 1 | Resume code | 8-char Crockford base32, dash-grouped (`K7QF-2M9X`). Shown once on create; re-showable on demand in Settings. QR/deeplink = post-v1. No passphrase (keep frictionless). Server stores only `resume_code_hash` (sha256); raw code shown to client once and cached in localStorage. |
| 2 | Real-time transport | **SSE** (`GET /requests/{id}/stream`) for generation progress. Poll fallback endpoint provided (`GET /requests/{id}`). A failure is the `failed` event with `{message, code}`, code ∈ busy/unavailable/budget/failed (`error_code` on the poll endpoint); the client words it per code, never shows `message` or exception text. `POST /requests/{id}/generate` starts at most one generation (conditional-UPDATE claim). No WebSockets in v1. |
| 3 | Background tasks | **In-process** `asyncio` task registry + FastAPI `BackgroundTasks` (SQLite single-writer + Compose favors in-process). A small `app/core/tasks.py` registry tracks status for SSE. No external broker in v1. |
| 4 | Replicate | **100% hosted** (pay-per-use, license-safe for flux-2-dev non-commercial weights). No self-hosting in v1. |
| 5 | Mastery formula | `mastery = clamp01( Σ wₛ·R(t,S) / N )` over a concept's N non-New items, weights `w`: Review=1.0, Relearning=0.7, Learning=0.5 (New excluded) — a card still being learned can't count as known. Held at 0.84 until the concept was answered correctly on **2 different UTC days** (owner decision 2026-10-28: the old weighted mean `÷ Σwₛ` made one answer, even a wrong one, "mastered" for a day). Once proven, a card whose latest answer was correct counts with `w=1.0` whatever its state (a correct but slow/hinted answer is FSRS Hard, which never advances a learning step — on state weights alone a slow reader could never master a topic); a wrong latest answer keeps the state weight. New-only concept ⇒ mastery 0. `mastered` ≥ 0.85; `needs_review` when `now > decay_due_at`. Frozen in `app/services/mastery.py` + fixture `tests/test_mastery.py`. |
| 6 | FSRS rating derivation | Deterministic, server-side, single mapping used by `/answers` and `/review`: `Again(1)`=incorrect; `Hard(2)`=correct AND (used_hint OR latency>slow_threshold); `Good(3)`=correct, no hint, normal; `Easy(4)`=correct, no hint, latency<quick_threshold. Thresholds: per-item-type static config in `app/core/constants.py` (`LATENCY_THRESHOLDS`). |
| 7 | Concept graph | Grown **lazily** by the generator (`INSERT OR IGNORE` on slug); LLM proposes prerequisite/related edges; admin can view/curate. No hand-seeded ontology in v1 beyond a tiny bootstrap. |
| 8 | Crisis resources | `app/data/crisis_resources.yaml` with per-country + global fallback (US 988, UK Samaritans 116 123, EU 112, Befrienders Worldwide link). Non-dismissable crisis card + AI-disclosure copy. **Carries a "legal review pending" note** in admin docs. |
| 9 | i18n scope | UI ships **`en` + `cs`** (Czech) at launch; generation auto-detects ANY language. A **single English** pedagogy cached prefix serves all languages; the output language is pinned by a "respond entirely in {language}" directive in the trailing user message (no per-language prompt copies to keep in sync). |
| 10 | Daily caps / retention | New-item daily cap: 20 (early_primary 10). `desired_retention` default 0.90 (0.85 casual / 0.95 deadline) — exposed as an *advanced* profile setting, not prominent. |
| 11 | Leaderboards | **OFF** by default. `competitive_opt_in` flag + personal-best framing exist; ability-banded leagues NOT shipped in v1. |
| 12 | Batches pre-gen | Mechanism provided as an **admin-triggered** action + script; no automatic nightly cron in v1. |
| 13 | Resume where you left off | **The server owns the position.** `lesson_progress.revealed_up_to` per (profile, lesson) and `quiz_attempts.current_index` per open attempt — both forward-only, and never behind a question the learner already answered. On open the client restores from `PUT /lessons/{id}/progress` / `POST /quizzes/{id}/attempts`, which replay the learner's already-graded answers: read-only (no FSRS review, no XP) and never for an unanswered item. `GET /profiles/me/continue` feeds the home "Continue" row — only a session touched within the last 14 days (`CONTINUE_WINDOW`); the learner can hide it on a device until they work on it again. Tasks from a parent are the only card above the prompt. The exact scroll offset is device-local (localStorage) only. A quiz is reviewable (`GET /quizzes/{id}/review`) only once an attempt is **completed**. |
| 14 | Daily streak | **Anything finished counts; days are UTC dates** (not tied to one country's time zone). One `settle_streak` per request, idempotent within a UTC day, from: a **graded answer** — lesson practice, quiz question or review card (`grade_and_reward` / `review_with_rating`); a crisis-support result (`support`), a refused request (404/409/422/429) or finishing an already finished quiz again (same summary, read-only) records nothing — a **finished lesson part** (`PUT /lessons/{id}/progress` moving the boundary forward; opening a lesson doesn't count) and a **finished quiz** (`finalize_attempt`). Missed days are forgiven silently, in order: rest days (`rest_days_per_week`, at least 1 for early_primary; a fresh allowance in every ISO week, and each missed day is charged to its own week — a missed Sunday and Monday take one rest day from each), freezes, then the 48 h repair window for a single missed day; nothing is spent on a gap that can't be bridged. The snapshot shows the streak **as it stands now** without writing: the stored length while the gap could still be bridged, else 0 (copy stays an invitation, never a loss). `settle_streak` and the snapshot share one pure helper (`next_streak_step`), so they can't disagree. Answer and lesson-progress responses carry the settled `streak` (and any `new_badges`) so the header updates without a refetch; the client re-reads the snapshot when a tab comes back after a few minutes. At startup, graded answers and finished quizzes after a learner's stored last active day are replayed once through the same rules (`services/streak_catchup.py` — credits lesson days from before this rule; idempotent). |
| 15 | Parents | **A parent follows a learner from their own phone with a parent code** — 10-char Crockford, `ABCDE-FGHJK` (a resume code is 8, so each screen recognises the other kind and says what to do). Made on the learner's device (⚙ Settings → For parents, `/parent` — the one place for parents: this device's overview + code, and children followed from this phone), one per learner; a new one replaces it at once, and sharing can be stopped. Stored as sha256 (lookup) + a Fernet copy so the learner's own device can show it again. It opens only `/parent/*` (`X-Parent-Code`): the same overview (`build_summary`, 7 or 30 days or 12 months — see below) and **tasks** — never learning as the child (answers, settings and content all take the resume code). Unknown parent codes draw on the same per-IP guessing budget as resume codes. The name a parent gives a child stays on the parent's device. To follow from more devices (a computer, a second phone), a parent's device shows a followed child's code again ("⋯" → follow on another device: QR, code to type, link), and a device with its own learner offers "I have a parent code" at the top of `/parent`. A **task** (`assignments`) is an ordinary learning request owned by the learner: the parent's text goes through the same sanitizer with the learner's class, curriculum and generation allowance (the parent's lesson/quiz choice overrides the wording), and is generated at once. Its state (preparing / ready / started / done, a quiz's score, failed → Start or Try again retries) is read from the request and the learner's own progress rows, never stored twice. A lesson is done when its last part is revealed or when the learner marks it finished (`PUT /lessons/{id}/finished` — in the lesson, or ✓ on a lesson task at home after a yes): the reading position stays, so the parent sees where they were ("marked finished at part 2 of 5"), and it earns nothing (no streak day, XP or badge). A test is done only when an attempt is finished — the learner can't mark it; a parent can take the task back. At most 20 open per learner; tasks older than 60 days drop off. Until the learner opens a task it is no activity of theirs (`family_service.own_request_filter` — overview counts, history). **The overview** covers whole UTC days (`?days=` 7 or 30; 365 = the last 12 calendar months, shown per month): **time spent learning** per day (month) and per kind, each lesson / test / review round worked on per day (time, a test's answers and result, where the learner is now, whether it was a task) — choosing a day's column lists only that day —, tasks given / done / open and those past their due day, level, XP earned, streak, topics mastered and badges, then the topics judged in words. **Time** is counted on the learner's device only while a lesson, test or review is on screen, the page is visible and the learner touched, typed or scrolled in the last 2 minutes, and is sent in ≤120 s increments (`POST /profiles/me/study-time`; a lesson or test only once this learner opened it) into `study_time` (per profile, UTC day, kind, request; ≤ 24 h a day). It was not kept before (2026-12), so older work is listed without time. |
| 16 | Answer-key check | **Every new closed question is answered once more, without its key, before it is stored** (`llm/key_check.py`, `SA_KEY_CHECK_MODEL_ID`, default Opus 5.5 at medium — chosen by `evals/key_check.py`; Haiku/Sonnet 5.5 rejected correct Czech items). It sees what a learner sees (no correct flags, answers, explanations; order/match answers in an order that gives nothing away) and the intent's subject/grade/language only. A question it answers differently, or calls flawed (a false "fact", a stem that asserts what it asks, a half-true statement, two defensible answers), is dropped. Fail-open: an error/refusal/timeout keeps everything, and a quiz never drops below 3 questions (more flagged than that → all kept, logged). Quizzes and lesson parts; hotspots aren't checked, short answers only for flaws. No DB writes during the call; its usage is logged afterwards. |
| 17 | Bakaláři (the school's system) | **A parent connects the learner's school Bakaláři from their own device** (`/parent/bakalari/*`, `X-Parent-Code`; a card in the followed child's tab): the school is found by town in Bakaláři's public directory (`sluzby.bakalari.cz`) or its address typed, then one sign-in. It uses the API the Bakaláři OnLine app talks to (v3, community-documented at github.com/bakalari-api/bakalari-api-v3) — **not an official interface for other apps** (chosen for private use, 2026-11-28; it may change in any Bakaláři release, so answers are parsed leniently), read-only: `/api/login`, `/api/3/homeworks`, `/api/3/marks` (`app/integrations/bakalari.py`). The password is used for that one sign-in, never stored or logged; only the latest refresh token is kept (Fernet, `bakalari_links`), swapped on every sync; when the school stops accepting it the link waits for the parent (`login_needed`). The address is typed by a parent, so the server calls only a public https host (every resolved address global, no redirects, capped bodies); sign-ins are limited per learner and network. Every `SA_BAKALARI_SYNC_MINUTES` (180; 0 = off; also "Read now"), one learner at a time (`services/bakalari_service.py`): homework not done and due today or later → a **lesson task** (a **test task** when its text announces a test — test, písemka, prověrka, diktát…); a mark of 3 or worse (or under 75 % of the points) from the last 14 days → a **practice-test task**. A text that names no topic (only page numbers, the kind of work, the subject: "PS str. 42", "Písemka z fyziky, kap. 3" — `names_a_topic`, deterministic) isn't prepared by itself. Any other — never the mark — goes through `sanitize_request` with the learner's class and curriculum, worded as a neutral note ("Zápis učitele v předmětu …"; as "I want to learn …" the classifier let "Přinést 50 Kč" through), must reach 0.75 classifier confidence, and only the validated intent is kept: these are ordinary tasks (#15) with `assignments.origin` (homework / mark) and `due_on`, shown with their due day. At most 4 new per sync, none once the learner has 8 open tasks, nothing while the day's budget is spent (such items are looked at again next time). **Whatever was read but isn't a task the parent sees on the card, with why** (`waiting` in the status: next read / many open tasks / budget / too brief / not something to learn / ticked off in Bakaláři) and can **prepare by hand**: the teacher's text opens in the task form to check or complete, and `POST /parent/assignments` with `bakalari_item` makes it a task with its origin and due day — also with 8 or more open (a parent may have 20 waiting), and also when it is too brief (`sanitize_request(accept_vague=True)`: a learning ask without a clear topic proceeds; safety routing and the day's budget are unchanged). The texts in that list come from the last read and stay in the process's memory only; after a restart the card reads again. Every item the sanitizer looked at is remembered by a sha256 of its Bakaláři id (`bakalari_items`: task / skipped — too vague, not sure, not suitable), so nothing is prepared twice, also after disconnecting and connecting again; no homework text, mark or pupil name is stored. A sync's generations run one after another once it has finished. |
| 18 | Email | **One layout for all mail** (§5), sent only through the admin's mail server. **To the operator** (the alert address `alert_email`, default edumaton@edumaton.com, admin → Settings → Mail; `services/alert_service.py`), in the background so no learner waits: a learner's own request answered with the support screen — never what they typed, only "admin → Audit" — at most once an hour; the day's AI budget used up, once a UTC day; a generation that failed because the key was turned down (`unavailable`) or for any other reason (`failed`) — not `busy` — the first, then at most every 6 h per cause. When each was last sent is kept in memory: a restart may repeat one. **To parents** (`services/parent_mail_service.py`; owner decisions 2026-12-10): a parent adds an address for a followed child on their own device (`/parent/mail`, `X-Parent-Code`; at most 5 per learner; every parent following the child sees them). Nothing but a confirmation link goes there until it is opened (`/mail/confirm`); a new link at most every 10 min. Then, in the language of the parent's screen and from 18:00 in their device's time zone (IANA, checked when given): the **weekly overview** on Sundays (on unless turned off; `build_summary`, 7 days); the **evening note** (opt-in), only on days with news — tasks finished (a test's score), new from school, couldn't be prepared, due tomorrow and not done — each told once (`evening_told`; the first look only notes what is there); and **Bakaláři (or Edookit, #19) needs signing in again**, at once, once per break. Emails never name the child — only the class, as the parent's screen names it. Every email can stop them all (`/mail/stop`); a new parent code or "stop sharing" deletes the addresses. The links carry `#m=<id>&t=<HMAC with APP_SECRET>` in the fragment (no server log); nothing secret is stored. Learners get no email. |
| 19 | Edookit (another school system) | **The same card, tasks and rules as #17, for schools that run Edookit** (`BakalariConnectIn.system` = `edookit`, `bakalari_links.system`; the routes, tables and services keep Bakaláři's name). Edookit's REST API works only with access the school's administrator sets up and isn't meant for parents, so `app/integrations/edookit.py` signs in as a browser does — through Plus4U, its identity service (OpenID Connect) — and reads three list pages: `/assignments/` (homework), `/exams/` (tests), `/evaluation/listing` (marks). **Not an official interface** (added 2026-12-24): a changed page becomes "not everything could be read" on the card (what could be read still counts), never "no homework"; a page that answers 403/404 is a module the school doesn't use. Structure and flow are known from pyedookit (github.com/TFoxik/pyedookit, MIT) and its anonymised captures, not taken as a dependency (it would see parents' passwords); **not tried against a live account yet**, and nobody has verified the rows of the tests page. The parent types the school's name or address; the server calls only https hosts of `edookit.net` and `plus4u.net`, checked on every redirect. The password is used for that one sign-in; only Plus4U's cookies are kept (Fernet). They last about 30 days, then the parent signs in again (card + email, #18); only Plus4U's own "sign-in required" ends a connection, any other trouble is tried again. A second factor, a CAPTCHA and Google/Microsoft accounts aren't supported (`bakalari_extra_step`). An announced test from tomorrow on → a **test task** (`origin` = `exam`, `due_on` = its day). **A parent's account shows the homework of all their children together**, told apart only by the class in the course's label: only what is surely for the learner's own school year is prepared by itself, the rest waits on the card (`other_class`) for the parent. From the 10th school year on the class is counted from the secondary school's first; in the 6th–9th a class numbered from 1 can be a grammar school's or a younger sibling's, so it waits, and so does everything when the labels name no class ("Prima"). Two children in the same year can't be told apart — the form recommends the child's own account. |

## 5. Conventions (all code)

- **Async everywhere** (SQLAlchemy async session, AsyncAnthropic, async replicate, async routes).
- **Config constants** centralized in `app/core/config.py` (env-driven `Settings`) and `app/core/constants.py`
  (pedagogy/gamification/visual constants). `MODEL_ID`, `SANITIZER_MODEL_ID`, `PROMPT_VERSION` are stamped on
  every generated row. **Bump `PROMPT_VERSION` whenever any text sent to a model changes** (prompts, curriculum
  data, output schemas) — `tests/test_prompt_version.py` fingerprints it all and fails until you do; it is also
  part of the picture cache key.
- **Runtime settings** (`services/runtime_settings.py`, admin → Settings): the admin sees the settings that matter day to day
  (models, budget, mail server, limits, timeouts, whether API keys are set, environment, prompt version) with
  their source (default / env / admin / code) and today's AI calls per model. Only `model_id`,
  `sanitizer_model_id` (fixed, evaluated, priced lists), `daily_budget_usd`, the mail server (`smtp_*`) and the alert address (`alert_email`, §4 #18) are
  editable — stored in `app_settings`, precedence **admin > environment > default**, applied in-process at once
  and re-applied at startup (one backend process). API keys come only from the environment and are reported as
  set / not set. The mail password is stored Fernet-encrypted (`is_secret`), reported only as set / not set and
  never logged. Mail (`services/mail_service.py`) goes out over STARTTLS or implicit TLS only, with the
  certificate checked; the admin can send a test email (`POST /admin/mail/test`). Every email is an HTML page
  for phones and computers (`app/data/mail_layout.html`, values escaped) with the same words as a plain-text
  alternative.
- **Structured LLM output**: the native structured-output format `messages.parse(output_format=PydanticModel)` builds, sent with `messages.create` so usage is logged and `stop_reason` checked before the output is validated (JSON-in-prompt for big schemas, tool use for the classifier). **Never** assistant
  prefill, **never** send `temperature`/`top_p`/`top_k`/`budget_tokens` (400 on Opus 4.8+). `thinking={"type":
  "adaptive"}` always on. Always check `stop_reason` before trusting parsed output. JSON-schema `minimum/maximum/
  minLength/maxLength` are stripped → enforce bounds in prompt text **and** Pydantic validators;
  regenerate (max 2 retries) on validation failure. Opus 5.5 rejects a forced `tool_choice` (use `auto`) and
  may answer `stop_reason:"refusal"`; set `effort` explicitly per call (5.5 defaults to medium). `additionalProperties:false` on every object.
- **Prompt caching:** each content family has a byte-identical `cache_control:{type:'ephemeral'}` system prefix
  (no `datetime.now`, no uuid, no unsorted json). Volatile data (date, profile id, language, mastery, topic)
  goes only in the trailing user message. Verify `usage.cache_read_input_tokens>0`; log to `generation_usage`.
- **All LLM/Replicate output is untrusted** → server sanitizes SVG (lxml) on store; client DOMPurifies markdown
  + SVG on render; strict CSP. Answers/explanations are **server-only** at delivery, revealed only by the
  grading endpoint.
- **Naming:** Python `snake_case`, modules lowercase. Vue components `PascalCase.vue`, composables `useX.ts`,
  Pinia stores `useXStore`. JSON API keys English; all student-facing *values* localized.
- API base path: `/api/v1`. Auth headers: learner `X-Resume-Code`; parent `X-Parent-Code` (only `/parent/*`, see §4 #15 — the client never sends both); admin `Authorization: Bearer <jwt>`. Lesson/quiz calls also send `X-Learning-Session: <request_id>`: lesson and quiz ids are sequential, so an id alone opens nothing — the request id, the creator's resume code, or having opened it before does (`services/content_access.py`; shared content such as recommendations opens by its request id).

## 6. Module ownership map (anti-drift partition)

The **spine** (written first, frozen): `app/core/*`, `app/db/*`, `app/models/*`, `app/schemas/*`,
all `app/api/v1/routes/*` handlers (they define the API contract and call services by frozen signature),
`app/main.py`; frontend `package.json`, `vite.config.ts`, `src/main.ts`, `src/style/*`, `src/types/*`,
`src/router/*`, `src/stores/*` (interfaces), `src/lib/api.ts`. Spine files are **read-only** to module agents.

Module bodies (filled by implementation agents, each owns DISJOINT files):

| Module | Files | Frozen interface it implements |
|--------|-------|-------------------------------|
| **B1 Sanitization** | `app/sanitization/{preprocess,classifier,validate,safety,audit,ratelimit}.py`, `app/data/patterns.yaml`, `app/data/crisis_resources.yaml` | `sanitize_request(raw, ctx) -> Decision` |
| **B2 LLM generation** | `app/llm/{client,prompts/*,lesson_generator,quiz_generator,grader}.py` | `generate_lesson(intent, request) -> Lesson`, `generate_quiz(...)`, `grade_answer(...)` |
| **B3 Visuals** | `app/visuals/{router,claude_svg,replicate_raster,cache,svg_sanitize}.py` | `ensure_visual(spec) -> VisualAsset` |
| **B4 Pedagogy/gamification services** | `app/services/{srs_service,mastery,leveling,gamification,badges,interleave}.py`, `app/data/badges.yaml` | the service signatures documented in §7 |
| **F1 Design system / shell** | `src/components/{common,layout}/*`, `src/composables/{useReducedMotion,useCelebration}.ts`, `src/locales/*` | design tokens already in `src/style/` |
| **F2 Question components** | `src/components/questions/*`, `src/components/content/{SafeContent,LessonSection,MathBlock}.vue`, `src/lib/safeContent.ts` | `AnswerEvent` contract in `src/types/question.ts` |
| **F3 Views + flows** | `src/views/*` (non-admin), store bodies, `src/composables/{useGeneration,useApi}.ts` | store interfaces + `src/lib/api.ts` |
| **F4 Gamification UI** | `src/components/gamification/*` | gamification API responses |
| **F5 Admin** | `src/views/admin/*` | admin API |

## 7. Service interface contract (B4 — frozen signatures)

```python
# app/services/srs_service.py
def new_card() -> dict                                   # py-fsrs Card.to_json()
def review(card_json: str, rating: int, now: datetime) -> tuple[dict, datetime]   # -> (new card_json, due)
def derive_rating(is_correct: bool, used_hint: bool, latency_ms: int|None, item_type: str) -> int

# app/services/mastery.py
def concept_mastery(cards: list[CardView], *, correct_days: int) -> float          # see decision #5
def node_state(mastery: float, prereqs_met: bool, decay_due_at: datetime|None, now: datetime) -> str

# app/services/leveling.py  (pure)
def xp_total_for_level(level: int) -> int          # round(100 * level**1.5)
def level_from_xp(total_xp: int) -> int
def xp_to_next(total_xp: int) -> int
def level_progress_pct(total_xp: int) -> float
def item_xp(item_difficulty: int, mastery_before: float, *, base: int = BASE_ITEM_XP) -> int  # round(base*diff/3*(1-mastery))
def combo_multiplier(consecutive_first_try: int) -> float   # pure/sync; 1.0 → 2.0 cap at 8

# app/services/gamification.py  (async, DB-touching)
async def grade_and_reward(db, profile, item, answer, attempt_id) -> GradeResult   # orchestrates srs+mastery+xp+streak+badges
async def finalize_attempt(db, profile, attempt_id) -> ResultsSummary              # end-of-quiz score/accuracy/mastery-delta + streak
async def settle_streak(db, profile, now) -> StreakInfo                            # once per request that finished something (§4 #14); silent rest-day/freeze/repair forgiveness

# app/services/badges.py
async def evaluate_badges(db, profile, event) -> list[BadgeAward]
```

## 8. Build order

1. **Spine** (this freeze + scaffold): contracts, models, schemas, config, routes calling service stubs,
   frontend shell + types + tokens, Docker, env. *(Claude main, sequential.)*
2. **Module bodies** in parallel against the spine. *(Agents.)*
3. **Adversarial review + integration**, then run end-to-end (backend pytest + uvicorn, frontend vite build),
   fix until green. *(Workflow + Claude main.)*

## 9. Key risks to actively guard (from design)

Prompt-injection→child-safety breakout (one-way flow + deterministic validate + red-team corpus in CI);
XSS via LLM/SVG output (dual sanitize + CSP); cost blow-up (verify cache hits, pin megapixels=1, asset cache);
prompt-cache silent misses (assert byte-identical prefix in tests); FSRS/mastery drift (lock formula + fixture);
SQLite write contention (WAL + INSERT OR IGNORE + funnel writes + 30 s busy_timeout; **never await a
model/Replicate call while the session holds an uncommitted write** — make the content first, then write
it in one short burst; `test_generation_never_holds_the_write_lock_during_an_llm_call` guards it). The
connection pool is shared by everyone: a long wait (model call, picture, open SSE stream) must not hold a
pooled connection either — end the transaction first, and streaming routes take no request-scoped session.
Deploys: `GET /api/v1/health` reports `active_generations`; `infra/scripts/update.sh` waits for 0, gates on
health, and rolls back to the previous images on failure.
