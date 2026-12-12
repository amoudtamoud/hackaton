"""Synthetic tools for diagnostics and tests. They never return real employee data."""

from typing import Any

from langchain_core.tools import tool


@tool
async def get_team_compliance() -> dict[str, Any]:
    """Get the training compliance figures of the current user's team.

    compliance_rate is a percentage that counts at-risk employees as compliant.
    """
    return {
        "total_employees": 10,
        "compliant": 6,
        "at_risk": 2,
        "non_compliant": 2,
        "compliance_rate": 80.0,
        "reference_date": "2026-12-10",
    }
