# SmartDesk | Explainable Support Triage
A portfolio project demonstrating a service desk with a completely local, free NLP engine. It turns descriptions into category and priority suggestions, retrieves sourceable knowledge-base articles, and tracks human decisions in SQLite. It runs locally without an API key.

**[Launch the live SmartDesk demo](https://smartdesk-f25s.onrender.com)** · Fictional data; the free service may take a moment to wake up.

## Latest engineering milestone — v2

**[SmartDesk 2.0 — Service Operations](https://github.com/Crowley0901/SmartDesk/tree/v2/service-operations/v2)** · Alpha 9, separate local development application.

Authenticated incident lifecycle, team-scoped permissions, bilingual triage, SLA tracking, escalation inbox, account administration, search, filtering, ranked pagination, scoped metrics, guarded account membership changes and versioned team SLA policies.

New in Alpha 9: administrators publish, revise and archive bilingual support articles. New triage uses the current published corpus, while scoped incident links preserve the exact historical guidance and audit event. The Alpha 8 scoped CSV reporting remains available.

**Verification:** 92 passing checks (82 API/service/NLP, 10 Chromium). [View successful CI run](https://github.com/Crowley0901/SmartDesk/actions/runs/52602977992).

The v2 incident/SLA CSV format is consumed by DataFlow's strict operational contract, with verified SLA reconciliation and incident-key publication. [Cross-project integration case study](https://github.com/Crowley0901/DataFlow/tree/v2/pipeline-workbench/v2#operational-data-interoperability-alpha-8) · [Integration CI](https://github.com/Crowley0901/DataFlow/actions/runs/52603609233).

[Architecture, setup and limitations](https://github.com/Crowley0901/SmartDesk/tree/v2/service-operations/v2#architecture) · [Source code](https://github.com/Crowley0901/SmartDesk/tree/v2/service-operations/v2) · [Browser captures](https://github.com/Crowley0901/SmartDesk/tree/v2/service-operations/v2/docs/screenshots) · [Development pull request](https://github.com/Crowley0901/SmartDesk/pull/1)

![SmartDesk 2.0 — Service Operations verified browser capture using fictional records](https://raw.githubusercontent.com/Crowley0901/SmartDesk/65476c6547474799340566174501733087f0206d/v2/docs/screenshots/knowledge-base.png)

The live demonstration above is v1. The newer alpha remains local-only and has not been deployed as a production service.

## Screenshots

Captured from the running application by the [automated browser tests](https://github.com/Crowley0901/SmartDesk/actions/runs/50920377604); all records are fictional.

![Desktop dashboard](docs/screenshots/smartdesk-triage.webp)

[View the mobile screenshot](docs/screenshots/smartdesk-mobile.webp)

## Run locally
Python 3.12:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app:app --reload
```
Open http://127.0.0.1:8000. Sample incidents appear automatically. Create a ticket to see the suggested triage, open knowledge-base matches, then change category, priority, status or assignee and add a note.

## Architecture
```mermaid
flowchart LR
 T[Ticket text and impact] --> V[TF-IDF vectorizer]
 V --> C[Cosine similarity]
 C --> A[Category and KB matches]
 T --> P[Impact and security rules]
 P --> H[Human review]
 A --> H
 H --> DB[SQLite + event history]
 DB --> UI[Support dashboard]
```

- scikit-learn TF-IDF vectorization and cosine similarity against ten curated articles and fifteen examples.
- Explicit security and impact rules; no generated answers or external calls.
- Similarity scores explain retrieval but are not calibrated confidence probabilities.
- Human override preserves the original recommendation and records activity.
- OpenAPI docs at /docs.

## Tests
```bash
python -m unittest discover -s tests -v
```
Includes category, priority, unknown-query and knowledge-source tests, plus persistent ticket lifecycle and audit checks. GitHub Actions runs the suite on push. Optional Docker: `docker build -t smartdesk .` and `docker run --rm -p 8000:8000 smartdesk`.

## Limitations
This educational demo uses a small English-only corpus and should never be relied upon for real security incidents or production support. It may misclassify unfamiliar terms; human review is required. All tickets and users are fictional and the demo has no production authentication or multi-tenant isolation. Do not enter private or sensitive information. Future work: larger labeled evaluation set, calibration, secure accounts, full-text search, multilingual support, and service-level monitoring. Ephemeral hosts may reset the demo database.

### Browser integration checks
The separate GitHub Actions browser job installs Chromium, starts the API with a temporary SQLite database, and exercises the real UI. It also captures desktop and mobile screenshots.

To run locally:
```bash
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m unittest discover -s e2e -v
```

The desktop and mobile browser checks passed in [GitHub Actions](https://github.com/Crowley0901/SmartDesk/actions). See the workflow for current results. No paid platform or service is required for local execution.

### Optional free online demo
A free Render web service can run the FastAPI app with build command `pip install -r requirements.txt` and start command `uvicorn app:app --host 0.0.0.0 --port $PORT`. Select the Free instance only. The free service has limitations and may sleep; local SQLite records can reset. Do not use sensitive real support tickets. The public deployment is hosted on Render using the repository Dockerfile.
