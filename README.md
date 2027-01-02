<!--
# @file      README.md
# @brief     Provides setup and run instructions for AutoPM-AI.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3
-->

# AutoPM-AI

## Start the application

```bash
docker ps -q | xargs -r docker stop
cp .env.example .env
docker compose up --build
export OLLAMA_MODELS_DIR="/home/basilisk/Project_AutoPM-AI/AutoPM-AI/ollama/models"
docker compose --profile ai up -d ollama (for local model)
```

- Frontend: http://localhost:5173
- Backend: http://localhost:8000
- API documentation: http://localhost:8000/docs

For an existing Alembic-managed database, apply schema updates after rebuilding:

```bash
docker compose exec backend sh -c 'PYTHONPATH=/app alembic upgrade head'
```

Earlier development databases may have been created automatically without Alembic
history. Verify their schema and establish the matching baseline before upgrading;
do not blindly stamp an existing database.

## Sign-in

With `DEV_AUTH=false` (the default) and no `OIDC_JWKS_URL`, the application asks for
an email and password. The first visit creates the administrator, who takes over
the existing development projects, so do this before anyone else can reach the
application. The administrator adds other users under **Settings**. Set
`DEV_AUTH=true` to restore the development identity header.

The application is served over plain HTTP; use it only on a trusted machine and
network, and change the default PostgreSQL password.

## MCP server

The `mcp` container serves MCP (streamable HTTP) at `http://localhost:8001/mcp`,
reachable only from this machine. Create a token under **Settings → MCP tokens**
and configure your MCP client to send `Authorization: Bearer apm_...`. Tools can
list, create and update projects, list, search and add text documents, read and
save WBS drafts, and read schedules, limited by your project roles. There are no
delete tools. Content returned to an MCP client may be sent to that client's AI
provider.

## LangChain and LangGraph

AI workflow infrastructure is grouped under `backend/app/ai/`:

- **Models and runtime:** `models.py` constructs local and online chat models and LangChain adapters
  for embeddings, document loading, splitting and passage retrieval. `runtime.py` provides the shared
  provider-aware text completion entry point used by document Q&A, WBS and risk workflows.
- **Prompts:** `prompts.py` holds named, source-versioned prompts for the assistant, document Q&A and
  risk analysis, and WBS generation.
- **Graphs:** `graphs/document_qa.py`, `graphs/wbs.py`, `graphs/project_agent.py` and
  `graphs/risk_analysis.py` coordinate their respective AI workflows. Nodes call shared model/runtime
  interfaces and domain-owned retrieval or tool services.
- **Workflow context:** graph calls carry workflow name, selected model, project/user scope, operation ID,
  and the prompt versions used in LangGraph run metadata. Operation IDs are also supplied as LangGraph
  thread IDs as checkpoint keys. PostgreSQL deployments persist LangGraph checkpoints in the app
  database; SQLite development uses an in-memory saver. Checkpoints are state snapshots, not a
  user-facing resume API: operation registration and cancellation remain process-local, and WBS
  generation still keeps intermediate aggregation data in service closures, so it cannot yet resume
  correctly after a process restart. Checkpoint rows may contain prompts, messages, and retrieved
  passages, so database access, backups, and retention apply to them too.
- **Tools:** `tools/project.py` exposes project-scoped read and proposal tools to the assistant graph.
  Tools record proposals; application routes enforce authorization and human approval before changes.
- **Memory:** `backend/app/memory.py` implements LangChain `BaseChatMessageHistory` over PostgreSQL,
  scoped per user, project and conversation kind. It stores durable chat history separately from
  LangGraph execution checkpoints.

Authentication, role checks, database transactions, audit events, provider consent and external side
effects remain application responsibilities. Local models need tool support (qwen and mistral).

LangSmith tracing is disabled.

## Jira tickets

In **Settings → Jira connection**, enter your Jira Cloud site URL, email and a
classic API token (without scopes). Saved settings stay locked until you choose
**Edit**. Then open a project's **Jira** tab, link it to a Jira project (manager
or admin), and press **Refresh tickets** for status, charts and a searchable list.
Each user sees only the tickets their own account can access.

**Create tickets** previews Epics, Stories and Tasks from the project schedule or
a chosen WBS draft (level 1 → Epic, level 2 → Story, deeper lowest-level items →
Task, created as Jira Sub-tasks), plus optional `[TEST]` risk tickets (off by default). Only one preview waits at a time,
and the tab lists which source was used for created tickets. The AI Assistant and
the MCP tools
`propose_jira_tickets` and `get_jira_tickets` can also be used. Nothing is written
to Jira until a signed-in user approves the proposal. Created tickets are labelled
`autopm`; a ticket with the same summary is not created twice.
Creation status is restored when you return to the Jira tab. If the backend
restarts during creation, check Jira and the creation history before retrying.
Jira and Risk tables show total counts and use numbered pages of six rows.

The token is stored encrypted; its key (`jira.key`) is kept in the document storage
volume. Jira needs password sign-in to be enabled.

## Project risks

The **Risks** tab shows signals from your last Jira refresh: incomplete tickets
that are overdue, due within seven calendar days, unassigned, or have a status
or label named `blocked`. Signals are not automatically confirmed risks. Add
them to the project risk register, or create a risk manually, and track its
severity, evidence, owner, area, mitigation and status. Filter signals and the
register by severity, owner or area. The charts show signal, registered-risk
severity and schedule-comparison breakdowns; select a category to filter.
Snapshot truncation and refresh time are
shown; refresh Jira to update the signals.

**Analyse with AI** (members and above) refreshes Jira, then sends the open
register risks, ticket signals and schedule status to the selected model. It
returns overall points, and analysis with a suggested mitigation for up to 30
items, highest severity first. Online providers ask for confirmation. Use a
suggestion to pre-fill the risk form; nothing is saved until you save it. The
latest analysis is kept per user.

Plan vs actual compares the latest imported schedule's finish dates to Jira
status, not a percent-complete estimate. Unlinked or unavailable tickets are
unknown. Select a Jira ticket explicitly for an existing schedule task; links
are specific to that schedule version and Jira site. Tickets newly created from
the schedule are linked to their source tasks automatically; existing links are
not overwritten and skipped duplicates are not inferred. Create a new preview
if you import a different schedule before approval. For newly created tickets
from a WBS, the app records their keys on their WBS items. WBS Project XML exports
carry item and draft IDs in Text1 and Text2 and Jira keys in Text3. Import that
XML into Schedule to link those tasks automatically. Existing tickets skipped by
summary and old previews have no verified link; link them manually. Imported
files without the IDs remain unlinked, and each user sees their own Jira snapshot.

## First development step

The application currently provides:

- Password sign-in and personal API tokens
- Organization and user setup
- Project creation and listing
- Project membership roles
- Project-level access checks
- Audit event recording

## Documents

Open a project and select **Documents** to upload or search its files. Project members,
managers, and administrators can delete a document using its **Delete** button.
After confirmation, the stored file, metadata, and extracted search text are removed.
This does not remove copies from backups. Search matches an exact word or phrase
(ignoring case) in extracted text; it does not yet answer questions. Image-only PDFs
need OCR, which is not yet available.

## AI document questions

The optional AI service uses Ollama on an NVIDIA GPU. Install the NVIDIA driver
and NVIDIA Container Toolkit before starting it. The following models can be
tested on a 12 GB RTX 3060; actual memory usage depends on the context and other
GPU workloads.

```bash
docker compose --profile ai up -d --build
docker compose exec ollama ollama pull nomic-embed-text
docker compose exec ollama ollama pull qwen2.5:7b-instruct-q4_K_M
docker compose exec ollama ollama pull qwen2.5:1.5b-instruct-q4_K_M
docker compose exec ollama ollama pull mistral:7b-instruct-v0.3-q4_K_M
```

For newer Qwen models, pull `qwen3:8b` (approximately 5.2 GB) or `qwen3:14b`
(approximately 9.3 GB) with the same `docker compose exec ollama ollama pull`
command. The 14B model can require CPU offloading on a 12 GB GPU because context
and runtime overhead also use memory. Its initial load can take several minutes,
especially on a hard disk; the app waits up to 10 minutes for a model response.
Refresh the model selector after downloading.

The local Ollama service enables Flash Attention and an 8-bit (`q8_0`) KV cache
by default. This can reduce cache memory use, but may affect output quality or
speed, and support varies by model and hardware. It does not change model weight
quantization or online providers. To use the full-precision cache, set
`OLLAMA_KV_CACHE_TYPE=f16` in `.env`; set `OLLAMA_FLASH_ATTENTION=0` to disable
Flash Attention as well. After changing either setting, recreate Ollama with
`docker compose --profile ai up -d ollama`; this interrupts active local requests.

The first request to a model loads it from disk, which can take more than a minute
from a hard disk; pressing **Stop** then cancels the load. Models stay loaded for
30 minutes of inactivity (`OLLAMA_KEEP_ALIVE`). Keeping `OLLAMA_MODELS_DIR` on an
SSD with a Linux filesystem makes loading much faster.

Ollama is available on the host at http://localhost:11434. The Compose port
mapping also exposes it on other host interfaces; Ollama's API is unauthenticated,
so restrict network access with a firewall if needed.

Open a project and select **Documents** to configure the model below the upload
panel and ask about its files. With a local model, questions, recent conversation
and document passages are sent to the local Ollama container. Online models are
optional and send content to their provider after confirmation (see below). The
model selector chooses the model for the current question; the choice is
not saved when leaving the page. The default is configured with `OLLAMA_MODEL`;
`OLLAMA_EMBEDDING_MODEL` defaults to `nomic-embed-text:latest` and must be installed
separately as shown above. The embedding model is not a selectable chat model.
After changing this setting in `.env`, recreate the backend with
`docker compose up -d backend`.
Questions and answers appear together in a chat-style panel with collapsible source
passages. Only passages referenced by the answer are displayed as citations; the
interface warns when citations are missing or inconsistent and does not display
passages when the model reports insufficient evidence. The model's citation
choices are not independently verified. If it supplies citation numbers without
inline markers, those numbers are added at the end of the answer.
The chat is temporary and remains available while switching tabs within the open
project; it is cleared when leaving the project, reloading the page, or changing
project documents. The last three completed exchanges (up to 1,500 characters of
each answer) are sent to help interpret follow-up questions.
Previous answers are not evidence; answers must be grounded in retrieved passages.
Model thought traces and internet search are not currently available; generated
links are not verified. Document questions and follow-up rewrites request
non-thinking mode when supported, leaving the token budget for the answer.
Project administrators can also browse for a trusted, single-file GGUF model up to
12 GiB and import it. Choose an installed chat-template model from the **same model
family** as the file; a mismatched template may produce unusable answers. Imports
are shared across projects and may temporarily require additional disk space.

Models are stored on the host in `./ollama/models/` by default, not in Git.
This is Ollama's managed model store: use `ollama pull` or the GGUF import UI
to register models rather than copying a GGUF file directly into this directory. To use
another host directory, set `OLLAMA_MODELS_DIR` in `.env`, copy any existing models
to that directory, and recreate Ollama with
`docker compose --profile ai up -d ollama`. Changing the path does not move models
automatically. An SSD can reduce cold-start loading time; model size and available
GPU memory also affect response speed. Ollama's default idle timeout remains
unchanged. An older installation
may still have a named Docker volume; preserve it until its models are copied and
verified. To stop only the AI service, run `docker compose stop ollama`. The rest of
the app can run without it.

Questions use local semantic search with an additional keyword match. Document
passages and embeddings are indexed in the application database on the first
question and reused until a document, embedding model or indexing format changes.
The first question after a change can therefore take longer. Indexes are
deleted with their documents. The separate **Search project knowledge** remains
exact-text search.

PDF citations show physical page numbers, including for previously uploaded PDFs.
Other formats do not have reliable page references and are labelled accordingly.
OCR is not available, so image-only pages cannot be searched. Semantic retrieval,
follow-up interpretation, answers and citations can be wrong or miss relevant
information. Draft documents are included and labelled; check the passages before
relying on an answer. Authentication and document handling are not
production-ready.

### Optional online AI

The project model panel supports ChatGPT/OpenAI, Claude/Anthropic, Gemini/Google,
Mistral AI, and OpenRouter for document questions and WBS generation. Each needs its own API
account, API key and model access; a consumer chat subscription does not
necessarily include API access. API use may incur charges.
Claude API billing and credits are separate from a Claude chat subscription.
OpenAI API billing and limits are also separate from ChatGPT subscriptions.

In **Documents** or **WBS**, open **AI model → Online provider setup**. A project
admin can select a provider, enter its model ID and API key, then save. Project
members can use the configured model; the key is never displayed again. Leave
the key blank when editing an existing project configuration to keep it, or
remove the project key using the button.

For Mistral AI, create a key in [Mistral Studio](https://console.mistral.ai/api-keys)
and select **Mistral AI** in the provider setup. The default model ID is
`mistral-small-latest`; choose a chat model with JSON output support and check
your account's model access and pricing. A Mistral HTTP 402 indicates an
organization billing issue; check [billing and credits](https://admin.mistral.ai/organization/billing),
your plan and spending limits.

For OpenRouter, create an API key in [OpenRouter](https://openrouter.ai/settings/keys)
and enter the full model ID from its [model catalog](https://openrouter.ai/models),
for example `google/gemini-3.5-flash-lite`. Choose a model that supports JSON
output; availability, pricing, and rate limits vary. No model is selected by
default. OpenRouter routes project content to an upstream model provider, whose
data practices also apply. Review OpenRouter's privacy settings and the model
provider's policies before sending project data.

Direct Grok/xAI integration is no longer listed. Existing Grok WBS drafts remain
available, and any old project xAI credentials remain in the database until an
admin removes them through the project provider DELETE API. Old `XAI_API_KEY`
and `XAI_MODEL` entries in `.env` are no longer used.

**Local use only:** project keys are stored **unencrypted in the database**,
including its backups. Anyone with database access can read them. Use only on a
trusted local machine and network. Do not use this key
storage for production or sensitive credentials. In-app key storage is disabled
when OIDC sign-in is used. A production deployment needs a
proper secrets manager, authenticated authorization and HTTPS.

Existing server-wide keys in `.env` remain supported and are available across
projects. A project configuration overrides its corresponding server-wide key;
removing it exposes the server-wide configuration again if present. See
`.env.example` for the optional server settings. Changing `.env` requires
recreating the backend, interrupting active requests. Model availability, pricing,
retention policies and supported features depend on the provider and account.

Before each online request, confirm that sending project content is permitted.
WBS generation sends extracted scope text and matching supporting passages;
document chat sends the question, recent chat history and matching passages.
Provider data handling and billing policies apply. Local Ollama embeddings are
still required for document chat and supporting-document search. Stopping an
online request closes the app's connection, but the provider may continue
processing or charge for it.
**Send to Schedule** on the WBS page adds the saved draft as a new schedule
version with draft dates (Monday–Friday, effort or 1 day, no AI). Jira links made
on an earlier schedule version are not carried over. **Save MS Project file**
downloads the same Project XML instead.

The project **Overview** shows the workflow (documents → WBS → schedule → Jira
tickets → risks), marks completed steps and offers the next one.

Generated WBS drafts are structured as Epic → Story → Task, and the WBS table
labels each row. Imported files keep their own outline and are labelled by level.
In the app, online WBS generation processes up to three scope batches concurrently. This can
reduce waiting time but may increase provider rate-limit errors, and Epic and Story
grouping can differ from sequential generation. All scope text is still processed.
OpenRouter WBS requests allow up to 8,192 output tokens per scope or dependency
batch, including any reasoning tokens counted by the model. The higher limit
can increase processing time and charges and does not guarantee completion.
Backend logs record provider request durations and WBS phase timings and counts,
but not the request content or API keys.

## Draft WBS

Open a project, select **WBS**, and choose a local or configured online model in the AI model panel.
The model selection is shared with **Documents**. Choose one primary scope document
and optionally supporting documents.
All extracted scope text is processed in batches; relevant supporting passages are
retrieved for each batch. Supporting-document searches are prepared together to
reduce repeated embedding requests. Generation can take a long time for larger documents and creates a new saved
draft version without replacing earlier versions.

While WBS generation or document chat is running, **Stop** cancels the request.
For local models it also attempts to unload the selected model. A stopped WBS is not
saved, and existing drafts and unsaved edits remain intact. Stopping can take
longer during document extraction. The result reports if unloading fails or
another tracked application request is using the model. Ollama is shared with
other clients, which the app cannot track; unloading may affect them. Operation
tracking requires a single backend worker/instance. Restarting the backend
interrupts its tracked requests.

Project members can edit nested WBS items, owners, effort and dependencies, then
save the draft. The spreadsheet-style table supports direct cell editing; use
**Details** on a row to change its parent, review sources or remove it, and
**+ Child** to add a nested item. Viewers can read drafts but cannot
generate or edit them. Unsaved changes remain
local until saved; concurrent edits require reloading rather than overwriting.

Use **Import WBS** to create a separate draft from an Excel `.xlsx`, native Microsoft
Project `.mpp`, or Microsoft Project XML file; no AI model is needed for import.
The first visible Excel worksheet must have a header row containing **Title**,
**Name**, or **Task Name**. To preserve nesting, include either **WBS** (dotted
numeric codes such as `1.1.2`, formatted as text) or **Outline Level** (positive
integers, with parents before children). Without either column, rows become
top-level items. Optional columns include **ID** or **Task ID**, **Description** or **Notes**, **Owner**
or **Resource Names**, **Effort (person-days)**, and **Dependencies** or
**Predecessors**. Replace formulas in imported columns with their values before
importing.

Imports retain task hierarchy, names, notes, resource names, work in person-days,
and predecessor descriptions when available. Project work is converted to days
using the source project's time-unit settings. Dependencies are editable text, not
linked schedule relationships. Displayed WBS numbers are regenerated, while
original task IDs and WBS codes are shown beside the items for reference. Dates,
durations, calendars, costs, actuals and
other scheduling data are not imported. The original file is not retained; keep
it separately and review imported details against it. Imports do not create an
approved baseline. The backend image includes Java and the LGPL-licensed MPXJ
library to read native Project files.

The model processes scope text in batches; batches that reach the model response
size are split and processed again. The draft may still omit work. Generated work, citations,
person-day estimates and dependencies require human review. Citations are
model-selected, not independently verified. Dependencies
are suggested only between earlier-listed work packages within each batch and can
miss other relationships;
they are not committed schedule links. No baseline is approved or applied. Extraction
can miss images, scanned pages and document content such as DOCX tables.

Drafts retain generated work and document metadata even if a source document is
deleted. Source passages are not stored in the draft; deleted or changed documents
are marked unavailable. Deleting a document does not delete WBS drafts derived from it.

## Gantt schedules

Open a project's **Schedule** tab and import a native Microsoft Project `.mpp`
file. Members, managers and admins can import; viewers can inspect saved
schedules. Each import creates a separate, read-only schedule version and does
not modify WBS drafts. The original file is not retained. The upload limit is
`MAX_DOCUMENT_SIZE_MB` (20 MiB by default).

The project Overview visualizes the latest imported schedule. Select a progress
category to explore its tasks; summary rows are excluded from the counts. In
Schedule, the progress chart and task search filter the table and timeline.
Filtering hides dependency arrows whose endpoints are not visible.

The table displays task IDs, names, start and finish times, durations,
predecessors and lag, resource assignments, percent complete, milestones,
total slack, cost and priority when supplied by the file. Scroll the task table
and timeline separately to see all columns and dates. The timeline displays
summary and task bars, milestones and supported dependency arrows. Tasks with
missing or invalid dates remain visible in the table without bars; external
or unavailable dependencies may not have arrows.

The chart uses calendar-day positions and approximate progress fills; it does
not calculate working calendars, dependency lag, critical paths or a new
schedule. Imported source values are shown without recalculation. A resource
pool with no tasks cannot be displayed as a schedule. Previous WBS imports did
not retain scheduling dates, so import the `.mpp` file again in **Schedule**.
