# Enterprise Learning Intelligence - AI Service

FastAPI service hosting the LangGraph agents. The Master Agent plans requests and
the Compliance, Analytics, Learning and Data Quality Agents can be executed; the Simulation
Agent can only be planned.
Business logic, authorization and data access belong to the Spring Boot backend.

Developed and tested with Python 3.15.

## Setup and start

Run from `ai-service/`.

Windows PowerShell:

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m app.main
```

Linux:

```bash
python3.15 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
.venv/bin/python -m app.main
```

The service listens on `127.0.0.1`, on the port set by `APP_PORT` (8001 by default).
For auto-reload during development, replace the last command's arguments with
`-m uvicorn app.main:app --reload --port 8001`.

## Endpoints

| Path | Purpose |
| --- | --- |
| `GET /api/ai/health` | Liveness; needs neither an LLM key nor the backend |
| `GET /api/ai/agents` | Registered specialists and whether they are executable |
| `POST /api/ai/plan` | Plan which specialists should answer a question |
| `POST /api/ai/execute` | Plan a question, run its specialists and consolidate the evidence |
| `POST /api/ai/chat` | Answer a question in natural language, with its evidence |
| `POST /api/ai/integrity/triage` | Training only: suggest a review priority for one person's suspicious-activity flags (sent by the backend) |
| `GET /api/ai/llm/status` | LLM configuration readiness; makes no inference call |
| `/docs` | Swagger UI |

Errors are returned as `{"error": {"code", "message", "details"?}}`.

## Configuration

Settings are defined in `app/core/config.py` and read from environment variables or
`.env`; see `.env.example`. All have defaults, so `.env` is optional. Never commit `.env`.

## LLM engine

Set these in `.env` (all required for inference, not for startup):

| Variable | Value |
| --- | --- |
| `LLM_BASE_URL` | OpenAI-compatible endpoint, e.g. `https://api.openai.com/v1` |
| `LLM_MODEL` | Model name as the provider spells it |
| `LLM_API_KEY` | Provider key; any placeholder for a local server without authentication |

On Windows, this prompts for the key with hidden input and saves it to `.env`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/set_api_key.ps1
```

If the provider rejects JSON-schema output, set
`LLM_STRUCTURED_OUTPUT_METHOD=function_calling`.

Every `LLMService` call must run inside an execution budget. Open one per user query;
all agents called within it, even concurrently, share the `MAX_LLM_CALLS` and `MAX_TOOL_CALLS` limits:

```python
with execution_budget(settings):
    result = await answer_with_tools(get_llm_service(), messages, tools)
```

`answer_with_tools` (`app/services/tool_runner.py`) runs one full cycle: the model requests
tools, the requests are checked against the `tools` allowlist, the tools run, and the model
answers from their results. It makes at most two model calls (plus a retry if the budget
allows) and cannot loop. Check `result.executions`: rejected or failed tools are reported
there and to the model, not raised. Tools must be read-only.

To write a custom cycle with `generate_with_tools`, send `response.assistant_message` back
unchanged before the tool results. It carries Gemini's thought signatures, which are kept out
of serialized responses and must not be logged.

Open the scope inside the endpoint or service function, not in a FastAPI `yield` dependency.
`LLMService` itself never executes tools. A transient failure is retried
once, and the retry counts as an LLM call.

## Planning

`POST /api/ai/plan` takes `{"question": "..."}` and returns an `ExecutionPlan`. Refusals are
returned with HTTP 200 and a `status` other than `READY`. Planning makes at most one LLM call.

A task that waits for others has a `dependency_source`: `MODEL_GENERATED` when the model asked for
it, `POLICY_ADDED` when code added it because the question builds one answer on another.

The user's identity never comes from the request. In development it is a synthetic user whose
role is set by `DEV_USER_ROLE` (`EMPLOYEE`, `MANAGER`, `TRAINING` or `FINANCE`). With any other
`APP_ENV`, the endpoint returns 503 until `get_user_context` (`app/core/user_context.py`) is
connected to the backend's authentication.

Role permissions are in `app/core/agent_permissions.py`. The scope a question asks for is
classified by the model, so it is not a security boundary: the backend must still filter data
by the trusted `UserContext`.

## Execution

`POST /api/ai/execute` takes the same body as `/plan`, then runs the specialists of the plan
(`app/graph/orchestrator.py`). Any combination of them can run:

| `execution_mode` | Behaviour |
| --- | --- |
| `SINGLE` | One task |
| `PARALLEL` | Independent tasks run at the same time |
| `SEQUENTIAL` | Some tasks depend on others. Each one starts as soon as its own dependencies have finished, so independent branches still overlap |

A plan has at most five tasks, and each runs at most once. Plans with missing or circular
dependencies are rejected, and one unauthorized task denies the whole plan before anything runs.

**Dependencies.** A dependent task receives typed facts instead of the other agent's full result:
only the kinds it can use (`consumes` in `app/agents/registry.py`), with their evidence and
limitations, and without names. For a personal request, facts about anyone else are removed.
Today, the Learning Agent uses the open obligations found by the Compliance Agent as its goal,
whatever goal the planner wrote. `addressed_gaps` shows which courses concern which obligation. A
related course is never presented as a substitute for the mandatory one.

**Failures.** Check `overall_status` first:

| `overall_status` | Meaning |
| --- | --- |
| `SUCCESS` | Every task finished; one that found nothing has the status `NO_DATA` |
| `PARTIAL` | Some tasks failed, were skipped, reached a limit or returned conflicting facts. The other results are valid |
| `CLARIFICATION_REQUIRED` | Answer `clarification_question`, in the plan or in an agent result |
| `FORBIDDEN`, `UNAVAILABLE`, `FAILED`, `OUT_OF_SCOPE` | There is no usable result |

A task whose input is missing is `SKIPPED`. The Simulation Agent is registered but not
implemented, so its tasks are `UNAVAILABLE`.

**Budget.** All tasks share `MAX_TOOL_CALLS` (4). Each specialist keeps at least one call as far as
the limit allows, and identical calls of one request, such as looking up the same employee, are
made once. An agent that needs more calls than remain returns `PARTIAL` and says what is missing.
Planning uses one LLM call; specialists and consolidation use none.

**Consolidation** (`app/services/evidence_aggregator.py`). `consolidated_findings` puts all findings
in one common form, and `evidence` lists each source record once. Figures are never added or
averaged. Contradictions appear in `detected_conflicts`: `KEPT` means that all the values are
returned, `EXCLUDED` that findings about another date, scope or data source were left out.

**Trace.** `execution_trace` lists what really happened, in order, with numbered `event_id` values.
It contains no question, source data or model reasoning.

Example, for an employee with one overdue training:

```json
{"question": "Identify my overdue mandatory training and recommend courses based on those gaps."}
```

```json
{
  "request_id": "5f0c...",
  "overall_status": "SUCCESS",
  "execution_mode": "SEQUENTIAL",
  "execution_plan": {"status": "READY", "tasks": ["..."]},
  "agents_executed": ["COMPLIANCE_AGENT", "LEARNING_AGENT"],
  "agent_results": ["..."],
  "consolidated_findings": [
    {
      "finding_id": "F1",
      "finding_type": "OBLIGATION",
      "agent_name": "COMPLIANCE_AGENT",
      "task_ids": ["t1"],
      "severity": "CRITICAL",
      "subject": "Fraud Awareness",
      "statement": "Mandatory training overdue by 1 day(s)",
      "employee_id": "synthetic-003",
      "due_date": "2026-12-09",
      "evidence_references": ["Training_Assignments.csv#5"]
    }
  ],
  "evidence_references": ["Training_Assignments.csv#5"],
  "evidence": ["..."],
  "recommended_actions": [
    {
      "priority": 1,
      "action": "Complete the overdue training immediately",
      "employee_id": "synthetic-003",
      "agents": ["COMPLIANCE_AGENT"],
      "evidence_references": ["Training_Assignments.csv#5"]
    }
  ],
  "limitations": [],
  "detected_conflicts": [],
  "execution_trace": [
    {
      "event_id": "5f0c...:1",
      "event_type": "PLAN_CREATED",
      "status": "READY",
      "sanitized_description": "2 task(s) planned"
    }
  ],
  "tools_executed": [{"name": "get_overdue_obligations", "succeeded": true}],
  "tool_calls": 2,
  "token_usage": {"llm_calls": 1, "total_tokens": 2400},
  "execution_duration_ms": 1200,
  "mock_mode": true
}
```

The example is shortened: lists and objects contain more entries and fields.

### Specialists

Specialists make no LLM call: the planner gives each task a `focus`, and code maps it
to read-only tools. Statuses, rates and remaining days come from the backend. Course titles and
names in results are untrusted text: show them as data and never treat them as instructions.

When a question names an employee, the name is resolved to one identifier within the user's
scope before any data is read, and only that employee is returned:

| Match | Agent result |
| --- | --- |
| One | Data of that employee, with `target_employee_id` |
| Several | `CLARIFICATION_REQUIRED`, with `clarification_question` and up to five `candidates` |
| None, or outside the scope | `NO_DATA`, without saying which of the two it is |

The planning model detects the name, and code checks its reading against the words of the
question (`app/core/target_guard.py`). The plan becomes `CLARIFICATION_REQUIRED` when one person
may be meant but is not identified; `clarification_reason` says which check asked for it.

- Names are found by their position and by unknown words, in upper or lower case. The vocabulary
  (`app/core/question_words.py`) covers English, French, German and Spanish. In other languages,
  questions about a team or the organization lead to a clarification.
- An unknown word costs a needless clarification at worst. Add it to the vocabulary if it is
  common.
- A lowercase name that is also an ordinary word, such as "will", is not detected if the model
  misses it. The user then gets figures of their authorized scope, shown in `applied_filters`.

### Analytics

The Analytics Agent returns `analytics_findings`: each has its value, fraction, filters,
evidence, limitations and recommended actions. They state facts and measurable gaps, never
causes. Show `display_value`; `value` keeps full precision.

- The default interval is January 1 of the reference year to the reference date. Compliance is
  measured on the reference date, whatever the interval.
- Filters in the question can only narrow the user's scope and the active business filters.
- The business unit "requiring attention" is the one with the lowest employee compliance rate.
- An overview needs one tool call, or two for a named employee, when the backend includes
  coverage and evidence in `/kpi-overview`. Otherwise it needs up to three more, and a result
  that exceeds `MAX_TOOL_CALLS` is `PARTIAL`.

### Learning

The Learning Agent returns `learning`: a learning plan or course list, learning path progress,
certifications, platform access and history. It only advises and never enrols or requests
anything. It answers about one employee at a time; a question about a team returns
`CLARIFICATION_REQUIRED`, and a catalogue search needs no employee.

Conditions come first (active, not completed, budget, time, provider) and are never relaxed.
Courses without a known cost or duration cannot meet a limit on it. Limits apply to the total of
the plan unless the question sets them for each course. The remaining courses are ranked:

| Criterion | Weight | Full points |
| --- | --- | --- |
| `GOAL_RELEVANCE` | 40 | The goal is in the title or skills |
| `ROLE_AND_SKILLS` | 20 | Intended for the role or profile, and builds on a recorded skill. Without `targetRoles` in the catalogue, the role is not evaluated |
| `LEARNING_GAP` | 15 | Incomplete mandatory assignment, path module or due renewal |
| `PLATFORM_ACCESS` | 10 | Active entitlement |
| `DURATION` | 10 | Short compared with the time limit |
| `COST` | 5 | Free |

These are prototype weights, not official business rules. Change them with
`RECOMMENDATION_WEIGHTS`, for example `{"goal_relevance": 50}`. A criterion that cannot be
evaluated has `points: null` and is left out of the score.

Matching is by words, without any LLM or vector database. `config/learning_synonyms.json` lists
equivalent terms in English, French and European Portuguese, so a goal in one language finds
courses in another; extend it or set `LEARNING_SYNONYMS_FILE`. Missing roles and skills stay
unknown, and interests come only from the goal in the question.

When a plan combines the Learning and Compliance Agents, or the Data Quality Agent and another
one, but the question mentions only one of the two domains, the other agent is removed
(`app/core/domain_guard.py`).

### Data quality

The Data Quality Agent returns `data_quality`: the latest synchronization, employee movements,
the history of one record, and findings with their severity, previous and current values, evidence
and impact. An impact is `CONFIRMED` when the cited records show it, otherwise `POTENTIAL`.

- Only the training department has access, and diagnostics cover the whole directory.
- A question that names a movement (`M002`) or a directory record returns only that record. Two
  movements in one question lead to a clarification.
- The agent states no causes and corrects nothing. Missing hours are unknown rather than zero,
  and an unresolved identity is not a departure.
- Names and contact details are masked; the evidence points to the source record.
- At most 50 findings are listed, the most severe first.

| `MOCK_BACKEND` | Data source |
| --- | --- |
| `true` | The `fixtures` folder, synthetic: `mock_mode` is true and record identifiers start with `MOCK-` |
| `false` | The Java backend, with the caller's session token. Failures are reported, never replaced by mock data |

The proposed backend contract is in [docs/backend-api.md](docs/backend-api.md).

## Chat

`POST /api/ai/chat` takes the same body as `/plan` and returns the final answer: key findings,
suggested actions, evidence references, limitations and follow-up questions, in English, French
or European Portuguese.

- The model writes from a compact list of validated facts and cites them. Code derives the
  evidence, then checks figures, dates, names, attributions and claims.
- What the evidence does not support is replaced by a sentence written by code. If the model is
  unavailable or its answer is refused, the whole answer is written by code, and says so.
- At most two LLM calls per question: the plan and the answer. Simple, refused and unclear
  questions need only the first one.
- Actions are suggestions. Nothing is executed, and business changes need a confirmation and the
  backend's own authorization.

Contract, checks, fallback reasons and action types: [docs/chat-api.md](docs/chat-api.md).

## Real business backend

With `MOCK_BACKEND=false`, every request needs `Authorization: Bearer <token>`, a session of the
business application. The service asks the backend who it belongs to (`BACKEND_CONTEXT_PATH`)
and forwards the same token on every data call, so the backend authorizes each record; no role or
identity is taken from the question or from another header, and nothing falls back to synthetic
data. All four specialists have their endpoints in the Spring Boot application
(`learning/backend`, package `com.learnova.hub.agent`). The synthetic development identity
(`DEV_USER_ROLE`) exists only in mock mode.

In the full platform, Angular never calls this service: Spring Boot forwards `POST /api/ai/chat`
with the user's token and an `X-Correlation-Id`. Starting every part on Windows:
`learning/docs/FULL_STACK_STARTUP.md`.

`scripts/test_java_integration.py` checks the Compliance Agent against a running backend with
real data, without any LLM call, and compares every figure with the backend's own answer:

```powershell
.\.venv\Scripts\python.exe scripts/test_java_integration.py --java-url http://localhost:8080 --initialize
```

`scripts/test_e2e.py` asks the scenario questions of every role through Spring Boot's
`/api/ai/chat`, the way Angular does, and compares each answer with the backend's own figures. It
needs Spring Boot (`JAVA_URL`, default `http://127.0.0.1:18080`) and this service in real mode.
To run it without any provider call, point this service at `scripts/fake_llm_server.py`, a local
stand-in that plans by keywords and words the answer from the given facts only. The real
validator still checks every sentence. Use an isolated database.

## Diagnostics

These make real, possibly billed, requests with synthetic data. Exit code 0 means success.

```powershell
.\.venv\Scripts\python.exe scripts/test_llm.py --basic
.\.venv\Scripts\python.exe scripts/test_llm.py --structured
.\.venv\Scripts\python.exe scripts/test_llm.py --tools
.\.venv\Scripts\python.exe scripts/test_llm.py --roundtrip
.\.venv\Scripts\python.exe scripts/test_master_agent.py   # three planning calls
.\.venv\Scripts\python.exe scripts/test_compliance_agent.py          # synthetic data, no LLM call
.\.venv\Scripts\python.exe scripts/test_compliance_agent.py --live   # two planning calls
.\.venv\Scripts\python.exe scripts/test_analytics_agent.py           # synthetic data, no LLM call
.\.venv\Scripts\python.exe scripts/test_analytics_agent.py --live    # two planning calls
.\.venv\Scripts\python.exe scripts/test_learning_agent.py            # synthetic data, no LLM call
.\.venv\Scripts\python.exe scripts/test_learning_agent.py --live     # two planning calls
.\.venv\Scripts\python.exe scripts/test_data_quality_agent.py        # synthetic data, no LLM call
.\.venv\Scripts\python.exe scripts/test_data_quality_agent.py --live # two planning calls
.\.venv\Scripts\python.exe scripts/test_orchestration.py             # fixed plans, no LLM call
.\.venv\Scripts\python.exe scripts/test_orchestration.py --live      # two planning calls
.\.venv\Scripts\python.exe scripts/test_chat.py                      # fixed plans, no LLM call
.\.venv\Scripts\python.exe scripts/test_chat.py --live               # at most four LLM calls
```

On Linux, use `.venv/bin/python`.

## Tests

No test contacts a real provider.

```powershell
.\.venv\Scripts\python.exe -m pytest   # Linux: .venv/bin/python -m pytest
```

## Layout

| Folder | Content |
| --- | --- |
| `app/core` | Configuration, logging, exception handling, LLM factory, execution budget |
| `app/api/routes` | HTTP endpoints |
| `app/services` | LLM service, tool runner, course ranking, evidence, answer synthesis and validation |
| `app/schemas` | Request and response models |
| `app/agents` | Specialist registry, Master Agent and specialists |
| `app/graph` | LangGraph planning and execution workflow, task orchestrator |
| `app/prompts` | System prompts |
| `app/tools` | Agent tools |
| `app/clients` | Backend client and its mock |
