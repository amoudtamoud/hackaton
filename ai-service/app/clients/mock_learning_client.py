"""Synthetic learning data for development. Production calculations belong to the backend."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.clients.mock_analytics_client import ANALYTICS_FIXTURE_FILE, MockAnalyticsClient
from app.clients.mock_backend_client import FIXTURE_FILE
from app.core.text import normalize_text
from app.schemas.agent import AgentType, DataScope, LearningConstraints, UserContext
from app.schemas.compliance import ContractModel, SourceReference
from app.schemas.learning import (
    AccessResponse,
    AccessStatus,
    ApprovalPolicy,
    CatalogueCourse,
    CatalogueResponse,
    Certification,
    CertificationsResponse,
    CertificationState,
    ContentRecord,
    HistoryResponse,
    LearningAssignment,
    LearningContext,
    LearningPath,
    LearningProfile,
    LearningRecord,
    PathModule,
    PathsResponse,
    PersonalRecord,
    PlatformAccess,
    ProfileResponse,
    mandatory_modules,
    path_progress,
)

LEARNING_FIXTURE_FILE = FIXTURE_FILE.with_name("learning.json")
EXPIRING_DAYS = 60


class _Certification(PersonalRecord):
    """Raw certificate. A renewal counts from the day its validation takes effect."""

    certification_id: str
    name: str
    mandatory: bool
    expires_on: date | None
    renews: str | None = None
    validated_on: date | None = None
    renewal_course_id: str | None = None
    source: SourceReference


class _PathAssignment(PersonalRecord):
    path_id: str
    completed_content: list[str]
    source: SourceReference


class _PathModule(ContentRecord):
    path_id: str
    position: int
    mandatory: bool
    source: SourceReference


class _Fixture(ContractModel):
    notice: str
    approval_policy: ApprovalPolicy
    profiles: list[LearningProfile]
    catalogue: list[CatalogueCourse]
    history: list[LearningRecord]
    assignments: list[LearningAssignment]
    certifications: list[_Certification]
    access: list[PlatformAccess]
    path_titles: dict[str, str]
    path_modules: list[_PathModule]
    path_assignments: list[_PathAssignment]


@dataclass(frozen=True)
class _Person:
    """The one authorized employee a request is about."""

    id: str
    source: SourceReference
    envelope: dict[str, Any]


class MockLearningClient(MockAnalyticsClient):
    """Compliance and analytics mocks plus learning, about the same synthetic employees."""

    def __init__(
        self,
        compliance_file: Path = FIXTURE_FILE,
        analytics_file: Path = ANALYTICS_FIXTURE_FILE,
        learning_file: Path = LEARNING_FIXTURE_FILE,
    ) -> None:
        super().__init__(compliance_file, analytics_file)
        self._learning = _Fixture.model_validate_json(learning_file.read_bytes())

    async def get_learning_profile(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> ProfileResponse:
        person = self._person(context, scope, employee_id)
        profile = next((p for p in self._learning.profiles if p.employee_id == person.id), None)
        if profile is None:
            # Nothing recorded: the directory record proves only that the employee exists.
            profile = LearningProfile(employee_id=person.id, source=person.source)
        return ProfileResponse(**person.envelope, profile=profile)

    async def get_learning_history(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> HistoryResponse:
        person = self._person(context, scope, employee_id)
        records = [r for r in self._learning.history if r.employee_id == person.id]
        return HistoryResponse(**person.envelope, records=records)

    async def get_learning_paths(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> PathsResponse:
        person = self._person(context, scope, employee_id)
        assigned = [a for a in self._learning.path_assignments if a.employee_id == person.id]
        return PathsResponse(**person.envelope, paths=[self._path(a) for a in assigned])

    async def get_certifications(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> CertificationsResponse:
        person = self._person(context, scope, employee_id)
        today = context.reference_date
        own = [c for c in self._learning.certifications if c.employee_id == person.id]
        effective = {c.certification_id for c in own if c.validated_on and c.validated_on <= today}
        renewals = {c.renews: c.certification_id for c in own if c.certification_id in effective}
        certifications = [
            Certification(
                **c.model_dump(exclude={"renews", "validated_on"}),
                state=_state(c.expires_on, today),
                superseded_by=renewals.get(c.certification_id),
            )
            for c in own
            # A renewal that is not validated yet replaces nothing.
            if c.renews is None or c.certification_id in effective
        ]
        return CertificationsResponse(**person.envelope, certifications=certifications)

    async def get_platform_access(
        self, context: UserContext, scope: DataScope, employee_id: str | None = None
    ) -> AccessResponse:
        person = self._person(context, scope, employee_id)
        known = {a.provider: a for a in self._learning.access if a.employee_id == person.id}
        providers = sorted({c.provider for c in self._learning.catalogue} | known.keys())
        unknown = {"employee_id": person.id, "status": AccessStatus.UNKNOWN}
        access = [known.get(p) or PlatformAccess(provider=p, **unknown) for p in providers]
        return AccessResponse(**person.envelope, access=access)

    async def search_training_catalogue(
        self, context: UserContext, scope: DataScope, search: LearningConstraints
    ) -> CatalogueResponse:
        self._authorized_employees(context, scope, agent=AgentType.LEARNING)
        terms = [normalize_text(term) for term in search.keywords]
        courses = [
            course
            for course in self._learning.catalogue
            if not terms or any(term in _searchable(course) for term in terms)
        ]
        return CatalogueResponse(
            scope=scope,
            reference_date=context.reference_date,
            courses=courses,
            approval_policy=self._learning.approval_policy,
        )

    async def get_learning_recommendations_context(
        self,
        context: UserContext,
        scope: DataScope,
        employee_id: str | None = None,
        keywords: Sequence[str] = (),
    ) -> LearningContext:
        person = self._person(context, scope, employee_id)
        target = (context, scope, employee_id)
        return LearningContext(
            **person.envelope,
            profile=(await self.get_learning_profile(*target)).profile,
            # The synthetic catalogue is short: no need to select courses by keyword.
            courses=self._learning.catalogue,
            approval_policy=self._learning.approval_policy,
            records=(await self.get_learning_history(*target)).records,
            paths=(await self.get_learning_paths(*target)).paths,
            certifications=(await self.get_certifications(*target)).certifications,
            access=(await self.get_platform_access(*target)).access,
            assignments=[a for a in self._learning.assignments if a.employee_id == person.id],
        )

    def _person(
        self, context: UserContext, scope: DataScope, employee_id: str | None
    ) -> _Person:
        wanted = employee_id or (context.user_id if scope is DataScope.PERSONAL else "")
        # Access is denied unless exactly this employee belongs to the scope.
        (employee,) = self._authorized_employees(context, scope, wanted, AgentType.LEARNING)
        envelope = {
            "scope": scope,
            "reference_date": context.reference_date,
            "employee_id": employee_id,
        }
        return _Person(employee.employee_id, employee.source, envelope)

    def _path(self, assignment: _PathAssignment) -> LearningPath:
        courses: dict[tuple[str, str], CatalogueCourse] = {}
        for course in self._learning.catalogue:
            courses.setdefault(course.identity, course)
        modules = [
            PathModule(
                **raw.model_dump(exclude={"path_id"}),
                title=courses[raw.identity].title,
                completed=raw.content_id in assignment.completed_content,
                course_active=courses[raw.identity].active,
                duration_hours=courses[raw.identity].duration_hours,
            )
            for raw in self._learning.path_modules
            if raw.path_id == assignment.path_id
        ]
        distinct = mandatory_modules(modules)
        completed, total = sum(distinct.values()), len(distinct)
        return LearningPath(
            path_id=assignment.path_id,
            employee_id=assignment.employee_id,
            title=self._learning.path_titles[assignment.path_id],
            completed_mandatory=completed,
            total_mandatory=total,
            progress_percent=path_progress(completed, total),
            modules=modules,
            source=assignment.source,
        )


def _searchable(course: CatalogueCourse) -> str:
    fields = [course.title, course.category, course.description, *course.skills]
    return normalize_text(" ".join(filter(None, fields)))


def _state(expires_on: date | None, today: date) -> CertificationState:
    if expires_on is None:
        return CertificationState.UNRESOLVED
    days = (expires_on - today).days
    if days < 0:
        return CertificationState.EXPIRED
    return CertificationState.EXPIRING if days <= EXPIRING_DAYS else CertificationState.VALID
