"""A stand-in for the LLM provider, for end-to-end tests without any model call.

OpenAI-compatible (POST /v1/chat/completions, structured output as JSON). It is test tooling,
never used by the application itself:

- Planning (schema PlanDraft): a fixed plan chosen by keywords of the question, so that each
  scenario exercises the intended specialists. The real planner code still validates the plan,
  corrects routing and enforces authorization.
- Synthesis (schema SynthesisDraft): a draft that quotes the facts it was given, with their
  identifiers. The real validator still checks every sentence.

    python scripts/fake_llm_server.py --port 18002
    LLM_BASE_URL=http://127.0.0.1:18002/v1/  LLM_MODEL=fake  LLM_API_KEY=test
    LLM_STRUCTURED_OUTPUT_METHOD=json_schema
"""

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

C, A, L, Q = "COMPLIANCE_AGENT", "ANALYTICS_AGENT", "LEARNING_AGENT", "DATA_QUALITY_AGENT"


def task(task_id, agent, depends_on=(), **focus):
    return {"task_id": task_id, "agent": agent, "objective": "Answer the question",
            "depends_on": list(depends_on), **focus}


# (pattern, tasks). The scope comes from the authorized scope of the prompt.
ROUTES = [
    (r"compliance by business unit.*data quality|data quality.*business unit",
     [task("t1", A, analytics_focus=["COMPLIANCE_BY_BUSINESS_UNIT"]),
      task("t2", Q, data_quality_focus=["OVERVIEW"])]),
    (r"overdue mandatory training and recommend|gaps",
     [task("t1", C, focus=["OVERDUE_TRAINING"]),
      task("t2", L, ["t1"], learning_focus=["RECOMMENDATIONS"])]),
    (r"compliance by business unit", [task("t1", A, analytics_focus=["COMPLIANCE_BY_BUSINESS_UNIT"])]),
    (r"implemented|implementation rate", [task("t1", A, analytics_focus=["IMPLEMENTATION_RATE"])]),
    (r"training hours|participations",
     [task("t1", A, analytics_focus=["TRAINING_HOURS", "TRAINING_PARTICIPATION"])]),
    (r"explain the training indicators|learning performance|corrective actions",
     [task("t1", A, analytics_focus=["KPI_OVERVIEW"])]),
    (r"recommend courses|learning opportunities",
     [task("t1", L, learning_focus=["RECOMMENDATIONS", "PLATFORM_ACCESS"])]),
    (r"learning path", [task("t1", L, learning_focus=["LEARNING_PATH"])]),
    (r"certifications", [task("t1", C, focus=["EXPIRING_CERTIFICATIONS"])]),
    (r"movement m\d+", [task("t1", Q, data_quality_focus=["RECORD_HISTORY"])]),
    (r"unresolved identities|missing hours",
     [task("t1", Q, data_quality_focus=["UNRESOLVED_IDENTITIES", "MISSING_HOURS"])]),
    (r"(directory|synchroni).*exceptions", [task("t1", Q, data_quality_focus=["OVERVIEW"])]),
    (r"directory|synchroni", [task("t1", Q, data_quality_focus=["DIRECTORY_CHANGES"])]),
    (r"data quality", [task("t1", Q, data_quality_focus=["OVERVIEW"])]),
    (r"at risk|non-compliant|who is", [task("t1", C, focus=["AT_RISK_EMPLOYEES", "OVERDUE_TRAINING"])]),
    (r"overdue", [task("t1", C, focus=["OVERDUE_TRAINING"])]),
    (r"deadline", [task("t1", C, focus=["UPCOMING_DEADLINES"])]),
    (r"pending|still need|mandatory training", [task("t1", C, focus=["OUTSTANDING_OBLIGATIONS"])]),
    (r"compliance", [task("t1", C, focus=["COMPLIANCE_STATUS"])]),
]
PERSON = re.compile(r"compliance status of ([A-Z][\w'-]+(?: [A-Z][\w'-]+)+)")


def plan(system: str, question: str) -> dict:
    scope = re.search(r"Authorized data scope: (\w+)", system)
    scope = scope.group(1) if scope else "PERSONAL"
    if m := PERSON.search(question):
        return {"intent": "Compliance of a named employee", "status": "READY",
                "names": [{"text": m.group(1), "kind": "PERSON"}],
                "requested_scope": "NAMED_EMPLOYEE", "target_employee": m.group(1),
                "tasks": [task("t1", C, focus=["COMPLIANCE_STATUS"])]}
    text = question.lower()
    for pattern, tasks in ROUTES:
        if re.search(pattern, text):
            tasks = json.loads(json.dumps(tasks))
            names = []
            if record := re.search(r"\b(M\d{3})\b", question):
                names = [{"text": record.group(1), "kind": "OTHER"}]
                for t in tasks:
                    t["record_reference"] = record.group(1)
            return {"intent": "Answer the question", "status": "READY", "names": names,
                    "requested_scope": scope, "tasks": tasks}
    return {"intent": "Unrelated question", "status": "OUT_OF_SCOPE", "names": [],
            "requested_scope": "UNCERTAIN", "tasks": []}


def synthesis(payload: dict) -> dict:
    """Quote the given facts; never add a figure of its own."""
    facts = payload.get("facts", [])
    # Figures first, then one statement per distinct text, named by its subject when shared.
    counts: dict[str, int] = {}
    for f in facts:
        counts[f["text"]] = counts.get(f["text"], 0) + 1
    # Statements about the whole first (their text is unique), then repeated per-record ones.
    # Caveats about coverage last: a writer states the figures first.
    caveat = re.compile(r"^Partial data")
    occurrence: dict[str, int] = {}
    order = []
    for f in facts:
        order.append((occurrence.get(f["text"], 0) > 0, bool(caveat.search(f["text"])), len(order), f))
        occurrence[f["text"]] = occurrence.get(f["text"], 0) + 1
    facts = [f for *_, f in sorted(order, key=lambda entry: entry[:3])]
    said, seen = [], set()
    # Conflicting facts are only stated together, with every value.
    in_conflict = set()
    for conflict in payload.get("conflicts", {}).values():
        said.append({"text": conflict["text"], "fact_ids": conflict["facts"]})
        in_conflict.update(conflict["facts"])
    for f in facts:
        text = f["text"]
        if f["id"] in in_conflict or "severity" in text:
            continue  # A severity total must cite every finding it counts; leave it out.
        subject = f.get("subject") or ""
        if subject and subject.lower() not in text.lower():
            text = f"{subject}: {text}"
        if text not in seen:
            seen.add(text)
            said.append({"text": text, "fact_ids": [f["id"]]})
    actions = [
        {"title": a["text"][:80], "explanation": a["text"], "action_type": "NONE",
         "fact_ids": a.get("facts", [])}
        for a in payload.get("suggested_actions", [])[:3]
    ]
    return {"answer": said[:12] or [{"text": "No information is available.", "fact_ids": []}],
            "executive_summary": [], "key_findings": said[12:18], "recommendations": actions,
            "limitations": []}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        schema = json.dumps(body.get("response_format", {})) + json.dumps(body.get("tools", []))
        messages = body["messages"]
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = messages[-1]["content"]
        if "SynthesisDraft" in schema:
            content = synthesis(json.loads(user))
        else:
            content = plan(system, user)
        reply = {
            "id": "fake", "object": "chat.completion", "created": 0, "model": "fake-llm",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": json.dumps(content)}}],
            "usage": {"prompt_tokens": len(json.dumps(messages)) // 4, "completion_tokens": 50,
                      "total_tokens": len(json.dumps(messages)) // 4 + 50},
        }
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # Quiet: questions are not logged.
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=18002)
    port = parser.parse_args().port
    print(f"Fake LLM listening on http://127.0.0.1:{port}/v1/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
