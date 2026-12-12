"""Grounded chat diagnostics on synthetic data.

Default: run two fixed plans and write both answers without any LLM call.
--live: plan and answer both questions with the configured model, two LLM calls each at most.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_orchestration import CASES, FixedPlanner  # noqa: E402

from app.agents.master_agent import MasterAgent  # noqa: E402
from app.api.routes.chat import build_response  # noqa: E402
from app.clients.mock_data_quality_client import MockDataQualityClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.execution_budget import execution_budget  # noqa: E402
from app.core.llm_errors import LLMError, LLMUnavailableError  # noqa: E402
from app.core.logging_config import configure_logging  # noqa: E402
from app.graph.workflow import build_workflow, create_specialists, run_chat  # noqa: E402
from app.schemas.chat import ChatResponse  # noqa: E402
from app.services.llm_service import get_llm_service  # noqa: E402
from app.services.recommendation_service import load_synonyms  # noqa: E402
from app.services.synthesis_service import SynthesisService  # noqa: E402

QUESTIONS = {
    "A": "Compare employee compliance across business units, investigate directory "
    "synchronization exceptions and recommend three priority actions.",
    "B": "Identify my overdue mandatory training and recommend relevant courses based on my "
    "learning gaps.",
}


class NoModel:
    """Stands in for the LLM, so that the offline run shows the deterministic answer."""

    async def generate_structured(self, *args, **kwargs):
        raise LLMUnavailableError()


def check_a(response: ChatResponse) -> dict[str, bool]:
    text = _text_of(response)
    return {
        "company rate": "78.95%" in text,
        "lowest unit": "Synthetic Unit B" in text and "50.00%" in text,
        "exceptions": any(
            action.action_type == "REVIEW_DIRECTORY_EXCEPTION"
            for action in response.recommended_actions
        ),
        "three actions": len(response.recommended_actions) >= 3,
        "limitations": bool(response.data_limitations),
    }


def check_b(response: ChatResponse) -> dict[str, bool]:
    text = _text_of(response)
    return {
        "overdue obligation": "Fraud Awareness" in text
        and "Training_Assignments.csv#5" in response.evidence_references,
        "courses": any(a.action_type == "VIEW_COURSE" for a in response.recommended_actions)
        and "Recognizing Payment Fraud" in text,
        "no equivalence": any("no business rule" in note for note in response.data_limitations),
    }


def _text_of(response: ChatResponse) -> str:
    parts = [response.answer, response.executive_summary or ""]
    parts += [finding.statement for finding in response.key_findings]
    parts += [f"{action.title} {action.explanation}" for action in response.recommended_actions]
    return " ".join(parts)


async def main(live: bool, only: str | None, save: str | None) -> int:
    configure_logging("INFO")
    settings = get_settings()
    # Always synthetic data, whatever MOCK_BACKEND says.
    specialists = create_specialists(
        MockDataQualityClient(),
        settings.recommendation_weights,
        load_synonyms(settings.learning_synonyms_file),
    )
    failures = 0
    for name, _, context, mode, tasks, _ in CASES:
        if only not in (None, name):
            continue
        service = get_llm_service() if live else NoModel()
        planner = MasterAgent(service) if live else FixedPlanner(tasks)
        workflow = build_workflow(
            planner, specialists, SynthesisService(service, settings.synthesis_max_output_tokens)
        )
        started = time.perf_counter()
        with execution_budget(settings) as budget:
            try:
                execution, synthesis = await run_chat(workflow, QUESTIONS[name], context)
            except LLMError as exc:
                # Stop: the next call would probably fail too, and still use quota.
                print(f"TEST {name} FAILED - {exc.code}: {exc.message}")
                return 1
        response = build_response(
            execution,
            synthesis,
            budget,
            total_ms=round((time.perf_counter() - started) * 1000, 1),
            mock_backend=True,
        )
        if save:
            draft = synthesis.draft.model_dump() if synthesis.draft else None
            content = {"draft": draft, "response": response.model_dump(mode="json")}
            Path(f"{save}_{name}.json").write_text(json.dumps(content, indent=1), "utf-8")
        print(json.dumps(response.model_dump(mode="json"), indent=2))
        known = {evidence.evidence_id for evidence in execution.evidence}
        checks = {
            "status": response.overall_status == "SUCCESS",
            "mode": response.execution_mode == mode,
            "agents": sorted(response.agents_executed) == sorted(task.agent for task in tasks),
            "evidence": set(response.evidence_references) <= known,
            "written by the model": not live or response.metadata.generation_mode == "LIVE_LLM",
            **(check_a if name == "A" else check_b)(response),
        }
        passed = all(checks.values())
        failures += not passed
        for label, succeeded in checks.items():
            print(f"  {'ok  ' if succeeded else 'FAIL'} {label}")
        label = "live" if live else "offline, no LLM call"
        print(f"TEST {name} {'PASSED' if passed else 'FAILED'} ({label})\n")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--live", action="store_true", help="at most four real LLM calls")
    parser.add_argument("--only", choices=["A", "B"], help="run a single test")
    parser.add_argument("--save", help="path prefix of a JSON file with the draft and the response")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.live, args.only, args.save)))
