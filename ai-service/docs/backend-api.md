# Backend API (Java)

Read-only endpoints the AI service calls when `MOCK_BACKEND=false`. The paths are defined in
`app/clients/backend_client.py` (`ENDPOINTS`) and the payloads in `app/schemas/`.

## Implementation status

All 33 endpoints exist in the Spring Boot application (`learning/backend`, package
`com.learnova.hub.agent`), together with `GET /api/agent/context`, which returns the identity of a
session. They are tested by `AgentApiIntegrationTest` on the real datasets and by
`scripts/test_e2e.py` through the whole platform.

| Group | Controller | Endpoints |
| --- | --- | --- |
| Compliance | `AgentComplianceController` | 7: employees, status, obligations, overdue-trainings, upcoming-deadlines, expiring-certifications, at-risk-employees |
| Analytics | `AgentAnalyticsController` | 10: kpi-overview, training-requests, implementation-rate, training-status, training-hours, training-participation, compliance-metrics, compliance-by-business-unit, evidence, data-coverage |
| Learning | `AgentLearningController` | 7: recommendation-context, profile, catalogue, history, paths, certifications, platform-access |
| Data quality | `AgentDataQualityController` | 9: overview, changes, movements, import-diagnostics, unresolved-identities, missing-hours, manager-references, change-evidence, record-history |

Decisions taken during the implementation:

- The calculations are shared, not repeated. Compliance figures come from `ComplianceService`
  and indicators from `KpiService.measure`, the same code as the dashboards, so the AI and the
  dashboards always show the same figures. A Manager's indicators cover only their active direct
  reports.
- A PIFOR obligation cites `PIFOR_Course_Mapping.csv` without a row, with record id
  `<employee code>:<PIFOR code>`. The mapping row is the rule shared by everyone it applies to;
  citing the row made the obligations of different people look like one obligation with
  several deadlines.
- Training statuses are counted per participation (person and course), with the most advanced
  state of its records: Completed, then In progress, Not completed, Not started. The four
  statuses add up to `INDIVIDUAL_PARTICIPATIONS`; `REPEATED_ATTEMPTS` gives the extra records.
- Data quality reads the files written by the last directory synchronization and never runs a
  synchronization. Personal directory fields (Mail, Login, names, BornOn, Gender, Prefix) are
  returned as `[masked]` or `[changed]`, never as values.
- Records with missing hours are counted three ways, each correct for its own question:
  `RECORDS_MISSING_HOURS` (active people in scope, dated within the interval; 1,038 on the
  reference data), the coverage of each provider (records of the people in scope and unmatched
  records, any date; IFCAM 1,186), and data quality `missing-hours` (every imported row; IFCAM
  1,769, LinkedIn 603).

This document covers compliance first, then the [analytics API](#analytics-api),
the [learning API](#learning-api) and the [data quality API](#data-quality-api).

## Endpoints

All are `GET`, under `BACKEND_BASE_URL` + `BACKEND_API_PREFIX` (default `/api/agent/compliance`).

| Path | Returns |
| --- | --- |
| `/employees` | Employees matching `query` (`Matches`) |
| `/status` | Status counts and employee compliance rate (`Summary`) |
| `/obligations` | All mandatory obligations, including completed ones (`Items`) |
| `/overdue-trainings` | Mandatory training past its deadline (`Items`) |
| `/upcoming-deadlines` | Incomplete mandatory training due today or later (`Items`) |
| `/expiring-certifications` | Certifications that expired or are within the 60-day window (`Items`) |
| `/at-risk-employees` | Employees whose overall status is `AT_RISK`, with the items causing it (`Employees`) |

## Request

| Part | Value |
| --- | --- |
| `Authorization` header | `Bearer <session token>`: the user's own session of the business application, forwarded unchanged |
| `scope` parameter | `PERSONAL`, `DIRECT_REPORTS` or `COMPANY` |
| `referenceDate` parameter | ISO date on which statuses are evaluated |
| `employeeId` parameter | Optional, on every path except `/employees`: return this employee only |
| `query` parameter | `/employees` only: a name or identifier typed by the user |
| Other parameters | Active business filters, if any |

## Authorization

**The backend must authorize every call itself, down to each record.**

- The session token identifies the user: look up their role and direct reports from it. No
  identity header is sent, and none may be trusted.
- `GET /api/agent/context` returns `{userId, role, referenceDate, businessFilters}` for the
  session. The AI service calls it once per request; `role` may use the backend's names
  (`Employee`, `Manager`, `Training`, `Finance`).
- Answer 403 when `scope` is wider than the role allows: employees see themselves, managers
  their direct reports, the training department the company, and finance nothing.
- `employeeId` narrows `scope` and never widens it. Check that the employee belongs to the
  scope, even though the identifier came from `/employees`.
- Answer 403 in the same way for an unknown `employeeId` and for one outside the scope, so that
  the response does not reveal who exists.

## Individual employees

When a question names someone, the AI service calls `/employees`, then passes the identifier it
received as `employeeId`. It never sends a name to the other paths.

`/employees` must:

- search only within the authorized scope;
- match `query` against the identifier, or else against names, ignoring case and accents;
- return **every** match, because names are not unique;
- return an empty list both when nobody matches and when the person is outside the scope;
- keep `query` out of access logs where possible, since it can contain a name.

| Matches | What the user gets |
| --- | --- |
| 0 | "No matching employee" (`NO_DATA`); no other request is made |
| 1 | That employee's data |
| 2 to 5 | A request to choose between the candidates (`CLARIFICATION_REQUIRED`) |
| More than 5 | A request for a full name or identifier, without listing anyone |

## Calculation rules

Employee status is the first that applies to any of the employee's obligations:
`NON_COMPLIANT`, `UNRESOLVED`, `AT_RISK`, `COMPLIANT`, `NOT_APPLICABLE`.

```text
employee compliance rate = 100 x (COMPLIANT + AT_RISK) / (COMPLIANT + AT_RISK + NON_COMPLIANT)
```

- `UNRESOLVED` and `NOT_APPLICABLE` employees are in neither part of the fraction.
- A zero denominator gives `null`, displayed as N/A.
- Send the rate at full precision; it is rounded to two decimals only for display.
- `UNRESOLVED` employees still count in the active headcount, in the denominator of average
  training hours, in the Unknown business unit when theirs is missing, and in
  obligation-level calculations for their known applicable obligations.

Example: 50 compliant, 20 at risk, 15 non-compliant, 10 unresolved and 5 not applicable give
70 / 85 = 82.35% for an active headcount of 100.

The AI service never calculates the production rate, but it rejects a summary whose counts do not
add up to `activeHeadcount` or whose rate differs from the formula by more than 0.01.

## Responses

Every response repeats `scope`, `referenceDate` and `employeeId` (`null` without that filter).
The AI service rejects a mismatch, so an ignored filter cannot disclose other employees.

`Items` (`Employees` has `employees`, each with `employeeId`, `employeeName`, `status`, `items`):

```json
{
  "scope": "DIRECT_REPORTS",
  "referenceDate": "2026-12-10",
  "employeeId": null,
  "items": [
    {
      "obligationId": "obl-03-1",
      "employeeId": "synthetic-003",
      "employeeName": "Sam Example",
      "kind": "TRAINING",
      "title": "Fraud Awareness",
      "mandatory": true,
      "status": "NON_COMPLIANT",
      "dueDate": "2026-12-09",
      "daysRemaining": -1,
      "completedOn": null,
      "durationHours": 2,
      "renewalPending": false,
      "missingInformation": [],
      "source": {
        "file": "Training_Assignments.csv",
        "row": 5,
        "recordId": "TA-0004",
        "type": "TRAINING_ASSIGNMENT"
      }
    }
  ]
}
```

`Summary`:

```json
{
  "scope": "DIRECT_REPORTS",
  "referenceDate": "2026-12-10",
  "employeeId": null,
  "activeHeadcount": 10,
  "compliant": 5,
  "atRisk": 2,
  "nonCompliant": 2,
  "unresolved": 0,
  "notApplicable": 1,
  "complianceRate": 77.77777777777777,
  "source": {
    "file": "compliance-calculation",
    "row": null,
    "recordId": "run-2026-12-10",
    "type": "CALCULATION"
  }
}
```

`Matches`:

```json
{
  "scope": "DIRECT_REPORTS",
  "referenceDate": "2026-12-10",
  "employeeId": null,
  "matches": [
    {
      "employeeId": "synthetic-003",
      "employeeName": "Sam Example",
      "source": {
        "file": "Employee_Movements.csv",
        "row": 4,
        "recordId": "EM-0003",
        "type": "EMPLOYEE_MOVEMENT"
      }
    }
  ]
}
```

- `kind`: `TRAINING` or `CERTIFICATION` (`dueDate` is then the expiry date).
- `status`: `NON_COMPLIANT`, `UNRESOLVED`, `AT_RISK`, `COMPLIANT` or `NOT_APPLICABLE`.
- `obligationId` must be unique across employees.
- Lists must be complete; pagination is not supported yet.

## Evidence

Every obligation, match and summary needs a `source`, which users see as proof.

| Contract field | Evidence field | Meaning |
| --- | --- | --- |
| `file` | `source_file` | Name of the imported file, without a path |
| `row` | `source_row` | Row in that file, counting the header as row 1; `null` for calculations |
| `recordId` | `record_id` | Stable identifier of the record in the backend |
| `type` | `evidence_type` | See below |
| none | `mock_mode` | Set by the AI service: `true` only for its own synthetic data |

`file` and `row` together must identify a single record.

| `type` | Source file |
| --- | --- |
| `TRAINING_ASSIGNMENT` | `Training_Assignments.csv` |
| `CERTIFICATION` | `Certifications.csv` |
| `EMPLOYEE_MOVEMENT` | `Employee_Movements.csv` |
| `LEARNING_ACTIVITY` | `Supplementary_Learning_Activity.csv` |
| `TRAINING_REQUEST` | `Training_Requests.csv` |
| `CALCULATION` | None: an aggregated figure |
| `PIFOR_MAPPING` | `PIFOR_Course_Mapping.csv`: the obligation of a PIFOR target group |

## Errors

| Status | Reported by the AI service as |
| --- | --- |
| 403 | `FORBIDDEN` |
| 422 (analytics filter without authorized data) | `NO_DATA` |
| 401, 404, 5xx, timeout | `UNAVAILABLE` |
| 200 with an invalid body | `ERROR` |

# Analytics API

Read-only KPI endpoints for the Analytics Agent. The paths are in `ANALYTICS_ENDPOINTS`
(`app/clients/backend_client.py`), the payloads in `app/schemas/analytics.py`. Identity headers,
authorization and errors are the same as for compliance, except where stated here.

## Analytics endpoints

All are `GET`, under `BACKEND_BASE_URL` + `BACKEND_ANALYTICS_PREFIX` (default `/api/agent/analytics`).

| Path | Returns | Required metrics |
| --- | --- | --- |
| `/kpi-overview` | `Metrics` | All metrics of the six paths below |
| `/training-requests` | `Metrics` | `TRAINING_REQUESTS`, `APPROVED_REQUESTS`, `PENDING_REQUESTS`, `REJECTED_REQUESTS` |
| `/implementation-rate` | `Metrics` | `IMPLEMENTATION_RATE`, `APPROVED_REQUESTS`, `IMPLEMENTED_TRAININGS`, `APPROVED_WITHOUT_QUALIFYING_ACTIVITY`, `APPROVED_WITHOUT_LINKED_ACTIVITY` |
| `/training-status` | `Metrics` | `STATUS_COMPLETED`, `STATUS_NOT_COMPLETED`, `STATUS_IN_PROGRESS`, `STATUS_NOT_STARTED`, `INDIVIDUAL_PARTICIPATIONS` |
| `/training-hours` | `Metrics` | `TOTAL_TRAINING_HOURS`, `AVERAGE_TRAINING_HOURS`, `ACTIVE_EMPLOYEES`, `EMPLOYEES_WITHOUT_ACTIVITY`, `RECORDS_MISSING_HOURS` |
| `/training-participation` | `Metrics` | `DISTINCT_COURSES`, `INDIVIDUAL_PARTICIPATIONS`, `REPEATED_ATTEMPTS` |
| `/compliance-metrics` | `Metrics` | `EMPLOYEE_COMPLIANCE_RATE`, `TRAINING_COMPLIANCE_RATE`, `OBLIGATION_COMPLIANCE_RATE`, `UNRESOLVED_EMPLOYEES` |
| `/compliance-by-business-unit` | `BusinessUnits` | |
| `/evidence` | `KpiEvidence`: the records behind one rate | |
| `/data-coverage` | `Coverage`: period and gaps of each provider | |

## Analytics filters

| Parameter | Value |
| --- | --- |
| `scope` | `DIRECT_REPORTS` or `COMPANY` |
| `referenceDate` | ISO date on which compliance and employment are evaluated |
| `startDate`, `endDate` | Reporting interval; both days are included |
| `businessUnit` | Optional: current primary business unit, or `Unknown` |
| `population` | Optional: `INTERNAL` or `EXTERNAL` |
| `employeeId` | Optional: one employee, already resolved with `/employees` |
| `metric` | `/evidence` only: `IMPLEMENTATION_RATE` or `EMPLOYEE_COMPLIANCE_RATE` |

- Managers get their direct reports and the training department the company. Answer 403 to
  employees and finance, and to any wider scope.
- Filters narrow the authorized scope and never widen it. `businessUnit` comes from the user's
  question: match it without case or accents.
- Answer 422 in the same way for a business unit that does not exist and for one outside the
  scope. The user is told that no data matches (`NO_DATA`).
- There is no company parameter, because the AI service has no trusted company identifier: the
  backend derives the company from the user.

## KPI definitions

The backend calculates every figure. The AI service checks that figures agree with each other
and rejects the response if they do not.

| KPI | Definition |
| --- | --- |
| Training requests | Distinct request identifiers created in the interval, in any state |
| Implemented trainings | Approved requests created in the interval with linked activity (same request identifier) that shows positive progress, completion or positive observed hours |
| Implementation rate | 100 x implemented / approved requests created in the interval |
| Status distribution | One status per participation; the four counts add up to the participations |
| Total hours | Sum of known observed hours of active employees, for activity dated in the interval |
| Average hours | Total hours / all active employees, including those without activity |
| Distinct courses | Distinct provider and content identifier with a participation, even with zero hours |
| Individual participations | Distinct active employee and course; repeated attempts count once |
| Employee compliance rate | 100 x (compliant + at-risk) / (compliant + at-risk + non-compliant) employees |
| Training compliance rate | Same formula over mandatory training obligations |
| Obligation compliance rate | Same formula over mandatory training and certification obligations |

- An activity status is neither an assignment status nor a compliance status; keep them apart.
- Missing hours are not zero: leave them out of the sum and count them in
  `RECORDS_MISSING_HOURS`. If nothing was observed at all, the total is `null`.
- Use activity without a date in no interval, and count it in `recordsWithoutDate`.
- Historical completions still count as evidence of compliance: the interval does not apply to
  compliance rates.
- Add up the numerators and denominators of business units; never average their percentages.
- A zero denominator gives `null`, displayed as N/A.
- Send full precision. Rates are displayed with two decimals and hours with four.

Provider rules:

| Provider | Observed hours | Activity date |
| --- | --- | --- |
| IFCAM | Spent minutes / 60 | Last access, else completion, else registration |
| LinkedIn | Viewed hours (decimal or `HH:MM:SS`) | Last viewed, else completion, else start |
| Pluralsight | Total hours, never the content duration | Last view date |
| Supplementary | Hours | Activity date |

The extraction date in a file name is never an activity date or a filter.

## Analytics responses

Every response repeats the request in `query`, with `null` or no field for an unused filter. The
AI service rejects any difference, so an ignored filter cannot disclose other data.

`Metrics`. Rates and the average need `numerator` and `denominator`:

```json
{
  "query": {
    "scope": "COMPANY",
    "referenceDate": "2026-12-10",
    "startDate": "2026-01-01",
    "endDate": "2026-12-10",
    "businessUnit": null,
    "population": null,
    "employeeId": null
  },
  "metrics": [
    {
      "metric": "IMPLEMENTATION_RATE",
      "value": 50.0,
      "numerator": 20,
      "denominator": 40,
      "source": {
        "file": "kpi-calculation",
        "row": null,
        "recordId": "implementation-rate-2026-12-10",
        "type": "CALCULATION"
      }
    }
  ]
}
```

`/kpi-overview` should also include the two optional fields below, so that one call answers the
whole question. The AI service allows four tool calls per question; without these fields it asks
for coverage and evidence separately.

| Field | Content |
| --- | --- |
| `coverage` | The `Coverage` response for the same query |
| `evidence` | A list of `KpiEvidence`, for `IMPLEMENTATION_RATE` and `EMPLOYEE_COMPLIANCE_RATE` |

In the following examples `query` and `source` are shortened.

`BusinessUnits`. Headcounts, numerators and denominators must add up to the total. Employees
without a business unit are in `Unknown`:

```json
{
  "query": {},
  "activeHeadcount": 22,
  "total": {
    "metric": "EMPLOYEE_COMPLIANCE_RATE",
    "value": 78.94736842105263,
    "numerator": 15,
    "denominator": 19,
    "source": {}
  },
  "businessUnits": [
    {
      "businessUnit": "Synthetic Unit B",
      "activeHeadcount": 3,
      "unresolved": 0,
      "compliance": {
        "metric": "EMPLOYEE_COMPLIANCE_RATE",
        "value": 50.0,
        "numerator": 1,
        "denominator": 2,
        "source": {}
      }
    }
  ]
}
```

`Coverage`. `coveredFrom` and `coveredTo` are the period the provider's data covers, `null`
when it delivered none:

```json
{
  "query": {},
  "providers": [
    {
      "provider": "LINKEDIN",
      "coveredFrom": "2026-03-01",
      "coveredTo": "2026-12-10",
      "recordsMissingHours": 1,
      "recordsWithoutDate": 1,
      "source": {}
    }
  ]
}
```

## Analytics evidence

`KpiEvidence` lists the records behind a rate:

```json
{
  "query": {},
  "metric": "IMPLEMENTATION_RATE",
  "counted": 20,
  "notCounted": 20,
  "records": [
    {
      "contribution": "NOT_COUNTED",
      "employeeId": "synthetic-003",
      "source": {
        "file": "Training_Requests.csv",
        "row": 12,
        "recordId": "RQ-0011",
        "type": "TRAINING_REQUEST"
      }
    }
  ]
}
```

- `COUNTED` records are in the numerator; `NOT_COUNTED` records only in the denominator.
- `counted` must equal the numerator of the rate, and both counts together its denominator.
- List at most 20 records, `NOT_COUNTED` first. The counts always cover all records.
- Authorize every record, and list only those that match all filters.
- Every metric needs its own `source`: findings without evidence are rejected.

# Learning API

Read-only endpoints for the Learning Agent. The paths are in `LEARNING_ENDPOINTS`
(`app/clients/backend_client.py`), the payloads in `app/schemas/learning.py`. Identity headers,
errors and the response envelope (`scope`, `referenceDate`, `employeeId`) are the same as for
compliance.

## Learning endpoints

All are `GET`, under `BACKEND_BASE_URL` + `BACKEND_LEARNING_PREFIX` (default `/api/agent/learning`).

| Path | Returns, besides the envelope |
| --- | --- |
| `/recommendation-context` | Every field below in one response, plus `assignments` |
| `/profile` | `profile` |
| `/catalogue` | `courses`, `truncated`, `approvalPolicy` |
| `/history` | `records` |
| `/paths` | `paths` |
| `/certifications` | `certifications` |
| `/platform-access` | `access` |

The agent makes one call per question: the dedicated path for a single topic, or else
`/recommendation-context`. With the employee lookup that is two of the four allowed tool calls.

## Learning filters

| Parameter | Paths | Value |
| --- | --- | --- |
| `scope`, `referenceDate` | All | As for compliance |
| `employeeId` | All except `/catalogue` | Required unless `scope` is `PERSONAL` |
| `keywords` | `/catalogue`, `/recommendation-context` | Comma-separated goal, synonyms and translations: a course matches if it contains any of them |
| `maxDurationHours`, `maxCostEur` | `/catalogue` | Limits for a course |
| `freeOnly` | `/catalogue` | `true`, or absent |
| `provider` | `/catalogue` | Provider named by the user |

- Personal data is always about one employee. Answer 403 when `employeeId` is missing outside
  `PERSONAL`, or outside the scope: employees see themselves, managers their direct reports, the
  training department the company, finance nothing.
- `/catalogue` contains no personal data.
- In `/recommendation-context`, `keywords` may only choose which courses to keep of a long
  catalogue; then set `truncated` to `true`. Always keep the courses of the employee's
  assignments, learning paths, certifications and their prerequisites, including inactive ones.
- The AI service applies every limit again, so the filters only reduce the response.

## Learning rules

| Subject | Rule |
| --- | --- |
| Course identity | `provider` + `contentId`, without case. `courseId` is the catalogue entry |
| Missing metadata | `null`, never 0 or an estimate. A course without a known cost or duration cannot meet a limit on it |
| Platform access | `ACTIVE`, `INACTIVE` or `UNKNOWN` on `referenceDate`. No entitlement record means `UNKNOWN`, even with learning activity |
| Path progress | 100 x distinct completed mandatory modules / distinct mandatory modules, at full precision |
| Optional modules | Listed, but not counted in the progress |
| No mandatory module | `progressPercent` is `null`, displayed as N/A with a validation issue |
| Deactivated courses | Stay in paths, assignments and history; the obligation remains |
| Certification renewals | A relevant renewal sets `supersededBy` on the earlier one from the day its validation takes effect. A renewal that is not validated is left out |
| Approval | Free voluntary enrolment needs none. Paid training follows `paidTrainingSteps` in order |

The AI service rejects a path whose counts or progress do not match its modules.

## Learning responses

`/recommendation-context`, with one example of each record. `source` is shortened:

```json
{
  "scope": "PERSONAL",
  "referenceDate": "2026-12-10",
  "employeeId": null,
  "profile": {
    "employeeId": "synthetic-employee",
    "role": "Engineer",
    "jobTitle": null,
    "profile": "Java Developer",
    "seniority": "Experienced",
    "hardSkills": null,
    "softSkills": null,
    "source": {}
  },
  "courses": [
    {
      "courseId": "CRS-002",
      "provider": "LINKEDIN",
      "contentId": "LI-AI-02",
      "title": "Machine Learning for Java Developers",
      "active": true,
      "description": null,
      "category": "Artificial Intelligence",
      "skills": ["machine learning", "java"],
      "targetRoles": ["Java Developer"],
      "durationHours": 2,
      "costEur": 0,
      "externalUrl": "https://learning.example/linkedin/li-ai-02",
      "prerequisites": ["CRS-001"],
      "source": {}
    }
  ],
  "truncated": false,
  "approvalPolicy": {
    "paidTrainingSteps": ["MANAGER", "TRAINING"],
    "source": {}
  },
  "records": [
    {
      "employeeId": "synthetic-employee",
      "provider": "LINKEDIN",
      "contentId": "LI-AI-01",
      "title": "Artificial Intelligence Foundations",
      "status": "COMPLETED",
      "completedOn": "2026-05-12",
      "observedHours": 1.5,
      "source": {}
    }
  ],
  "assignments": [
    {
      "employeeId": "synthetic-employee",
      "provider": "IFCAM",
      "contentId": "IF-SE-01",
      "title": "Information Security Essentials",
      "mandatory": true,
      "completed": false,
      "dueDate": "2026-12-10",
      "source": {}
    }
  ],
  "paths": [
    {
      "pathId": "PATH-AI",
      "employeeId": "synthetic-employee",
      "title": "Applied AI Foundations",
      "completedMandatory": 0,
      "totalMandatory": 1,
      "progressPercent": 0,
      "modules": [
        {
          "position": 4,
          "provider": "IFCAM",
          "contentId": "IF-AI-01",
          "title": "Responsible Artificial Intelligence",
          "mandatory": true,
          "completed": false,
          "courseActive": true,
          "durationHours": 1.5,
          "source": {}
        }
      ],
      "source": {}
    }
  ],
  "certifications": [
    {
      "certificationId": "CERT-02",
      "employeeId": "synthetic-employee",
      "name": "Cloud Practitioner",
      "mandatory": false,
      "state": "EXPIRED",
      "expiresOn": "2026-06-30",
      "supersededBy": "CERT-03",
      "renewalCourseId": "CRS-019",
      "source": {}
    }
  ],
  "access": [
    {
      "employeeId": "synthetic-employee",
      "provider": "LINKEDIN",
      "status": "ACTIVE",
      "source": {}
    }
  ]
}
```

- In `profile`, `null` means unknown and `[]` means known to be empty.
- `records[].status`: `COMPLETED`, `IN_PROGRESS` or `NOT_STARTED`.
- `certifications[].state`: `VALID`, `EXPIRING`, `EXPIRED` or `UNRESOLVED` (no expiry date).
- `access` lists every provider of the catalogue. `source` is required for `ACTIVE` and
  `INACTIVE`, and `null` for `UNKNOWN`.

## Profile mapping

`profile` comes from the HR employee workbook:

| Workbook column | Contract field | Used for |
| --- | --- | --- |
| Role (14 values) | `profile.role` | Ranking: compared with `targetRoles`, if any |
| Profile (108 values) | `profile.profile` | Ranking: compared with `targetRoles`, if any |
| Job Title, if present | `profile.jobTitle` | Ranking: compared with `targetRoles`, if any |
| Hard Skills (empty) | `profile.hardSkills` | Ranking: compared with the course `skills` |
| Soft Skills (empty) | `profile.softSkills` | Ranking: compared with the course `skills` |
| Seniority (Senior, Expér., Junior) | `profile.seniority` | Not used in the ranking |

- Role and Profile are different fields: never merge them or fill one from the other. The
  backend uses the HR Role, not the Profile, in the rules that map mandatory training.
- The supplied catalogue has no `targetRoles` column. The field is optional enrichment: leave
  it out or send `[]`, and the ranking then does not evaluate the role.
- Both skill columns are empty for all 2360 records: send `null`. Skills then stay unknown, and
  the ranking uses only the role and the profile.
- The profile is professional context: it tells which courses are intended for it, and proves no
  skill. Never derive skills from it, the job title, completed courses or other employees.
- The workbook has no interests. They come only from the goal stated in the question.

## Learning evidence

Every record above needs its own `source`, as for compliance. The additional types are:

| `type` | Source file |
| --- | --- |
| `TRAINING_CATALOGUE` | `Training_Catalogue.csv` |
| `PLATFORM_ACCESS` | `Platform_Access.csv` |
| `LEARNING_PATH` | `Learning_Paths.csv`: a module of a path |
| `LEARNING_PATH_ASSIGNMENT` | `Learning_Path_Assignments.csv` |
| `EMPLOYEE_PROFILE` | The HR employee workbook: file, and row of the employee |
| `APPROVAL_POLICY` | None: the rule in force |

# Data quality API

Read-only endpoints for the Data Quality Agent. The paths are in `DATA_QUALITY_ENDPOINTS`
(`app/clients/backend_client.py`), the payloads in `app/schemas/data_quality.py`. Identity
headers and errors are the same as for compliance.

The backend owns identity reconciliation, synchronization, the directory export and every
calculation. The AI service explains the stored results and never changes a record.

## Data quality endpoints

All are `GET`, under `BACKEND_BASE_URL` + `BACKEND_DATA_QUALITY_PREFIX` (default
`/api/agent/data-quality`).

| Path | Returns, besides `query` |
| --- | --- |
| `/overview` | Every field of the six paths below, for the latest synchronization |
| `/changes` | `synchronization`, `changes` |
| `/movements` | `movements` |
| `/import-diagnostics` | `diagnostics` |
| `/unresolved-identities` | `identities` |
| `/missing-hours` | `missingHours` |
| `/manager-references` | `managerIssues` |
| `/change-evidence` | `movement`, `change`, `continuity` of one `movementId` |
| `/record-history` | `externalId`, `employeeId`, `events` of one directory record |

The agent makes one call per question, plus the employee lookup when a person is named.

## Data quality filters

| Parameter | Required | Meaning |
| --- | --- | --- |
| `scope` | Yes | `COMPANY` |
| `referenceDate` | Yes | As for compliance |
| `employeeId` | No | Only records of this employee; unattributed records are left out |
| `movementId` | `/change-evidence` | Compared without case |
| `externalId` | `/record-history`, unless `employeeId` is given | Compared without case |

Each response repeats the filters in `query`, which the AI service checks. Answer 422 when the
movement or record does not exist.

## Data quality authorization

Only the training department may call these endpoints. Answer 403 to employees, managers and
finance, whatever the scope: a manager shown in the directory, including a fallback manager,
gains no permission. The AI service checks the role before planning, before execution and in
each tool, but the backend must decide by itself.

Send no names. Unresolved identities carry only counts and sources. The agent masks email
addresses, and shows values only for the fields in `_SHOWN_FIELDS`
(`app/agents/data_quality_agent.py`); any other value becomes `[hidden]`.

## Reconciliation rules expected from the backend

- The current HR register defines the current persons. Contract history only preserves earlier
  identities and never adds to the headcount.
- Match authorized email aliases by normalized email, never by name alone. Conflicting and
  ambiguous identities stay unresolved, and unmatched records stay in the diagnostics.
- Absence from the HR register alone is not a departure. A removed record without a departure
  movement is reported as an issue.
- ExternalId is a string that never changes once assigned, including on internalization. A new
  record gets `NEW-` followed by its current internal or external employee code, whichever is
  not empty, such as `NEW-0303`.
- Each movement is applied once. Surviving records keep their order and new ones follow in
  ExternalId order.
- The directory has 28 columns. Mandatory training codes are normalized and deduplicated before
  records are compared. A change of format only, or no change, creates no entry in `changes`.

The AI service rejects a response whose totals do not match `changes`, that repeats a movement,
lists a field that did not change, or links a change to another movement or record.

## Data quality responses

`/change-evidence?movementId=M002`:

```json
{
  "query": {"scope": "COMPANY", "referenceDate": "2026-12-10", "movementId": "M002"},
  "movement": {
    "movementId": "M002",
    "movementType": "INTERNALIZATION",
    "employeeId": "synthetic-301",
    "effectiveDate": "2026-12-02",
    "applied": true,
    "externalIdBefore": "EXT-0301",
    "externalIdAfter": "EXT-0301",
    "source": {
      "file": "Employee_Movements.csv",
      "row": 102,
      "recordId": "MOCK-MV-M002",
      "type": "EMPLOYEE_MOVEMENT",
      "movementId": "M002"
    }
  },
  "change": {
    "changeId": "CHG-002",
    "changeType": "MODIFIED",
    "externalId": "EXT-0301",
    "employeeId": "synthetic-301",
    "movementId": "M002",
    "fields": [
      {"field": "EmploymentCategory", "before": "EXTERNAL", "after": "INTERNAL"},
      {
        "field": "Email",
        "before": "employee.301@partner.example",
        "after": "employee.301@internal.example"
      }
    ],
    "previousSource": {
      "file": "Directory_Previous.csv",
      "row": 12,
      "recordId": "MOCK-DP-301",
      "type": "DIRECTORY_RECORD",
      "movementId": "M002"
    },
    "currentSource": {
      "file": "Directory_Current.csv",
      "row": 12,
      "recordId": "MOCK-DC-301",
      "type": "DIRECTORY_RECORD",
      "movementId": "M002"
    }
  },
  "continuity": {
    "historyRecordsBefore": 2,
    "historyRecordsLinked": 2,
    "source": {
      "file": "Contract_History.csv",
      "row": 14,
      "recordId": "MOCK-CH-301",
      "type": "CONTRACT_HISTORY",
      "movementId": "M002"
    }
  }
}
```

- `movementType`: `NEW_JOINER`, `DEPARTURE`, `INTERNALIZATION`, `MANAGER_CHANGE`,
  `BUSINESS_UNIT_CHANGE`, `EMPLOYEE_DATA_CHANGE`, `INTERNAL_MOBILITY`, `PIFOR_RECALCULATION` or
  `UNCHANGED`. The last one has no `change`.
- `externalIdBefore` and `externalIdAfter` are `null` when there is no record on that side.
- `changeType`: `ADDED`, `REMOVED` or `MODIFIED`. `previousSource` is `null` when added,
  `currentSource` when removed.
- `continuity` counts the earlier learning records of the person, and those linked to the current
  identity. Without it, the agent does not confirm that the learning history was preserved.

The exceptions in `/overview`, with examples:

```json
{
  "synchronization": {
    "synchronizationId": "SYNC-2026-12-02",
    "completedOn": "2026-12-02",
    "columnCount": 28,
    "added": 1,
    "removed": 1,
    "modified": 6,
    "unchanged": 15,
    "source": {
      "file": "directory-synchronization",
      "row": null,
      "recordId": "MOCK-SYNC-2026-12-02",
      "type": "CALCULATION"
    }
  },
  "diagnostics": [
    {
      "diagnosticId": "DIAG-EMAIL-1",
      "code": "MISSING_FIELD",
      "affectedRecords": 1,
      "field": "Email",
      "externalId": "EXT-0010",
      "employeeId": "synthetic-010",
      "source": {"file": "HR_Register.csv", "row": 11, "recordId": "MOCK-HR-010", "type": "HR_RECORD"}
    },
    {
      "diagnosticId": "DIAG-BU-1",
      "code": "UNSUPPORTED_BUSINESS_UNIT",
      "affectedRecords": 1,
      "field": "BusinessUnit",
      "value": "Synthetic Unit Z",
      "externalId": "EXT-0102",
      "employeeId": "synthetic-102",
      "source": {"file": "HR_Register.csv", "row": 13, "recordId": "MOCK-HR-102", "type": "HR_RECORD"}
    },
    {
      "diagnosticId": "DIAG-COV-1",
      "code": "PARTIAL_COVERAGE",
      "affectedRecords": 1,
      "provider": "LINKEDIN",
      "coveredFrom": "2026-03-01",
      "coveredTo": "2026-12-10",
      "source": {
        "file": "import-diagnostics",
        "row": null,
        "recordId": "MOCK-COVERAGE-LINKEDIN",
        "type": "IMPORT_DIAGNOSTIC"
      }
    }
  ],
  "identities": [
    {
      "identityId": "IDT-001",
      "reason": "AMBIGUOUS",
      "candidateCount": 2,
      "affectedRecords": 1,
      "sources": [
        {
          "file": "LinkedIn_Activity.csv",
          "row": 201,
          "recordId": "MOCK-UA-0201",
          "type": "LEARNING_ACTIVITY"
        }
      ]
    }
  ],
  "missingHours": [
    {
      "provider": "IFCAM",
      "affectedRecords": 1,
      "sources": [
        {
          "file": "IFCAM_Activity.csv",
          "row": 5,
          "recordId": "MOCK-IF-0004",
          "type": "LEARNING_ACTIVITY"
        }
      ]
    }
  ],
  "managerIssues": [
    {
      "issueId": "MGR-001",
      "externalId": "EXT-0102",
      "employeeId": "synthetic-102",
      "reason": "NOT_FOUND",
      "managerReference": "EXT-0999",
      "fallbackApplied": true,
      "source": {"file": "HR_Register.csv", "row": 13, "recordId": "MOCK-HR-102", "type": "HR_RECORD"}
    }
  ]
}
```

- `diagnostics[].code`: `MISSING_FIELD`, `UNSUPPORTED_BUSINESS_UNIT` or `PARTIAL_COVERAGE`.
- `identities[].reason`: `NO_MATCH`, `AMBIGUOUS` or `CONFLICTING`.
- `managerIssues[].reason`: `NOT_FOUND`, `INACTIVE` or `SELF_REFERENCE`.
- `sources` holds at most 20 references; `affectedRecords` is the real number.

`/record-history` returns `events`, oldest first, each with `eventId`, `effectiveDate`,
`movementId`, `movementType`, `fields` and `source`.

## Data quality evidence

Sources have the same fields as for compliance, plus an optional `movementId`, which becomes
`movement_id` in the evidence. The additional types are:

| `type` | Source file |
| --- | --- |
| `DIRECTORY_RECORD` | The previous or current directory file |
| `HR_RECORD` | The HR register |
| `CONTRACT_HISTORY` | The contract history |
| `IMPORT_DIAGNOSTIC` | None: a result of the import |

## To confirm with the backend team

- Decided: the user's own session token is forwarded; no identity header is used.
- `STATUS_NOT_COMPLETED` means "ended without completion"; unfinished activity with progress is
  `STATUS_IN_PROGRESS`, as implemented.
- LinkedIn `Hours Viewed` holds durations such as `01:04:47` (341 of 603 rows). The importer
  reads it as a decimal number, so no LinkedIn row has observed hours (about 204.7 hours are not
  counted). Is that intended?
- Is the training compliance rate limited to mandatory training, with certifications only in the
  obligation rate? The AI service assumes so.
- Can a user belong to several companies? A trusted company filter would then be needed.
- Will the Hard Skills and Soft Skills columns ever be filled, and with which separator?
- If `targetRoles` are added to the catalogue later, will they use values of Role or of Profile?
- Is there a business mapping of courses that can replace a mandatory training? Without one, the
  AI service never says that another course fulfils an obligation.
- Is "expiring" 60 days for every certification, as the synthetic data assumes?
- Does paid training that is mandatory follow the same approval steps?
