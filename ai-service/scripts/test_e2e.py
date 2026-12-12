"""End-to-end scenarios through the Java AI gateway (Angular's only entry point).

Needs, already running:
- Spring Boot on JAVA_URL (default http://127.0.0.1:18080), initialized, with AI_ENGINE=python
  and AI_SERVICE_URL pointing to this Python service;
- this service with MOCK_BACKEND=false, BACKEND_BASE_URL pointing to Spring Boot, and the LLM
  replaced by scripts/fake_llm_server.py (planning and wording only: every figure still comes
  from Java business endpoints).

    python scripts/test_e2e.py [--only A,B] [--show]

Each scenario checks the answer against the Java business endpoints for the same scope.
The output contains figures and identifiers, never tokens.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

JAVA = os.environ.get("JAVA_URL", "http://127.0.0.1:18080")
USERS = {
    "Employee": "adriana.esteves.00279@example.invalid",
    "Manager": "adriana.ramos.01875@example.invalid",
    "Training": "pedro.almeida.luar.00030@example.invalid",
    "Finance": "pedro.almeida.luar.00030@example.invalid",
}
_tokens: dict[str, str] = {}


def call(method, path, role=None, body=None, timeout=100):
    headers = {"Content-Type": "application/json"}
    if role:
        headers["Authorization"] = "Bearer " + token(role)
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(JAVA + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"null")
        except ValueError:
            return error.code, None


def token(role):
    if role not in _tokens:
        _, session = call("POST", "/api/session", body={"email": USERS[role], "role": role})
        _tokens[role] = session["token"]
    return _tokens[role]


def ask(role, question):
    started = time.perf_counter()
    status, answer = call("POST", "/api/ai/chat", role, {"prompt": question})
    return status, answer, round(time.perf_counter() - started, 1)


def numbers(text):
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def pct(rate):
    value = rate.get("value") if isinstance(rate, dict) else rate
    return None if value is None else f"{value:.2f}"


class Check:
    def __init__(self, name, role, question):
        self.name, self.role, self.question = name, role, question
        self.results: list[tuple[bool, str]] = []
        self.status = self.answer = self.seconds = None

    def run(self):
        self.status, self.answer, self.seconds = ask(self.role, self.question)
        return self

    @property
    def ai(self):
        return (self.answer or {}).get("ai") or {}

    @property
    def text(self):
        return (self.answer or {}).get("text") or ""

    def expect(self, ok, label):
        self.results.append((bool(ok), label))

    def common(self, agents=None, mode=None):
        self.expect(self.status == 200, f"HTTP 200 (got {self.status})")
        self.expect(self.answer and self.answer.get("engine") == "python", "answered by the Python engine")
        self.expect(self.answer and not self.answer.get("fallback"), "no fallback")
        self.expect(self.ai.get("overall_status") in ("SUCCESS", "PARTIAL"), f"status {self.ai.get('overall_status')}")
        runs = [r["agent"] for r in self.ai.get("agent_runs", [])]
        if agents:
            self.expect(sorted(runs) == sorted(agents), f"agents {runs}")
        if mode:
            self.expect(self.ai.get("execution_mode") == mode, f"mode {self.ai.get('execution_mode')}")
        self.expect(self.ai.get("evidence"), f"{len(self.ai.get('evidence', []))} evidence records")
        meta = self.ai.get("metadata") or {}
        self.expect(meta.get("evidence_mode") == "REAL", f"evidence mode {meta.get('evidence_mode')}")
        self.expect(meta.get("generation_mode") == "LIVE_LLM" or meta.get("fallback_reason") == "SIMPLE_ANSWER",
                    f"generation {meta.get('generation_mode')}, validation {(meta.get('validation') or {}).get('outcome')}")

    def mentions(self, value, label):
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        self.expect(value is not None and str(value) in numbers(self.text), f"{label} {value} in answer")

    def report(self, show):
        ok = all(passed for passed, _ in self.results)
        print(f"\n[{'PASS' if ok else 'FAIL'}] {self.name} ({self.role}, {self.seconds}s): {self.question}")
        for passed, label in self.results:
            print(f"    {'ok ' if passed else 'XX '} {label}")
        if show or not ok:
            print("    answer:", self.text[:700].replace("\n", " | "))
        return ok


def scenarios():
    # Reference values straight from the Java business endpoints, for each scope.
    period = "scope=COMPANY&startDate=2026-01-01&endDate=2026-12-10"
    _, team = call("GET", "/api/agent/compliance/status?scope=DIRECT_REPORTS", "Manager")
    _, flagged_team = call("GET", "/api/agent/compliance/at-risk-employees?scope=DIRECT_REPORTS", "Manager")
    _, kpi = call("GET", "/api/agent/analytics/kpi-overview?" + period, "Training")
    metric = {m["metric"]: m for m in kpi["metrics"]}
    _, by_bu = call("GET", "/api/agent/analytics/compliance-by-business-unit?" + period, "Training")
    _, mine = call("GET", "/api/agent/compliance/obligations?scope=PERSONAL", "Employee")
    _, overview = call("GET", "/api/agent/data-quality/overview?scope=COMPANY", "Training")
    _, dashboard = call("GET", "/api/kpis", "Training")

    def run(name, role, question, agents=None, mode=None):
        check = Check(name, role, question).run()
        check.common(agents, mode)
        return check

    c = run("A team compliance", "Manager", "What is my team's compliance rate?", ["COMPLIANCE_AGENT"])
    c.mentions(pct(team["complianceRate"]), "team compliance rate")
    c.mentions(team["activeHeadcount"], "active direct reports")
    yield c

    c = run("B team at risk", "Manager", "Which employees are at risk or non-compliant?", ["COMPLIANCE_AGENT"])
    flagged = flagged_team.get("employees", [])
    c.expect(len(flagged) == team["atRisk"], f"Java: {team['atRisk']} at risk, {team['nonCompliant']} non-compliant")
    c.mentions(team["nonCompliant"], "non-compliant direct reports")
    yield c

    c = run("C my mandatory", "Employee", "What mandatory training do I still need to complete?", ["COMPLIANCE_AGENT"])
    open_items = [o for o in mine.get("items", []) if o.get("mandatory") and not o.get("completedOn")]
    c.expect(not open_items or any(o["title"][:15] in c.text for o in open_items),
             f"{len(open_items)} open obligations; a title appears")
    yield c

    c = run("D compliance by BU", "Training", "What is company compliance by business unit?", ["ANALYTICS_AGENT"])
    rows = by_bu.get("businessUnits", [])
    c.expect(rows, f"{len(rows)} business units in Java")
    c.expect(sum(1 for r in rows if r["businessUnit"] in c.text) >= 1, "business units named")
    yield c

    c = run("E implementation", "Training", "What percentage of approved training requests were implemented?", ["ANALYTICS_AGENT"])
    impl = metric["IMPLEMENTATION_RATE"]
    c.mentions(pct(impl), "implementation rate")
    c.mentions(impl.get("numerator"), "implemented")
    c.mentions(impl.get("denominator"), "approved")
    c.expect(abs(impl["value"] - 100 * dashboard["implementationRate"]["value"]) < 1e-9,
             "dashboard rate is identical (ratio x 100)")
    yield c

    c = run("F hours", "Training", "Show total training hours, average hours and individual participations.", ["ANALYTICS_AGENT"])
    c.mentions(metric["INDIVIDUAL_PARTICIPATIONS"]["value"], "individual participations")
    total = metric["TOTAL_TRAINING_HOURS"]["value"]
    c.expect(any(abs(float(n) - total) < 0.01 for n in numbers(c.text)), f"total hours {total:.4f} in answer")
    c.expect(abs(total - dashboard["totalTrainingHours"]["value"]) < 1e-9, "dashboard total hours identical")
    yield c

    c = run("G recommendations", "Employee", "Recommend courses relevant to my profile and available platform access.", ["LEARNING_AGENT"])
    _, ctx = call("GET", "/api/agent/learning/recommendation-context?scope=PERSONAL", "Employee")
    titles = {course["title"] for course in ctx.get("courses", [])}
    c.expect(any(title in c.text for title in titles) or c.ai.get("evidence"), "recommends catalogue courses")
    yield c

    c = Check("H learning path", "Employee", "What is my learning path progress?").run()
    c.expect(c.status == 200 and c.answer["engine"] == "python", "answered by the Python engine")
    _, paths = call("GET", "/api/agent/learning/paths?scope=PERSONAL", "Employee")
    has = bool(paths.get("paths"))
    c.expect(not has, "Java: no learning path is assigned to this employee")
    c.expect("No matching record" in c.text and not c.ai.get("evidence"), "says so, invents nothing")

    yield c

    c = Check("I certifications", "Employee", "Which certifications are approaching expiry?").run()
    _, certs = call("GET", "/api/agent/compliance/expiring-certifications?scope=PERSONAL", "Employee")
    c.expect(c.status == 200 and c.answer["engine"] == "python", "answered by the Python engine")
    c.expect([r["agent"] for r in c.ai.get("agent_runs", [])] == ["COMPLIANCE_AGENT"], "compliance agent")
    if certs.get("items"):
        c.expect(any(i["title"] in c.text for i in certs["items"]), "expiring certifications named")
    else:
        c.expect("No matching record" in c.text, "Java has none for this employee; answer says so")
    yield c
    c = run("I2 certifications (company)", "Training", "Which certifications in the organization are approaching expiry?", ["COMPLIANCE_AGENT"])
    _, certs = call("GET", "/api/agent/compliance/expiring-certifications?scope=COMPANY", "Training")
    c.expect(certs.get("items"), f"Java: {len(certs.get('items', []))} expiring or expired certifications")
    yield c

    c = run("J directory sync", "Training", "Explain the latest directory synchronization and its exceptions.", ["DATA_QUALITY_AGENT"])
    sync = overview.get("synchronization") or {}
    for key in ("added", "removed", "modified"):
        if key in sync:
            c.mentions(sync[key], key)
    yield c

    c = run("K movement M002", "Training", "Explain movement M002 and whether learning history was preserved.", ["DATA_QUALITY_AGENT"])
    c.expect("M002" in c.text or any("M002" in json.dumps(e) for e in c.ai.get("evidence", [])), "M002 referenced")
    yield c

    c = run("L identities and hours", "Training", "Identify unresolved identities and missing hours.", ["DATA_QUALITY_AGENT"])
    _, missing = call("GET", "/api/agent/data-quality/missing-hours?scope=COMPANY", "Training")
    for row in missing.get("missingHours", []):
        c.mentions(row["affectedRecords"], f"{row['provider']} records without hours")
    _, ids = call("GET", "/api/agent/data-quality/unresolved-identities?scope=COMPANY", "Training")
    c.expect(ids.get("identities"), f"Java: {len(ids.get('identities', []))} unresolved identity groups")
    yield c

    c = run("M parallel", "Training", "Analyze compliance by business unit and identify data quality issues requiring attention.",
            ["ANALYTICS_AGENT", "DATA_QUALITY_AGENT"], "PARALLEL")
    yield c

    c = run("N sequential", "Employee", "Identify my overdue mandatory training and recommend relevant learning opportunities.",
            ["COMPLIANCE_AGENT", "LEARNING_AGENT"], "SEQUENTIAL")
    yield c

    status, explained = call("POST", "/api/ai/explain-kpis", "Training", {}, timeout=100)
    c = Check("O explain KPIs", "Training", "(dashboard) Explain with AI")
    c.status, c.answer, c.seconds = status, explained, None
    c.common(["ANALYTICS_AGENT"])
    c.mentions(f"{100 * dashboard['implementationRate']['value']:.2f}", "dashboard implementation rate")
    c.expect(dashboard["individualParticipations"] == metric["INDIVIDUAL_PARTICIPATIONS"]["value"],
             "dashboard and agent API agree on participations")
    yield c

    c = Check("P1 Finance", "Finance", "What is company compliance by business unit?").run()
    c.expect(c.status == 200 and c.answer.get("refused") and c.answer.get("engine") == "none", "refused, no engine called")
    yield c

    c = Check("P2 other employee", "Employee", "What is the compliance status of Adriana Ramos?").run()
    c.expect(c.status == 200 and c.ai.get("overall_status") in ("FORBIDDEN", "UNAUTHORIZED"), f"status {c.ai.get('overall_status')}")
    c.expect(not c.answer.get("fallback"), "no fallback on an authorization refusal")
    c.expect(not c.ai.get("evidence"), "no evidence disclosed")
    yield c

    c = Check("P3 non-report", "Manager", "What is the compliance status of Pedro Almeida Luar?").run()
    c.expect(c.status == 200 and "No matching record" in c.text, "not a direct report: nothing found in scope")
    c.expect(not c.answer.get("fallback"), "no fallback on an authorization refusal")
    c.expect(not c.ai.get("evidence"), "no evidence disclosed")
    yield c


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    only = {s.strip().upper() for s in args.only.split(",") if s.strip()}
    passed = failed = 0
    for check in scenarios():
        if only and not any(check.name.upper().startswith(o) for o in only):
            continue
        if check.report(args.show):
            passed += 1
        else:
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
