# SmartDesk v2 | Service Operations

**Alpha 9 · Versioned knowledge management, scoped incident evidence and local bilingual retrieval.** A service desk for fictional internal support incidents with explainable English/Spanish triage, auditable human decisions, and service-level clocks. The original public SmartDesk v1 remains unchanged.

## Verified browser screenshots

![Versioned knowledge base](docs/screenshots/knowledge-base.png)

[Linked historical revision and incident audit](docs/screenshots/knowledge-linked.png) · captured in the Alpha 9 browser run with fictional records.

![Incident lifecycle](docs/screenshots/incident-lifecycle.png)

[Escalation inbox](docs/screenshots/escalation-inbox.png) · [Mobile Spanish triage](docs/screenshots/mobile-triage.png) · captured from the successful hosted browser test run with fictional data.

## What problem does it solve?

Support teams must acknowledge requests, route them, manage handoffs and resolve issues against deadlines. A classification suggestion alone cannot deliver that workflow. SmartDesk stores the original recommendation, a controlled ticket lifecycle, agent decisions and immutable initial deadlines, so the application can surface overdue work without rewriting history.

## Versioned support knowledge (alpha 9)

Open **Knowledge base** to search the shared directory of support procedures by ID, title, category or literal keywords. The ten built-in articles are seeded once at revision 1. Administrators can publish a new article, edit its English/Spanish terms, category and guidance, or archive/republish it. Every change appends a revision with actor, reason and UTC timestamp; stale writes and no-op publications are rejected. Existing authenticated databases gain the knowledge tables at startup without overwriting tickets or previously archived articles. Back up before upgrading.

New incident triage uses only the latest published revisions in a single local transaction. The stored suggestion retains the exact retrieved revision and guidance; retries and previous incidents never change when an article is edited or archived. Administrators and agents can link a currently published revision to an incident in their authorized teams. Linking increments the incident version and writes an audit event atomically. A later edit or archive does not alter the linked guidance. Viewers can read published articles and scoped linked evidence, but cannot edit or attach anything.

The directory is shared across all teams: never publish confidential incident or customer details. It is bounded to 250 article IDs and 50 links per incident. Archived content and the full history are available only to administrators, except for exact historical revisions already linked within an authorized incident. This is a local portfolio workflow, not a compliance-grade document approval or tamper-evident system.

## Searchable incident queue (alpha 6)

Filter by status, priority, team (administrator only) and literal Unicode text in title or description. Exact numeric or INC-style identifiers are also accepted. Each request checks team scope before counting or selecting records. The page uses the existing SLA ranking and a deterministic ID tie-breaker, with consistent count and records in one SQLite read transaction. The interface fetches 20 incidents at a time; metrics represent the entire authorized scope, not the filtered page. Results can shift between pages when incidents change. The legacy list and metrics endpoints remain compatible.

## Incident and SLA CSV export (alpha 8)

Select filters in the incident queue, apply them, and click **Export CSV**. The export includes every matching incident (not only the visible page), up to 5,000 records. Larger exports fail explicitly; narrow the filters. A single authorized SQLite read transaction captures the same search, status, priority and team filters as the queue, with one UTC clock for the SLA calculations. Exports are ordered by incident ID for reproducibility. Admins can export all teams; agents and viewers see only their team. Session revocation applies to export requests as well.

Only operational metadata is exported: incident ID, team, classification, priority, lifecycle status, timestamps, policy revision, version, response and resolution state and overdue seconds. No titles, descriptions, notes, account names or authentication data are exported. This data is still private operational metadata; keep files local and use fictional incidents in portfolio demonstrations. The report evaluates the current SLA state at export time, not historical compliance percentages.

## Team membership and versioned SLA policies (alpha 7)

Administrators can edit another account’s team and role. Changes require the directory’s expected membership, revoke existing sessions, and cannot strand assigned active incidents. Reopening a resolved incident whose former assignee no longer has access returns it to Acknowledged under the reopening agent.

Each team can configure first-response and resolution targets for Critical, High and Normal priority, measured in elapsed minutes. The API validates deadline order and an expected policy revision. Revisions are append-only, and each new incident captures its team's current revision; existing incidents and duplicate creation requests retain their original targets. Reclassification uses that captured revision and can only tighten deadlines. Existing authenticated databases receive an additive revision column defaulting to the original policy (revision zero). Back up before upgrading. A policy update records an administration event with actor and reason. No external notification scheduler or business-hour calendar is implied.

In **Administration**, select **Edit membership** beside an account or **SLA policy** beside a team. Both operations are restricted to administrators.

## Architecture

```mermaid
flowchart LR
    A[Incident form] --> B[FastAPI]
    B --> C[Local bilingual TF-IDF]
    K[(Published KB revisions)] --> C
    F --> K
    C --> D[Suggestion and evidence]
    D --> E[Human review]
    E --> F[Versioned lifecycle transaction]
    F --> G[(SQLite tickets and events)]
    G --> H[SLA evaluation]
    H --> I[Queue and metrics]
```

| Component | Responsibility |
|---|---|
| desk/triage.py | Bilingual TF-IDF retrieval, category abstention, explicit security/impact rules and KB evidence |
| desk/service.py | Idempotent ticket creation, versioned state changes, SLA calculation, audit and queue ordering |
| desk/api.py | Validated FastAPI routes, session handling and security headers |
| desk/auth.py, desk/manage.py, desk/administration.py | Account provisioning, hashed credentials, revocable sessions, team access and administration history |
| desk/knowledge.py | Shared published catalogue, append-only article revisions and immutable incident links |
| desk/policies.py | Append-only team SLA revisions and prospective policy validation |
| desk/escalation.py | Durable, idempotent SLA breach detection and transactional inbox delivery |
| static/ | Browser workspace for incident creation, queue, SLA clocks, actions and events |
| desk/evaluate.py | Reproducible synthetic evaluation |

## Run free and locally

Python 3.12. From the repository root on the v2 branch:

```sh
cd v2
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m desk.manage init --username admin --team support
python -m uvicorn desk.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and sign in with the password created during initialization. Create a fictional ticket, acknowledge it, start work, resolve with a note, and close it. Use the status filter and inspect deadlines and audit history. The UI supports English or Spanish incident text; controls remain in English. It starts without seeded tickets.

## Administration and account recovery (alpha 4)

![Account administration with fictional accounts](docs/screenshots/account-administration.png)

After bootstrap, sign in as an administrator and open **Administration**. Create a team, create an account with an initial password, inspect team and account directories, reset a password, or disable/re-enable access. All mutations recheck the administrator role inside a write transaction. The directory omits password hashes and session tokens; administrative history records only action, target, actor, source and non-secret metadata.

- Resetting a password or changing activation revokes every session for that account. Re-enabling does not restore old sessions. A concurrent sign-in cannot issue a session using a password that has just been reset.
- Web administrators cannot disable themselves. Web and CLI refuse to disable the last active administrator or an account with assigned active incidents until those incidents are handed off.
- Team and role can be changed by another administrator with the safeguards described above. No self-service recovery, emailed passwords, identity-provider integration or mandatory first-login password rotation is implemented. Do not use real credentials or share them in logs.
- The existing authenticated alpha.3 schema gains an additive administration history table at startup. Older unauthenticated databases remain unsupported. Back up before upgrading.
- Offline recovery is available to an operator with direct access to the database (stop the local service first; credentials are entered at a prompt):

```bash
python -m desk.manage reset-password admin
python -m desk.manage enable support-agent
```

The administrator can now manage accounts in the browser, but initial bootstrap remains an explicit CLI step.

## Accounts, teams and access boundaries (alpha 3)

Create teams and users from the local terminal. Passwords are prompted; no default or embedded credentials. Stop the server only if changing the database path; normal account operations are transactional.

```sh
python -m desk.manage team-add network
python -m desk.manage user-add agent01 --role agent --team support
python -m desk.manage user-add analyst01 --role viewer --team support
python -m desk.manage disable agent01
```

| Permission | Admin | Agent | Viewer |
|---|---|---|---|
| Queue, details, metrics and inbox | All teams | Own team | Own team |
| Read current published knowledge | Yes | Yes | Yes |
| Publish/archive and revision history | Yes | No | No |
| Attach published knowledge revision | All teams | Own team | No |
| Create incidents | Any team | Own team | No |
| Acknowledge/classify/assign/note/resolve/close | All teams | Own team; assigned agent required to start/resolve | No |
| Scan and deliver escalation inbox | Yes | No | No |
| Mark delivered escalation read | All teams | Own team | No |

- The server obtains actor identity from a revocable database-backed session, never a client-supplied actor field. Lifecycle audit events and escalation read acknowledgments record the authenticated username.
- Passwords use PBKDF2-SHA256 with 600,000 iterations. Opaque sessions expire after eight hours; tokens are stored as hashes. The browser uses HttpOnly, SameSite=Strict cookies; mutations require a custom header and reject foreign origins.
- Team scope is enforced inside each service transaction, including read queries, escalation access and assignee validation. Viewers cannot perform mutations. Active agents from the incident team and administrators can be assigned; admin actions are global by design. Incident create references are unique per team. Account disable removes existing sessions and refuses to disable the last active administrator.
- The service is intended for loopback/trusted local operators, not a public deployment. Set `SMARTDESK_SECURE_COOKIE=1` when using HTTPS in a separately reviewed setup. Login throttling is local, per client address, not distributed or proxy-aware. There is no account recovery or self-service password change.
- The new default database is `smartdesk-auth.sqlite3`. Set `SMARTDESK_V2_DB` for both the CLI and server to use another path (or the CLI `--db` before the subcommand). Old unauthenticated alpha.2 databases are refused without modifying their data; use a fresh path. A migration from unverified demo identities to real accounts is not implemented.

## Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Open
    Open --> Acknowledged: Acknowledge / assign
    Acknowledged --> InProgress: Start
    InProgress --> Resolved: Resolve with note
    Resolved --> InProgress: Reopen with reason
    Resolved --> Closed: Close with note
    Closed --> [*]
```

Assignments and classifications are tracked separately. Each action requires the last observed ticket version; concurrent changes using the same version cannot both succeed. Retry creation within the same team with the same client reference and identical payload returns the existing ticket. A reused reference with a different payload returns HTTP 409. Original NLP suggestions remain available after overrides. Each saved action records before/after lifecycle snapshots and the authenticated account identity.

### Illustrative SLA policy

| Priority | First response | Resolution |
|---|---:|---:|
| Critical | 15 min | 4 hr |
| High | 1 hr | 8 hr |
| Normal | 4 hr | 24 hr |

These are fictional policies, not contractual industry standards. Both clocks are calendar time (UTC), starting at creation. The assigned agent must acknowledge before starting. A later priority increase may tighten deadlines; a downgrade never extends them. Reopening does not reset the resolution deadline. A response or resolution after the deadline remains a breach. A resolution reopened later clears the current resolution timestamp but preserves earlier resolution events. The queue ranks active unresolved breaches first, followed by priority and deadline. Metrics show current clock state, not historical SLA percentages. Active escalation is surfaced on read. Alpha 2 also persists first-observed clock breaches, with separate explicit local inbox delivery; no background notification service is running.

### Persistent escalation inbox (alpha 2)

A deadline breach is more than a number on the dashboard. The inbox persists the first observed response or resolution breach per incident in SQLite. Detection and delivery remain separate operations:

1. Use **Check & deliver** in the web workspace to scan incidents and deliver up to 100 pending events locally. Alternatively use the scan and deliver API endpoints independently.
2. Review the recorded deadline, ticket, current priority and delivery status. Open the incident for its original audit history.
3. Mark a delivered notification read. Repeated delivery and read requests do not create duplicates or change the original timestamps.

- Detection uses the original SLA boundary (strictly after the deadline is breached). A successful incident action also checks the before/after state, so a late completion or reopen is not lost between scans. Closed incidents can have historical breaches.
- A unique ticket/clock constraint enforces one recorded escalation per SLA clock across retries and concurrent scans. If a deadline tightens after a breach is recorded, the first recorded deadline is preserved rather than rewritten.
- Delivery changes pending records in a single local transaction; a rollback leaves them pending and safe to retry. There is no email, SMS, external webhook, or background worker. Delivery means visible in the shared local inbox, not receipt by a real person.
- Read acknowledgment is idempotent and shared by the team (not per-user notification state). Admins and agents can mark items in their authorized teams; viewers are read-only. Pagination uses an exclusive event-ID cursor.

### Local NLP

The current published English/Spanish KB revisions define keyword retrieval via TF-IDF/cosine similarity, starting with ten curated built-in articles. Low similarity or ambiguous category margin returns General and an abstention flag; impact/security phrase rules are explicit. The UI retains article IDs, exact revisions and conservative guidance. No external API or paid key; similarity is not calibrated confidence.

```sh
python -m desk.evaluate
```

The [16 labeled synthetic smoke cases](examples/evaluation.json) and [recorded evaluation](examples/evaluation-result.json) are authored alongside the system. They are intentionally small and vocabulary-aligned: all 16 passed (8 English, 8 Spanish) locally, **not evidence of production accuracy**. More independent labels, adversarial variants, expert review and language coverage are needed.

## API

| Endpoint | Purpose |
|---|---|
| GET /api/health | Health |
| POST /api/triage | Preview local suggestion |
| POST /api/tickets | Create or replay by client reference |
| GET /api/tickets?status=Open | Legacy sorted work queue |
| GET /api/queue?search=VPN&priority=High&limit=20&offset=0 | Authorized ranked page, total and navigation metadata |
| GET /api/metrics/summary | Scoped aggregate metrics without returning incident records |
| GET /api/tickets/{id} | Incident, deadlines, suggestion and events |
| POST /api/tickets/{id}/actions | Version-checked lifecycle or review action |
| GET /api/queue/export.csv?search=VPN&priority=High | Authorized CSV snapshot of all matching incident/SLA metadata (max. 5,000) |
| GET /api/metrics | Queue counts and active overdue escalations |
| GET /api/kb?search=...&limit=25&offset=0 | Published catalogue; admins can include archives |
| GET /api/kb/{id}/history?before=N | Admin-only paginated immutable revisions |
| POST /api/kb/{id}/revisions | Admin publish/archive with expected revision |
| POST /api/tickets/{id}/knowledge | Attach exact published revision with expected ticket version |
| GET /api/escalations?limit=20&before=ID | Persistent escalation inbox; exclusive ID cursor |
| POST /api/escalations/scan | Detect overdue and late-completed clocks |
| POST /api/escalations/deliver?limit=100 | Transactionally deliver pending events locally |
| POST /api/escalations/{id}/read | Mark a delivered event read, idempotently |

## Test

```sh
python -m unittest discover -s tests -v
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m unittest discover -s e2e -v
```

[Alpha.9 GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/52602977992) passed **82 API/service/NLP tests and ten Chromium workflows (92 distinct checks)**. The new checks cover append-only publication, optimistic revision conflicts, archived-content visibility, scoped links, preserved historical guidance, additive migration, concurrent requests, a complete browser publication/linking workflow, and mobile viewer access.

[Alpha.8 GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/52424355943) passed **70 API/service/NLP tests and eight Chromium workflows (78 distinct checks)**. The new checks cover export authorization, cross-team denial, filtered exports beyond a single page, current SLA state, private-field exclusion, export limits, revoked sessions and an actual browser CSV download.

[Alpha.7 GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/52417058340) verified **64 API/service/NLP tests and seven Chromium workflows (71 distinct checks)**, including session revocation, handoff guards, historical SLA preservation, policy validation, additive migration, and browser administration. The run contains a fictional team-policy browser capture in its artifacts.

[Alpha.6 GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/52411910021) verified 56 API/service/NLP tests and six Chromium workflows (62 distinct checks). Coverage includes scoped counts, Unicode literal search, combined filters, deterministic SLA ranking, pagination and safe aggregate metrics.

[Alpha.4 GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/52400275122) passed all 52 API/service/NLP tests and five Chromium workflows, including account provisioning, password recovery, disabling/re-enabling access and team isolation. [Account administration screenshot](docs/screenshots/account-administration.png) was captured in the successful browser test.

[Alpha.3 GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/52397466859) passed 43 API/service/NLP tests and four Chromium workflows, including authentication, team isolation, viewer permissions, incident lifecycle, escalation inbox and mobile Spanish triage. Tests cover authorization, concurrent detection/delivery, deadline boundaries, transactional recovery, durable inbox, pagination, schema checks and the original lifecycle and triage behavior. All captures use invented incidents.

## Scope and next milestones

This is a local development alpha with authenticated roles and team boundaries. It does **not** send external notifications, support per-user read state, provide an immutable/tamper-evident event store or establish production readiness. Keep the server bound to loopback and use only invented incidents. SQLite data exists only in the configured local database. The queue uses bounded SQL pages and scoped aggregate metrics; case-folded substring search scans matching rows and offset pages can shift as incidents change. High-volume workloads have not been benchmarked. Security classification is merely a suggestion, not incident-response advice. Next increments: self-service recovery with verified identity, indexed full-text search and background checks, external delivery retry adapters, business-hour calendars, and independent evaluation. No paid software or cloud account is required after dependency installation.
