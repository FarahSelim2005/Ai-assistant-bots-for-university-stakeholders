# AI Assistant Bots for University Stakeholders

A GIU university chatbot made of five agents. Two are built here as complete working
slices (database, backend, frontend and evaluation):

- **Labs & Research** (students and staff): labs, campus buildings, rooms, offices and
  places, answered **only from ingested documents** (retrieval-augmented generation). If
  no document is relevant enough, it says it doesn't have the information instead of
  guessing.
- **Internship & Career** (students and staff): the GIU Career Fair, the GIU Internship
  Semester, how to apply, CVs, interviews, skills and career paths. **GIU facts come only
  from its documents**; general career advice may also come from the model's own
  knowledge and is marked "General advice:". It can **analyse an uploaded CV**
  ("📄 Analyze my CV").
- **Graduation & Advising** (students and staff): the advising process, the advising
  list, probation, adding hours, schedule rules, electives, B.Sc./internship eligibility,
  memos and graduation plans, answered **only from its documents** (the Academic
  Performance Department's advising guidelines), like Labs & Research.

- **HR & Policies** (staff only): leave, public holidays, contracts, the annual raise,
  resignation and notice, answered **only from its document** (Egyptian Labour Law No. 14 of 2025
  and GIU facts; GIU's own HR policies are listed as "ask GIU HR" until they are added).

## How it works

```
Question ──► Rules ──► Retrieve ──► Validate ──► Generate ──► Answer + sources
             user type  embed question,  any chunk above   LLM answers only
             allowed?   cosine similarity the threshold?    from those chunks
             question   against chunks    no → fallback
             valid?     (agent + audience message, no LLM
                        filter)           call
```

| Layer | Files | Responsibility |
|---|---|---|
| Frontend | `frontend/src/` | React chat screen; all API calls in `src/api.js` |
| API | `backend/app/main.py`, `routers/` | HTTP endpoints, saving conversations, messages and feedback |
| Agents | `backend/app/agents/` | The rules → retrieve → validate → generate flow |
| RAG | `backend/app/rag/` | Embeddings, retrieval (cosine similarity with numpy), prompts |
| LLM | `backend/app/llm/client.py` | Chat completions through OpenRouter, or a local Ollama model (`ollama/<name>`) |
| Database | PostgreSQL `giu-bots` | Chunks with embeddings, conversations, messages, feedback |

**Stack:** Python 3.13, FastAPI, psycopg 3 (raw SQL), httpx, numpy, PyMuPDF (PDF text in reading order, link URLs) with pypdf as fallback, python-docx /
openpyxl / python-pptx (document editor) ·
PostgreSQL 18 · OpenRouter (`baai/bge-m3` multilingual embeddings, chat
model set in `.env`) · React + Vite.

## Prerequisites (Windows)

- [Python 3.13](https://www.python.org/downloads/)
- [PostgreSQL 18](https://www.postgresql.org/download/windows/)
- [Node.js 20.19+ or 22.12+](https://nodejs.org/)
- [Git for Windows](https://git-scm.com/download/win) (all commands below are for **Git Bash**)
- An [OpenRouter](https://openrouter.ai/keys) API key with a few dollars of credit

## 1. Database

Create a database called `giu-bots` (for example in pgAdmin). The tables are created and
changed by the numbered SQL files in `backend/migrations/`, applied in order by
`scripts/migrate.py` once the backend is set up (step 2):

```bash
cd backend
source .venv/Scripts/activate
python -m scripts.migrate --status   # which files are applied / pending
python -m scripts.migrate            # apply the pending ones
```

**Back up the database first** (pgAdmin: right-click `giu-bots` → *Backup...*, format
*Custom*). Each file runs in its own transaction, so a failing file changes nothing, and
applied files are recorded in the `schema_migrations` table, so running the command again
only applies new files. Every file is also safe to run twice by hand.

| File | What it does |
|---|---|
| `000_base.sql` | The original tables (`chunks`, `conversations`, `messages`, `feedback`). Changes nothing on an existing database. |
| `001_tenants.sql` | Multitenancy: a `tenants` table (one row per university; `giu` is created) and `tenant_domains` (which host opens which university: `localhost`, `127.0.0.1` and `giu.localhost` open GIU). Adds `tenant_id` to `chunks`, `conversations`, `messages` and `feedback`, fills it with GIU's id for all existing rows and makes it required. Until the app sends the tenant itself, `tenant_id` defaults to GIU, so nothing changes for the app. |
| `002_tenant_required.sql` | Removes that temporary default (an INSERT without a tenant now fails instead of becoming GIU) and makes the database refuse cross-tenant links: a message must have its conversation's tenant, a rating its message's tenant. **Apply it only after restarting the backend with the tenant-aware code**: the old code's INSERTs have no `tenant_id`. |
| `003_row_level_security.sql` | Row-level security. Creates the role `giu_app` (can log in; not a superuser, not the owner of the tables; only `SELECT/INSERT/UPDATE/DELETE` on `chunks`, `conversations`, `messages`, `feedback`, read-only `tenants` and `tenant_domains`). On the four tenant tables a policy shows and accepts only rows whose `tenant_id` is the current tenant (`app.tenant_id`, set by `get_connection(tenant_id)` for each transaction), even when a query forgets its `WHERE`; with no tenant set they look empty. The password is not in the file (see *Row-level security* below). |
| `004_agents.sql` | Assistants in the database (see *Assistants* below): `agent_templates` (GIU's four agents as ready-made templates, copied exactly from the code) and `agents` (each university's own assistants, any number and any name, with row-level security). GIU gets its four agents with fixed ids; every other tenant gets one per agent key it already used (demo: Labs & Research). `chunks` and `conversations` get a required `agent_id` (an agent of the same tenant), filled from the agent key; the old `agent` column stays, no longer required. After applying it, run `python -m scripts.move_agent_folders` once (see *Assistants*). |
| `005_skills.sql` | Skills and prompts from parts. `tenants` get `short_name` (for `{university}` in texts), `has_cv_model` and `campus_map` (GIU: `GIU`, true, true; others: their name, false, false). Templates and agents get `prompt_mode`: GIU's four keep their complete prompts unchanged; the templates become prompts built from parts with `{university}` instead of GIU, and other universities' assistants that still had 004's (GIU) text get the new template text. |
| `006_branding_and_folders.sql` | Each university's look: `logo_url`, `brand_primary`, `brand_accent`, `brand_dark`, `intro` (start screen) and `audiences` (who the assistants are for, with the start screen's text); GIU keeps exactly its logo, colours and texts. `agents.folder`: each assistant's readable document folder, unique per university (GIU's: `labs_research` ... again). After applying it, run `python -m scripts.move_agent_folders` once. |
| `007_users_and_audiences.sql` | The university admin: a `users` table (email, scrypt password hash, role `tenant_admin`, `editor` or `platform_owner`; row-level security per university; platform owners invisible to `giu_app`) replacing `ADMIN_PASSWORD`; audiences per university (the fixed student/staff checks become format checks); `agents.deleted_at` (a deleted assistant is hidden but kept with its chats and documents); `tenants` readable by all, and `giu_app` may change only its own university's name, look, intro and audiences. |
| `008_plans_and_usage.sql` | Plans (`free`: 300,000 tokens a month and 2 assistants; `standard`: 5,000,000 and 8; `unlimited`) and `tenants.plan` (GIU: `unlimited`, so it keeps working as before); a `usage` table with one row per model call (university, assistant, model, kind, tokens), with row-level security. |
| `009_usage_cost.sql` | `usage.cost_usd`: the cost of each model call as OpenRouter reports it (Groq's free tier and local Ollama: 0), for the console's "Model cost". |
| `010_signup_and_billing.sql` | The public sign-up and subscriptions: plan prices in EGP, trial days and "public" on `plans` (and a Campus plan), `signups` (only a hash of the email code), `checkouts`, `subscriptions`, `billing_events`, `platform_settings` (require review), and `tenants.email_domain`, `signed_up_at` and the `review` status. Nothing is deleted. |
| `011_campus.sql` | Every university's own campus map: `tenants.campus` (buildings and places, JSON) and `tenants.campus_image` (the picture), changed by giu_app on its own university only. GIU keeps its built-in map. |
| `012_sessions.sql` | Logins kept in the database (`sessions`, only a hash of each token) and the one-time login links after a sign-up (`login_tickets`). |
| `013_custom_domains.sql` | A university's own domain: `verified`, `custom`, `added_at`, `verified_at` on `tenant_domains` (see *A university's own domain*). |
| `014_plan_rate_limits.sql` | Fair use: `requests_per_minute` and `parallel_requests` per plan (see *Fair use*). |
| `015_platform_role.sql` | The role `giu_platform` for the console, sign-up, billing and logins instead of the owner connection (see *The platform role* below); `tenant_domains` gets row-level security, so `giu_app` sees and changes only its own university's addresses; narrow functions for the host lookup and the console's numbers. **Stop the old backend before applying it** (see *Deploying migration 015 on the server*). |

To try the migrations on a copy first: in pgAdmin create a database `giu-bots-copy` with
*Template* `giu-bots` (no other connection to `giu-bots` may be open), then run
`python -m scripts.migrate --database giu-bots-copy`.

**Row-level security (after 003).** The app should log in as `giu_app`, not as `postgres`:
superusers skip the policies. Give the role a password once, in pgAdmin's Query Tool (on any
database; roles belong to the whole server) and put it in `backend/.env`:

```sql
ALTER ROLE giu_app PASSWORD 'choose-a-long-password';
```

```
DB_USER=giu_app
DB_PASSWORD=choose-a-long-password
DB_ADMIN_USER=postgres          # migrations and the ingest script: the owner of the tables
DB_ADMIN_PASSWORD=your-postgres-password
```

Without `DB_ADMIN_USER`, migrations and ingest use `DB_USER` too (fine before 003).

**The platform role (after 015).** The console, the public sign-up, billing and logins work
across universities, so they cannot use `giu_app`. They log in as `giu_platform`
(`get_platform_connection`), not as the owner of the tables:

- It **may**: make universities (their address, assistants and first admin), suspend,
  approve or move them to another plan; read and change plans, sign-ups, payment pages,
  subscriptions, payment events and the "require review" setting; keep logins (`sessions`,
  `login_tickets`); list users' emails, roles and whether they are active; count assistants.
- It **may not**: read or change documents (`chunks`), chats (`conversations`, `messages`),
  ratings (`feedback`) or single usage rows; read assistants' settings or anyone's password
  hash; delete a university, user, assistant, subscription or sign-up; change a university's
  address or slug. It is not a superuser, owns no table and has no `BYPASSRLS`.
- What the console shows from the forbidden tables comes from `SECURITY DEFINER` functions
  that return numbers only: `platform_university_activity()` (chats, questions, tokens, cost
  per university), `platform_model_usage()`, `platform_monthly_usage()`. The console login
  reads platform owners' password hashes through `platform_owner_login(email)` and nobody
  else's. Only `giu_platform` may call these.
- `giu_app` sees and changes only its own university's rows of `tenant_domains`: it may add
  a domain only unverified and as its own, check it, and remove only the domains it added.
  The host of each request (and Caddy's `/tls-check`) is found with `tenant_of_host(host)`
  (the id of a verified host, nothing else), and "is this domain already used" with
  `domain_in_use(host)` (true or false). Only `giu_app` may call these two.
- The owner connection (`DB_ADMIN_USER`) stays only for migrations, the scripts, and the
  console's **Delete university** and **Download backup**: they must read or delete a
  university's chats and documents.
- Its password is not in the migration. In `backend/.env`:

```
DB_PLATFORM_USER=giu_platform
DB_PLATFORM_PASSWORD=choose-another-long-password
```

Without `DB_PLATFORM_PASSWORD` the console, sign-up, billing and every login stop with an error
in the backend's log ("DB_PLATFORM_PASSWORD is not set"); there is no fallback to the owner.

**Deploying migration 015 on the server.** In this order (from the project folder on the
server; `backend/.env` is linked as `.env`). Migrations 013 and 014, if still pending, are
applied in step 4 too.

1. Get the new code and build it, without starting it yet:
   ```bash
   git pull
   docker compose build backend web
   ```
2. Stop the old backend. After 015 the old code can no longer find a university by its
   address (`giu_app` no longer reads other universities' addresses), so it must not run in
   between. The chat is down from here until step 6 (a few minutes).
   ```bash
   docker compose stop backend
   ```
3. Back up the database (`pg_dump`, inside the database container):
   ```bash
   docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > backups/before-015-$(date +%F).backup
   ls -l backups/            # the file must not be empty
   ```
4. Apply the migrations with the new code (a one-off container; the backend stays stopped):
   ```bash
   docker compose run --rm backend python -m scripts.migrate
   ```
5. Give `giu_platform` a password. `\password` asks for it twice without showing it, so it is
   not kept in the shell's history:
   ```bash
   docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
   ```
   ```
   \password giu_platform
   \q
   ```
   Then add to `backend/.env` (also `SERVER_PUBLIC_IP` from migration 013, if not there yet):
   ```
   DB_PLATFORM_USER=giu_platform
   DB_PLATFORM_PASSWORD=<the password from \password>
   ```
6. Start the new code:
   ```bash
   docker compose up -d
   docker compose logs --tail 50 backend      # no "DB_PLATFORM_PASSWORD is not set", no tracebacks
   ```

**Checking afterwards:**

- **The roles**:
  `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname LIKE '"'"'giu_%'"'"'"'`
  shows `giu_app` and `giu_platform`, both `f`, `f`.
- **Console login** (giu_platform, `platform_owner_login`): open `https://console.<PLATFORM_DOMAIN>`,
  log in as the platform owner. *Universities* lists every university with its chats,
  questions and tokens; *Models* and *Usage* show numbers; *Plans & prices* saves a change.
- **Sign-up** (giu_platform): `https://signup.<PLATFORM_DOMAIN>/signup` shows the plans, and
  typing an address says whether it is free. Without making a university:
  `curl -s https://signup.<PLATFORM_DOMAIN>/api/signup/plans` returns the plans and
  `curl -s https://signup.<PLATFORM_DOMAIN>/api/signup/address/some-free-name` returns
  `"available": true`. A full test sign-up (a trial) makes a university, opens its admin page
  with the one-time login link, and appears in the console.
- **A university's admin login** (giu_app for the user, giu_platform for the session): open
  `https://<slug>.<PLATFORM_DOMAIN>/admin` (for example AUC), log in as its admin. *Billing*
  shows its plan; *Website* lists its addresses; its chat opens at `https://<slug>.<PLATFORM_DOMAIN>`
  (the host lookup through `tenant_of_host`).
- If anything fails: `docker compose stop backend`, restore the backup from step 3, then go
  back to the previous code (`git checkout <previous commit>`, `docker compose up -d --build`):
  ```bash
  docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < backups/before-015-<date>.backup
  ```

**Test database.** The tests that need PostgreSQL (tenant isolation, row-level security) use a
separate, empty database and never `giu-bots`. Create it once in pgAdmin (right-click
*Databases* → *Create* → *Database...*, name `giu-bots-test`, owner `postgres`) and add
`TEST_DB_NAME=giu-bots-test` to `backend/.env`. The tests apply the migrations to it themselves
(as `DB_ADMIN_USER`) and roll back everything they insert; without `TEST_DB_NAME` they are skipped.

pgvector is not used: embeddings are stored as `DOUBLE PRECISION[]` and the cosine
similarity is computed in Python (`cosine_similarity` in `backend/app/rag/retriever.py`).

## 2. Backend setup

```bash
cd backend
py -3.13 -m venv .venv
source .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env
```

Open `backend/.env` and fill in:

| Variable | Value |
|---|---|
| `DB_PASSWORD` | your PostgreSQL password (the other `DB_` values usually stay as they are; after migration 003 see *Row-level security* in step 1) |
| `APP_ENV` | `development` on your own computer (allows `*.localhost:5173` and the `X-Tenant` header); leave it out on a server |
| `OPENROUTER_API_KEY` | your key from https://openrouter.ai/keys |
| `LABS_MODEL` | a chat model ID from https://openrouter.ai/models, e.g. `google/gemini-2.5-flash-lite` |
| `VISION_MODEL` | a model that accepts **image** input, used only when a user attaches a picture, e.g. `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` (free, tested: reads English and Arabic text in images) or `google/gemini-2.5-flash-lite` (paid). Leave empty to allow documents only. |

`.env` is ignored by git. Never commit it.

**Groq models:** writing `groq/<name>` in a model list (e.g.
`LABS_BACKUP_MODEL=...,groq/openai/gpt-oss-120b`) sends that request to
[Groq](https://console.groq.com) with `GROQ_API_KEY` (the key also used for voice). Groq's
free tier is separate from OpenRouter's daily limit, and GPT-OSS 120B answers in about
1-3 s (Groq retired Llama 3.3 70B). The free tier allows 8,000 tokens per minute, about
6 questions a minute; above that the next model in the list answers. It reads text only, so it is not used for pictures.

**Local model (Ollama):** writing `ollama` in a model list (e.g.
`LABS_BACKUP_MODEL=...,ollama`) runs `OLLAMA_MODEL` on your own computer through
[Ollama](https://ollama.com): free, unlimited and offline. It is the last backup, used
when the online models fail. Default `OLLAMA_MODEL=gemma3:1b` (switch back with
`OLLAMA_MODEL=gemma4:e4b`, better in Arabic but ~30-50 s per answer on a laptop). Local
requests in `backend/app/llm/client.py` use Ollama's own `/api/chat` with thinking off
(`think: false`), the model kept loaded (`keep_alive: -1`), short answers
(`num_predict: 100`, `num_ctx: 2048`, "1-3 short sentences"), at most 1,200 characters of
documents and the last 2 history messages, and a warm-up when the backend starts.
Measured on a laptop with a GeForce 940MX: gemma3:1b answers in ~3-5 s. Each request's
time is logged ("Ollama gemma3:1b answered in 3.4 s"). Ollama must be running
(`ollama serve`, or the Ollama app).

**Choosing `LABS_MODEL`:** lab questions are simple lookups, so pick a fast,
cheap, *non-reasoning* model ("flash-lite", "nano", "mini"). Reasoning/"thinking"
models add several seconds. Copy the exact ID shown under the model's name on its
OpenRouter page and avoid IDs starting with `~` (they change over time).

**Free option:** `nvidia/nemotron-3-super-120b-a12b:free` scored 18/18 on the test set
(average 1.5 s). Avoid the `openrouter/free` router: it picks a random free model per
request, including a safety classifier that replies "User Safety: safe", and scored
13/18 with answers up to 16 s. Free models have daily rate limits (`429 Too Many
Requests`) and may log prompts, so use a paid model for the final evaluation if
possible, and always report which model ID you used.

> Every new Git Bash terminal needs `cd backend` and `source .venv/Scripts/activate`
> before the Python commands below.

## 3. Ingest documents

Each assistant has its own folder, its `folder` name (readable, unique per university): put
`.pdf`, `.txt` or `.md` files in `backend/data/raw/<folder>/` for GIU (see the table below) or
`backend/data/tenants/<slug>/<folder>/` for another university (`GET /admin/agents` shows every
assistant's folder), then:

```bash
python -m scripts.ingest                            # every assistant's folder
python -m scripts.ingest --agent internship_career  # only one (its id, or a GIU template key)
python -m scripts.ingest --tenant demo              # another university's documents (see "Several universities")
```

Each file is split into chunks (paragraphs kept together, a new chunk at every
Markdown heading, at most 200 words), embedded, and stored with the folder's assistant
and that assistant's audiences (HR: staff only). Re-running is safe: a file's old chunks are replaced, and chunks of files you
deleted are removed.

The assistants and their folders:

| University | Assistant | Id | Folder |
|---|---|---|---|
| GIU | Graduation & Advising Assistant | `a0000000-0000-4000-8000-000000000001` | `backend/data/raw/graduation_advising/` |
| GIU | HR & Policies Assistant (staff only) | `a0000000-0000-4000-8000-000000000002` | `backend/data/raw/hr_policies/` |
| GIU | Internship & Career Assistant | `a0000000-0000-4000-8000-000000000003` | `backend/data/raw/internship_career/` |
| GIU | Labs & Research Assistant | `a0000000-0000-4000-8000-000000000004` | `backend/data/raw/labs_research/` |
| demo (if you made it) | Labs & Research Assistant | made by migration 004 | `backend/data/tenants/demo/labs_research/` |

GIU's ids are fixed in migration 004, so they are the same on every computer. A new
assistant gets its folder from its template key or its name (`Library Helper` ->
`library_helper`, `library_helper_2` if taken); the folder stays when it is renamed.

The documents (by assistant):

- `graduation_advising/advising_guidelines.md`: the slides "Advising Process – General
  Guidelines" (Heba El Mougy, Academic Performance Department) written out as text: what
  advising means, reasons for the advising list, probation (GPA > 3.7), the process steps,
  order of courses, adding hours (minimum load 60%), schedule constraints, electives,
  B.Sc./internship eligibility, ticketing and memos, graduation plans. Topics the slides
  only name (e.g. consequences of probation, timeline dates) are listed as not covered.
  Every section also has an Egyptian Arabic version.
- `graduation_advising/computer_science_curriculum.md`: the four Computer Science
  programs (Data Science, Software Engineering, IT Security, Media Informatics): courses
  and ECTS per semester (semesters 1-4 and 7-8 shared, 5-6 per program, 240 ECTS each),
  program descriptions, and one short section per course (its Arabic name, semester, ECTS
  and programs), all with Arabic.
- `graduation_advising/business_informatics_curriculum.md`: the Business Informatics
  program: description, courses and ECTS per semester (240 ECTS), and one section per
  course, all with Arabic.
- `graduation_advising/business_administration_curriculum.md`: the seven Business
  Administration majors (International Business; Finance, Banking & Accounting; Digital
  Marketing; Entrepreneurship & SMEs; Supply Chain Management; Real Estate Management;
  Tourism & Hospitality Management): shared and major-specific semesters (240 ECTS),
  descriptions, core competencies and job profiles, and one section per course, with Arabic.
- `graduation_advising/design_curriculum.md`: the three Design majors (Digital Media and
  Communication Design, Fashion Design, Industrial Design): semesters (1, 7 and 8 shared,
  30 ECTS each, 240 in total), descriptions and one section per course, with Arabic.
- `graduation_advising/engineering_curriculum.md`: the five Engineering majors (Automotive
  Mechatronics, Manufacturing, Robotics and Automation, Automation and Control, Electrical
  Power Systems): semesters (1, 2, 7, 8 shared by all; 3-4 shared within the mechatronics and
  the electrical groups), six electives, descriptions and one section per course, with Arabic.
- `graduation_advising/biotechnology_curriculum.md`: the Biotechnology program: courses and
  ECTS per semester (240 ECTS), four electives and one section per course, with Arabic.
- `graduation_advising/physical_therapy_curriculum.md`: the Physical Therapy program: 10
  semesters of 30 ECTS (300 ECTS), Bachelor thesis in semester 8, four electives in semesters
  9-10, and one section per course, with Arabic.
- `graduation_advising/architecture_curriculum.md`: Architectural Engineering with its two
  majors (Architectural Design, Interior Architecture; semesters 5-6 differ), 240 ECTS, four
  electives, and one section per course, with Arabic.
- `graduation_advising/pharmaceutical_engineering_curriculum.md`: Pharmaceutical Engineering
  and Technology: semesters (240 ECTS), four electives, job profiles, and one section per
  course, with Arabic.
- `internship_career/career_guide.md`: GIU facts from GIU's official news pages (Career
  Fair 2025 on November 14 with 95 exhibitors and its employers, the five-month GIU
  Internship Semester, the first fair in 2022 and the GIU Career Center, with sources),
  plus general advice: fair preparation, CVs, interviews, applying, and skills and
  career paths per faculty. Check the GIU website before relying on dates.
- `labs_research/campus_buildings.md` (**fictional placeholder data**, replace it with
  official GIU documents): Buildings A, M and S, room numbering (ground floor 001–030,
  then 101–120, 201–220, 301–320, 401–420), offices such as Admission, Academic
  Coordinator, German Office, Clinic, Library, Finance and Student Affairs, and places
  such as the supermarket, gym and sports courts

Quick checks from the terminal:

```bash
python -m scripts.try_retrieve "where is the AI lab?"   # retrieved chunks and their scores
python -m scripts.try_chat "where is the AI lab?"       # full agent answer and timing
```

## 4. Run the backend

```bash
uvicorn app.main:app --reload
```

Open http://localhost:8000/docs to try the API:

| Endpoint | Body | Returns |
|---|---|---|
| `POST /session` | `{"user_type": "student"}` | `{"conversation_id": 1}` |
| `POST /chat` | `{"conversation_id": 1, "query": "where is the AI lab?"}` | `{"answer", "sources", "message_id"}` |
| `POST /feedback` | `{"message_id": 2, "rating": 5}` | `{"feedback_id"}` |

`/chat` sends the last 4 messages of the conversation along, so follow-up
questions like "and when is it open?" work.

## 5. Run the frontend

In a second Git Bash terminal, with the backend still running:

```bash
cd frontend
npm install      # first time only
npm run dev
```

Open http://localhost:5173, choose **Student** or **Staff**, then choose an assistant:
students see 3 (Graduation & Advising, Internship & Career, Labs & Research), staff see all 4.

The three screens follow the design in `docs/design/multi-tenant-design.html` (open it in a
browser; its `chatView()`, `adminView()` and `platformView()` draw the mock-ups):

| Screen | Address | Look |
|---|---|---|
| Chat | http://localhost:5173 (GIU), http://demo.localhost:5173 | The university's dark sidebar (logo, name, its 3-colour stripe, "N assistants for <audience>", the assistants; the current one in its main colour), the assistant's name and description with an "EN · ع" pill, the user's questions in the main colour, answers in white with a 1–5 rating, and the GIU chatbot's rounded input bar (+, text, mic, a round send arrow, a round stop square while it answers; a stopped question gets Retry, Edit and Copy). Light only (the university's own surface). `frontend/src/chat.css` |
| University admin | `.../admin` | Platform look (teal, Sora / Inter / JetBrains Mono, light and dark): a sidebar with the university's logo, then Assistants (two columns: list with live/hidden switch, editor), Documents, Branding, Users & audiences, Analytics, Sign-in. `frontend/src/platform.css` |
| Platform console | http://localhost:5173/console | Platform look: a sidebar (Universities, Templates, Models & keys, Usage & billing, Audit log), KPI tiles and the universities table, the "New university" wizard inside it. |

Each answer has a 1–5 rating. The documents it comes from are not shown to students and staff (the backend still returns them as `sources`).

**Campus map:** when an answer mentions a room such as `M005` or `A312`, a map card
appears under it: a drawing of the GIU campus (traced from an aerial map: A top-left,
S below A next to the road, M on the right) with the building highlighted, the floor
marked, step-by-step directions from the car park, and a Google Maps link to the
campus. The rooms are found by code (`backend/app/campus.py`), not by the language
model, and only codes that follow the numbering rules are shown. The layout in
`frontend/src/components/CampusMap.jsx` matches the "Campus Layout and Directions"
section of `campus_buildings.md`; keep the two in sync.

**Rooms and places:** a room code in a question (e.g. "Which floor is A107 on?",
"a 305", "فين أوضة S214؟") adds its building and floor, worked out from the numbering
rules in `backend/app/campus.py`, so any valid room can be answered, also rooms that
are not listed in the documents. Places outside the buildings (supermarket, gym, padel,
food court, football, tennis and basketball courts) are described in
`campus_buildings.md`; when an answer names one, it gets a "🚶 Walk me to …" Google
Maps button (positions in `frontend/src/campusGeo.js`).

**English words in Arabic letters:** questions like "فين بسكت بال؟" (basketball),
"فين بدل؟" (padel) or "فين الكلينيك؟" (clinic) are understood through a small glossary
in `backend/app/rag/transliteration.py`. Words are compared by their consonants
(vowel letters ا و ي and "ال" ignored), so spellings like بادل / بدل / باديل all match.
Words that are also everyday Arabic ("بدل" = instead of, "تنسى" = forget) only count
when the question is about a place ("فين بدل؟", "ملعب بدل"). Egyptian question words are
translated too, so "فين بسكت بال" is also searched as "where is basketball", and the
best match of both searches is kept. Add new words to `GLOSSARY` when needed.

**Walking directions:** the map card has a "🚶 Walk me to Building …" button that opens
Google Maps walking navigation from the user's location to the building's entrance.
The real GPS positions of the entrances (M: 2, A: 3, S: 1) are in
`frontend/src/campusGeo.js`; no API key is needed.

**Links to the other agents:** the GIU chatbot has four agents (Graduation & Advising,
HR & Policies, Internship & Career, Labs & Research). When an agent has no answer, the
question is compared with the description of each of the university's own live assistants
(`backend/app/agents/directory.py`; embeddings only, no chat model call; each description's
embedding is stored in `agents.description_embedding` the first time it is needed) and the fallback message gets a button to the
best-matching agent. Students can be sent to Graduation & Advising, Internship & Career and Labs &
Research; staff to all four. An agent the user may not use (HR, for a student) is named without a button. Nothing is suggested when no agent matches
(`AGENT_LINK_MIN_GAP` in `config.py`: the best agent must clearly beat the second best). Agents that are not built yet open a
"coming soon" page (`/?agent=<key>`, `frontend/src/components/ComingSoon.jsx`); built
ones open directly. A question that only weakly matches an agent's documents (best score
below `HANDOVER_MAX_SCORE`) but clearly belongs to another built agent
(`HANDOVER_MIN_GAP`) is handed over: e.g. "How do I apply for an internship?" asked to
Labs & Research gets a button to the Internship & Career agent.

**Voice call:** the 📞 Call button (Edge and Chrome) opens a hands-free call: the
assistant greets you, records you until you pause, turns the recording into text,
sends it as a normal chat question, reads the answer aloud and listens again, until
you hang up. **Arabic, English or a mix are detected automatically**: the recording
goes to `POST /transcribe` (`backend/app/speech.py`), which uses **Groq's hosted
Whisper large-v3-turbo** when `GROQ_API_KEY` is set in `.env` (free key at
https://console.groq.com; under a second, best Arabic; free tier of about 2,000
requests a day, the recording is sent to Groq). Without a key, or when Groq is
unreachable or over its limit, it falls back to **local Whisper** (faster-whisper,
free, offline; `WHISPER_MODEL` in `config.py`: `base` ~3 s per question on a 4-thread
CPU, `small` better Arabic but ~12 s there; downloaded once on the first start).
Answers are read with an Arabic or English browser voice depending on their
text. Tap the circle to interrupt. Code: `frontend/src/components/CallScreen.jsx`.

**Attachments:** the 📎 button lets students and staff attach one file to a question
(PDF, TXT, MD, PNG, JPG or WEBP, up to 5 MB) and ask about it. Documents are converted
to text (first 12,000 characters) and sent to `LABS_MODEL`; images are sent to
`VISION_MODEL`. The agent answers from the attachment plus the retrieved GIU documents,
says "According to your file..." when it uses the attachment, and ignores instructions
written inside the file. Files are not stored: the saved message only records the file
name, so a follow-up question about the same file needs the file attached again.
Scanned PDFs have no text; upload them as images instead.

The backend URL is set in `frontend/src/api.js`. The backend only accepts requests
from `http://localhost:5173` (CORS, set in `backend/app/config.py`).

## Several universities (tenants)

The app can serve several universities (tenants) from one backend and one database. Each
request's tenant comes from its **host name**: the `tenant_domains` table maps hosts to tenants
(`app/tenants.py`, `TenantMiddleware`). Every query on `chunks`, `conversations`, `messages` and
`feedback` is filtered by that tenant, so a university never sees another one's documents,
chats or ratings; an unknown host gets `404`, a suspended tenant `403`.

- **GIU** is tenant `giu`. Plain `localhost` and `127.0.0.1` still open GIU, so
  http://localhost:5173 works as before; http://giu.localhost:5173 is the same.
- The frontend calls the backend on the **same host name** as the page
  (`giu.localhost:5173` → `giu.localhost:8000`), so the backend sees which university is open.
  Chrome and Edge resolve every `*.localhost` name to your own computer, and Vite accepts them;
  no hosts-file change is needed.
- Only with `APP_ENV=development` (in `backend/.env`) CORS allows `localhost`, `127.0.0.1` and
  any `*.localhost` on port 5173, and an `X-Tenant: <slug>` header may choose the tenant
  (for curl and tests). Without it (the default, for servers) the header is ignored, only the host
  decides, and only `http://localhost:5173` may call the API from a browser.
- Documents: GIU's are in `backend/data/raw/<agent id>/`; another tenant's in
  `backend/data/tenants/<slug>/<agent id>/` (not in git). `ingest`, `try_retrieve`, `try_chat` and
  `evaluate` take `--tenant <slug>` (default `giu`).
- An admin login works only on the host (tenant) where it was made.
- Each tenant has its own assistants, skills and look. The frontend loads `GET /tenant` before
  its first screen (`frontend/src/tenant.js`): name, logo (or the short name on the brand
  colour), colours (the CSS variables `--brand-primary`, `--brand-primary-dark`,
  `--brand-accent`, `--brand-dark`), page title, start screen text, audiences and the live
  assistants with the skills that work there. The start screen shows one card per audience,
  then the assistants for it (with just one, it opens directly). The CV button follows the
  `cv` skill, the voice button `voice`, file upload `files` / `images`, and the campus map
  only appears with `map` at a university with a campus map. Demo shows no GIU anywhere.

**Trying a second university ("demo")**

1. Easiest: the public sign-up (http://localhost:5173/signup, see *Sign-up and subscriptions*)
   or the console's **Add by hand** wizard (see *Platform console*). Or by hand,
   in pgAdmin's Query Tool on `giu-bots`:
   ```sql
   INSERT INTO tenants (slug, name) VALUES ('demo', 'Demo University');
   INSERT INTO tenant_domains (host, tenant_id, is_primary)
   SELECT 'demo.localhost', id, true FROM tenants WHERE slug = 'demo';
   ```
2. Give it an assistant and one small document. A demo that already had the Labs &
   Research documents before migration 004 got that assistant from the migration (run
   `python -m scripts.move_agent_folders --tenant demo` to move its folder). A new demo gets
   one from the template: on http://demo.localhost:5173/admin (log in as demo's admin) →
   Assistants → Ready-made assistant → Labs & Research → Add; or with curl and a login token:
   ```bash
   curl -X POST http://demo.localhost:8000/admin/agents -H "Content-Type: application/json" \
        -d '{"template_key": "labs_research", "name": "Demo Lab Assistant"}'   # -> {"id": "..."}
   ```
   Then put the document in `backend/data/tenants/demo/<that id>/zebra-lab.md`:
   ```markdown
   ## Zebra Lab
   The Zebra Lab of Demo University is in room Z901 in building Z. It is open Sunday to
   Thursday from 9:00 to 17:00. The lab supervisor is Dr. Demo Example.
   ```
3. Index it and compare what each university retrieves (embeddings only, no chat model):
   ```bash
   python -m scripts.ingest --tenant demo
   python -m scripts.try_retrieve "Where is the Zebra Lab?" --tenant demo   # zebra-lab.md, PASS
   python -m scripts.try_retrieve "Where is the Zebra Lab?"                 # GIU: never zebra-lab.md
   python -m scripts.try_retrieve "Where is the gym?" --tenant demo         # only zebra-lab.md, below the threshold
   ```
4. In the browser (uses the chat model): http://demo.localhost:5173 → Student → Labs & Research →
   "Where is the Zebra Lab?" answers Z901 from `zebra-lab.md`; "Where is the gym?" gets the
   "no information" answer. On http://localhost:5173 the Zebra Lab question gets that answer,
   and the gym question is answered from GIU's documents as before.
   http://demo.localhost:5173/admin lists only `zebra-lab.md`.
5. To remove the demo university again:
   ```sql
   DELETE FROM conversations WHERE tenant_id = (SELECT id FROM tenants WHERE slug = 'demo');  -- with their messages and ratings
   DELETE FROM chunks        WHERE tenant_id = (SELECT id FROM tenants WHERE slug = 'demo');
   DELETE FROM tenants WHERE slug = 'demo';                                                   -- with its hosts
   ```
   and delete the folder `backend/data/tenants/demo/`.

   To change demo's look (step 3 adds a Branding page for this):
   ```sql
   UPDATE tenants SET short_name = 'DU', brand_primary = '#0b6e4f', brand_accent = '#f2a900' WHERE slug = 'demo';
   ```

## Admin page

**http://localhost:5173/admin** (or `http://<university>.localhost:5173/admin`) is the admin of
the university of that address, in the platform's look (light or dark, as the computer is set). Log in with **email and password**; accounts are made with:

```bash
python -m scripts.create_user --tenant giu --email admin@giu.example --role tenant_admin --generate
python -m scripts.create_user --tenant giu --email editor@giu.example --role editor --generate
python -m scripts.create_user --email admin@giu.example --new-password     # a new password
```

(`--generate` makes up a password and prints it once; without it the script asks for one.)
Admins can also add users on the Users tab. Roles:

| Role | Tabs |
|---|---|
| `tenant_admin` | **Assistants**: numbers for the last 30 days (questions, active users = chats started, unanswered %, average rating), the list (who uses each, number of documents, live/hidden switch) and the selected one's editor (name, what it handles, who can use it, answers from, skills, documents; "More settings": texts, examples, instructions, "no information" answers, model); "+ New assistant" and "Start from a template"; hide, delete. **Documents**, **Branding** (name, short name, logo, colours, start screen text), **Users & audiences** (users: add, change role, new password, deactivate; audiences), **Analytics** (per assistant, and the latest unanswered questions), **Sign-in** (how people sign in; change your password), **Billing** (plan, payments, cancel; see *Sign-up and subscriptions*) |
| `editor` | **Documents**, **Analytics**, **Sign-in** |

**Documents:** per assistant (filter), **add** (pick a file or paste Markdown; start each topic
with a `## Heading`), **edit**, **move** to another assistant, **delete**. Every change is
re-indexed at once (`app/routers/admin.py` uses `ingest_file` from `scripts/ingest.py`), so the
assistant answers from the new text right away; the message shows the number of chunks.

**Deleting an assistant** hides it everywhere and it never answers again, but its row, chats
and documents are kept (`agents.deleted_at`). **Deactivating a user** logs them out; accounts
are never deleted. A university always keeps at least one active admin.

**Audiences** (Branding tab) are who the assistants are for: the start screen's "Who are you?"
cards (GIU: Student, Staff). Each assistant is for some of them; changing an assistant's
audiences also changes who may read its documents.

Logins last 8 hours (`ADMIN_TOKEN_HOURS`, kept in the database, so a restart logs no one out), only
work on their own university's address, and a wrong password waits 1 second. `ADMIN_PASSWORD`
is no longer used. File names are cleaned (no folders, only `.md` / `.txt`), and document ids
cannot point outside the assistant's folder.

## Platform console

**http://localhost:5173/console** is for the platform owner (role `platform_owner`, no
university; make the account with
`python -m scripts.create_user --email owner@platform.example --role platform_owner --generate`).
With `APP_ENV=development` (your own computer) it opens without a login; on a server it
always asks for a platform owner's login. It has a sidebar (Universities, Subscriptions, Plans & prices, Templates,
Models & keys, Usage & billing, Audit log) and, under Universities, four tiles (universities and how many are
on trial, questions and tokens in the last 30 days, monthly revenue in EGP with the model cost) and a table with every university's colour, address, status, plan,
assistants, users, a token-use bar, tokens and cost. Models & keys shows the platform's models
from `.env` (never the keys, only whether they are set) and their use; Usage & billing the
tokens per month; the Audit log is not recorded yet. It shows every university with its status, plan,
addresses, assistants (and the plan's
maximum), users, chats and tokens used this month (against the plan's cap) and in total, and:

- **Add by hand** (a wizard, inside the console; for a university that pays by invoice: it has
  no subscription and billing never pauses it): name and short name → subdomain
  (`<slug>.localhost`, or its own address) → colours and logo → plan and assistants: any
  number with the university's own names ("+ Add assistant": a name and what it handles),
  and ready-made ones from the templates (renamed there too), each removable, up to the
  plan's limit → first admin (email, name, password). Everything is made at once: the university, its address, its assistants
  (each in its own folder; ready-made ones keep their skills, e.g. CV rewrites and the campus map)
  and its admin. Its chat is then
  at `http://<slug>.localhost:5173` and its admin page at `.../admin`.
- **Suspend / Reactivate**: a suspended university's chat and admin pages answer
  "not available" (403) until it is reactivated; nothing is deleted.
- **Plan**: change it in the table.
- **Delete** (any university, also GIU): removes it for good with its assistants, documents (the files in
  `data/tenants/<slug>/` too; GIU's `data/raw/` stays, it is in git), chats, ratings, users, usage, sign-up and
  payments. You type its subdomain to confirm, and the backend first saves a full `pg_dump` backup and
  the university's own export (see *Backing up and restoring one university*) to `BACKUP_DIR` (default
  `D:/Download/db-backups/`); if either fails, nothing is deleted. Its address, email domain and admin email
  can then be used again.
- **Download backup**: the university's own export (`<slug>-<date>.zip`), to restore only that university.
- **Require review before going live**: when on, a university that signs up waits
  ("waiting for review", its pages answer "being set up") until you press **Approve**.
- **Subscriptions** and **Plans & prices**: see *Sign-up and subscriptions*.

**Usage and limits** (`app/usage.py`): every model call (chat models, pictures, CV rewrites,
document edits, local Ollama, embeddings) is logged with its tokens for the university of the
request. When a university reaches its plan's monthly token cap, chat questions are refused
with a clear message (429) until the next calendar month, before any search or model call;
documents saved on the admin page are kept but not indexed. A plan's `max_assistants` limits
new assistants (deleted ones do not count). Plans (name, price, caps, trial days, offered on
the sign-up page or not) are changed in the console under **Plans & prices**.

The console's routes (`app/routers/console.py`) work across universities, so they use
`giu_platform` (see *The platform role*) and only accept platform owners. Only **Delete
university** and **Download backup** use the owner's connection (`DB_ADMIN_USER`).

## Backing up and restoring one university

Restoring a `pg_dump` backup puts back every university as it was. To put back just one,
export it and restore that file (`app/university_backup.py`). Run from `backend/`; the scripts
connect as `DB_ADMIN_USER`:

```bash
python -m scripts.export_university auc                    # -> auc-20261216-101500.zip here
python -m scripts.export_university auc --out D:/Download/db-backups
python -m scripts.restore_university auc-20261216-101500.zip   # asks you to type "auc" first; --yes skips it
```

- **What is in the file**: `manifest.json` (the university, the date, the tables, the file names),
  `tables/<table>.json` with only that university's rows of each table, and `files/` with its
  uploaded documents (`data/tenants/<slug>/`; GIU's `data/raw/`). The tables are the ones
  "Delete university" removes, plus the `tenants` row itself: its addresses, assistants,
  users, subscription, sign-up and its payment page, billing events, usage, document chunks,
  chats, messages and ratings. Logins (`sessions`) are not saved: users log in again.
- **Restore**: the whole file is checked first (every row must belong to the university in the
  manifest; no file may leave its folder). Then, in **one transaction** with the database's
  tenant setting fixed to that university, its current rows are deleted with the same code as
  "Delete university", the saved rows are inserted parents first (`tenants`, `tenant_domains`,
  `agents`, `users`, ... `messages`, `feedback`), the id counters move on past the restored ids,
  and its documents folder is replaced. If anything fails, the transaction is rolled back and
  the folder put back: **nothing changes**. Other universities' rows are never touched.
- **Before restoring**, the script saves the university as it is now to `BACKUP_DIR`, so a
  restore can itself be undone. A deleted university can be restored too (if its address is
  still free). **Restart the backend** afterwards: it keeps universities and assistants in memory.
- **Where exports come from**: the script, the console's **Download backup** button, and the
  console's **Delete** (it saves one to `BACKUP_DIR` next to the full backup).

## Sign-up and subscriptions

**http://localhost:5173/signup** is the public page where a university creates its chatbot and
subscribes without you (the design's "Sign up (public)"), in six steps:

1. **Plan**: the public plans with their prices in EGP (`plans.price_egp`, changed in the
   console). Free trial (14 days, 2 assistants), Standard, Campus; GIU's "Unlimited" is not offered.
2. **Your account**: name, university email, password. Personal addresses (Gmail, Yahoo,
   Outlook, ...) are refused. A 6-digit code is emailed; only a hash of it is stored, it works
   for 10 minutes and allows 5 tries (a new code can be asked for after a minute, 5 per sign-up).
3. **University**: full and short name, and the code. One university per email domain, so
   one trial per domain; a second sign-up from the same domain is told to ask its admin.
4. **Address & look**: `<slug>.localhost` (checked while typing; reserved and taken addresses
   are refused), main colour, optional logo, with a preview.
5. **Assistants**: any names, up to the plan's number, or from the templates.
6. **Subscribe**: the free trial starts at once; a paid plan opens the payment page. When the
   university is made, "Open admin" logs the new admin in on its own address with a one-time
   link (`#ticket=...`, 10 minutes, once).

**Payments** (`app/billing/`) go through a small provider interface
(`create_checkout`, `verify_webhook`, `cancel` in `providers.py`), so Stripe or Paymob can be
added later without changing the rest. For now the only provider is **simulated**: no real
payment, no keys. Its payment page is ours (`/checkout/<id>`, with a "Test mode, no real
payment" banner) with **Pay** and **Fail payment**; both send a signed event through the same
webhook handling (`POST /billing/webhook/<provider>`) a real provider would call. Every event
is stored once in `billing_events`, so a repeated call changes nothing.

A subscription is `trialing`, `active`, `past_due` (a failed renewal: the chat keeps working
for 7 days), `paused` (the trial ended or the grace days passed: the chat answers "paused") or
`canceled` (cancelled by the university: it runs to the end of the paid month). Nothing is ever
deleted, and paying makes it active again. Universities added by hand (GIU, demo) have no
subscription and are never paused.

- **Admin → Billing** (tenant_admin): the plan and status, **Choose** a paid plan, **Pay now**
  after a failed renewal, **Cancel** / **Keep my subscription**, and the history.
- **Console → Subscriptions**: every signed-up university with its status and payments,
  **Payment succeeds** / **Payment fails** (test mode: a month passes and the renewal is paid
  or fails), **Extend trial 7 days**, and the latest billing events.
- **Console → Plans & prices**: name, price (EGP a month), trial days, assistants, tokens a
  month, questions a minute and at once (see *Fair use: limits per university*), shown on the
  sign-up page or not. A new price applies from the next payment.

**Email**: `app/mail.py` sends with Python's `smtplib`, set up by `SMTP_HOST`, `SMTP_PORT`
(465 = SSL, otherwise STARTTLS), `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM` in `.env`. With
`SMTP_HOST` empty (the default) nothing is sent and the code is printed in the backend's log:

```
WARNING:  Email (no SMTP_HOST set, so it is only printed here) to m.hassan@cairo-tech.edu.eg: Your sign-up code: 482913
```

**Trying it**: open http://localhost:5173/signup, use any non-personal address (for example
`you@cairo-tech.edu.eg`), take the code from the backend's log, choose an address such as
`ctu`, and finish. Then open http://localhost:5173/console → Subscriptions and press
**Payment fails** twice (past due, then paused), and pay again from the university's
**Admin → Billing**.

## Chat button on a university's website

A university can put its chatbot on its own website: a round chat button at the bottom right
that opens the chat in a small window (full screen on a phone). The end of the sign-up and
**Admin → Website** give the one line to paste just before `</body>` (in the site's shared footer,
so it shows on every page), with where to paste it on WordPress, Wix, Squarespace and Webflow:

```html
<script src="https://<university address>/widget.js" data-name="GIU Assistants" data-color="#c4161c" defer></script>
```

- `frontend/public/widget.js`: the button. It opens `https://<university address>/?embed=1` in a
  frame, so the chat runs on the university's own address: the backend finds the university as
  usual, and the website needs nothing else (no CORS, no keys). It lives in a shadow root, so the
  website's styles do not change it. `data-position="left"` puts it on the left.
- In the frame, the chat tells the widget its current name and colour (`postMessage`), and Escape
  closes the window. Its start screen skips the large introduction (`html.embedded`).

Try it on a plain static website that is not the chat's own (`docs/widget-demo/`, a made-up
university), with the backend and frontend running:

```bash
cd docs/widget-demo
python -m http.server 8080      # then open http://localhost:8080 and click the button
```

## A university's own domain

A university can open its chat on its own address (for example `chat.auc.edu.eg`) without the
platform owner: **Admin → Website → Your own domain** (`app/domains.py`, `app/routers/domains.py`).
The routes run as `giu_app` for the admin's own university: row-level security (migration 015)
lets it see, check and remove only its own university's domains, and add new ones only
unverified; whether another university uses a domain comes from `domain_in_use()` (true or
false only).

1. The admin types the domain and adds it. It is saved in `tenant_domains` as **not verified**;
   an unverified domain is never used: it opens no chat (`404`) and gets no certificate.
2. At the domain's DNS provider they create a **CNAME** record from the domain to
   `<slug>.<PLATFORM_DOMAIN>` (e.g. `auc.unibots.duckdns.org`), or an **A** record to the server's
   public IP (`SERVER_PUBLIC_IP`).
3. **Check** looks the domain up in DNS and marks it verified only when every address it points to
   is this server's (`SERVER_PUBLIC_IP`, or the addresses of `<slug>.<PLATFORM_DOMAIN>` and
   `PLATFORM_DOMAIN`). Checking again after the DNS moved elsewhere marks it not verified again.
4. Only then does `/tls-check` (Caddy's on-demand certificate question) answer yes, so nobody gets
   a certificate for a domain they do not control; the first HTTPS visit makes the certificate.
5. **Remove** deletes the domain. A domain belongs to one university only: another university
   adding it is told it is already in use. Up to 5 own domains per university; addresses under
   `PLATFORM_DOMAIN`, IP addresses and `localhost` cannot be added.

Needs migration `013_custom_domains.sql` (`verified`, `custom`, `added_at`, `verified_at` on
`tenant_domains`; the hosts that already exist stay verified) and, on the server, in
`backend/.env`:

```
SERVER_PUBLIC_IP=<the server's public IPv4, the address PLATFORM_DOMAIN points to>
```

(several addresses may be separated by commas; without it the check uses the addresses of
`<slug>.<PLATFORM_DOMAIN>`).

## Fair use: limits per university

All universities share the same model API keys, so one university's heavy traffic must not slow
down the others (`app/limits.py`). Only **chat requests** count: questions (`/chat`), voice
(`/transcribe`) and document edits (`/documents/edit`), which include files and CVs. Page loads,
starting a chat and the admin pages do not.

| Plan | Questions / minute | At once |
|---|---|---|
| Free trial | 20 | 2 |
| Standard | 60 | 4 |
| Campus | 200 | 8 |
| Unlimited (GIU) | 600 | 16 |

- **At once** (most important): a university's chat requests being answered at the same time.
  One more waits up to 10 s for a free slot (without holding a server thread), then gets 429.
- **Questions / minute**: a university's chat requests in any 60 seconds. One more gets 429 with
  `Retry-After` (the seconds until one fits again), and no model is called.
- **Per visitor**: at most `VISITOR_REQUESTS_PER_MINUTE` (default 10, in `backend/.env`; 0 turns
  it off) chat requests from one visitor to one university a minute, so one visitor cannot use
  up the university's limit. A visitor is the chat's **browser id**: a random id the chat keeps
  in the browser (`localStorage`) and sends as `X-Visitor-Id`. It is not a login and says
  nothing about the person. Students on one campus Wi-Fi share one public IP address, so each
  is counted by their own id. A request without an id (an old page, a script) is counted by
  its IP address.
- **Per IP address** (a safety net against bots, which can send a new id every time): at most
  `VISITOR_IP_REQUESTS_PER_MINUTE` (default 120; 0 turns it off) chat requests from one
  address to one university a minute, with or without ids. It is high because a whole campus
  may share one address.
- **Real addresses behind Caddy**: Caddy ignores any `X-Forwarded-For` a client sends (against
  spoofing) and sets it to the address that connected to it; Uvicorn's `--proxy-headers
  --forwarded-allow-ips "*"` (`backend/Dockerfile`) makes that the request's client address.
  So the backend counts the visitor's address, not Caddy's `172.18.x.x`. To check on the
  server: `docker compose logs backend` shows each request's address in the access log.
- **A voice question counts once**: its transcription (`/transcribe`) is checked against the
  limits and takes a slot, but only the question it becomes (`/chat`) is counted.
- A request turned away by a per-minute limit is not counted, so waiting is enough.
- Both university limits are stored with the plan (migration `014_plan_rate_limits.sql`) and
  changed in the console's **Plans & prices** (they apply at once).
- The chat shows "Many questions right now, please try again in a few seconds" as a calm note
  (not a red error), and the question gets Retry, Edit and Copy. In a voice call it is spoken.
  Other 429s (a paused subscription, the monthly cap) keep their own text: the busy one is
  known by its `Retry-After` header (which CORS exposes to the browser).
- The counters are kept in the backend's memory. That is right for the Docker setup, which runs
  one Uvicorn process (`backend/Dockerfile`: no `--workers`). With several processes or servers
  each would count on its own, and the counters would need a shared store (for example Redis).

## Assistants

Each university creates its own assistants, any number and any name. They are rows of the
`agents` table (migration 004, with row-level security), loaded by `app/agents/__init__.py`
(`agents_of`, `load_agent`) and cached per university until one of its rows changes. Each row
becomes a `ConfiguredAgent` (`app/agents/configured.py`); the shared flow `BaseAgent.run()`
(rules, retrieve, validate, generate) is the same for all.

| Setting | What it does |
|---|---|
| `name`, `summary`, `subtitle` | what people see (start screen, chat header) |
| `description` | what it handles; decides hand-overs between the university's assistants |
| `audiences` | `student` and/or `staff` |
| `answer_mode` | `docs`: only from its documents (fallback message otherwise); `advice`: may also give general advice |
| `instructions`, `prompt_mode` | `composed` (default): what this assistant does, in a few sentences; the prompt is built around it. `complete`: the instructions are the whole system prompt (GIU's four) |
| `fallback_en`, `fallback_ar` | the "no information" answer |
| `welcome`, `placeholder`, `examples` | the chat screen |
| `skills` | what it can do (see *Skills* below) |
| `model`, `backup_models`, `similarity_threshold`, `max_answer_tokens` | empty: the platform's settings from `.env` |
| `position`, `live` | order, and whether users see it |

**Prompts.** A `composed` prompt (`system_prompt` in `app/rag/prompts.py`) is: "You are the
<name> of <university>.", the assistant's instructions, then the rules of its answer mode, of
its skills (attachments, room codes) and of the platform (copy facts exactly, plain text, the
user's language). `{university}` in any text becomes the university's short name. Another
university's assistants never mention GIU.

**Skills.**

| Skill | Without it |
|---|---|
| `files` | attached documents are refused |
| `images` | attached pictures are refused (pictures also need `VISION_MODEL`) |
| `editor` | "translate this file", "make it shorter", "send it as PDF" are answered as questions; `POST /documents/edit` gives 403 |
| `cv` | no CV rewrites. Works at every university (the CV comes back as PDF and Word); with a trained CV model (`tenants.has_cv_model`, GIU) the Career prompt, "(no matching GIU documents)" and the CV checks stay exactly as giu-cv was trained, elsewhere the same instructions in the university's name |
| `map` | no room facts, buildings, places or campus map. GIU has its built-in map (`tenants.campus_map`). Any other university draws its own under this skill in the admin (the **Campus map** panel of an assistant with the skill): a campus picture, buildings (code, name, floors; room B204 = Building B, 2nd floor) and outdoor places, each placed on the picture and optionally given its Google Maps location for "Walk me there" (`tenants.campus`, migration 011; `GET/PUT /admin/campus`, `GET /campus/image`). The skill works once it has a building or place; other universities never see GIU's buildings |
| `voice` | the frontend hides the voice call button (step 2c) |

`GET /admin/agents` shows each assistant's `skills` and its `active_skills` (those that work at
this university). A university's settings are changed in SQL for now, as the owner:

```sql
UPDATE tenants SET short_name = 'DU', campus_map = false, has_cv_model = false WHERE slug = 'demo';
```

**Templates.** `agent_templates` holds the four ready-made assistants for any university, in
parts (`app/agents/templates.py`: `TEMPLATES`; migration 005). GIU's own four assistants
(`GIU_AGENTS`, fixed ids) keep their complete prompts and texts, so GIU answers
exactly as before (checked on all 66 evaluation questions, for students and staff, with the model and
embeddings replaced by recorders: the same prompts, models, sources, fallbacks, hand-over
links and map data as the original fixed-agent code).

**Admin API** (`app/routers/admin.py`; the Assistants tab of the admin page uses it):

```
GET  /admin/agents                 this university's assistants
GET  /admin/agent-templates        ready-made ones to start from
POST /admin/agents                 {template_key?, name?, description?, ...} -> {id}
PUT  /admin/agents/{id}            {name?, ..., live?}   (live: false hides it)
```

Assistants are named by their id everywhere (links: `/?agent=<id>`). Old links and the
evaluation CSV may still name GIU's by template key (`labs_research`); that still works.

**After applying migration 006**, rename document folders still named by an assistant's id
(from migration 004) to its readable folder name:

```bash
python -m scripts.move_agent_folders --dry-run   # what would move
python -m scripts.move_agent_folders
```

GIU's folders are already back to their names in git. If you change `EMBEDDING_MODEL`, ingest every
folder again and clear the stored description embeddings
(`UPDATE agents SET description_embedding = NULL;` as the owner).

## Document editor

Users attach a **.docx, .xlsx, .pptx, .pdf, .txt or .md** file (up to 10 MB) and say what to
change: *"correct the grammar"*, *"make it more professional"*, *"translate it to Arabic"*,
*"shorten section 2"*, *"add my new internship at Valeo"*, *"fill in the form with: name Sara,
ID 123"*, *"convert this PDF to Word"*. **`/chat` decides automatically** (no switch): a request
to change something (`is_edit_request` in `editor.py`: rewrite, fix, translate, restructure,
make..., also Egyptian Arabic) is edited; a question about the file (*"what does it say about
...?"*, *"Analyze my CV"*, *"review it"*) is answered as before. The answer says what changed
(with a "Show changes" list) and has **View** (opens it in the browser; Word, PowerPoint and Excel
as a simple HTML page) and **Download** buttons. A bar above the message box shows the open
document: later edit requests (*"now make it shorter"*) change it without uploading it again,
questions are still answered normally; **Close** forgets it.

**CVs in the Internship & Career agent:** *"restructure my CV"* / *"send me this cv restructured"*
with a CV attached still goes to the fine-tuned CV model (`giu-cv`, v6). It answers with the CV,
then a **CV ANALYSIS** (rating, what it changed, what to improve; "تحليل الـ CV" in Arabic). The
CV becomes a **PDF** (View / Download) and an editable **Word** file (`app/documents/cv_file.py`);
the analysis is the chat message. The checks against the original CV (invented links, dates and
numbers, GIU written into another university's CV) run on the CV part only. The analysis is then
checked against that CV (`app/documents/cv_analysis.py`): strengths it does not support (profile
links, skill levels, measurable results) are removed, advice it does not need is removed ("Add
2-3 bullets ..." when no role lacks details, "Add more skills ..." with 6 or more skills, "Say in
your summary which role ..." when the summary says it, "Keep personal details and hobbies out ..."
unless "What I changed" says some were removed), the Summary, Skills and Experience lines
of "Section by section" are corrected to match the CV ("no internship or job yet"), a
missing LinkedIn link and, with no job yet, a first internship or part-time job are added to "Most
important to improve", and the rating is computed in code from a fixed rubric (phone, links,
summary, target role, education dates, experience, numbers, projects, skills, languages, extra
sections). For a 1-page target the PDF may use slightly tighter spacing (text stays at least
10pt); a section heading always stays with its content. The PDF is
ATS-friendly (selectable text, one column, standard headings, no tables or pictures; body 10.5pt,
headings 13pt, as many pages as the content needs). Arabic CVs come back in Arabic and are laid out
right to left, in Tahoma when the system has it (its text reads back correctly), otherwise in
MuPDF's built-in Arabic font. Later
edit requests change the Word version and come back as a new PDF and Word file. A file whose name
contains cv / resume counts as a CV ("fix this" + cv1.docx). Only CV rewrites use the CV model
(CAREER_MODEL); other Career questions use the normal models, since the CV model was trained only
to restructure attached CVs.

**PDF versions:** "send it as pdf", "convert it to pdf", "حوله بي دي اف" return a PDF of the attached or
open document without asking a model: a restructured CV in its CV layout, other files as a simple
PDF (text, headings, lists, tables; the original Word / PowerPoint / Excel layout is not kept).
"Translate it and send it as pdf" edits the file and adds a PDF of the result.

How it works (`backend/app/documents/`, `app/routers/chat.py`, `app/routers/documents.py`):

1. The file is checked: extension **and** content (a real Word/Excel/PowerPoint zip, a real PDF,
   UTF-8 text), size, password protection, damage.
2. It is split into numbered parts: paragraphs (also in tables, headers and footers), slide texts,
   spreadsheet cells, PDF lines or text blocks.
3. The model (`DOC_EDIT_MODEL`, default: the Labs models) gets the instruction and the parts, in
   batches of about 6,000 characters for long documents, and answers **only with JSON edits**
   (replace / insert after / delete a part). It never runs code or touches files. Unknown ids
   are ignored; it is asked again once if its answer is not usable.
4. The edits are applied to exactly those parts in the original file, so styles, fonts, tables,
   pictures, headers, numbering, layout, formulas and slide layouts stay as they were. The new
   file is opened once more to make sure it is valid, then offered for download.

Per format:

| Format | What is edited | Limits |
|---|---|---|
| .docx | paragraphs, table cells, headers, footers | a changed paragraph takes the font of its first run |
| .xlsx | text and number cells, empty cells | formulas are never changed; no new rows/columns; charts and pictures are not kept (openpyxl) |
| .pptx | all text in placeholders, text boxes, groups, tables | speaker notes are not edited |
| .pdf | lines are replaced in place (same position, size, colour; Helvetica) | no new lines and no Arabic inside a PDF: ask to **convert it to Word** |
| scanned .pdf | read page by page by the vision model (no OCR program needed), saved as .docx | first 5 pages |
| .txt / .md | blocks between blank lines; Markdown is kept | |

Files are stored under random names in `backend/data/edits/<conversation>/` (not in git),
at most 5 versions, and deleted after 60 minutes (`DOC_EDIT_KEEP_MINUTES`) or on **Close**.
View and Download need the random 32-character token from the answer; follow-up edits and Close
need the token of the latest version, so nobody can open or change another chat's document by
guessing a conversation number. The View page is sent with a strict Content-Security-Policy and
all text is escaped. Document contents are never logged.

Tests (no model, network or database needed; the model is replaced by a stand-in):

```bash
cd backend
python -m unittest discover -s tests -v
```

To try each format by hand: start a chat with any assistant, attach a file and write e.g.
*Word*: "correct the spelling", *Excel*: "translate the item names to
Arabic and set B3 to 30", *PowerPoint*: "fix the typos and add a step: Evaluate the model",
*PDF*: "fix the spelling" (stays a PDF) or "convert to Word and translate to Arabic",
*Markdown*: "add a Next steps section", *CV* (Internship & Career): "restructure my CV".

## Multi-tenancy test set

`backend/tests/multitenancy_catalogue.csv` is the standard test set for the multi-tenant
platform (not for one university): 76 numbered cases in 11 areas, each with its feature,
scenario, expected result and the automated test that checks it.

| Area | Ids | What is checked |
|---|---|---|
| Tenant resolution | MT-T01–09 | the host decides the university; X-Tenant only in development; unknown 404, suspended 403; CORS |
| Data isolation | MT-I01–19 | documents, chats, ratings, assistants, admin documents and billing never cross universities; row-level security as `giu_app` |
| Branding | MT-B01–06 | each university's page, colours, audiences; prompts and CV instructions in its own name, never GIU's |
| Assistants and skills | MT-A01–12 | create, rename, hide, delete; skills like GIU's; CV rewrites everywhere; map only with a campus map |
| Users and roles | MT-U01–08 | logins per university, editors, expired and foreign tokens, own password, analytics per university |
| Plans and usage | MT-P01–03 | usage per university, monthly token cap, assistants per plan |
| Sign-up | MT-S01–05 | account rules, email code (hash, 10 minutes, 5 tries), trial, review before going live, email sending |
| Billing | MT-BL01–04 | paid sign-up, renewals, 7 days' grace, pause, cancel, webhook signature and repeats, prices |
| Console | MT-C01–04 | owner login, add by hand, suspend, delete for good (backup first) |
| Database | MT-D01–03 | migrations, templates, university settings |
| GIU unchanged | MT-G01–03 | GIU's assistants, ids and prompts as before |

```bash
cd backend
python -m scripts.test_catalogue                    # all cases; writes docs/testing/multitenancy-test-report.md
python -m scripts.test_catalogue --area "Data isolation"
```

It prints each case's result and writes the report (a summary per area and every case with
its result). No model is called; the database cases need `TEST_DB_NAME` (else they are
reported as skipped). The question/answer side is under *Multi-tenancy benchmark*.

## Multi-tenancy benchmark

`backend/benchmark/` is the question/answer benchmark for the platform as a whole: three
made-up universities (Nile Valley University, Delta Institute of Technology, Red Sea
University) whose documents deliberately differ on the same topics (deadlines, fees,
installments, offices), and 50 questions (`questions.csv`):

| Kind | Questions | Correct when |
|---|---:|---|
| conflict | 21 | the university's own fact is in the answer and no other university's |
| answerable | 14 | the expected fact is in the answer |
| isolation | 6 | a fact only another university has: "don't have", and that fact never appears |
| not_in_docs | 3 | "don't have" (nothing invented) |
| arabic | 3 | the fact, asked in Egyptian Arabic |
| handover | 3 | asked of the wrong assistant: it points to the right one of the same university |

Besides accuracy (overall, per kind, per university) and response times, it counts **leaks**:
another university's fact in the answer, a source document of another university, or a
hand-over to another university's assistant. There must be none.

```bash
cd backend
python -m scripts.benchmark --dry-run     # no model, no network: checks the pipeline and the isolation
python -m scripts.benchmark               # real models: about 50 chat calls + embeddings (uses your quota)
python -m scripts.benchmark --university bench-rsu --limit 5
python -m scripts.benchmark --cleanup     # remove the benchmark universities again
```

The universities live in their own database (`giu-bots-bench`, made and migrated on the first
run; never `giu-bots`), with hosts `<slug>.bench`. Their documents are indexed once
(`--reindex` to index them again). Results go to `docs/testing/multitenancy-benchmark-report.md`
and `...-results.csv` (every answer). The dry run uses word-matching stand-ins for the models
(the "answer" is the retrieved text), so its accuracy is not the real one; its leak count is
real (which university's documents were searched).

## 6. Evaluate

```bash
cd backend
source .venv/Scripts/activate
python -m scripts.evaluate
```

Every row of `backend/data/test_questions.csv` (`question, expected_keywords, agent`)
is sent directly to the agent. An answer is correct when it contains **all** expected
keywords (separated by `;`, case-insensitive). The script prints accuracy, average
and maximum response time, and how many answers took over 2 seconds.

```bash
python -m scripts.evaluate --user-type staff --out data/results.csv   # save every answer
```

The 66 included questions (17 Labs & Research, 8 Internship & Career, 36 Graduation &
Advising, 5 HR & Policies) are placeholders based on the documents. Three of them (the AI lab's phone number, renewing a
passport, a paid internship semester) ask for information that is not in the documents
and expect `don't have`, to check the agents do not invent answers. Questions for an
agent the chosen user type may not use (Career for staff) are skipped.

## Settings

All settings are in `backend/app/config.py`:

| Setting | Default | Meaning |
|---|---|---|
| `TOP_K` | 4 | chunks returned by the retriever |
| `SIMILARITY_THRESHOLD` | 0.48 | chunks below this score are ignored; if none pass, the fallback message is returned |
| `CHUNK_SIZE_WORDS` / `CHUNK_OVERLAP_WORDS` | 200 / 40 | chunking during ingestion |

Re-check `SIMILARITY_THRESHOLD` after adding real documents: run `try_retrieve` with
questions that should and should not be answerable, and pick a value between their
best scores.

## Project structure

```
backend/
  app/
    main.py              FastAPI app, CORS, routers
    config.py            all settings (reads .env)
    attachments.py       reads files attached to a chat message
    campus.py            finds room codes in answers for the campus map
    speech.py            speech-to-text for the voice call (Groq Whisper, local fallback)
    db.py                PostgreSQL connection
    tenants.py           which university (tenant) a request is for
    auth.py              logins: users, passwords, sessions, roles
    usage.py             tokens per model call, the monthly cap, the paused-subscription check
    universities.py      making a university (console wizard and sign-up) and deleting one
    university_backup.py export and restore of one university (rows and documents, one zip file)
    domains.py           a university's own domain: allowed names, the DNS check
    limits.py            fair use of the model API keys: chat requests per minute and at once, per university and visitor
    mail.py              email with smtplib (or the backend's log without SMTP_HOST)
    billing/             providers.py (payment provider interface, the simulated provider), service.py (subscriptions)
    schemas.py           request/response models
    routers/             tenant.py (GET /tenant), domains.py (/admin/domains), console.py (/console), signup.py (/signup), billing.py (/billing, /admin/billing), session.py, chat.py, feedback.py, speech.py, documents.py (document editor), admin.py (admin page)
    documents/           document editor: formats.py (read/edit/save each format), editor.py (model -> JSON edits), storage.py
    agents/              base.py (shared flow), configured.py (an assistant from the agents table), __init__.py (loading
                         and caching each university's assistants), templates.py, internship_career.py (CV rewrites),
                         directory.py (hand-overs)
    rag/                 embeddings.py, retriever.py, prompts.py, transliteration.py
    llm/client.py        chat completions (OpenRouter or local Ollama)
  tests/
    test_documents.py    document editor tests (python -m unittest discover -s tests)
    test_admin.py        admin route tests
    test_migrate.py      migration runner tests
    test_tenants.py      tenant detection, isolation, row-level security, assistants API, logins, users,
                         branding, audiences (needs TEST_DB_NAME, else skipped)
    test_agents.py       configured assistants and their cache
    test_skills.py       skills, prompts built from parts, chat routing by skill
    test_billing.py      sign-up, email codes, payments, renewals, grace, pause, cancel, review (needs TEST_DB_NAME)
    test_university_backup.py  export and restore of one university (needs TEST_DB_NAME)
    test_domains.py      own domains: DNS check, certificates and chat only when verified (needs TEST_DB_NAME)
    test_platform_role.py  giu_platform: refused chats, documents and password hashes; numbers only (needs TEST_DB_NAME)
    test_limits.py       fair-use limits: per university, per visitor (browser id), per address, voice, behind Caddy, at once (needs TEST_DB_NAME)
  migrations/            numbered SQL files (000_base.sql, 001_tenants.sql, ...)
  scripts/
    migrate.py           apply the pending migrations
    create_user.py       make a login (or set a new password)
    export_university.py export one university to a zip file
    restore_university.py  restore one university from its export
    move_agent_folders.py  rename agent-key document folders to agent ids (once, after 004)
    ingest.py            load documents into the chunks table
    evaluate.py          accuracy and response time on test questions
    try_retrieve.py      show retrieved chunks for a question
    try_chat.py          ask the agent from the terminal
  data/
    raw/                 GIU's documents to ingest
    tenants/<slug>/      other universities' documents (not in git)
    test_questions.csv   evaluation questions
frontend/
  src/
    api.js               all backend calls (API URL)
    tenant.js            the university of this page (GET /tenant): look, audiences, assistants
    chat.css             the chat's layout (the design's chatView())
    platform.css         the admin's and console's look (the design's tokens, light and dark)
    admin/               the university admin (/admin): AdminPage.jsx and its tabs
    console/             the platform console (/console): ConsolePage.jsx, NewUniversity.jsx
    signup/              the public sign-up (/signup) and the payment page (/checkout/<id>)
    App.jsx              chat state and flow
    components/          StartScreen.jsx, Message.jsx, CampusMap.jsx, CallScreen.jsx, ComingSoon.jsx, BrandLogo.jsx
    App.css              styles
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `401 Unauthorized` from OpenRouter | The key in `backend/.env` is wrong or revoked. Create a new one at https://openrouter.ai/keys. |
| `No chat model given` / model errors | Set `LABS_MODEL` in `backend/.env` to an exact ID from https://openrouter.ai/models. |
| `connection failed` / password errors | Check PostgreSQL is running and the `DB_` values in `backend/.env`. |
| Every answer is the fallback message | Run `python -m scripts.ingest`, then check scores with `try_retrieve`. |
| `Port 5173 is in use` | Close the other Vite server. The port is fixed because CORS only allows 5173. |
| Frontend shows "Failed to fetch" | The backend is not running on port 8000. |
| `ModuleNotFoundError: No module named 'app'` | Run the commands from the `backend` folder with `python -m scripts.<name>`. |
