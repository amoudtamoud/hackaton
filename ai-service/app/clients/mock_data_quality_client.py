"""Synthetic data quality results for development.

Reconciliation, synchronization and the directory export belong to the backend: the fixture
stores their results, and this client only filters them.
"""

from pathlib import Path
from typing import Any

from app.clients.backend_client import BackendFilterError
from app.clients.mock_analytics_client import ANALYTICS_FIXTURE_FILE
from app.clients.mock_backend_client import FIXTURE_FILE
from app.clients.mock_learning_client import LEARNING_FIXTURE_FILE, MockLearningClient
from app.schemas.agent import AgentType, UserContext
from app.schemas.compliance import ContractModel
from app.schemas.data_quality import (
    ChangeEvidence,
    ChangeReport,
    ChangeType,
    DataQualityOverview,
    DataQualityQuery,
    DiagnosticsResponse,
    DirectoryChange,
    HistoryEvent,
    IdentitiesResponse,
    IdentityContinuity,
    ImportDiagnostic,
    ManagerIssue,
    ManagerIssuesResponse,
    MissingHours,
    MissingHoursResponse,
    Movement,
    MovementsResponse,
    RecordHistory,
    Synchronization,
    UnresolvedIdentity,
)

DATA_QUALITY_FIXTURE_FILE = FIXTURE_FILE.with_name("data_quality.json")


class _Event(HistoryEvent):
    external_id: str
    employee_id: str | None = None


class _Fixture(ContractModel):
    notice: str
    synchronization: Synchronization
    movements: list[Movement]
    changes: list[DirectoryChange]
    continuity: dict[str, IdentityContinuity]
    earlier_events: list[_Event]
    diagnostics: list[ImportDiagnostic]
    identities: list[UnresolvedIdentity]
    missing_hours: list[MissingHours]
    manager_issues: list[ManagerIssue]


class MockDataQualityClient(MockLearningClient):
    """All the mocks, about the same synthetic employees."""

    def __init__(
        self,
        compliance_file: Path = FIXTURE_FILE,
        analytics_file: Path = ANALYTICS_FIXTURE_FILE,
        learning_file: Path = LEARNING_FIXTURE_FILE,
        data_quality_file: Path = DATA_QUALITY_FIXTURE_FILE,
    ) -> None:
        super().__init__(compliance_file, analytics_file, learning_file)
        self._quality = _Fixture.model_validate_json(data_quality_file.read_bytes())

    async def get_data_quality_overview(
        self, context: UserContext, query: DataQualityQuery
    ) -> DataQualityOverview:
        parts = [
            await self.get_directory_change_report(context, query),
            await self.get_employee_movements(context, query),
            await self.get_import_diagnostics(context, query),
            await self.get_unresolved_identities(context, query),
            await self.get_missing_activity_hours(context, query),
            await self.get_manager_reference_issues(context, query),
        ]
        return DataQualityOverview(**{key: value for part in parts for key, value in part})

    async def get_directory_change_report(
        self, context: UserContext, query: DataQualityQuery
    ) -> ChangeReport:
        changes = self._select(context, query, self._quality.changes)
        synchronization = self._quality.synchronization
        if query.employee_id is not None:
            listed = [change.change_type for change in changes]
            synchronization = synchronization.model_copy(
                update={
                    "added": listed.count(ChangeType.ADDED),
                    "removed": listed.count(ChangeType.REMOVED),
                    "modified": listed.count(ChangeType.MODIFIED),
                    "unchanged": int(not changes),
                }
            )
        return ChangeReport(query=query, synchronization=synchronization, changes=changes)

    async def get_employee_movements(
        self, context: UserContext, query: DataQualityQuery
    ) -> MovementsResponse:
        movements = self._select(context, query, self._quality.movements)
        return MovementsResponse(query=query, movements=movements)

    async def get_import_diagnostics(
        self, context: UserContext, query: DataQualityQuery
    ) -> DiagnosticsResponse:
        diagnostics = self._select(context, query, self._quality.diagnostics)
        return DiagnosticsResponse(query=query, diagnostics=diagnostics)

    async def get_unresolved_identities(
        self, context: UserContext, query: DataQualityQuery
    ) -> IdentitiesResponse:
        self._select(context, query, [])
        # Unresolved records belong to nobody, so an employee filter leaves none.
        identities = [] if query.employee_id else self._quality.identities
        return IdentitiesResponse(query=query, identities=identities)

    async def get_missing_activity_hours(
        self, context: UserContext, query: DataQualityQuery
    ) -> MissingHoursResponse:
        self._select(context, query, [])
        missing = [] if query.employee_id else self._quality.missing_hours
        return MissingHoursResponse(query=query, missing_hours=missing)

    async def get_manager_reference_issues(
        self, context: UserContext, query: DataQualityQuery
    ) -> ManagerIssuesResponse:
        issues = self._select(context, query, self._quality.manager_issues)
        return ManagerIssuesResponse(query=query, manager_issues=issues)

    async def get_directory_change_evidence(
        self, context: UserContext, query: DataQualityQuery
    ) -> ChangeEvidence:
        wanted = (query.movement_id or "").casefold()
        found = [
            m
            for m in self._select(context, query, self._quality.movements)
            if m.movement_id.casefold() == wanted
        ]
        if not found:
            raise BackendFilterError("No data in the authorized scope matches the filters")
        (movement,) = found
        changes = [c for c in self._quality.changes if c.movement_id == movement.movement_id]
        return ChangeEvidence(
            query=query,
            movement=movement,
            change=changes[0] if changes else None,
            continuity=self._quality.continuity.get(movement.movement_id),
        )

    async def get_directory_record_history(
        self, context: UserContext, query: DataQualityQuery
    ) -> RecordHistory:
        events = [
            _Event(
                event_id=movement.movement_id,
                effective_date=movement.effective_date,
                movement_id=movement.movement_id,
                movement_type=movement.movement_type,
                fields=next(
                    (
                        c.fields
                        for c in self._quality.changes
                        if c.movement_id == movement.movement_id
                    ),
                    [],
                ),
                source=movement.source,
                external_id=movement.external_id_after or movement.external_id_before,
                employee_id=movement.employee_id,
            )
            for movement in self._quality.movements
            if movement.applied
        ]
        selected = [
            event
            for event in self._select(context, query, [*self._quality.earlier_events, *events])
            if query.external_id is None
            or event.external_id.casefold() == query.external_id.casefold()
        ]
        if not selected:
            raise BackendFilterError("No data in the authorized scope matches the filters")
        selected.sort(key=lambda event: (event.effective_date, event.event_id))
        return RecordHistory(
            query=query,
            external_id=selected[-1].external_id,
            employee_id=selected[-1].employee_id,
            events=[
                HistoryEvent(**event.model_dump(exclude={"external_id", "employee_id"}))
                for event in selected
            ],
        )

    def _select(
        self, context: UserContext, query: DataQualityQuery, records: list[Any]
    ) -> list[Any]:
        """Records of the authorized scope; denied unless the user may see diagnostics."""
        self._authorized_employees(context, query.scope, query.employee_id, AgentType.DATA_QUALITY)
        if query.employee_id is None:
            return records
        return [record for record in records if record.employee_id == query.employee_id]
