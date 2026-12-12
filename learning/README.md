# wincore Learning Hub

A training management & intelligence hub for the wincore hackathon.
**Not** a content-delivery platform: ingests IFCAM, LinkedIn Learning, Pluralsight, HR data + 12 complementary CSVs, automates the IFCAM directory and change report, and produces deterministic compliance/KPI numbers that the role-aware AI can only *explain*.

## Golden rule
Numbers come from the Java engine. AI only summarises/explains them. Every number in an AI answer must appear in a tool output (`AnswerVerifier`). Missing values → `"unavailable"`.

## Prerequisites
- Docker 24+ with Docker Compose v2
- Java 21 (only if you want to run the backend outside Docker)
- Node 20 (only for direct Angular dev)

## Quick start
```bash
./run.sh init     # brings up db + backend, imports HR, applies movements, runs IFCAM sync
# → data/output/IFCAM_Directory.csv + IFCAM_Change_Report.csv (byte-identical on re-run)
./run.sh test     # runs the backend unit tests (29 pure-function tests pass)
./run.sh restore  # re-runs init; AT05/AT16 — baseline is reproduced
```
Frontend at http://localhost:4200 after `./run.sh up`.

## Demo roles (§5.12 — pick one; roles never combine)
| Role | Email |
|---|---|
| Employee | `adriana.esteves.00279@example.invalid` |
| Manager  | `adriana.ramos.01875@example.invalid` |
| Training | `pedro.almeida.luar.00030@example.invalid` |
| Finance  | `pedro.almeida.luar.00030@example.invalid` |

The login page is a role picker — the JWT it issues binds email + role + personCode.

## AI assistant
Running everything on Windows (PostgreSQL, Spring Boot, Python AI service, Angular): see
[docs/FULL_STACK_STARTUP.md](docs/FULL_STACK_STARTUP.md).

- `POST /api/ai/chat` and `POST /api/ai/explain-kpis` go through `AiGateway`. With `AI_ENGINE=python` (default) it forwards the question to the Python AI service (`AI_SERVICE_URL`, `AI_TIMEOUT_SECONDS`) with the user's own session token and an `X-Correlation-Id`.
- The AI service reads business data only through `/api/agent/{compliance,analytics,learning,data-quality}/**`, where Java authorizes every record and calculates every figure.
- If the AI service is unreachable, times out, returns an invalid answer or reports that its model is unavailable, the `FallbackIntentEngine` answers instead, and the answer is marked `fallback` with the reason. Authorization failures are never replaced by a fallback answer. Finance has no AI access.
- `ai_interaction` records metadata only (engine, status, agents, timings, token counts, correlation ID), never the question or the answer.
- `AI_ENGINE=fallback` keeps the deterministic engine only.
- `AI_PROVIDER`, `AI_MODEL` and `AI_API_KEY` in `application.yml` are not read by any code: the model is configured in the AI service.

## Activity review (suspicious activity)
Training role only, menu **Admin → Activity Review** (`/api/integrity/**`).
- **Java detects** with fixed, audited thresholds (`integrity.*` parameters): many completions in one day (≥ 5), completed with < 25% of the expected hours, completed with 0 h recorded, and more than 8 h of course time completed in one day. Sources have dates only, and LinkedIn reports no hours, so time-based rules skip those rows; the scan reports this coverage.
- **The AI triages**: for one person it suggests a priority (low/medium/high), innocent explanations and questions. It never sees the name, and every number it writes must appear in the evidence (`AnswerVerifier`), or the rule-based text is shown instead, without a priority.
- **A person decides**: To review → In review → Confirmed / Dismissed (a reason is required), or reopened. Nobody can decide their own case. Decisions are audited and never change compliance, KPIs or IFCAM files.

## Where things live
```
backend/                       Spring Boot 3.3 + Java 21 + Flyway + JJWT + POI + Commons CSV
  src/main/java/com/wincore/hub/
    config/   ReferenceDateProvider (only place that resolves "today")
    parameter/ ParameterService (audited edits)
    event/    DomainEventPublisher, NotificationListener, AuditController
    security/ Session, Role, JwtService, ScopeService, SessionController
    ingestion/ CsvReader (BOM aware), XlsxReader, HrImporter, Diagnostics
    population/ PersonRow, PersonRepository, MovementApplier (idempotent)
    identity/ IdentityResolver (join by email)
    ifcam/    DirectorySyncService (pure fn), DirectoryCsvWriter, PiforResolver
    compliance/ ObligationBuilder, ComplianceEvaluator, ComplianceService
    kpi/      KpiService (10 KPIs with Rate + traceability)
    learningpath/ PathProgressService (§5.9)
    assignment/ AssignmentService
    approval/ ApprovalService (state derived from history)
    catalogue/ CatalogueController (never-delete, deactivate instead)
    access/   AccessController (entitlement separate from activity)
    certification/ CertificationController
    ai/       AiGateway, PromptSanitizer, AnswerVerifier,
              FallbackIntentEngine, ToolRegistry (role-gated)
    snapshot/ AdminController (/initialize, /test-copy, /restore)
    api/      HealthController
  src/main/resources/db/migration/     Postgres schema V1
  src/main/resources/db/migration-h2/  H2 variant for tests

frontend/                Angular 17 standalone components, Material + ng2-charts
data/input/              READ-ONLY — 20 datasets
data/output/             IFCAM_Directory.csv, IFCAM_Change_Report.csv, baseline/
docs/                    DATA_PROFILE.md, ASSUMPTIONS.md, ARCHITECTURE.md, TEST_REPORT.md, FD.md
scripts/profile_data.py  stdlib-only profiler (if pandoc/pandas/Python libs unavailable)
run.sh                   driver — up / init / test / restore / profile
docker-compose.yml       db + backend + frontend
CLAUDE.md                plan + build instructions (source of truth here while FD.md is a stub)
PROGRESS.md              phase checklist
```

## Known limitations (be honest!)
See `PROGRESS.md`. The 29 pure-function tests pass. End-to-end AT tests require loaded fixtures on a running Postgres.
