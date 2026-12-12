from collections.abc import Callable, Sequence
from datetime import date
from functools import partial
from math import fsum
from typing import Any

from app.agents.backend_specialist import BackendSpecialist
from app.clients.backend_client import BackendClient
from app.core.formatting import format_percent
from app.schemas.agent import (
    AgentTask,
    AgentType,
    DataScope,
    FactType,
    LearningConstraints,
    LearningFocus,
    TaskFilters,
    UserContext,
)
from app.schemas.compliance import ComplianceStatus, EmployeeMatch, SourceReference
from app.schemas.consolidation import ConsolidatedFinding, UpstreamContext
from app.schemas.execution import AgentResult, AgentResultStatus, Evidence, RecommendedAction
from app.schemas.learning import (
    AccessReport,
    AccessStatus,
    AddressedGap,
    CatalogueResponse,
    Certification,
    CertificationReport,
    CertificationState,
    CourseRecommendation,
    HistoryReport,
    LearningContext,
    LearningPath,
    LearningPlan,
    LearningRecord,
    LearningReport,
    MandatoryItem,
    PathModule,
    PathReport,
    PlatformAccess,
    RankingWeights,
)
from app.services.recommendation_service import (
    Advice,
    Synonyms,
    goal_from_titles,
    recommend,
    related_courses,
    search_terms,
)
from app.tools import learning_tools as tools
from app.tools.compliance_tools import evidence_from

F = LearningFocus

# One dedicated tool answers a single topic; several topics share the aggregated context.
_TOOLS = {
    F.LEARNING_HISTORY: tools.get_learning_history,
    F.LEARNING_PATH: tools.get_learning_paths,
    F.CERTIFICATIONS: tools.get_certifications,
    F.PLATFORM_ACCESS: tools.get_platform_access,
}
_ACCESS_GUIDANCE = {
    AccessStatus.ACTIVE: "An active entitlement is recorded",
    AccessStatus.INACTIVE: "The entitlement is inactive: ask for access before planning a course",
    AccessStatus.UNKNOWN: "No entitlement is recorded. Learning activity does not prove access, "
    "so confirm it before planning a course",
}
MAX_MANDATORY_ACTIONS = 5
MAX_HISTORY = 20
MAX_GAPS = 10
NO_SUBSTITUTE = (
    "It is related to an open obligation, but no business rule shows that it fulfils it"
)


class LearningAgent(BackendSpecialist):
    """Recommends courses and explains learning data of one employee, without any LLM call.

    It only advises: it never enrols, requests or approves anything, and a recommendation
    never creates an obligation.
    """

    name = AgentType.LEARNING
    label = "learning"

    def __init__(
        self,
        client: BackendClient,
        weights: RankingWeights | None = None,
        synonyms: Synonyms = (),
    ) -> None:
        super().__init__(client)
        self._weights = weights or RankingWeights()
        self._synonyms = synonyms

    async def _retrieve(
        self,
        task: AgentTask,
        context: UserContext,
        scope: DataScope,
        employee: EmployeeMatch | None,
        upstream: Sequence[UpstreamContext],
    ) -> AgentResult:
        constraints = task.learning or LearningConstraints()
        notes = []
        focus = list(dict.fromkeys(task.focus)) or [F.RECOMMENDATIONS]
        employee_id = employee.employee_id if employee else None
        subject = employee_id or (context.user_id if scope is DataScope.PERSONAL else None)
        if subject is None and focus != [F.COURSE_SEARCH]:
            return self._result(
                task,
                AgentResultStatus.CLARIFICATION_REQUIRED,
                "Learning information is given for one employee at a time",
                clarification_question="Which employee do you mean? "
                "Please give one full name or identifier.",
            )

        gaps: list[ConsolidatedFinding] = []
        if upstream and not {F.RECOMMENDATIONS, F.COURSE_SEARCH}.isdisjoint(focus):
            # The obligations another specialist found are the goal, not the wording of the model.
            gaps = _open_obligations(upstream, subject)
            if not gaps:
                return self._result(
                    task,
                    AgentResultStatus.NO_DATA,
                    "The previous results contain no open obligation to base courses on",
                    target_employee_id=employee_id,
                )
            if constraints.learning_goal or constraints.keywords:
                notes.append("Courses are based on the open obligations found, not on another goal")
            if any(source.status is AgentResultStatus.PARTIAL for source in upstream):
                notes.append("The previous results are incomplete, so obligations may be missing")
            titles = list(dict.fromkeys(gap.subject for gap in gaps))
            constraints = constraints.model_copy(
                update={"learning_goal": None, "keywords": titles}
            )

        # The backend must also find courses described in another language.
        search = constraints.model_copy(
            update={"keywords": search_terms(constraints, self._synonyms)}
        )
        if subject is None:
            name = tools.search_training_catalogue.__name__
            call = partial(
                tools.search_training_catalogue, self._client, context, scope, search
            )
        elif len(focus) == 1 and focus[0] in _TOOLS:
            tool = _TOOLS[focus[0]]
            name = tool.__name__
            call = partial(tool, self._client, context, scope, employee_id)
        else:
            name = tools.get_learning_recommendations_context.__name__
            call = partial(
                tools.get_learning_recommendations_context,
                self._client,
                context,
                scope,
                employee_id,
                search,
            )
        run = await self._run_tools({name: call})

        if task.filters != TaskFilters():
            notes.append("Business unit, population and date filters are not applied to learning")
        if name not in run.results:
            return self._result(
                task,
                run.failure_status(),
                "No learning data could be retrieved",
                limitations=notes + run.limitations,
                tools_executed=run.usages,
                target_employee_id=employee_id,
            )

        if gaps:
            constraints = constraints.model_copy(
                update=goal_from_titles(constraints.keywords, run.results[name].courses)
            )
        builder = _ReportBuilder(
            subject, constraints, self._weights, self._synonyms, self._client.is_mock
        )
        builder.add(run.results[name], focus)
        if gaps:
            builder.link_gaps(gaps, upstream, run.results[name])
        if builder.is_empty:
            status = AgentResultStatus.NO_DATA
        else:
            status = AgentResultStatus.PARTIAL if builder.gaps else AgentResultStatus.SUCCESS
        answered = status is not AgentResultStatus.NO_DATA
        if answered and employee:
            # Shows which record the name in the question was resolved to.
            builder.cite(employee.source)
        return self._result(
            task,
            status,
            builder.summary(context.reference_date),
            learning=builder.report if answered else None,
            evidence=list(builder.evidence.values()) if answered else [],
            recommended_actions=builder.actions if answered else [],
            limitations=notes + builder.gaps + builder.limitations,
            tools_executed=run.usages,
            target_employee_id=employee_id,
        )


class _ReportBuilder:
    """Builds the report and collects the evidence it cites."""

    def __init__(
        self,
        subject: str | None,
        constraints: LearningConstraints,
        weights: RankingWeights,
        synonyms: Synonyms,
        is_mock: bool,
    ) -> None:
        self._subject = subject
        self._constraints = constraints
        self._weights = weights
        self._synonyms = synonyms
        self._is_mock = is_mock
        self.report = LearningReport(employee_id=subject)
        self.evidence: dict[str, Evidence] = {}
        self.actions: list[RecommendedAction] = []
        self.limitations: list[str] = []
        # Requested topics without an answer.
        self.gaps: list[str] = []

    @property
    def is_empty(self) -> bool:
        report = self.report
        return not (
            report.learning_plan
            or report.courses
            or report.learning_paths
            or report.certifications
            or report.platform_access
            or report.learning_history
        )

    def cite(self, source: SourceReference) -> str:
        evidence = evidence_from(source, is_mock=self._is_mock)
        self.evidence[evidence.evidence_id] = evidence
        return evidence.evidence_id

    def add(self, data: Any, focus: Sequence[LearningFocus]) -> None:
        if F.RECOMMENDATIONS in focus:
            # Existing obligations come before any recommendation.
            self._add_mandatory(data)
        sections: dict[LearningFocus, Callable[[], None]] = {
            F.LEARNING_PATH: lambda: self._add_paths(data.paths),
            F.CERTIFICATIONS: lambda: self._add_certifications(data.certifications),
            F.RECOMMENDATIONS: lambda: self._add_plan(data),
            F.COURSE_SEARCH: lambda: self._add_courses(data),
            F.PLATFORM_ACCESS: lambda: self._add_access(data.access),
            F.LEARNING_HISTORY: lambda: self._add_history(data.records),
        }
        for topic, add_section in sections.items():
            if topic in focus:
                add_section()

    def summary(self, reference_date: date) -> str:
        report = self.report
        parts = []
        if plan := report.learning_plan:
            parts.append(f"{len(plan.ordered_course_recommendations)} recommended course(s)")
        if report.courses:
            parts.append(f"{len(report.courses)} course(s) found")
        for path in report.learning_paths:
            parts.append(
                f"learning path progress {path.display_progress} "
                f"({path.completed_mandatory_modules} of {path.total_mandatory_modules} "
                "mandatory modules)"
            )
        if report.certifications:
            parts.append(f"{len(report.certifications)} certification(s)")
        if report.platform_access:
            parts.append(f"{len(report.platform_access)} platform(s)")
        if report.learning_history:
            parts.append(f"{len(report.learning_history)} learning record(s)")
        about = f"employee {self._subject}" if self._subject else "catalogue only"
        text = "; ".join(parts) if parts else "No matching learning data"
        return f"{text} ({about}, reference date {reference_date})"

    # --- Mandatory training and learning paths -------------------------------------------

    def _add_mandatory(self, data: LearningContext) -> None:
        items = []
        listed = set()
        pending = [a for a in data.assignments if a.mandatory and not a.completed]
        # A course missing from a partial catalogue is not known to be deactivated.
        offered = {course.identity for course in data.courses if course.active}
        deactivated = {course.identity for course in data.courses} - offered
        for assignment in sorted(pending, key=lambda a: (a.due_date or date.max, a.content_id)):
            if assignment.identity in listed:
                continue
            listed.add(assignment.identity)
            items.append(
                MandatoryItem(
                    title=assignment.title,
                    provider=assignment.provider,
                    origin="ASSIGNMENT",
                    due_date=assignment.due_date,
                    evidence_references=[self.cite(assignment.source)],
                    limitations=_deactivated(assignment.identity not in deactivated),
                )
            )
        for path in data.paths:
            for module in _remaining(path):
                if module.identity not in listed:
                    listed.add(module.identity)
                    items.append(self._module_item(module))
        self.report.mandatory_priorities = items
        for item in items[:MAX_MANDATORY_ACTIONS]:
            due = f" due on {item.due_date}" if item.due_date else ""
            kind = "assignment" if item.origin == "ASSIGNMENT" else "learning path module"
            self._act(
                f"Complete the mandatory {kind}{due} before any recommended course",
                item.evidence_references,
            )

    def _add_paths(self, paths: Sequence[LearningPath]) -> None:
        if not paths:
            self.gaps.append("No learning path is assigned")
        has_priorities = bool(self.report.mandatory_priorities)
        for path in paths:
            remaining = [self._module_item(module) for module in _remaining(path)]
            mandatory = {m.identity for m in path.modules if m.mandatory}
            issues = []
            if path.total_mandatory == 0:
                issues.append("The path has no mandatory module, so its progress is not defined")
            if len(mandatory) < sum(m.mandatory for m in path.modules):
                issues.append("A mandatory module is listed several times and was counted once")
            self.limitations += issues
            self.report.learning_paths.append(
                PathReport(
                    path_id=path.path_id,
                    title=path.title,
                    completed_mandatory_modules=path.completed_mandatory,
                    total_mandatory_modules=path.total_mandatory,
                    progress_percent=path.progress_percent,
                    display_progress=format_percent(path.progress_percent),
                    remaining_mandatory_modules=remaining,
                    optional_modules=len(
                        {m.identity for m in path.modules if not m.mandatory} - mandatory
                    ),
                    evidence_references=list(
                        dict.fromkeys(
                            [self.cite(path.source), *(self.cite(m.source) for m in path.modules)]
                        )
                    ),
                    validation_issues=issues,
                )
            )
            if remaining and not has_priorities:
                for item in remaining[:MAX_MANDATORY_ACTIONS]:
                    self._act(
                        "Complete the next mandatory module of the learning path",
                        item.evidence_references,
                    )

    def _module_item(self, module: PathModule) -> MandatoryItem:
        return MandatoryItem(
            title=module.title,
            provider=module.provider,
            origin="LEARNING_PATH",
            evidence_references=[self.cite(module.source)],
            limitations=_deactivated(module.course_active),
        )

    # --- Courses -------------------------------------------------------------------------

    def _add_plan(self, data: LearningContext) -> None:
        advice = recommend(
            data, self._constraints, self._weights, self.cite, synonyms=self._synonyms
        )
        self.limitations += advice.limitations
        courses = advice.courses
        if not courses:
            self.gaps.append(_no_course(advice))
            if count := len(self.report.mandatory_priorities):
                self.gaps.append(f"{count} mandatory item(s) are still to be completed")
            return
        if left_out := _left_out(advice):
            self.limitations.append(left_out)

        limit = self._constraints.max_duration_hours
        hours = _total([c.duration_hours for c in courses])
        remaining = None
        if limit is not None and hours is not None and not self._constraints.limits_per_course:
            remaining = round(limit - hours, 4)
        plan_notes = []
        if self.report.mandatory_priorities:
            plan_notes.append("Open mandatory training outside the plan needs additional time")
        if hours is None:
            plan_notes.append("The total duration is unknown because a course has no duration")
        next_action = self._next_action(courses[0])
        references = [ref for c in courses for ref in c.evidence_references]
        self.report.learning_plan = LearningPlan(
            learning_goal=self._constraints.learning_goal,
            ordered_course_recommendations=courses,
            total_duration_hours=hours,
            total_cost_eur=_total([c.cost_eur for c in courses]),
            remaining_time_budget=remaining,
            recommended_next_action=next_action,
            evidence_references=list(dict.fromkeys(references)),
            limitations=plan_notes,
        )
        self._act(next_action, courses[0].evidence_references)

    def _next_action(self, course: CourseRecommendation) -> str:
        steps = []
        if count := len(self.report.mandatory_priorities):
            steps.append(f"First complete the {count} open mandatory item(s).")
        conditions = []
        if course.platform_access is not AccessStatus.ACTIVE:
            conditions.append("confirm access to its platform")
        if course.approval_required:
            conditions.append(f"obtain the approvals ({' -> '.join(course.approval_steps)})")
        elif course.approval_required is None:
            conditions.append("ask for its cost, because paid training needs approval")
        start = f"start with course {course.course_id}"
        if conditions:
            text = f"{', '.join(conditions)}, then {start}"
            steps.append(f"{text[0].upper()}{text[1:]}.")
        else:
            steps.append(f"{start[0].upper()}{start[1:]}: free voluntary enrolment, no approval.")
        return " ".join(steps)

    def _add_courses(self, data: CatalogueResponse) -> None:
        advice = recommend(
            data,
            self._constraints,
            self._weights,
            self.cite,
            synonyms=self._synonyms,
            as_plan=False,
        )
        self.limitations += [n for n in advice.limitations if n not in self.limitations]
        self.report.courses = advice.courses
        if not advice.courses:
            self.gaps.append(_no_course(advice))
        elif left_out := _left_out(advice):
            self.limitations.append(left_out)

    def link_gaps(
        self,
        gaps: Sequence[ConsolidatedFinding],
        upstream: Sequence[UpstreamContext],
        data: CatalogueResponse,
    ) -> None:
        """Show which courses answer which obligation, and that a related one is no substitute."""
        plan = self.report.learning_plan
        advised = [*(plan.ordered_course_recommendations if plan else ()), *self.report.courses]
        catalogue = {course.course_id: course for course in data.courses}
        assignments = data.assignments if isinstance(data, LearningContext) else []
        assigned = {a.identity for a in assignments if a.mandatory and not a.completed}
        for course in advised:
            if catalogue[course.course_id].identity not in assigned:
                course.limitations.append(NO_SUBSTITUTE)
        if not (advised or self.report.mandatory_priorities):
            return
        known = {e.evidence_id: e for source in upstream for e in source.evidence}
        for gap in gaps:
            related = related_courses(gap.subject, data.courses, self._synonyms)
            self.report.addressed_gaps.append(
                AddressedGap(
                    title=gap.subject,
                    due_date=gap.due_date,
                    related_course_ids=[c.course_id for c in advised if c.course_id in related],
                    evidence_references=gap.evidence_references,
                )
            )
            self.evidence |= {r: known[r] for r in gap.evidence_references}
        if missing := sum(not gap.related_course_ids for gap in self.report.addressed_gaps):
            self.limitations.append(
                f"No recommended course concerns {missing} of {len(gaps)} open obligation(s)"
            )

    # --- Records -------------------------------------------------------------------------

    def _add_certifications(self, certifications: Sequence[Certification]) -> None:
        # A validated renewal replaces the earlier certification.
        current = [c for c in certifications if c.superseded_by is None]
        if replaced := len(certifications) - len(current):
            self.limitations.append(
                f"{replaced} earlier certification(s) were replaced by a validated renewal"
            )
        if not current:
            self.gaps.append("No certification is recorded")
        for item in sorted(current, key=lambda c: (c.expires_on or date.max, c.certification_id)):
            references = [self.cite(item.source)]
            guidance = _certification_guidance(item)
            self.report.certifications.append(
                CertificationReport(
                    certification_id=item.certification_id,
                    name=item.name,
                    mandatory=item.mandatory,
                    state=item.state,
                    expires_on=item.expires_on,
                    guidance=guidance,
                    renewal_course_id=item.renewal_course_id,
                    evidence_references=references,
                )
            )
            if item.state is not CertificationState.VALID:
                self._act(guidance, references)

    def _add_access(self, access: Sequence[PlatformAccess]) -> None:
        if not access:
            self.gaps.append("No platform is known, so access is unknown")
        for item in sorted(access, key=lambda a: a.provider):
            references = [self.cite(item.source)] if item.source else []
            self.report.platform_access.append(
                AccessReport(
                    provider=item.provider,
                    status=item.status,
                    explanation=_ACCESS_GUIDANCE[item.status],
                    evidence_references=references,
                )
            )

    def _add_history(self, records: Sequence[LearningRecord]) -> None:
        if not records:
            self.gaps.append("No learning activity is recorded")
        ordered = sorted(
            records, key=lambda r: (-(r.completed_on or date.min).toordinal(), r.content_id)
        )
        if len(ordered) > MAX_HISTORY:
            self.limitations.append(
                f"Only {MAX_HISTORY} of {len(ordered)} learning records are listed"
            )
        if missing := sum(r.observed_hours is None for r in ordered):
            self.limitations.append(f"{missing} learning record(s) have no observed hours")
        self.report.learning_history = [
            HistoryReport(
                title=r.title,
                provider=r.provider,
                status=r.status,
                completed_on=r.completed_on,
                observed_hours=r.observed_hours,
                evidence_references=[self.cite(r.source)],
            )
            for r in ordered[:MAX_HISTORY]
        ]

    def _act(self, action: str, references: list[str]) -> None:
        self.actions.append(
            RecommendedAction(
                priority=len(self.actions) + 1,
                action=action,
                employee_id=self._subject,
                evidence_ids=references,
            )
        )


def _open_obligations(
    upstream: Sequence[UpstreamContext], subject: str | None
) -> list[ConsolidatedFinding]:
    """Overdue and at-risk obligations, only of the employee the answer is about."""
    open_statuses = (ComplianceStatus.NON_COMPLIANT, ComplianceStatus.AT_RISK)
    found = [
        fact
        for source in upstream
        for fact in source.facts
        if fact.finding_type is FactType.OBLIGATION
        and fact.status in open_statuses
        and fact.subject
        and (subject is None or fact.employee_id == subject)
    ]
    return found[:MAX_GAPS]


def _remaining(path: LearningPath) -> list[PathModule]:
    """Incomplete mandatory modules in path order, each one once."""
    completed = {m.identity for m in path.modules if m.mandatory and m.completed}
    remaining: dict[tuple[str, str], PathModule] = {}
    for module in sorted(path.modules, key=lambda m: m.position):
        if module.mandatory and module.identity not in completed:
            remaining.setdefault(module.identity, module)
    return list(remaining.values())


def _deactivated(is_active: bool) -> list[str]:
    if is_active:
        return []
    return [
        "The course is not offered any more, but the obligation remains: "
        "ask the training department for an alternative"
    ]


def _total(values: Sequence[float | None]) -> float | None:
    return None if None in values else round(fsum(values), 4)


def _left_out(advice: Advice) -> str:
    reasons = [f"{count} {reason}" for reason, count in sorted(advice.excluded.items())]
    return f"Courses left out: {', '.join(reasons)}" if reasons else ""


def _no_course(advice: Advice) -> str:
    text = f"None of the {advice.considered} catalogue course(s) meets every condition"
    left_out = _left_out(advice)
    return f"{text}. {left_out}. No condition was relaxed" if left_out else text


def _certification_guidance(item: Certification) -> str:
    if item.state is CertificationState.VALID:
        return "Valid: no action is needed now"
    if item.state is CertificationState.UNRESOLVED:
        return "Complete the missing expiry date to determine the state of the certification"
    if not item.mandatory:
        return "Renew the voluntary certification if it is still useful"
    if item.state is CertificationState.EXPIRING:
        return "Renew the mandatory certification before it expires"
    return "Renew the expired mandatory certification"
