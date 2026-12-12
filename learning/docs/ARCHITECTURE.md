# Architecture

```
┌───────────────────────── Angular 17 standalone UI ──────────────────────────┐
│   My Learning · Team · Company · Executive KPIs · Catalogue · Admin · AI    │
└──────────────────────────────── REST / JWT ─────────────────────────────────┘
                                   │
┌────────────────────────── Spring Boot 3.3 backend ──────────────────────────┐
│ api  ← controllers (thin)                                                    │
│ security/  SessionController · ScopeService · @PreAuthorize                  │
│ ingestion  CsvReader · XlsxReader · ImportRun · Diagnostic                   │
│ identity   IdentityResolver · EmailAlias                                     │
│ population HrPopulationService · MovementApplier (idempotent/MovementID)     │
│ ifcam      DirectorySyncService (pure) · ChangeReportWriter                  │
│ compliance ObligationBuilder · ComplianceEvaluator · EmployeeStatusAgg       │
│ kpi        KpiCalculator (pure)                                              │
│ learningpath  PathProgressService                                            │
│ assignment  AssignmentService  · approval  ApprovalService                   │
│ certification · catalogue · access                                           │
│ event  DomainEventPublisher → AuditListener / NotificationListener          │
│ ai   AiGateway · ToolRegistry · PromptSanitizer · PiiMinimizer               │
│       AnswerVerifier · FallbackIntentEngine                                  │
│ snapshot  Admin init / test-copy / restore                                   │
└─────────────────────────────────────────────────────────────────────────────┘
                                   │
┌─────────────────────────── PostgreSQL 16 + pgvector ─────────────────────────┐
│ import_run · raw_row · diagnostic · person · email_alias · movement_applied  │
│ learning_activity · course(+embedding) · assignment · obligation_state       │
│ training_request · approval_decision · approver_config · certification       │
│ learning_path · path_module · path_assignment · platform_access              │
│ parameter · pifor_rule · audit_event · notification · ai_interaction         │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Golden rule
Numbers come from the Java engine. AI only summarises/explains them. Every number an AI answer contains must appear in a tool output (`AnswerVerifier`). Missing values → `"unavailable"`.

## Pure engines
`DirectorySyncService`, `ComplianceEvaluator`, `KpiCalculator`, `PathProgressService` take **inputs + ref date** and return a result. They never touch the clock (`ReferenceDateProvider`), never log, never short-circuit on errors — they produce explicit diagnostics so idempotency holds (`AT16`).

## Idempotency
- Importers key rows by a `natural_key` UNIQUE. Re-import → zero new rows.
- `movement_applied(movement_id PK)` prevents re-application.
- `IFCAM Directory` normalises previous CSV **before** diffing, so re-running against the same baseline yields byte-identical outputs.
- `Notification.event_key` UNIQUE prevents duplicate notifications.

## Role-based access
Every service entry calls `ScopeService.requireScope(session, target)`. Controllers are thin. `@PreAuthorize` protects Training-only configuration endpoints. **AI tools** go through the same `ScopeService` with the JWT's identity — the LLM cannot elevate privileges.
