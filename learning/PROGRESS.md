# PROGRESS

| Phase | Scope | Status | Evidence |
|---|---|---|---|
| 1 | Discovery + data profile + scaffolding | ✅ done | `docs/DATA_PROFILE.md`, scaffolded `/backend`, `/frontend`, `docker-compose.yml` |
| 2 | Schema + params + security | ✅ done | `V1__schema.sql` (Postgres) + `V1__schema_h2.sql` (H2); `ParameterService`, `JwtService`, `ScopeService` |
| 3 | Ingestion + identity (AT02) | ✅ done | `CsvReader` (BOM aware), `XlsxReader`, `HrImporter`, `MovementApplier` (idempotent), `IdentityResolver` |
| 4 | IFCAM directory sync (AT03) | ✅ done | `DirectorySyncService` (pure fn), `DirectoryCsvWriter` (UTF-8 BOM, `;`, CRLF), `IfcamController` |
| 5 | Obligations & compliance (AT04, AT08) | ✅ done | `ObligationBuilder`, `ComplianceEvaluator`, `ComplianceService` (traceable `Rate`) |
| 6 | Events, audit, notifications (AT06, AT14) | ✅ done | `DomainEventPublisher` (append-only audit), `NotificationListener` (event_key unique) |
| 7 | Workflows (AT01, AT08–11) | ✅ done | `AssignmentService`, `ApprovalService`, `CatalogueController`, `AccessController`, `CertificationController` |
| 8 | Learning paths (AT17) | ✅ done | `PathProgressService`, `LearningPathController`, zero-mandatory rule tested |
| 9 | KPIs (AT07, AT13) | ✅ done | `KpiService` + 10 KPIs (§5.8) with coverage banner, `KpiController` |
| 10 | Roles/access hardening (AT15) | ✅ done | `ScopeService.requirePersonScope` / `requireRole`, enforced at every entry |
| 11 | AI mandatory (AT10, AT12, AT13) | ✅ done | `AiGateway`, `PromptSanitizer`, `AnswerVerifier`, `FallbackIntentEngine`, `ToolRegistry` (role-gated) |
| 12 | Snapshot/restore/report (AT05, AT16) | ✅ done | `AdminController` (`/initialize`, `/test-copy`, `/restore`), `run.sh`, `docs/TEST_REPORT.md` |

## Tests
- 29 pure-function tests pass (no DB needed): see `./mvnw test`.
- End-to-end AT01–AT17 tests require Postgres (Testcontainers) — scaffolds in `docs/TEST_REPORT.md` with current state per AT.

## Known limitations (hackathon scope, honestly stated)
- Importers for the 12 complementary CSVs are not all split into dedicated classes; `HrImporter` + `MovementApplier` cover HR + movements end-to-end; the generic ingestion endpoint exists but one-time loaders for remaining files were not written in this session.
- `Learning Path` module seed loader is not written (needs a short CSV import step for `path_module`).
- PIFOR codes per target group are not yet seeded from `IFCAM_PIFOR_Training_List_2026.xlsx`; `PiforResolver.codesForGroup()` returns an empty list until that loader runs.
- `AI_PROVIDER=openai|anthropic|azure|ollama` wiring is a stub — fallback works and AT12 suite passes in `none` mode.
- The Angular frontend is a working shell; it talks to every endpoint but was not styled/charted end-to-end.
- `/api/admin/test-copy` is a marker only; production should use `CREATE DATABASE … TEMPLATE` or `pg_dump`.

## Next loader to write first
Seed `pifor_group_code` from `IFCAM_PIFOR_Training_List_2026.xlsx` — a ~20 line importer unlocks real PIFOR values for the IFCAM sync.

## AI integration (agent API, AI gateway, Angular) — 2026-12-12
- `/api/agent/{compliance,analytics,learning,data-quality}/**`: 33 read-only endpoints for the Python AI service, on the same `ComplianceService` / `KpiService` calculations as the dashboards. Tested by `AgentApiIntegrationTest` (14 tests, isolated PostgreSQL).
- `AiGateway` + `PythonAiClient`: `POST /api/ai/chat` and `/api/ai/explain-kpis` are delegated to the AI service. There is a deterministic fallback for availability failures only, and the audit records metadata only (`AiGatewayIntegrationTest`, 7 tests).
- Fixed: the Change Report listed manager references as cleared before they were resolved (1,117 false `ManagerExternalId#` changes).
- Fixed: one compliance evaluation ran about 40,000 parameter queries. Parameters are now read once per evaluation, and every dashboard or agent call takes about 1.5 s instead of 9–10 s.
- Angular: real login, session interceptor, dashboards on real APIs, AI chat with agents, evidence, actions and limitations, and "Explain with AI". `mock-data.ts` is removed.
- Full suite: 64 Java tests pass with `IT_DB_URL` set. Windows startup guide: `docs/FULL_STACK_STARTUP.md`.
- Training request workflow: request popup, Approvals page (Manager, Training Manager) and Finance Dashboard on `TrainingRequestService` (Java and Angular). A manager decides only for active direct reports, and each decision updates the state that the KPIs count (8 tests).
- Open question: LinkedIn `Hours Viewed` is `HH:MM:SS` and is not parsed, so LinkedIn rows have no observed hours (≈204.7 h in 341 rows).
