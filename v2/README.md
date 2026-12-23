# SmartDesk v2 | Service Operations

**Alpha 1 · AI-assisted local portfolio project.** A service desk for fictional internal support incidents with explainable English/Spanish triage, auditable human decisions, and service-level clocks. The original public SmartDesk v1 remains unchanged.

## Verified browser screenshots

![Incident lifecycle](docs/screenshots/incident-lifecycle.png)

[Mobile Spanish triage](docs/screenshots/mobile-triage.png) · captured from the successful hosted browser test run with fictional data.

## What problem does it solve?

Support teams must acknowledge requests, route them, manage handoffs and resolve issues against deadlines. A classification suggestion alone cannot deliver that workflow. SmartDesk stores the original recommendation, a controlled ticket lifecycle, agent decisions and immutable initial deadlines, so the application can surface overdue work without rewriting history.

## Architecture

```mermaid
flowchart LR
    A[Incident form] --> B[FastAPI]
    B --> C[Local bilingual TF-IDF]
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
| desk/api.py | Validated FastAPI routes and error handling |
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
python -m uvicorn desk.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 (Swagger/OpenAPI at /docs). Create a fictional ticket, acknowledge it as a demo agent, start work, resolve with a note, and close it. Use the status filter and inspect deadlines and audit history. The UI supports English or Spanish incident text; controls remain in English. It starts without seeded tickets.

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

Assignments and classifications are tracked separately. Each action requires the last observed ticket version; concurrent changes using the same version cannot both succeed. Retry creation with the same client reference and identical payload returns the existing ticket. A reused reference with a different payload returns HTTP 409. Original NLP suggestions remain available after overrides. Each saved action records before/after lifecycle snapshots and a demo agent identity.

### Illustrative SLA policy

| Priority | First response | Resolution |
|---|---:|---:|
| Critical | 15 min | 4 hr |
| High | 1 hr | 8 hr |
| Normal | 4 hr | 24 hr |

These are fictional policies, not contractual industry standards. Both clocks are calendar time (UTC), starting at creation. The assigned agent must acknowledge before starting. A later priority increase may tighten deadlines; a downgrade never extends them. Reopening does not reset the resolution deadline. A response or resolution after the deadline remains a breach. A resolution reopened later clears the current resolution timestamp but preserves earlier resolution events. The queue ranks active unresolved breaches first, followed by priority and deadline. Metrics show current clock state, not historical SLA percentages. Escalation is surfaced on read; no background notification service is running.

### Local NLP

The ten curated English/Spanish KB documents define keyword retrieval via TF-IDF/cosine similarity. Low similarity or ambiguous category margin returns General and an abstention flag; impact/security phrase rules are explicit. The UI retains article IDs and conservative guidance. No LLM, external API, paid key or claim of calibrated confidence.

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
| GET /api/tickets?status=Open | Sorted work queue |
| GET /api/tickets/{id} | Incident, deadlines, suggestion and events |
| POST /api/tickets/{id}/actions | Version-checked lifecycle or review action |
| GET /api/metrics | Queue counts and active overdue escalations |

## Test

```sh
python -m unittest discover -s tests -v
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m unittest discover -s e2e -v
```

23 local API/service/NLP tests passed, covering creation retries, concurrent action conflict, state transitions, clock boundary, escalation, immutable deadlines, human override and bilingual retrieval. Two browser workflows are configured: desktop lifecycle and mobile Spanish triage. Local Chromium was unavailable. [GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions/runs/51398704746) passed all 23 API/service/NLP tests and both browser workflows after adding explicit accessible action-control labels.

## Scope and next milestones

This is a local development alpha. It does **not** authenticate the demo agents, perform real authorization, send notifications, conceal tickets between users, or provide an immutable/tamper-evident event store. Keep the server bound to loopback and use only invented incidents. SQLite data exists only in the configured local database; the queue is designed for small demo datasets, not high-volume workloads. Security classification is merely a suggestion, not incident-response advice. Next increments: authenticated roles and team boundaries, pagination, persistent escalation delivery, scheduled checks, business-hour calendars, and independent evaluation. No paid software or cloud account is required after dependency installation.
