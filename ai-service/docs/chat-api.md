# Chat API

`POST /api/ai/chat` answers a question in natural language from verified evidence. It plans,
runs the specialists, consolidates their evidence, writes the answer and validates it:

```text
validate_context -> master_planner -> validate_plan -> orchestrator -> evidence_aggregator
                 -> synthesis -> response_validation
```

`/plan` and `/execute` are unchanged. A refused or unclear question goes straight to the last
two steps, without a second LLM call.

## Request

```json
{"question": "Identify my overdue mandatory training and recommend relevant courses."}
```

The question has 1 to 2,000 characters. Any other field is rejected with 422: the identity,
role and reference date come only from the trusted application context.

## Response

```json
{
  "request_id": "5f0c...",
  "answer": "Your mandatory training Fraud Awareness is overdue by 1 day...",
  "executive_summary": null,
  "key_findings": [
    {
      "statement": "Fraud Awareness is overdue by 1 day.",
      "severity": "CRITICAL",
      "finding_ids": ["F1"],
      "evidence_references": ["Training_Assignments.csv#5"]
    }
  ],
  "recommended_actions": [
    {
      "title": "Complete Fraud Awareness",
      "explanation": "It was due on 9 December 2026.",
      "priority": 1,
      "supporting_evidence": ["Training_Assignments.csv#5"],
      "action_type": "VIEW_COURSE",
      "target": "CRS-021",
      "requires_confirmation": false
    }
  ],
  "evidence_references": ["Training_Assignments.csv#5"],
  "data_limitations": ["..."],
  "suggested_questions": ["Which of my mandatory trainings are due soon?"],
  "agents_executed": ["COMPLIANCE_AGENT", "LEARNING_AGENT"],
  "execution_mode": "SEQUENTIAL",
  "overall_status": "SUCCESS",
  "reference_date": "2026-12-10",
  "mock_mode": true,
  "token_usage": {
    "planning": {"llm_calls": 1, "input_tokens": 2271, "output_tokens": 149, "total_tokens": 2420},
    "synthesis": {"llm_calls": 1, "input_tokens": 1496, "output_tokens": 361, "total_tokens": 1857},
    "total": {"llm_calls": 2, "input_tokens": 3767, "output_tokens": 510, "total_tokens": 4277}
  },
  "execution_duration_ms": 5988.9,
  "metadata": {
    "language": "en",
    "generation_mode": "LIVE_LLM",
    "fallback_reason": null,
    "evidence_mode": "MOCK",
    "llm_calls": 2,
    "tool_calls": 2,
    "latency": {
      "planning_ms": 3921.1, "orchestration_ms": 38.1, "synthesis_ms": 1998.5, "total_ms": 5988.9
    },
    "validation": {
      "outcome": "PASSED", "checked_parts": 8, "replaced_parts": 0, "removed_parts": 0, "issues": []
    }
  }
}
```

Three more fields describe how the answer was produced, for the "How this answer was generated"
and "Sources and evidence" views. They hold only what actually ran:

```json
  "evidence": [
    {"evidence_id": "Training_Assignments.csv#5", "source_file": "Training_Assignments.csv",
     "source_row": 5, "record_id": "A-0005", "evidence_type": "TRAINING_ASSIGNMENT",
     "movement_id": null, "mock_mode": false}
  ],
  "agent_runs": [
    {"task_id": "t1", "agent": "COMPLIANCE_AGENT", "status": "SUCCESS", "depends_on": [],
     "duration_ms": 41.2, "tools": [{"name": "get_overdue_trainings", "succeeded": true}],
     "evidence_count": 3},
    {"task_id": "t2", "agent": "LEARNING_AGENT", "status": "SUCCESS", "depends_on": ["t1"],
     "duration_ms": 55.0, "tools": [{"name": "get_recommendation_context", "succeeded": true}],
     "evidence_count": 5}
  ],
  "routing_corrections": []
```

- `evidence`: the records cited in `evidence_references`, with their file, row and type.
- `agent_runs`: one entry per specialist task, in plan order, with its dependencies, duration,
  tools and the number of records it returned. A failed tool has `succeeded: false`.
- `routing_corrections`: corrections that code made to the model's plan before anything ran
  (see [Routing corrections](#routing-corrections)).

Check `overall_status` first. `PARTIAL` answers state in `data_limitations` what is missing.
`executive_summary` is null for simple answers. Token counts are null when the provider does
not report them.

## Suggested actions

Actions are suggestions. This service never executes one, and has no endpoint that does.

| `action_type` | `target` | Confirmation | Roles |
| --- | --- | --- | --- |
| `VIEW_COURSE` | Course identifier or title | No | All |
| `VIEW_LEARNING_PATH` | Title of the path | No | All |
| `VIEW_EMPLOYEE` | Employee identifier | No | MANAGER, TRAINING |
| `VIEW_KPI_DETAILS` | Name of the metric | No | MANAGER, TRAINING |
| `PREPARE_REMINDER` | Employee identifier | Yes | MANAGER, TRAINING |
| `REVIEW_TRAINING_REQUEST` | - | Yes | MANAGER, TRAINING |
| `REVIEW_DIRECTORY_EXCEPTION` | Reference of the record | Yes | TRAINING |
| `NONE` | - | No | All |

`target` is null when the suggestion is about several objects. When `requires_confirmation` is
true, the application must ask a person, and then call a backend workflow that checks the
permission again. FINANCE has no access to the assistant.

## Evidence validation

The model receives a compact list of validated facts (`F1`, `S1`...), not source records,
specialist responses, names or evidence identifiers. Every text it writes must cite fact
identifiers; code derives the evidence references from them. `app/services/response_validator.py`
then checks each text, without a model:

| Check | Refused |
| --- | --- |
| References | Unknown facts, texts without evidence |
| Figures | Percentages, "x of y", counts and dates that no cited fact contains, roundings, differences |
| Attribution | A rate, date or number of days next to the wrong unit, course or employee |
| Names | Identifiers, employees, courses and links that are not in the evidence of the request |
| Courses | A course described as replacing an obligation, an additional one as fulfilling it |
| Statements | Actions claimed as done, causes, trends, wrong severities, "no overdue" next to an overdue item |
| Contradictions | A contradictory fact used without all its values |
| Quantities | A figure counting something else: employees for obligations, data issues for directory changes, requests for approvals, courses for participations, hours for people |
| Metrics | A compliance rate given as a completion rate, or the reverse; an organization-wide figure outside the authorized scope |
| Course types | An optional course called mandatory, or the assigned one called optional |
| Language | A text in another language than the question |

- A wrong finding or suggestion is replaced by the sentence code writes for the same facts, or
  removed when it has none: `outcome` is `CORRECTED`.
- A wrong `answer` is replaced as a whole: `outcome` is `REJECTED` and `fallback_reason` is
  `UNSUPPORTED_CLAIMS`. The model is not asked again.
- Critical obligations, limitations and contradictions are added by code when the model omits them.

The checks are lexical. They guarantee figures, identifiers and their evidence, not every nuance
of a sentence: for example, they cannot tell two metrics apart when both have the same value.
The application should therefore always show the evidence next to the answer.

## Fallback

`generation_mode` is `DETERMINISTIC_FALLBACK` when code wrote the answer from the same facts.

| `fallback_reason` | Meaning |
| --- | --- |
| `SIMPLE_ANSWER`, `NO_DATA` | One fact, or none: no model needed |
| `FORBIDDEN`, `OUT_OF_SCOPE`, `CLARIFICATION_REQUIRED`, `EXECUTION_FAILED` | Nothing to write from |
| `MODEL_TIMEOUT`, `MODEL_RATE_LIMITED`, `MODEL_QUOTA_EXHAUSTED`, `MODEL_UNAVAILABLE` | The synthesis call failed |
| `INVALID_MODEL_RESPONSE`, `UNSUPPORTED_CLAIMS` | The draft was refused |
| `BUDGET_EXHAUSTED` | No LLM call was left |

In the last three rows, `data_limitations` also says that the answer was written without the model.
An LLM failure during planning has no fallback, because nothing is known yet: it returns the
same HTTP error as `/plan` (for example 503 `llm_quota_exhausted` or 504 `llm_timeout`).

## Routing corrections

Before anything runs, code corrects the model's plan and lists what it changed in
`execution_plan.routing_corrections` (also logged with the plan): `UNMENTIONED_DOMAIN_REMOVED`
(for example learning for a request of generic actions), `REDUNDANT_RATES_REMOVED` (compliance
when analytics already gives the requested rates and no obligation is asked for),
`DUPLICATE_TASK_REMOVED`, `DEPENDENCY_ADDED`, `GROUP_SCOPE_CORRECTED` and
`DIRECTORY_SCOPE_CORRECTED`. Specialists are only removed or linked, never added, and the role
check applies to the corrected plan.

## Languages

The language comes from the question: English, French or European Portuguese. Any other language
is answered in English. Names, titles, identifiers and evidence references are never translated.
In the fallback, a limitation without a known translation stays in English.

## Token budget

- At most two LLM calls per question (`MAX_LLM_CALLS=2`): one for the plan, one for the answer,
  neither of them retried. At most four tool calls (`MAX_TOOL_CALLS=4`).
- At most 30 facts are sent, the most urgent first. `SYNTHESIS_MAX_OUTPUT_TOKENS` (1,800) limits
  the answer separately from `LLM_MAX_OUTPUT_TOKENS`.
- `token_usage` gives the planning and the synthesis separately.
