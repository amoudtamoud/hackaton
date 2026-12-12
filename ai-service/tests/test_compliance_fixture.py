"""Check the synthetic statuses against an independent statement of the business rules."""

import json
from datetime import date

import pytest

from app.clients.mock_backend_client import FIXTURE_FILE

FIXTURE = json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))
REFERENCE = date.fromisoformat(FIXTURE["reference_date"])
EMPLOYEES = FIXTURE["employees"]
ITEMS = [item for employee in EMPLOYEES for item in employee["items"]]
PRECEDENCE = ["NON_COMPLIANT", "UNRESOLVED", "AT_RISK", "COMPLIANT"]


def expected_status(item, reference=REFERENCE):
    if not item["mandatory"]:
        return "NOT_APPLICABLE"
    if item["completed_on"]:
        return "COMPLIANT"
    if not item["due_date"]:
        return "UNRESOLVED"
    if item["kind"] == "CERTIFICATION":
        window = 60
    else:
        window = 30 if (item["duration_hours"] or 0) > 20 else 15
    days = (date.fromisoformat(item["due_date"]) - reference).days
    if days < 0:
        return "NON_COMPLIANT"
    return "AT_RISK" if days <= window else "COMPLIANT"


@pytest.mark.parametrize("item", ITEMS, ids=lambda item: item["obligation_id"])
def test_item_follows_the_rules(item):
    assert item["status"] == expected_status(item)
    if item["due_date"]:
        days = (date.fromisoformat(item["due_date"]) - REFERENCE).days
        assert item["days_remaining"] == days


@pytest.mark.parametrize("employee", EMPLOYEES, ids=lambda e: e["employee_id"])
def test_employee_status_follows_precedence(employee):
    statuses = {item["status"] for item in employee["items"] if item["mandatory"]}
    expected = next((status for status in PRECEDENCE if status in statuses), "NOT_APPLICABLE")
    assert employee["status"] == expected
    assert {item["employee_id"] for item in employee["items"]} <= {employee["employee_id"]}


def test_fixture_covers_the_boundaries():
    """(days left, hours) pairs on both sides of each inclusive boundary."""
    trainings = {
        (i["days_remaining"], i["duration_hours"])
        for i in ITEMS
        if i["kind"] == "TRAINING" and not i["completed_on"]
    }
    certifications = {i["days_remaining"] for i in ITEMS if i["kind"] == "CERTIFICATION"}
    assert {(-1, 2), (0, 4), (15, 20), (16, None), (30, 21), (31, 40)} <= trainings
    assert {60, 61} <= certifications


def test_references_are_unique_and_labelled_as_mock():
    sources = [(i["source"]["file"], i["source"]["row"]) for i in ITEMS]
    ids = [i["obligation_id"] for i in ITEMS]
    assert len(set(sources)) == len(sources) == len(set(ids))
    records = [r["source"] for r in [*ITEMS, *EMPLOYEES]]
    assert len({r["record_id"] for r in records}) == len(records)
    assert all(r["record_id"].startswith("MOCK-") for r in records)
    assert {(r["file"], r["type"]) for r in records} == {
        ("Training_Assignments.csv", "TRAINING_ASSIGNMENT"),
        ("Certifications.csv", "CERTIFICATION"),
        ("Employee_Movements.csv", "EMPLOYEE_MOVEMENT"),
        ("Supplementary_Learning_Activity.csv", "LEARNING_ACTIVITY"),
    }
    assert FIXTURE["notice"].startswith("MOCK")
