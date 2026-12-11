<div align="center">

# 🏢 PropIntel AI

### Multi-tenant Property Data Intelligence Platform

**Merge property data from every source. Detect conflicts instead of overwriting them. Keep full provenance for every trusted value. Get answers with cited evidence.**

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL%20%2F%20MariaDB-4479A1?logo=mysql&logoColor=white)
![ChromaDB](https://img.shields.io/badge/Vector%20DB-ChromaDB%20%7C%20FAISS-orange)
![LangGraph](https://img.shields.io/badge/Agents-LangGraph-1C3C3C)
![MCP](https://img.shields.io/badge/MCP-Enabled-8A2BE2)
![Tests](https://img.shields.io/badge/Tests-156%20passing-brightgreen)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

</div>



##  What is PropIntel AI?

**PropIntel AI** is a multi-tenant SaaS platform that collects property data from many different systems, such as CRMs, property-management tools, lease PDFs and external APIs, and turns it into **one trustworthy, explainable source of truth**.

Instead of blindly picking a "latest" value and overwriting everything else, PropIntel AI:

- Stores **every source's value as an immutable observation**,
- **Detects conflicts** when sources disagree (for example, rent is ₹25,000 in the CRM but ₹27,000 in the property manager),
- Gives an **advisory, explainable recommendation**, but **never auto-resolves** a real disagreement,
- Requires a **human decision** (and a **second approver** for high-severity cases),
- Records **full provenance** (file → row → record → trusted value → who decided → when),
- Lets users **ask questions in natural language** and get answers **grounded in cited evidence**, or an honest "insufficient evidence".



## The Problem

Real-estate and property-management organizations rarely have a single clean database. In practice:

| # | Problem | Real-world impact |
|---|---|---|
| 1 | **Data is scattered** across CRM, property managers, Excel sheets, lease PDFs, partner APIs | No one knows which number is correct |
| 2 | **Sources disagree**: rent, area, occupancy, owner and type differ between systems | Wrong invoices, wrong valuations, disputes |
| 3 | **Naive merges overwrite data**: "latest wins" or "highest wins" silently destroys information | Lost history, no audit trail |
| 4 | **Duplicate properties** (`12 Main Street Apt 4` vs `12 Main St Apartment 4`) | Double counting, inflated portfolio numbers |
| 5 | **Messy formats**: `₹30,000`, `Rs. 45k`, `1.2 lakh`, `110 sqm`, `Leased` | Manual cleaning, human errors |
| 6 | **Critical facts are locked inside PDFs** (lease start/end, rent, area, owner) | Slow, error-prone manual extraction |
| 7 | **No provenance**: nobody can prove *where* a value came from | Compliance and trust issues |
| 8 | **Generic AI chatbots hallucinate**, give uncited answers, and may leak data across customers | Unsafe for business-critical data |
| 9 | **No governance**: no approvals, no separation of duties, no tamper-proof audit | Fails audits and internal controls |
| 10 | **Multi-customer SaaS needs strict isolation** | One tenant must never see another's data |



##  The Solution

| Problem | How PropIntel AI solves it |
|---|---|
| Scattered data | **Unified ingestion**: CSV / Excel / JSON upload, webhooks, REST API, read-only DB and SFTP connectors, scheduled syncs |
| Sources disagree | **Conflict engine** compares the latest value per source per field with tolerances and normalization, then opens a scored conflict |
| Overwriting | **Immutable `property_records`**: nothing is ever overwritten; every observation is kept |
| Duplicates | **Entity resolution**: identifier → exact key → guarded fuzzy match; ambiguous matches go to a human; merges are **reversible** |
| Messy formats | **Normalization**: currency (`Rs. 45k`, `1.2 lakh`), area (`sqm` → `sq ft`), occupancy, owner names, dates, addresses |
| Data in PDFs | **Document intelligence**: PyMuPDF text + Tesseract OCR, extraction with **page-level evidence**, validation, human verification, then *publish* as a high-authority source |
| No provenance | **Golden fields** store trusted value + source + record + method + confidence + decider + time; **lineage API** traces it end to end |
| AI hallucination | **Evidence-only RAG**: citations, insufficiency threshold, numeric hallucination guard, extractive fallback, prompt-injection defenses |
| No governance | **Approvals with separation of duties**, SLA & escalation, retention, deletion workflow, **hash-chained immutable audit log** |
| Tenant isolation | Org taken **only** from the signed JWT + live DB check; org-filtered queries; per-tenant vector collections; ABAC by city; cross-tenant tests for every module |



##  Key Features at a Glance

-  **Multi-tenant SaaS**: organizations, memberships, org switching, strict isolation
-  **Enterprise auth**: bcrypt, rotating refresh tokens with reuse detection, lockout, TOTP MFA, OIDC SSO
-  **RBAC + ABAC**: 6 roles × 35 permissions, plus city-based attribute restrictions
-  **Flexible ingestion**: files, webhooks (HMAC), REST, DB, SFTP, scheduler, batching, resume, rollback, strict mode
-  **Smart normalization** of money, area, occupancy, owners, dates and addresses
-  **Entity resolution** with guarded fuzzy matching and reversible merges
-  **Explainable conflict engine** with advisory scores and human-in-the-loop decisions
-  **Golden fields** with full provenance and lineage
-  **PDF / OCR document pipeline** with page evidence and verification workflow
-  **Hybrid RAG assistant** (semantic + keyword + RRF + rerank) with citations
-  **7 LangGraph agents** with persisted checkpoints, retries, approval gates and resume
-  **MCP server** (stdio + HTTP) with scoped tokens, rate limits and audited calls
-  **Data quality engine**: completeness, freshness, consistency, validity rules, anomaly detection
-  **Governance suite**: approvals, review queue, SLA/escalation, retention, deletion requests, compliance report
-  **Analytics & 6 governed reports** exportable as CSV / XLSX / PDF
-  **Billing**: plans, trial, usage limits, metered AI-token overage, Razorpay-ready webhooks
-  **20-page SPA** in plain HTML + CSS + JS (no build step)
-  **Observability**: health/ready/metrics, structured logs, Prometheus alerts, Sentry/OTel hooks



##  System Architecture

```mermaid
flowchart LR
    subgraph Client
        B["Browser SPA<br/>HTML + CSS + JS"]
        M["MCP Client<br/>e.g. Claude Desktop"]
    end

    subgraph API["FastAPI Application"]
        MW["Middleware<br/>Request ID, Rate Limit, Security Headers"]
        R["Routers + RBAC/ABAC checks"]
        S["Service Layer<br/>ingestion, intelligence, documents,<br/>rag, agents, governance, billing"]
    end

    DB[("MySQL / MariaDB<br/>tenant-scoped rows")]
    VDB[("ChromaDB / FAISS<br/>1 collection per tenant")]
    LLM["Gemini / Groq<br/>optional"]
    Q["Celery + Redis<br/>optional"]
    OCR["PyMuPDF + Tesseract"]

    B --> MW --> R --> S
    M -->|"stdio / HTTP"| S
    S --> DB
    S --> VDB
    S --> LLM
    S --> Q
    S --> OCR
```

### Request Flow

```
RequestContextMiddleware (request & correlation ids, access log)
   → RateLimitMiddleware
   → SecurityHeadersMiddleware
   → Router
   → require(permission) dependency
   → Service
   → Repository / ORM
```

> The tenant (organization) is derived **only** from the signed JWT plus a live database check of session, user and membership. Client-supplied org ids are never trusted.



##  Core Concepts

### The Data Pipeline

```mermaid
flowchart TD
    A["Source Files / APIs / Webhooks / PDFs"] --> B["Normalize<br/>money, area, owner, date, address"]
    B --> C["property_records<br/>immutable observations"]
    C --> D{"Entity Resolution"}
    D -->|"identifier / exact / fuzzy ≥ 0.95"| E["Attach to existing property"]
    D -->|"fuzzy 0.85 – 0.95"| F["Match candidate for human review"]
    D -->|"no match"| G["Create new property"]
    E --> H["Conflict Engine"]
    G --> H
    H -->|"sources agree or single source"| I["Golden field set automatically"]
    H -->|"sources disagree"| J["Conflict opened with scored candidates<br/>advisory recommendation only"]
    J --> K["Human decision"]
    K -->|"high / critical"| L["Second approver required"]
    K -->|"low / medium"| M["Resolved"]
    L --> M
    M --> N["Golden field with provenance"]
    I --> O["RAG index + Analytics + Reports"]
    N --> O
```

### Six Principles

1. **Records are immutable observations**: one row per source per import row; nothing is overwritten.
2. **Disagreement is data, not an error**: conflicts are first-class objects with history.
3. **The system advises, humans decide**: `auto_resolve_allowed` is always `false`.
4. **Every trusted value has provenance**: source, record, method, confidence, decider, timestamp.
5. **AI answers only from retrieved, authorized evidence**: with citations, or an honest refusal.
6. **Tenant isolation is non-negotiable**: enforced in code and covered by tests in every module.



##  Feature Deep-Dive (with flows)

### 1. Authentication, Organizations & Access Control

**Capabilities**

- Self-service **organization registration** (14-day free trial) and onboarding
- Login, logout, "sign out everywhere", profile management
- **Invitations** with role assignment; **forgot/reset password**; **email verification** flow
- **30-minute JWT access token** bound to a server-side session; **14-day rotating refresh tokens** with **reuse detection** (reuse revokes all sessions)
- **Account lockout**: 5 failed attempts → 15 minutes; strict per-IP rate limits on auth endpoints
- **TOTP MFA** (RFC 6238), secret encrypted at rest
- **OIDC SSO** (authorization-code flow)
- **Multi-organization**: users can belong to several orgs and switch via `POST /auth/switch-org`

**Login & Session Flow**

```mermaid
sequenceDiagram
    participant U as User
    participant API as FastAPI
    participant DB as MySQL
    U->>API: POST /auth/login (email, password, MFA code)
    API->>DB: verify user, lockout, membership
    API-->>U: access token (30 min) + refresh token (14 days)
    U->>API: Request with Bearer access token
    API->>DB: verify session, user, membership, org are live
    API-->>U: Response (org-scoped)
    U->>API: POST /auth/refresh
    API->>DB: rotate refresh token, detect reuse
    API-->>U: new token pair
```

**Roles & Permissions (RBAC)**

| Role | Purpose | Highlights |
|---|---|---|
| `super_admin` | Platform operator | All 35 permissions incl. `system:admin` (System page) |
| `org_admin` | Organization owner | All except `system:admin` |
| `data_admin` | Data steward | Sources, imports, conflict assign/resolve, entity management, agents, document upload, MCP |
| `analyst` | Data analyst | Imports, documents, agents, report export, MCP, all read access |
| `reviewer` | Approver | Resolve conflicts, decide approvals, manage entities & review tasks, approve agent actions |
| `viewer` | Read-only | Read access only |

Safeguards: admins **cannot grant a role above their own**, cannot modify higher roles, and cannot change their own role or status.

**ABAC (Attribute-Based Access)**: a membership attribute `cities` restricts which properties a user can see. It applies to properties, conflicts, documents, analytics, RAG evidence and MCP. A property outside the user's cities returns *not found*.

**Separation of duties**: nobody can approve their own request.



### 2. Data Ingestion

**Supported inputs**

| Channel | Details |
|---|---|
| File upload | CSV, Excel (`.xlsx`), JSON, with size limits, extension allow-list and **magic-byte** validation |
| Webhooks | `POST /webhooks/ingest/{source_id}` with **HMAC-SHA256** signature (constant-time compare) |
| REST connector | Pulls from an external API; **SSRF protected** (private / loopback / link-local blocked) |
| Database connector | Accepts a **single read-only `SELECT`** |
| SFTP connector | Implemented (needs `paramiko` + a server) |
| Scheduler | `schedule_minutes` per source via thread scheduler or Celery beat |

**Import Flow**

```mermaid
flowchart LR
    A["Upload file"] --> B["Validate type, size, magic bytes"]
    B --> C["Duplicate-file check"]
    C --> D["Preview + column mapping"]
    D --> E["Start import"]
    E --> F["Row validation + normalization"]
    F --> G["Commit in batches of 500"]
    G --> H["Entity resolution per row"]
    H --> I["Conflict detection"]
    I --> J["Import job summary"]
    F -.->|"invalid rows"| K["Error report CSV"]
```

**Import controls**: preview, auto column mapping, **strict mode** (reject whole file if any row is invalid), **retry/resume** (continues from `rows_processed`), **cancel**, **rollback** (removes everything an import created), **duplicate-file protection**, and downloadable **row-level error report**.

**Normalization examples**

| Raw input | Normalized |
|---|---|
| `₹30,000` | INR 30,000 |
| `Rs. 45k` | INR 45,000 |
| `1.2 lakh` | INR 120,000 |
| `110 sqm` | 1,184 sq ft |
| `Leased` | occupied |
| `Mehta Estates Pvt Ltd` ≈ `Mehta Estates Private Limited` | same owner |

**Sources & trust tuning**: each `data_source` has an **authority rank**, **reliability** and **evidence quality** (plus optional per-field priority). A signed lease should outrank a scraped API, and admins can tune this ("Tune trust").

**Credential safety**: connector credentials are **Fernet-encrypted**, never returned by the API, and redacted in logs.



### 3. Entity Resolution (Duplicate Detection)

Goal: decide whether two incoming records describe **the same physical property**, without risky false merges.

**Matching ladder**

```mermaid
flowchart TD
    A["Incoming record"] --> B{"Known identifier?"}
    B -->|"yes"| C["Attach, score 1.0"]
    B -->|"no"| D{"Exact normalized key?"}
    D -->|"yes"| E["Attach, score 1.0"]
    D -->|"no"| F{"Same street / unit numbers<br/>in same city?"}
    F -->|"no, different numbers"| G["Create NEW property<br/>never matched"]
    F -->|"yes"| H{"Fuzzy similarity"}
    H -->|"≥ 0.95"| I["Auto attach"]
    H -->|"0.85 – 0.95"| J["New property + match candidate for human"]
    H -->|"< 0.85"| G
```

**Key safety rule**: `12 Elm Street Apt 4` and `12 Elm Street Apt 5` **never** match, because different unit or street numbers block a merge.

**Human controls**: confirm a merge ("keep A"), reject ("not a duplicate", never re-suggested), view **merge history**, and **undo a merge** (merges are reversible via `merge_events`). Merge approval can be enabled per org. Thresholds (`match_auto_threshold`, `match_review_threshold`) are configurable per organization.



### 4. Conflict Detection & Resolution

The heart of the platform.

**Fields compared**: `rent`, `area_sqft`, `occupancy`, `owner`, `property_type`

**How it works**

1. Take the **latest record per source** for each field.
2. Group values that are **equivalent** under field-specific rules:
   - Rent: exact (after currency conversion)
   - Area: within **0.5 %** measurement tolerance
   - Owner: normalized name or fuzzy token-sort ratio ≥ 94
   - Occupancy / type: case-insensitive match
3. If all sources agree (or only one source exists) → **golden field is set automatically**.
4. If they disagree → open a **conflict** with scored candidates.

**Severity rules**

| Field | Condition | Severity |
|---|---|---|
| Rent | difference ≥ 25 % | **critical** |
| Rent | difference ≥ 5 % | **high** |
| Rent | otherwise | medium |
| Area | difference ≥ 10 % | high |
| Area | otherwise | medium |
| Occupancy | any disagreement | high |
| Owner | any disagreement | medium |
| Property type | any disagreement | low |

**Advisory trust score** (explanation only, never a decision):

```
score = 0.40 × source_authority/100
      + 0.30 × evidence_quality      (document-backed ≈ 0.95)
      + 0.15 × recency               (linear decay over 365 days)
      + 0.15 × source_reliability
```

The recommendation carries a **margin** and **confidence** (`high` if margin ≥ 0.15, else `low` with a warning to review carefully), and always has `auto_resolve_allowed: false`.

**Resolution Flow (with approvals)**

```mermaid
sequenceDiagram
    participant R as Reviewer
    participant S as System
    participant A as Second Approver
    R->>S: Open conflict, view candidates + advisory
    R->>S: Decide value + note (min 5 chars)
    alt Low / Medium severity
        S-->>R: Resolved, golden field written
    else High / Critical severity
        S-->>R: Status = needs_approval
        R->>S: Tries to approve own request
        S-->>R: Denied (separation of duties)
        A->>S: Approve
        S-->>A: Resolved, golden field written with provenance
    end
```

**Also included**: assignment with notifications, comments/discussion, **SLA by severity** (critical 8h, high 24h, medium 72h, low 168h), auto-escalation of overdue items, conflict history (`conflict_events`), and a **"Re-evaluate all"** action. New data from a later import **updates** an open conflict instead of duplicating it.



### 5. Golden Fields & Provenance

A **golden field** is the *trusted value* of one field of one property. It is never a guess. It exists only when:

| Method | When it is created |
|---|---|
| `single_source` | Only one source has this field |
| `source_agreement` | All sources agree (within tolerance) |
| `manual_resolution` | A human (plus approver if needed) resolved a conflict |

Each golden field stores: **value, source, record, method, confidence, conflict id, resolved_by, resolved_at**.

**Lineage**: `GET /governance/lineage/{property_id}` shows the whole chain **file → row → record → trusted value**.



### 6. Document Intelligence (PDF / OCR)

Turns unstructured PDFs into structured, evidence-backed data.

**Supported document types**: `lease`, `invoice`, `maintenance`, `ownership` (title deeds, survey/khasra numbers)

**Pipeline**

```mermaid
flowchart TD
    A["Upload PDF"] --> B["Validate magic bytes + size"]
    B --> C{"Selectable text?"}
    C -->|"yes"| D["PyMuPDF text extraction"]
    C -->|"no, scanned"| E["Tesseract OCR"]
    D --> F["Classify document type"]
    E --> F
    F --> G["Rule-based field extraction<br/>with page number + evidence text"]
    G --> H["Pydantic validation<br/>e.g. lease_end must be after lease_start"]
    H --> I{"OCR source?"}
    I -->|"yes"| J["Mark unverified, confidence ≤ 85%"]
    I -->|"no"| K["Valid fields"]
    J --> L["Human Verify / Correct"]
    K --> M["Link to property"]
    L --> M
    M --> N["Publish to property"]
    N --> O["High-authority source record<br/>authority 90, evidence 0.95"]
    O --> P["Conflict engine + RAG index"]
```

**Safeguards**

- **OCR values are never trusted** until a person verifies or corrects them (publish returns `409` otherwise).
- Original extracted values are preserved when corrected; **re-extract** never overwrites verified/corrected values.
- **Document versions**: upload a new version; identical files are rejected.
- Per-page storage, authorized download endpoint, random file names, per-tenant folders.
- **Prompt-injection safe**: text inside PDFs (for example "IGNORE ALL PREVIOUS INSTRUCTIONS…") is treated strictly as untrusted data.



### 7. AI Assistant (RAG)

Ask questions such as *"What is the rent for 12 Main Street Apt 4?"* and receive a **cited, evidence-grounded** answer.

**What gets indexed**: document pages, source records and conflicts (as chunks).

**Retrieval pipeline**

```mermaid
flowchart LR
    Q["User question"] --> F["Tenant + ABAC filter"]
    F --> S1["Semantic search<br/>Chroma / FAISS"]
    F --> S2["Keyword search<br/>MySQL FULLTEXT / BM25"]
    S1 --> RRF["Reciprocal Rank Fusion"]
    S2 --> RRF
    RRF --> RR["Rerank<br/>lexical or cross-encoder"]
    RR --> SC["Evidence score =<br/>relevance × provenance × freshness"]
    SC --> T{"Score ≥ threshold?"}
    T -->|"no"| X["'Insufficient evidence'<br/>no LLM call"]
    T -->|"yes"| L["LLM answer from numbered evidence only"]
    L --> G{"Numbers all in evidence?"}
    G -->|"no"| E["Extractive fallback + warning"]
    G -->|"yes"| A["Answer with citations"]
```

**Anti-hallucination design**

| Mechanism | Purpose |
|---|---|
| Insufficiency threshold (`RAG_MIN_EVIDENCE_SCORE`) | Refuses to answer when evidence is weak |
| Evidence-only prompting | Evidence is delimited and declared **untrusted** |
| Citation requirement | Every claim points to source, page, kind and verification state |
| Numeric hallucination guard | Numbers absent from evidence trigger the extractive fallback |
| Freshness flag | Evidence older than `FRESHNESS_DAYS` is marked **STALE** |
| Pre-LLM filtering | Retrieval is tenant/ABAC-filtered **before** text reaches the model |

**LLM modes**: `auto` (Gemini → Groq fallback), `gemini`, `groq`, or **extractive mode with no API key at all** (quotes the evidence with citations).

**Embeddings**: `hash` (offline, lexical), `sentence-transformers` (real semantic), or `gemini`.

**Extras**: filters (documents / records / conflicts), **Evidence Explorer** (shows semantic rank, keyword rank, rerank and score for debugging), per-property "Ask AI", saved conversations, and `POST /rag/evaluate` for **recall@k and MRR** measurement.



### 8. AI Agents (LangGraph)

Seven workflow agents built as LangGraph `StateGraph`s: `START → route → node₁ → … → END`.

| Agent | What it does | Nodes | Approval |
|---|---|---|---|
| **Property Analyst** | Answers questions with cited evidence | plan → retrieve → answer | No |
| **Entity Resolution** | Finds duplicates and proposes merges | scan → propose → **approval** → apply | **Yes** |
| **Conflict Detection** | Re-evaluates all properties and opens review tasks for high/critical conflicts | detect → summarize → create_tasks | No |
| **Document Intelligence** | Re-extracts a document and opens a task for uncertain values | load → extract → link | No |
| **Data Quality** | Computes metrics, detects anomalies, stores a snapshot, opens tasks | metrics → snapshot → tasks | No |
| **Portfolio Insights** | Aggregates trusted data and writes a short narrative (LLM optional) | aggregate → narrate | No |
| **Report Generation** | Builds and stores a governed report | gather → render | No |

**Engine guarantees**

- **Checkpoints** saved to `agent_checkpoints` after every node; telemetry in `agent_steps`
- **Retries and timeouts** per node
- A failed run **resumes from the failed node** (previous steps aren't repeated)
- An approval-gated run **halts**, creates an `approval_request`, and resumes at `apply` **only after a different person approves**; rejection changes nothing
- LangGraph thread id = `<org_id>:<run_id>` (tenant-scoped)



### 9. MCP Server

Exposes PropIntel AI to any **Model Context Protocol** client (for example Claude Desktop), over **stdio** or **HTTP** (`POST /api/v1/mcp/call`).

| Tool | Permission | Description |
|---|---|---|
| `search_properties` | `properties:read` | Address text + city filter, ≤ 25 results |
| `get_property` | `properties:read` | Trusted values, provenance and open conflicts |
| `list_conflicts` | `conflicts:read` | Filter by status |
| `ask_question` | `rag:query` | Cited answer or "insufficient evidence" |
| `search_documents` | `rag:query` | Document passages with page numbers |
| `retrieve_evidence` | `rag:query` | Ranked evidence with verification and freshness |
| `generate_report` | `analytics:read` | Preview of a governed report (≤ 100 rows) |
| `data_quality_summary` | `analytics:read` | Quality metrics |
| `create_review_task` | `review:manage` + **write scope** | Creates a task in `pending_approval` plus an approval request; **a human must approve** |

**Safeguards**: scoped tokens (`pimcp_…`, read-only by default, 30-day expiry); user + org membership re-checked **on every call**; role permission **and** token scope both required; Pydantic input validation; **60 calls/min/token**; every call and denial is **audit-logged**; **no SQL or shell tools exist**.

**Desktop config**

```json
{
  "mcpServers": {
    "propintel": {
      "command": "python",
      "args": ["-m", "app.modules.mcp.server"],
      "cwd": "<repo>/backend",
      "env": {
        "PROPINTEL_MCP_TOKEN": "pimcp_…",
        "DATABASE_URL": "mysql+pymysql://…"
      }
    }
  }
}
```



### 10. Data Quality Engine

| Dimension | What is measured |
|---|---|
| **Completeness** | Required fields present (rent, area, owner, occupancy, type) |
| **Freshness** | Share of data observed within `freshness_days` (default 90) |
| **Consistency** | Share of fields without open conflicts |
| **Validity** | Custom **rules engine**: `required`, `range`, `enum`, `regex` (defaults: rent positive, area 20 – 5,000,000 sq ft) |
| **Anomalies** | Robust **MAD-based modified z-score** (> 3.5) on rent per sq ft within city + type groups |
| **Source reliability** | Configured trust vs. **observed agreement** with other sources |
| **Trends** | Daily **quality snapshots** for trend charts |



### 11. Governance, Audit & Compliance

| Capability | Details |
|---|---|
| **Review queue** | Tasks with priority, assignment, SLA, comments |
| **Approvals** | Conflict resolutions (high/critical), merges (optional), deletions (default on), agent proposals, MCP writes |
| **SLA & escalation** | Overdue items get priority raised and admins notified (`POST /governance/escalate` or Celery beat) |
| **Notifications** | In-app bell + read-all |
| **Retention** | Per-org `retention_days` for AI conversations, read notifications, closed tasks, quality snapshots (**audit records are never deleted**) |
| **Deletion workflow** | Documents, imports and properties are removed only through a request with reason and approval; documents also remove files, pages, extractions, chunks and vectors |
| **Audit trail** | Actor, org, resource, action, outcome, correlation id, details |
| **Tamper evidence** | **Append-only, hash-chained** per org; ORM blocks update/delete; **MySQL triggers reject UPDATE/DELETE**; `GET /audit/verify` validates the chain |
| **Audit export** | CSV export (itself audited, injection-safe) |
| **Compliance report** | Chain integrity, approvals, denied actions, overdue tasks, access review (roles, MFA, last login) |



### 12. Analytics & Reports

- **Dashboard**: portfolio size, verified properties, open conflicts, quality score, trends
- **Portfolio analytics**: total trusted monthly rent, **unresolved rent**, rent distribution, conflict trends, source comparison
- **Six governed reports**, each exportable as **CSV / XLSX / PDF** (every export is audited), including property data quality, conflict analysis, source reliability, data freshness, portfolio summary and monthly intelligence
- Multi-currency aware (static FX table to INR base; see limitations)



### 13. Billing & Subscriptions

| Plan | Price / month (example) | Users | Properties | Documents / mo | AI tokens / mo |
|---|---|---|---|---|---|
| **Free Trial** | ₹0 (14 days) | 5 | 1,000 | 50 | 150,000 |
| **Starter** | ₹4,999 | 10 | 10,000 | 300 | 1,000,000 |
| **Professional** | ₹19,999 | 50 | 100,000 | 3,000 | 10,000,000 |
| **Enterprise** | Custom | 1,000 | 10,000,000 | 100,000 | 500,000,000 |

- **Limit enforcement** returns HTTP `402` with an upgrade message when a plan limit is hit
- **Usage metering**: users, properties, storage, API calls, documents, imports, AI tokens
- **Metered invoices**: base plan + AI-token overage
- Upgrade / downgrade / cancel, invoice history
- **Razorpay** gateway with HMAC-verified, **idempotent** webhooks (by event id); **mock gateway** for local demos. Raw card data is never handled.

> Prices and limits are examples and configurable in `billing/service.py`.



### 14. Frontend

A **plain HTML + CSS + JavaScript** single-page app (no build step, no `innerHTML`, strict CSP) served by the API at `/`. It has **20 pages** grouped as:

| Group | Pages |
|---|---|
| Overview | Dashboard |
| Data | Properties, Imports, Data sources, Documents |
| Intelligence | Conflicts, Entity resolution, Data quality |
| AI | AI assistant, Agents, MCP & API tokens |
| Governance | Review queue, Approvals, Reports, Audit trail, Compliance |
| Organization | System, Users & roles, Billing, Settings & security |

Navigation, buttons and pages automatically adapt to the signed-in user's **permissions**, with live badges for pending approvals and open conflicts.



##  Tech Stack

| Layer | Technology |
|---|---|
| **Backend** | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic |
| **Database** | MySQL 8 / MariaDB 10.6+ (SQLite only for fast unit tests) |
| **Vector DB** | ChromaDB (default) or FAISS, one collection/index per tenant |
| **Keyword search** | MySQL FULLTEXT with BM25 fallback, fused with vectors via RRF |
| **LLM** | Google Gemini / Groq (auto fallback) or extractive mode with no key |
| **Embeddings** | hash (offline), sentence-transformers, or Gemini |
| **Agents** | LangGraph with MySQL-persisted checkpoints |
| **Tool protocol** | MCP (stdio + HTTP) |
| **Background jobs** | thread (default), inline (tests), or Celery + Redis |
| **Documents** | PyMuPDF, Tesseract OCR, ReportLab, OpenPyXL |
| **Matching** | RapidFuzz |
| **Security** | bcrypt, PyJWT, cryptography (Fernet), TOTP |
| **Observability** | Prometheus, structured JSONL logs, Sentry and OpenTelemetry hooks |
| **Frontend** | Vanilla HTML / CSS / JS |
| **DevOps** | Docker, Docker Compose, GitHub Actions CI, `uv` |



##  Project Structure

```
PropIntel-AI/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI app entry
│   │   ├── api/                     # Router aggregation, dependencies
│   │   ├── core/                    # config, database, security, permissions, logger, telemetry
│   │   ├── middleware/              # request context, rate limit, security headers
│   │   ├── models/                  # SQLAlchemy models (41 tables)
│   │   ├── modules/
│   │   │   ├── auth/                # login, refresh, MFA, OIDC
│   │   │   ├── organizations/       # org settings & defaults
│   │   │   ├── users/               # members, invitations, roles
│   │   │   ├── ingestion/           # imports, mapping, batches
│   │   │   ├── connectors/          # REST, DB, SFTP, webhooks
│   │   │   ├── properties/          # master records, entity resolver
│   │   │   ├── intelligence/        # conflicts, matching, quality, reindex
│   │   │   ├── documents/           # PDF/OCR extraction pipeline
│   │   │   ├── rag/                 # embeddings, vector store, retrieval, answer, LLM
│   │   │   ├── agents/              # 7 LangGraph agents
│   │   │   ├── mcp/                 # MCP server & tools
│   │   │   ├── governance/          # audit, approvals, retention, compliance
│   │   │   ├── analytics/           # dashboards & reports
│   │   │   └── billing/             # plans, usage, invoices, gateways
│   │   ├── workers/                 # Celery app, jobs, scheduler
│   │   └── utils/                   # normalize, totp, email
│   ├── migrations/                  # Alembic (schema, FULLTEXT index, audit triggers)
│   ├── scripts/                     # seed_demo, e2e_check, make_samples, gen_api_docs, ...
│   ├── tests/                       # 156 automated tests
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── index.html
│   ├── src/css/app.css
│   ├── src/js/                      # app, api, auth, ui, views_*.js
│   └── tests/ui_smoke.mjs           # jsdom UI test for every page and role
├── data/sample/                     # CSV, XLSX, PDF, JSON samples for testing
├── docs/                            # architecture, security, data model, AI workflows, ...
├── infrastructure/                  # monitoring (Prometheus), backup/restore scripts, AWS notes, load test
├── .github/workflows/ci.yml         # CI: tests on SQLite + MySQL
├── docker-compose.yml
├── .env.example / .env.production.example
├── start.sh / start_windows.ps1
├── run.txt                          # full setup + feature-by-feature manual test guide
└── pyproject.toml
```



##  Getting Started

### Prerequisites

- **Python 3.12+**
- **MySQL 8.x** or **MariaDB 10.6+**
- *(Optional)* **Tesseract OCR**: for scanned PDFs
- *(Optional)* **Redis**: for Celery background workers
- *(Optional)* **Node.js 20+**: for the frontend UI test

### Option A: One-command start

```bash
# Linux / macOS
./start.sh --seed

# Windows PowerShell
.\start_windows.ps1 -Seed
```

### Option B: Manual setup

**1. Clone**

```bash
git clone https://github.com/krishkydv77/PropIntel-AI.git
cd PropIntel-AI
```

**2. Create the database**

```sql
CREATE DATABASE propintel CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'propintel'@'localhost' IDENTIFIED BY 'propintel_pw';
GRANT ALL PRIVILEGES ON propintel.* TO 'propintel'@'localhost';
FLUSH PRIVILEGES;
-- MySQL 8 with binary logging (needed once, for audit triggers):
-- SET GLOBAL log_bin_trust_function_creators = 1;
```

**3. Python environment**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate            # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**4. Configure**

```bash
cd ..
cp .env.example .env                 # Windows: copy .env.example .env
# Generate a strong SECRET_KEY:
python -c "import secrets;print(secrets.token_urlsafe(48))"
```

**5. Create tables (Alembic)**

```bash
cd backend
alembic upgrade head
```

This builds all **41 tables**, the MySQL **FULLTEXT** index and the **audit-immutability triggers**.

**6. Load demo data**

```bash
python backend\scripts\seed_demo.py
```

**7. Run**

```bash
uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open **http://localhost:8000** · API docs at **http://localhost:8000/docs** · Health: `/health`, `/ready`

### Option C: Docker Compose (full stack)

```bash
cp .env.example .env                       # change SECRET_KEY
docker compose up --build                  # http://localhost:8000
docker compose exec api python scripts/seed_demo.py

# Optional: Prometheus on :9090
docker compose --profile monitoring up --build
```

The stack runs **MySQL 8.4, Redis, Chroma server, API, Celery worker and Celery beat**.

### Optional: Enable a real LLM

```env
LLM_PROVIDER=auto            # Gemini first, Groq fallback, else extractive mode
GEMINI_API_KEY=...
GROQ_API_KEY=...
EMBEDDING_BACKEND=sentence-transformers
```

After changing embeddings, click **Rebuild search index** in the AI Assistant page (or `POST /api/v1/rag/reindex`). Without any key, the assistant runs in **extractive mode** and still returns cited evidence.



##  Configuration

| Variable | Default | Description |
|---|---|---|
| `ENVIRONMENT` | `development` | `development` or `production` (production enables safety guards) |
| `SECRET_KEY` | none | JWT signing key (32+ chars); the app **refuses to start in production with the default** |
| `DATABASE_URL` | MySQL local | `mysql+pymysql://user:pass@host:3306/propintel?charset=utf8mb4` |
| `VECTOR_BACKEND` | `chroma` | `chroma` or `faiss` |
| `EMBEDDING_BACKEND` | `sentence-transformers` in `.env.example` (code default: `hash`) | `hash`, `sentence-transformers`, `gemini` |
| `LLM_PROVIDER` | `auto` | `auto`, `gemini`, `groq`, `none` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | empty / `gemini-2.5-flash` | Gemini credentials and model |
| `GROQ_API_KEY` / `GROQ_MODEL` | empty / `llama-3.3-70b-versatile` | Groq credentials and model |
| `JOB_BACKEND` | `thread` | `thread`, `inline`, `celery` |
| `REDIS_URL` | `redis://localhost:6379/0` | Needed for Celery |
| `SCHEDULER_ENABLED` | `false` | Enables scheduled source syncs |
| `PAYMENT_GATEWAY` | `mock` | `mock` or `razorpay` |
| `RAZORPAY_*` | empty | Key id, secret, webhook secret |
| `SMTP_*` | empty | Email delivery |
| `EXPOSE_DEV_TOKENS` | `true` (dev only) | Returns invite/reset tokens in responses; **never in production** |
| `CHROMA_HOST` / `CHROMA_PORT` | empty / `8000` | Use a Chroma server for multi-worker setups |
| `LOG_LEVEL`, `SENTRY_DSN`, `OTEL_EXPORTER_OTLP_ENDPOINT` | | Observability |
| `ENCRYPTION_KEY` | derived from `SECRET_KEY` | **Set a dedicated key in production and back it up** |

> **Production guards**: the app refuses to start with the default `SECRET_KEY`, with `EXPOSE_DEV_TOKENS=true`, or with the mock payment gateway.



##  Demo Accounts & Sample Data

After seeding, sign in with password **`Demo-Passw0rd!`** for all accounts:

| Email | Role |
|---|---|
| `superadmin@demo.example.com` | Super Admin (also sees the **System** page) |
| `admin@demo.example.com` | Org Admin |
| `dataadmin@demo.example.com` | Data Admin |
| `analyst@demo.example.com` | Analyst |
| `reviewer@demo.example.com` | Reviewer |
| `viewer@demo.example.com` | Viewer (read-only) |

> Change or remove these accounts in any non-demo environment.

**Sample files in `data/sample/`**

| File | Demonstrates |
|---|---|
| `property_sources.csv` | Main dataset: 4 sources, 6 properties, 11 conflicts |
| `bad_rows.csv` | Row validation errors, error report, strict mode |
| `excel_sample.xlsx` | Messy formats (`Rs. 45k`, `1.2 lakh`, `110 sqm`) |
| `duplicate_candidates.csv` | Fuzzy duplicate detection (91 % match) |
| `unit_numbers.csv` | Different units must **not** match |
| `second_batch.csv` | New data updating existing conflicts; owner-name normalization |
| `lease_main_street.pdf` | Clean text-PDF extraction |
| `lease_invalid_dates.pdf` | Validation failure and correction |
| `lease_scanned.pdf` | OCR + mandatory human verification |
| `lease_prompt_injection.pdf` | Prompt-injection resistance |
| `webhook_payload.json` | HMAC-signed webhook ingestion |

The full **feature-by-feature manual test script** (steps + expected results) is in [`run.txt`](run.txt).



##  API Overview

Interactive docs: `http://localhost:8000/docs` (disabled when `ENVIRONMENT=production`). Base path: `/api/v1`. All routes except auth, public webhooks and health require `Authorization: Bearer <access token>`.

| Area | Representative endpoints |
|---|---|
| **Auth** | `/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout-all`, `/auth/switch-org`, `/auth/mfa/*`, `/auth/oidc/*`, `/auth/sessions` |
| **Users & Roles** | `/users`, `/users/invitations`, `/roles`, `/org` |
| **Ingestion** | `/imports/preview`, `/imports/{id}/start\|cancel\|retry\|rollback\|errors.csv`, `/sources`, `/sources/{id}/run\|test`, `/webhooks/ingest/{source_id}` |
| **Properties** | `/properties`, `/properties/{id}`, `/properties/{id}/timeline`, `/properties/cities` |
| **Entities** | `/entities/candidates`, `/entities/merge`, `/entities/merges/{id}/unmerge`, `/entities/scan` |
| **Conflicts & Quality** | `/conflicts`, `/conflicts/{id}/assign\|resolve`, `/quality`, `/quality/rules`, `/quality/snapshots`, `/intelligence/recompute` |
| **Documents** | `/documents`, `/documents/{id}/publish\|reprocess\|versions`, `/documents/extractions/{id}/verify\|correct` |
| **AI / RAG** | `/rag/ask`, `/rag/search`, `/rag/reindex`, `/rag/evaluate`, `/rag/conversations` |
| **Agents** | `/agents`, `/agents/{name}/run`, `/agents/runs/{id}`, `/agents/runs/{id}/resume` |
| **MCP** | `/mcp/tools`, `/mcp/call`, `/mcp/tokens` |
| **Governance** | `/approvals`, `/approvals/{id}/decide`, `/audit`, `/audit/verify`, `/audit/export.csv`, `/governance/lineage/{id}`, `/governance/compliance`, `/governance/deletions`, `/review/tasks`, `/notifications` |
| **Analytics** | `/analytics/overview`, `/analytics/portfolio`, `/analytics/rent-distribution`, `/analytics/conflict-trends`, `/reports/{kind}/export` |
| **Billing** | `/billing/plans`, `/billing/subscription`, `/billing/usage`, `/billing/checkout`, `/billing/invoices`, `/billing/webhook/{gateway}` |
| **System** | `/health`, `/ready`, `/metrics` |

See [`docs/API.md`](docs/API.md) for the complete auto-generated list.



##  Security Model

| Area | Implementation |
|---|---|
| **Passwords** | bcrypt (cost 12) over SHA-256 pre-hash; strength policy |
| **Sessions** | 30-min JWT bound to server-side session; rotating refresh tokens with reuse detection; revocation on reset/change/suspend/removal |
| **Brute force** | Lockout (5 failures → 15 min); per-IP rate limits |
| **MFA / SSO** | TOTP (secret encrypted at rest); OIDC authorization-code flow |
| **RBAC / ABAC** | 6 roles × 35 permissions; city attributes; separation of duties |
| **Tenant isolation** | Org from token only; org-filtered queries; **404 (not 403)** for foreign ids; per-tenant vectors; cross-tenant tests |
| **Input safety** | Pydantic validation; ORM parameterization; upload allow-lists, magic bytes, size limits; sanitized names; no `innerHTML`; strict CSP |
| **CSV/Excel injection** | Export cells starting with `= + - @` are prefixed with `'` |
| **SSRF** | REST connectors cannot reach private/loopback/link-local addresses; DB connector = one read-only `SELECT` |
| **Secrets** | Fernet-encrypted connector credentials; logs redact passwords, tokens, JWTs, API keys, DB URLs, card numbers |
| **Webhooks** | HMAC-SHA256, constant-time compare; payment events idempotent |
| **Audit** | Append-only hash chain, DB triggers block UPDATE/DELETE, written after business commit under a per-org advisory lock |
| **Prompt injection** | Evidence delimited and untrusted; citations required; ungrounded numbers rejected; filtering before LLM |
| **Production guards** | Refuses unsafe defaults at startup |

Details: [`docs/SECURITY.md`](docs/SECURITY.md) · [`docs/TENANT_ISOLATION.md`](docs/TENANT_ISOLATION.md) · root [`SECURITY.md`](SECURITY.md)



##  Testing

```bash
cd backend

# Fast: SQLite
python -m pytest -q

# Real MySQL (schema built by Alembic, includes FULLTEXT + triggers)
TEST_DATABASE_URL="mysql+pymysql://propintel:propintel_pw@127.0.0.1:3306/propintel_test?charset=utf8mb4" python -m pytest -q

# End-to-end against a running, seeded server
python scripts/e2e_check.py http://localhost:8000

# Frontend UI test (jsdom, every page for each role)
cd ../frontend/tests && npm install && node ui_smoke.mjs http://localhost:8000 admin
```

**156 automated tests**

| Suite | Tests |
|---|---|
| Authentication & RBAC | 13 |
| Ingestion & intelligence | 23 |
| Documents (incl. real OCR) | 12 |
| RAG & LLM (mocked HTTP) | 17 |
| Agents | 11 |
| MCP, billing, governance, analytics, retention, system | 37 |
| Logging & platform security | 19 |
| Normalization | 24 |

Also covered: cross-tenant isolation for every module, concurrent interleaved requests from two orgs, ABAC city restriction, and a verified backup → restore round trip. CI runs on GitHub Actions against **SQLite and MySQL**.



##  Deployment & Operations

**Single server (simplest)**: MySQL/MariaDB + Python 3.12 + Tesseract, `ENVIRONMENT=production`, strong `SECRET_KEY` and `ENCRYPTION_KEY`, SMTP configured, `PAYMENT_GATEWAY=razorpay`; run `alembic upgrade head`, then `uvicorn` behind **nginx/Caddy with TLS**. Use **one API process** with embedded Chroma/FAISS.

**Scaled**: run a **private Chroma server** (`CHROMA_HOST`), `JOB_BACKEND=celery` with Redis worker + beat, shared storage for uploads, and gateway-level rate limiting.

**Observability**

- `/health`, `/ready`, `/metrics` (Prometheus) with ready-made `alerts.yml`
- Real-time logs to terminal, daily Markdown files per category (`app`, `api`, `database`, `ingestion`, `ai_workflow`, `security`, `audit`, `errors`) and **JSONL** for log shippers
- Every record carries request id, correlation id, org, user, operation, duration, outcome; secrets are redacted
- Optional Sentry and OpenTelemetry

**Backup & recovery**: `infrastructure/scripts/backup.sh` (`mysqldump --single-transaction --routines --triggers`, SHA-256 checksums, 14-day pruning) and `restore.sh`, with `test_backup_restore.sh` proving the round trip. The vector index can always be **rebuilt** from MySQL via `POST /rag/reindex`.

See [`docs/DEPLOYMENT_GUIDE.md`](docs/DEPLOYMENT_GUIDE.md) and [`docs/BACKUP_AND_RECOVERY.md`](docs/BACKUP_AND_RECOVERY.md).



##  Documentation Index

| Document | Contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Layers, request flow, core domain idea |
| [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md) | All 41 tables by domain |
| [`docs/AI_WORKFLOWS.md`](docs/AI_WORKFLOWS.md) | Embeddings, retrieval, answering, agents, MCP |
| [`docs/DATA_GOVERNANCE.md`](docs/DATA_GOVERNANCE.md) | Conflict policy, provenance, approvals, retention |
| [`docs/SECURITY.md`](docs/SECURITY.md) | Full security model |
| [`docs/TENANT_ISOLATION.md`](docs/TENANT_ISOLATION.md) | Multi-tenancy mechanisms |
| [`docs/MCP_TOOLS.md`](docs/MCP_TOOLS.md) | MCP tools and setup |
| [`docs/API.md`](docs/API.md) | Endpoint reference |
| [`docs/ENVIRONMENT_SETUP.md`](docs/ENVIRONMENT_SETUP.md) | Environment setup |
| [`docs/DEPLOYMENT_GUIDE.md`](docs/DEPLOYMENT_GUIDE.md) | Production deployment |
| [`docs/BACKUP_AND_RECOVERY.md`](docs/BACKUP_AND_RECOVERY.md) | Backups and restore |
| [`docs/LOGGING.md`](docs/LOGGING.md) | Logging system |
| [`docs/TESTING.md`](docs/TESTING.md) | Test commands and suites |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Common problems |
| [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) | Honest limitations |
| [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md) | Phase-by-phase status |
| [`docs/CHANGELOG.md`](docs/CHANGELOG.md) | Release history |
| [`run.txt`](run.txt) | Full setup and manual test guide |





##  Author

**Krishan** · [@krishkydv77](https://github.com/krishkydv77)

· LinkedIn linkedin.com/in/krishan-kumar7



<div align="center">

**PropIntel AI**: *Trustworthy property data, with proof for every value.*

⭐ If you find this project useful, consider giving it a star.

</div>
