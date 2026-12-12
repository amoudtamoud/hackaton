"""Integrity triage endpoint: Training only, structured output, safe without a model."""

import json

import httpx
import pytest

from app.core.config import Settings, get_settings
from app.core.user_context import get_user_context, synthetic_user_context
from app.main import create_app
from app.schemas.agent import UserRole
from app.services.llm_service import get_llm_service
from tests.llm_fakes import Provider, completion, make_service, make_settings

CASE = {
    "referenceDate": "2026-12-10",
    "employee": {"employeeId": "X000279", "businessUnit": "CAPS", "jobTitle": "Consultant"},
    "baseline": {"completionsLast365Days": 20, "completionsTotal": 31},
    "thresholds": {"burstMinCompletions": 5, "tooFastRatio": 0.25, "dayOverloadHours": 8},
    "flags": [
        {
            "flagId": 7,
            "rule": "BURST",
            "date": "2026-10-20",
            "reviewStatus": "OPEN",
            "summary": "13 completions on 2026-10-20 (review threshold: 5 per day).",
            "evidence": {"date": "2026-10-20", "completions": 13, "threshold": 5},
        }
    ],
}

DRAFT = {
    "risk_level": "MEDIUM",
    "summary": "The employee completed 13 courses on one day.",
    "benign_explanations": ["Bulk import by the provider.", "  ", "a", "b", "c"],
    "reviewer_questions": ["Were they imported in bulk?"],
}


def make_app(role: UserRole, settings: Settings, llm=None):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_user_context] = lambda: synthetic_user_context(role)
    if llm is not None:
        app.dependency_overrides[get_llm_service] = lambda: llm
    return app


async def post(app, body):
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/api/ai/integrity/triage", json=body)


async def test_training_gets_a_structured_triage():
    provider = Provider(completion(json.dumps(DRAFT)))
    app = make_app(UserRole.TRAINING, make_settings(), make_service(provider))
    response = await post(app, CASE)
    assert response.status_code == 200
    body = response.json()
    assert body["risk_level"] == "MEDIUM"
    assert body["benign_explanations"] == ["Bulk import by the provider.", "a", "b"]
    assert body["flags_considered"] == 1
    # The case file reaches the model as data, without the employee's name.
    sent = provider.requests[0]["messages"][-1]["content"]
    assert "13 completions on 2026-10-20" in sent


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.EMPLOYEE, UserRole.FINANCE])
async def test_other_roles_are_refused(role):
    provider = Provider(completion(json.dumps(DRAFT)))
    response = await post(make_app(role, make_settings(), make_service(provider)), CASE)
    assert response.status_code == 403
    assert provider.requests == []


async def test_without_a_model_the_backend_is_told_to_fall_back():
    settings = Settings(_env_file=None, llm_api_key="", llm_model="")
    response = await post(make_app(UserRole.TRAINING, settings), CASE)
    assert response.status_code == 503


async def test_a_case_without_flags_is_rejected():
    provider = Provider(completion(json.dumps(DRAFT)))
    app = make_app(UserRole.TRAINING, make_settings(), make_service(provider))
    response = await post(app, CASE | {"flags": []})
    assert response.status_code == 422
