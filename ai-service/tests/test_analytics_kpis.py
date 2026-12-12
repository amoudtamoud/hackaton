"""The ten KPIs of the synthetic backend, read through the validated tools."""

import json
from datetime import date

import pytest

from app.clients.mock_analytics_client import (
    ANALYTICS_FIXTURE_FILE,
    MockAnalyticsClient,
    normalize_activity,
)
from app.core.formatting import format_hours, format_percent
from app.core.user_context import synthetic_user_context
from app.schemas.agent import DataScope, Population, UserRole
from app.schemas.analytics import AnalyticsQuery, MetricValue
from app.tools import analytics_tools as tools

TRAINING = synthetic_user_context(UserRole.TRAINING)
MANAGER = synthetic_user_context(UserRole.MANAGER)
FIXTURE = json.loads(ANALYTICS_FIXTURE_FILE.read_text(encoding="utf-8"))
SOURCE = {"file": "f.csv", "record_id": "r1", "type": "CALCULATION"}


def query(scope=DataScope.COMPANY, **fields):
    values = {
        "reference_date": date(2026, 12, 10),
        "start_date": date(2026, 1, 1),
        "end_date": date(2026, 12, 10),
    }
    return AnalyticsQuery(scope=scope, **(values | fields))


async def metrics(tool, context=TRAINING, client=None, **fields):
    response = await tool(client or MockAnalyticsClient(), context, query(**fields))
    return {m.metric.value: m for m in response.metrics}


def client_with(tmp_path, **changes):
    file = tmp_path / "analytics.json"
    file.write_text(json.dumps(FIXTURE | changes), encoding="utf-8")
    return MockAnalyticsClient(analytics_file=file)


def request(number, created_on, state="APPROVED", employee="synthetic-003"):
    source = SOURCE | {"record_id": f"r{number}", "type": "TRAINING_REQUEST"}
    return {
        "request_id": f"R{number}",
        "employee_id": employee,
        "created_on": created_on,
        "state": state,
        "source": source,
    }


def activity(day="2026-05-01", hours=1.0, employee="synthetic-003", content="C1", **fields):
    return {
        "provider": "SUPPLEMENTARY",
        "employee_id": employee,
        "content_id": content,
        "activity_date": day,
        "hours": hours,
        "progress": None,
        "completed": False,
        "request_id": None,
        "source": SOURCE,
    } | fields


def values(found, *names):
    return [found[name].value for name in names]


# --- Requests and implementation (A, B, C) -----------------------------------------------


async def test_requests_are_counted_in_every_state():
    found = await metrics(tools.get_training_requests_summary)

    names = ("TRAINING_REQUESTS", "APPROVED_REQUESTS", "PENDING_REQUESTS", "REJECTED_REQUESTS")
    assert values(found, *names) == [100, 40, 40, 20]


async def test_implementation_rate_is_20_of_40():
    found = await metrics(tools.get_implementation_rate)

    rate = found["IMPLEMENTATION_RATE"]
    assert (rate.numerator, rate.denominator, rate.value) == (20, 40, 50)
    names = ("IMPLEMENTED_TRAININGS", "APPROVED_WITHOUT_QUALIFYING_ACTIVITY")
    assert values(found, *names) == [20, 20]


async def test_only_positive_linked_activity_implements_an_approved_request(tmp_path):
    client = client_with(
        tmp_path,
        requests=[request(n, "2026-05-01") for n in range(1, 7)]
        + [request(7, "2026-05-01", "PENDING")],
        activities=[
            activity(hours=0, progress=0, request_id="R1"),  # Linked but not started.
            activity(hours=None, progress=None, request_id="R2"),  # Nothing observed.
            activity(hours=None, progress=0.1, request_id="R3"),
            activity(hours=None, completed=True, request_id="R4"),
            activity(hours=0.5, request_id="R5"),
            activity(hours=5, employee="synthetic-003"),  # Same employee, but not linked: R6.
            activity(hours=5, request_id="R7"),  # Not approved.
        ],
    )

    found = await metrics(tools.get_implementation_rate, client=client)

    assert found["IMPLEMENTATION_RATE"].numerator == 3
    assert found["IMPLEMENTATION_RATE"].denominator == 6
    assert found["APPROVED_WITHOUT_LINKED_ACTIVITY"].value == 1


async def test_interval_includes_both_boundaries(tmp_path):
    days = ["2025-12-31", "2026-01-01", "2026-12-10", "2026-12-11"]
    client = client_with(
        tmp_path,
        requests=[request(n, day) for n, day in enumerate(days)],
        activities=[activity(day, hours=1, content=day) for day in days],
    )

    found = await metrics(tools.get_kpi_overview, client=client)

    assert values(found, "TRAINING_REQUESTS", "TOTAL_TRAINING_HOURS") == [2, 2]


async def test_repeated_request_is_counted_once(tmp_path):
    client = client_with(tmp_path, requests=[request(1, "2026-05-01")] * 2)

    found = await metrics(tools.get_training_requests_summary, client=client)

    assert found["TRAINING_REQUESTS"].value == 1


# --- Status, hours and participation (D to H) --------------------------------------------


async def test_status_distribution_is_exclusive():
    found = await metrics(tools.get_training_status_distribution)

    counts = values(
        found,
        "STATUS_COMPLETED",
        "STATUS_IN_PROGRESS",
        "STATUS_NOT_COMPLETED",
        "STATUS_NOT_STARTED",
    )
    assert counts == [21, 10, 1, 6]
    assert sum(counts) == found["INDIVIDUAL_PARTICIPATIONS"].value


async def test_hours_average_includes_employees_without_activity():
    found = await metrics(tools.get_training_hours)

    average = found["AVERAGE_TRAINING_HOURS"]
    assert format_hours(found["TOTAL_TRAINING_HOURS"].value) == "91.6917 h"
    assert average.denominator == found["ACTIVE_EMPLOYEES"].value == 22
    assert found["EMPLOYEES_WITHOUT_ACTIVITY"].value == 6
    assert format_hours(average.value) == "4.1678 h"


async def test_missing_hours_are_not_zero_hours(tmp_path):
    activities = [activity(hours=None), activity(hours=0, content="C2")]
    client = client_with(tmp_path, activities=activities)

    found = await metrics(tools.get_training_hours, client=client)
    only_missing = await metrics(
        tools.get_training_hours, client=client_with(tmp_path, activities=activities[:1])
    )

    assert values(found, "TOTAL_TRAINING_HOURS", "RECORDS_MISSING_HOURS") == [0, 1]
    # Nothing was observed: the total is unknown.
    assert only_missing["TOTAL_TRAINING_HOURS"].value is None
    assert only_missing["AVERAGE_TRAINING_HOURS"].value is None


async def test_attempts_count_once_and_zero_hour_participation_counts(tmp_path):
    client = client_with(
        tmp_path,
        activities=[
            activity(hours=1),
            activity(hours=2),  # Second attempt of the same person and course.
            activity(hours=0, content="C2"),
            activity(hours=1, employee="synthetic-201"),
            activity(hours=9, employee="synthetic-900"),  # No longer active.
            activity(day=None, hours=9, content="C3"),  # Cannot be placed in the interval.
        ],
    )

    found = await metrics(tools.get_kpi_overview, client=client)

    names = ("DISTINCT_COURSES", "INDIVIDUAL_PARTICIPATIONS", "REPEATED_ATTEMPTS")
    assert values(found, *names, "TOTAL_TRAINING_HOURS") == [2, 3, 1, 4]


# --- Compliance (I, J) -------------------------------------------------------------------


async def test_three_separate_compliance_rates():
    found = await metrics(tools.get_compliance_metrics)

    rates = {name: (m.numerator, m.denominator) for name, m in found.items() if m.denominator}
    assert rates == {
        "EMPLOYEE_COMPLIANCE_RATE": (15, 19),
        "TRAINING_COMPLIANCE_RATE": (16, 19),
        "OBLIGATION_COMPLIANCE_RATE": (19, 23),
    }


async def test_manager_team_compliance_is_7_of_9():
    found = await metrics(
        tools.get_compliance_metrics, MANAGER, scope=DataScope.DIRECT_REPORTS
    )

    assert format_percent(found["EMPLOYEE_COMPLIANCE_RATE"].value) == "77.78%"


async def test_compliance_ignores_the_reporting_interval():
    found = await metrics(tools.get_compliance_metrics, start_date=date(2026, 12, 1))

    assert found["EMPLOYEE_COMPLIANCE_RATE"].denominator == 19


async def test_business_units_reconcile_with_the_total():
    response = await tools.get_compliance_by_business_unit(
        MockAnalyticsClient(), TRAINING, query()
    )

    rates = {u.business_unit: u.compliance for u in response.business_units}
    assert {unit: format_percent(r.value) for unit, r in rates.items()} == {
        "Synthetic Unit A": "80.00%",
        "Synthetic Unit B": "50.00%",
        "Synthetic Unit C": "75.00%",
        "Synthetic Unit D": "100.00%",
        "Unknown": "N/A",
    }
    assert sum(r.numerator for r in rates.values()) == response.total.numerator == 15
    assert sum(r.denominator for r in rates.values()) == response.total.denominator == 19
    # The mean of the percentages (76.25%) would be wrong.
    assert format_percent(response.total.value) == "78.95%"


# --- Filters, rounding and providers -----------------------------------------------------


async def test_populations_partition_the_headcount():
    counts = [
        (await metrics(tools.get_training_hours, population=p))["ACTIVE_EMPLOYEES"].value
        for p in Population
    ]

    assert counts == [19, 3]


async def test_zero_denominator_is_not_applicable(tmp_path):
    client = client_with(tmp_path, requests=[request(1, "2026-05-01", "REJECTED")])

    rate = (await metrics(tools.get_implementation_rate, client=client))["IMPLEMENTATION_RATE"]

    assert (rate.value, rate.denominator, format_percent(rate.value)) == (None, 0, "N/A")


@pytest.mark.parametrize(
    ("formatted", "expected"),
    [
        (format_percent(200 / 3), "66.67%"),
        (format_percent(0.125), "0.13%"),  # Half up, not half to even.
        (format_percent(None), "N/A"),
        (format_hours(1 / 3), "0.3333 h"),
        (format_hours(0), "0.0000 h"),
        (format_hours(None), "N/A"),
    ],
)
def test_rounding_is_only_for_display(formatted, expected):
    assert formatted == expected


def test_full_precision_is_kept():
    metric = MetricValue(
        metric="IMPLEMENTATION_RATE", value=200 / 3, numerator=2, denominator=3, source=SOURCE
    )

    assert metric.value == 200 / 3


@pytest.mark.parametrize(
    ("raw", "hours", "day"),
    [
        (
            {
                "provider": "IFCAM",
                "spent_minutes": 90,
                "last_access": None,
                "completed_on": "2026-02-02",
                "registered_on": "2026-01-01",
            },
            1.5,
            date(2026, 2, 2),
        ),
        (
            {
                "provider": "LINKEDIN",
                "viewed_hours": "01:30:00",
                "last_viewed": "2026-03-03",
                "completed_on": None,
                "started_on": None,
            },
            1.5,
            date(2026, 3, 3),
        ),
        (
            {
                "provider": "PLURALSIGHT",
                "total_hours": None,
                "content_duration": 8,
                "last_view_date": "2026-04-04",
                "completion_percentage": 0.5,
            },
            None,  # The content duration never replaces observed hours.
            date(2026, 4, 4),
        ),
    ],
)
def test_provider_rules(raw, hours, day):
    found = normalize_activity(raw | {"employee_id": "e", "content_id": "c"})

    assert (found.hours, found.activity_date) == (hours, day)


def test_fixture_is_synthetic():
    assert FIXTURE["notice"].startswith("MOCK")
    people = {r["employee_id"] for r in [*FIXTURE["requests"], *FIXTURE["activities"]]}
    assert all(person.startswith("synthetic-") for person in people)
