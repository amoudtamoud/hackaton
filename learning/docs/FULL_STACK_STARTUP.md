# Full-stack startup on Windows (PowerShell)

How to run the whole platform on one Windows machine: PostgreSQL, Spring Boot, the Python AI
service and Angular. All commands are Windows PowerShell 5.1 or later.

| Part | URL | Folder |
| --- | --- | --- |
| Angular (the only UI) | http://localhost:4200 | `learning/frontend` |
| Spring Boot (business API, AI gateway) | http://localhost:8080 | `learning/backend` |
| Python AI service | http://localhost:8001, Swagger at http://localhost:8001/docs | `ai-service` |
| PostgreSQL 16 + pgvector | localhost:5432 | Docker container `learnova-db` |

How the parts talk to each other:
- The browser only talks to Angular, and Angular only talks to Spring Boot (`/api`, through the
  dev-server proxy).
- Spring Boot sends AI questions to Python (`POST /api/ai/chat`) with the user's own session
  token.
- Python reads business data only through Spring Boot's `/api/agent/**` endpoints, with that same
  token. It never touches the database.

## Prerequisites

- Docker Desktop (for PostgreSQL).
- JDK 21 to run Spring Boot on the host. Run `java -version` to check. Without JDK 21, use
  option B in step 2.
- Node.js 20 or later, with npm.
- Python 3.15 with the virtual environment of `ai-service` (see `ai-service/README.md`).
- A Gemini API key for real AI answers. Without one, Spring Boot still answers with its
  deterministic engine, and the answer is marked as a fallback.

Open one PowerShell window per service. The paths below assume the repository is in `D:\hackathon`.

## 1. PostgreSQL

```powershell
cd D:\hackathon\learning
docker compose up -d db
docker compose ps        # learnova-db must show "healthy"
```

The database keeps its data in the Docker volume `learnova-db`. Never run `docker compose down -v`
unless you mean to delete it.

## 2. Spring Boot

**Option A: JDK 21 on the host (recommended).**

```powershell
cd D:\hackathon\learning\backend
$env:AI_ENGINE = 'python'                          # 'fallback' = never call Python
$env:AI_SERVICE_URL = 'http://localhost:8001'
$env:AI_TIMEOUT_SECONDS = '75'
.\mvnw.cmd spring-boot:run
```

**Option B: Spring Boot in Docker as well.**

```powershell
cd D:\hackathon\learning
docker compose up -d backend
```

In Docker, Spring Boot reaches Python through `http://host.docker.internal:8001`. Python must then
listen on every interface: use the start command of option B in step 4.

When `http://localhost:8080/api/health` answers, Spring Boot is ready:

```powershell
Invoke-RestMethod http://localhost:8080/api/health
```

## 3. Load the data (first run only)

The import reads the 20 files in `learning/data/input` (read-only). It writes the IFCAM directory
and its change report to `learning/data/output`. Run it as the Training role:

```powershell
$body = '{"email":"pedro.almeida.luar.00030@example.invalid","role":"Training"}'
$session = Invoke-RestMethod -Method Post -Uri http://localhost:8080/api/session -ContentType 'application/json' -Body $body
Invoke-RestMethod -Method Post -Uri http://localhost:8080/api/admin/initialize -Headers @{ Authorization = "Bearer $($session.token)" } -TimeoutSec 900
```

This takes about 30 seconds. **It replaces the data of the database**, so run it once, or when
you deliberately want to reload. The Admin Console page has the same button.

## 4. Python AI service

```powershell
cd D:\hackathon\ai-service
.\scripts\set_api_key.ps1                          # once: stores the Gemini key in .env, hidden input
$env:MOCK_BACKEND = 'false'                        # real business data from Spring Boot
$env:BACKEND_BASE_URL = 'http://localhost:8080'
.\.venv\Scripts\python.exe -m app.main             # option A: listens on 127.0.0.1:8001
```

For option B (Spring Boot in Docker), start it on every interface instead. Allow the port only
on private networks:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8001
```

Values set with `$env:` apply only to that window and override `.env`. Check the service:

```powershell
Invoke-RestMethod http://localhost:8001/api/ai/health
Invoke-RestMethod http://localhost:8001/api/ai/llm/status   # no inference call
```

## 5. Angular

```powershell
cd D:\hackathon\learning\frontend
npm install                                        # first run only
$env:BACKEND_URL = 'http://localhost:8080'         # where the dev server sends /api
npm start                                          # http://localhost:4200
```

The proxy (`proxy.conf.js`) waits up to 90 seconds for an answer, longer than the AI timeout.

## Demo roles

The login page is a role picker. Each session has exactly one role.

| Role | Email | Lands on | AI assistant |
| --- | --- | --- | --- |
| Employee | adriana.esteves.00279@example.invalid | My Learning | own records only |
| Manager | adriana.ramos.01875@example.invalid | Team | active direct reports only |
| Training | pedro.almeida.luar.00030@example.invalid | Company | whole organization, data quality |
| Finance | pedro.almeida.luar.00030@example.invalid | Finance Dashboard | none |

## Environment variables

| Variable | Read by | Default | Meaning |
| --- | --- | --- | --- |
| `DB_URL`, `DB_USER`, `DB_PASSWORD` | Spring Boot | local `learnova_main` | Database |
| `LEARNOVA_INPUT`, `LEARNOVA_OUTPUT` | Spring Boot | `../data/input`, `../data/output` | Dataset and output folders |
| `AI_ENGINE` | Spring Boot | `python` | `python`: ask the AI service; `fallback`: deterministic answers only |
| `AI_SERVICE_URL` | Spring Boot | `http://localhost:8001` | Address of the AI service |
| `AI_TIMEOUT_SECONDS` | Spring Boot | `75` | Longest wait for one AI answer |
| `MOCK_BACKEND` | Python | `true` | `false` for real data through Spring Boot; `true` only for tests |
| `BACKEND_BASE_URL` | Python | `http://localhost:8080` | Address of Spring Boot |
| `BACKEND_TIMEOUT_SECONDS` | Python | `10` | Longest wait for one business call |
| `LLM_API_KEY`, `LLM_MODEL` | Python | from `.env` | Gemini settings; keep them in `.env`, never commit it |
| `MAX_LLM_CALLS`, `MAX_TOOL_CALLS` | Python | `2`, `4` | Per-question budget |
| `BACKEND_URL` | Angular dev server | `http://localhost:8080` | Target of the `/api` proxy |

## Diagnostics

| Symptom | Cause and check |
| --- | --- |
| Answers carry the "Fallback answer · UNAVAILABLE" chip | Spring Boot cannot reach Python: check step 4, `AI_SERVICE_URL`, and for option B the `0.0.0.0` start. |
| "Fallback answer · TIMEOUT" | Python took longer than `AI_TIMEOUT_SECONDS`. |
| "Fallback answer · MODEL_UNAVAILABLE" | The model provider refused or was unavailable (quota, 503). The answer comes from the deterministic engine. |
| Python answers 503 `identity_unavailable` | Python cannot reach Spring Boot: check `BACKEND_BASE_URL`. It never answers from synthetic data. |
| "Not authorized" in the chat | Expected for a request outside the role's scope. There is never a fallback for authorization. |
| Angular returns to the role picker on its own | Spring Boot answered 401 (expired or invalid session). Sign in again. |
| The AI service never answers with real data | Check that `MOCK_BACKEND=false` is set in the window that runs Python. |
| A port is already in use | `Get-NetTCPConnection -LocalPort 8080` shows the process that holds it. |

Spring Boot records every AI interaction in `ai_interaction`: role, engine, status, agents, timings,
token counts and the correlation ID. It records metadata only: never the question, the answer or
any record. The same `X-Correlation-Id` is sent to Python.

## Testing without a model

The end-to-end scenarios run the whole stack with real data, but replace the model with a local
stand-in for planning and wording (`ai-service/scripts/fake_llm_server.py`). Every figure still
comes from Spring Boot. Use an isolated database for this, never your working one.

```powershell
cd D:\hackathon\ai-service
.\.venv\Scripts\python.exe scripts\fake_llm_server.py --port 18002
# In the window that starts Python, before step 4:
$env:LLM_BASE_URL = 'http://127.0.0.1:18002/v1/'; $env:LLM_API_KEY = 'test'; $env:LLM_MODEL = 'fake-llm'
# Then, with Spring Boot and Python running:
$env:JAVA_URL = 'http://localhost:8080'
.\.venv\Scripts\python.exe scripts\test_e2e.py
```

Test suites: `.\.venv\Scripts\python.exe -m pytest` (Python), `.\mvnw.cmd test` (Java; the
integration tests run only when `IT_DB_URL` names an isolated database), and `npx ng build`
(Angular).
