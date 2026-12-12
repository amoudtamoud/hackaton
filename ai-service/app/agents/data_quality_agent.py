import re
from collections.abc import Iterable, Mapping, Sequence
from functools import partial

from app.agents.backend_specialist import BackendSpecialist
from app.schemas.agent import (
    AgentTask,
    AgentType,
    DataQualityFocus,
    DataScope,
    TaskFilters,
    UserContext,
)
from app.schemas.compliance import EmployeeMatch, SourceReference
from app.schemas.consolidation import UpstreamContext
from app.schemas.data_quality import (
    DIRECTORY_COLUMNS,
    AffectedEntity,
    BusinessImpact,
    ChangeEvidence,
    ChangeReport,
    ChangeType,
    DataQualityFinding,
    DataQualityOverview,
    DataQualityQuery,
    DataQualityReport,
    DataQualityResponse,
    DiagnosticCode,
    DiagnosticsResponse,
    DirectoryChange,
    FieldChange,
    HistoryEntry,
    IdentitiesResponse,
    IdentityContinuity,
    IdentityIssueReason,
    ImpactLevel,
    ImportDiagnostic,
    IssueSeverity,
    IssueType,
    ManagerIssue,
    ManagerIssueReason,
    ManagerIssuesResponse,
    MissingHours,
    MissingHoursResponse,
    Movement,
    MovementReport,
    MovementsResponse,
    MovementType,
    RecordHistory,
    RecordHistoryReport,
    SynchronizationReport,
    UnresolvedIdentity,
    ValueChange,
)
from app.schemas.execution import AgentResult, AgentResultStatus, RecommendedAction
from app.tools import data_quality_tools as tools
from app.tools.compliance_tools import evidence_from, source_id
from app.tools.data_quality_tools import DataQualityTool

F = DataQualityFocus
T = IssueType
S = IssueSeverity
M = MovementType

# Most severe findings first; the rest is only counted.
MAX_ENTRIES = 50
HIDDEN = "[hidden]"

NO_CAUSE = "The records show what differs; they do not establish the cause"
MASKED = "Names and contact details are masked; the cited source records contain them"

_TOOLS: dict[DataQualityFocus, DataQualityTool] = {
    F.DIRECTORY_CHANGES: tools.get_directory_change_report,
    F.MOVEMENTS: tools.get_employee_movements,
    F.IMPORT_DIAGNOSTICS: tools.get_import_diagnostics,
    F.UNRESOLVED_IDENTITIES: tools.get_unresolved_identities,
    F.MISSING_HOURS: tools.get_missing_activity_hours,
    F.MANAGER_REFERENCES: tools.get_manager_reference_issues,
}

# Directory fields whose values may be shown. Any other value is personal until proven otherwise.
_SHOWN_FIELDS = {
    "externalid": "ExternalId",
    "employmentcategory": "EmploymentCategory",
    "businessunit": "BusinessUnit",
    "primarybusinessunit": "PrimaryBusinessUnit",
    "managerexternalid": "ManagerExternalId",
    "jobtitle": "JobTitle",
    "role": "Role",
    "profile": "Profile",
    "seniority": "Seniority",
    "location": "Location",
    "status": "Status",
    "mandatorytrainingcodes": "MandatoryTrainingCodes",
}
_TRAINING_CODES = "mandatorytrainingcodes"

_MOVEMENT_TEXTS = {
    M.NEW_JOINER: "A new joiner movement is recorded",
    M.DEPARTURE: "A departure movement is recorded",
    M.INTERNALIZATION: "The person moved from external to internal employment",
    M.MANAGER_CHANGE: "The person was assigned to another manager",
    M.BUSINESS_UNIT_CHANGE: "The person moved to another business unit",
    M.EMPLOYEE_DATA_CHANGE: "Employee data was updated",
    M.INTERNAL_MOBILITY: "The person changed position inside the organization",
    M.PIFOR_RECALCULATION: "The mandatory training codes were recalculated",
    M.UNCHANGED: "The record was compared and no business value differs, so there is no change "
    "event",
}
_IDENTITY_TEXTS = {
    IdentityIssueReason.NO_MATCH: "Imported records match no person in the current register",
    IdentityIssueReason.AMBIGUOUS: "Imported records match several people in the current register",
    IdentityIssueReason.CONFLICTING: "The identifiers of imported records contradict each other",
}
_MANAGER_TEXTS = {
    ManagerIssueReason.NOT_FOUND: "The manager reference matches no current directory record",
    ManagerIssueReason.INACTIVE: "The manager reference points to an inactive record",
    ManagerIssueReason.SELF_REFERENCE: "The record is referenced as its own manager",
}


class DataQualityAgent(BackendSpecialist):
    """Explains synchronization results and source discrepancies, without any LLM call.

    The backend reconciles, synchronizes and calculates. Every finding cites its records; the
    agent never corrects data, supposes a cause or decides who an unresolved identity is.
    """

    name = AgentType.DATA_QUALITY
    label = "data quality"

    async def _retrieve(
        self,
        task: AgentTask,
        context: UserContext,
        scope: DataScope,
        employee: EmployeeMatch | None,
        upstream: Sequence[UpstreamContext],
    ) -> AgentResult:
        employee_id = employee.employee_id if employee else None
        if scope is DataScope.PERSONAL:
            return self._ask(
                task,
                "Diagnostics cover the whole directory, not your own data. Do you want the "
                "organization-wide results?",
            )
        topics = set(task.focus) or {F.OVERVIEW}
        record = task.record
        query = DataQualityQuery(
            scope=scope,
            reference_date=context.reference_date,
            employee_id=employee_id,
            movement_id=record.movement_id if record else None,
            external_id=record.external_id if record else None,
        )
        notes = _scope_notes(task, employee_id)
        if query.movement_id:
            tool: DataQualityTool = tools.get_directory_change_evidence
        elif query.external_id or (employee_id and F.RECORD_HISTORY in topics):
            tool = tools.get_directory_record_history
        elif topics == {F.RECORD_HISTORY}:
            return self._ask(
                task, "Which directory record do you mean? Please give one identifier."
            )
        elif len(topics) == 1:
            tool = _TOOLS.get(next(iter(topics)), tools.get_data_quality_overview)
        else:
            # One aggregated call answers any combination of topics.
            tool = tools.get_data_quality_overview
            if F.RECORD_HISTORY in topics:
                notes.append("The history of a record needs its identifier, so it is not included")

        name = tool.__name__
        run = await self._run_tools({name: partial(tool, self._client, context, query)})
        if name not in run.results:
            return self._result(
                task,
                run.failure_status(),
                "The data quality information could not be retrieved",
                limitations=run.limitations,
                tools_executed=run.usages,
                target_employee_id=employee_id,
            )

        response = run.results[name]
        if isinstance(response, DataQualityOverview) and F.OVERVIEW not in topics:
            response = _only(response, topics)
        report, truncated = _build_report(
            response, totals=F.OVERVIEW in topics or F.DIRECTORY_CHANGES in topics
        )
        notes += truncated
        if report.is_empty:
            return self._result(
                task,
                AgentResultStatus.NO_DATA,
                "No matching change or issue is recorded",
                limitations=notes,
                tools_executed=run.usages,
                target_employee_id=employee_id,
            )
        if report.findings:
            notes.append(NO_CAUSE)
        if _has_masked_values(report):
            notes.append(MASKED)
        cited = report.evidence_references()
        sources = {source_id(source): source for source in _sources_of(run.results[name])}
        return self._result(
            task,
            AgentResultStatus.SUCCESS,
            _summarize(report),
            data_quality=report,
            evidence=[
                evidence_from(source, is_mock=self._client.is_mock)
                for reference, source in sources.items()
                if reference in cited
            ],
            recommended_actions=_actions(report.findings),
            limitations=list(dict.fromkeys(notes)),
            tools_executed=run.usages,
            target_employee_id=employee_id,
        )

    def _ask(self, task: AgentTask, question: str) -> AgentResult:
        return self._result(
            task,
            AgentResultStatus.CLARIFICATION_REQUIRED,
            "The request needs one more detail, so no data was retrieved",
            clarification_question=question,
        )


def _scope_notes(task: AgentTask, employee_id: str | None) -> list[str]:
    notes = []
    if task.filters != TaskFilters():
        notes.append("Business unit, population and period filters are not applied here")
    if task.scope is DataScope.DIRECT_REPORTS and employee_id is None:
        notes.append("Diagnostics cover the whole directory, not one team")
    if employee_id and not task.record:
        notes.append("Records that are not attributed to a person cannot be listed by employee")
    return notes


# --- Report ------------------------------------------------------------------------------


# Parts of the overview that each topic needs, when several topics share one call.
_SECTIONS: dict[DataQualityFocus, str] = {
    F.DIRECTORY_CHANGES: "changes",
    F.MOVEMENTS: "movements",
    F.IMPORT_DIAGNOSTICS: "diagnostics",
    F.UNRESOLVED_IDENTITIES: "identities",
    F.MISSING_HOURS: "missing_hours",
    F.MANAGER_REFERENCES: "manager_issues",
}


def _only(response: DataQualityOverview, topics: set[DataQualityFocus]) -> DataQualityOverview:
    """The overview without the parts that no requested topic asks for."""
    wanted = {_SECTIONS[topic] for topic in topics if topic in _SECTIONS}
    if F.RECORD_HISTORY in topics:
        wanted.add("movements")
    return response.model_copy(update={name: [] for name in _SECTIONS.values() if name not in wanted})


def _build_report(
    response: DataQualityResponse, *, totals: bool = True
) -> tuple[DataQualityReport, list[str]]:
    """Explain whatever the response contains; the overview contains several parts.

    `totals`: whether the synchronization totals were asked for, with the changes or an overview.
    """
    findings: list[DataQualityFinding] = []
    report = DataQualityReport()
    movements = response.movements if isinstance(response, MovementsResponse) else []
    if isinstance(response, ChangeReport):
        if totals:
            report.synchronization = SynchronizationReport(
                **response.synchronization.model_dump(
                    include=set(SynchronizationReport.model_fields)
                ),
                evidence_references=[source_id(response.synchronization.source)],
            )
        findings += _column_findings(response)
        types = {m.movement_id: m.movement_type for m in movements}
        findings += [_change_finding(change, types) for change in response.changes]
    for movement in movements:
        report.movements.append(_movement_report(movement))
        findings += _movement_findings(movement, response.query)
    if isinstance(response, DiagnosticsResponse):
        findings += [_diagnostic_finding(diagnostic) for diagnostic in response.diagnostics]
    if isinstance(response, IdentitiesResponse):
        findings += [_identity_finding(identity) for identity in response.identities]
    if isinstance(response, MissingHoursResponse):
        findings += [_hours_finding(missing) for missing in response.missing_hours]
    if isinstance(response, ManagerIssuesResponse):
        findings += [_manager_finding(issue) for issue in response.manager_issues]
    if isinstance(response, ChangeEvidence):
        movement, change, continuity = response.movement, response.change, response.continuity
        report.movements.append(_movement_report(movement, change, continuity, explained=True))
        findings += _movement_findings(movement, response.query)
        if change:
            findings.append(
                _change_finding(change, {movement.movement_id: movement.movement_type})
            )
        if continuity:
            findings += _continuity_findings(movement, continuity)
    if isinstance(response, RecordHistory) and response.events:
        report.history = _history_report(response)

    notes = []
    findings.sort(key=lambda finding: _rank(finding.severity))
    if len(findings) > MAX_ENTRIES:
        notes.append(
            f"Only {MAX_ENTRIES} of {len(findings)} findings are listed: the most severe, "
            "with at least one of each kind"
        )
        kept = {id(f) for f in _one_of_each_kind_first(findings)[:MAX_ENTRIES]}
        findings = [finding for finding in findings if id(finding) in kept]
    if len(report.movements) > MAX_ENTRIES:
        notes.append(f"Only {MAX_ENTRIES} of {len(report.movements)} movements are listed")
    report.findings = findings[:MAX_ENTRIES]
    report.movements = report.movements[:MAX_ENTRIES]
    return report, notes


def _movement_report(
    movement: Movement,
    change: DirectoryChange | None = None,
    continuity: IdentityContinuity | None = None,
    *,
    explained: bool = False,
) -> MovementReport:
    before, after = movement.external_id_before, movement.external_id_after
    preserved = before == after if before and after else None
    sentences = [_MOVEMENT_TEXTS[movement.movement_type]]
    if not movement.applied:
        sentences.append("It has not been applied to the directory")
    if preserved is not None:
        sentences.append(
            "The same ExternalId identifies the record before and after"
            if preserved
            else "The ExternalId differs before and after"
        )
    if continuity:
        linked, total = continuity.history_records_linked, continuity.history_records_before
        sentences.append(
            f"{linked} of {total} earlier learning records are linked to the current identity"
        )
        if preserved and linked == total:
            sentences.append("The historical learning identity was preserved")
    elif explained and movement.movement_type is M.INTERNALIZATION:
        sentences.append("No record confirms whether the earlier learning history is linked")
    if explained and movement.applied and not change and movement.movement_type is not M.UNCHANGED:
        sentences.append("No directory difference is recorded for it")

    sources = [movement.source]
    if change:
        sources += _sides(change)
    if continuity:
        sources.append(continuity.source)
    return MovementReport(
        **movement.model_dump(include=set(MovementReport.model_fields)),
        external_id_preserved=preserved,
        explanation=". ".join(sentences),
        evidence_references=_references(sources),
    )


def _history_report(response: RecordHistory) -> RecordHistoryReport:
    return RecordHistoryReport(
        external_id=response.external_id,
        employee_id=response.employee_id,
        entries=[
            HistoryEntry(
                event_id=event.event_id,
                effective_date=event.effective_date,
                movement_id=event.movement_id,
                movement_type=event.movement_type,
                changed_fields=_values(event.fields),
                evidence_references=[source_id(event.source)],
            )
            for event in response.events
        ],
    )


# --- Findings ----------------------------------------------------------------------------


def _confirmed(description: str) -> BusinessImpact:
    return BusinessImpact(level=ImpactLevel.CONFIRMED, description=description)


def _potential(description: str) -> BusinessImpact:
    return BusinessImpact(level=ImpactLevel.POTENTIAL, description=description)


def _column_findings(response: ChangeReport) -> list[DataQualityFinding]:
    totals = response.synchronization
    if totals.column_count == DIRECTORY_COLUMNS:
        return []
    return [
        DataQualityFinding(
            issue_id=f"{totals.synchronization_id}-COLUMNS",
            issue_type=T.DATA_COVERAGE_LIMITATION,
            severity=S.HIGH,
            affected_entity=_entity("IMPORT", totals.synchronization_id),
            affected_record_count=1,
            detected_difference="The directory does not have the expected number of columns",
            previous_value=str(DIRECTORY_COLUMNS),
            current_value=str(totals.column_count),
            evidence_references=[source_id(totals.source)],
            business_impact=_potential("Reports that use the directory may miss information"),
            recommended_action="Check the directory export against its column contract",
        )
    ]


def _change_finding(
    change: DirectoryChange, types: Mapping[str, MovementType]
) -> DataQualityFinding:
    fields = {_key(field.field) for field in change.fields}
    movement_type = types.get(change.movement_id or "")
    issue_type, severity = T.DIRECTORY_CHANGE, S.INFO
    impact = _confirmed("The directory shows the current values")
    action, limitations = None, []
    if change.change_type is ChangeType.ADDED:
        difference = "The record is only in the current directory"
    elif change.change_type is ChangeType.REMOVED:
        difference = "The record is only in the previous directory"
        # Types are unknown when only the change report was read.
        if change.movement_id is None or movement_type not in (None, M.DEPARTURE):
            severity = S.HIGH
            impact = _potential("Reports may leave out a person who is still active")
            action = "Verify the status of the person in the HR register"
            limitations = ["Absence from the directory alone does not show that a person left"]
    else:
        labels = {**_SHOWN_FIELDS, "email": "Email"}
        known = [label for key, label in labels.items() if key in fields]
        hidden = len(change.fields) - len(known)
        others = f"{hidden} other field{'s' if hidden > 1 else ''}" if hidden else ""
        difference = f"Changed: {', '.join([*known, *filter(None, [others])])}"
        if movement_type is M.PIFOR_RECALCULATION or fields == {_TRAINING_CODES}:
            issue_type = T.PIFOR_CHANGE
            impact = _confirmed("The mandatory training codes of the record changed")
            limitations = ["The effect on the person's compliance is not evaluated here"]
        elif fields & {"businessunit", "primarybusinessunit"}:
            impact = _potential("Figures by business unit may change")
        if change.movement_id is None:
            severity = S.MEDIUM
            action = "Verify the change: no movement is recorded for it"
    values = _values(change.fields)
    return DataQualityFinding(
        issue_id=change.change_id,
        issue_type=issue_type,
        severity=severity,
        affected_entity=_entity("DIRECTORY_RECORD", change.external_id, change.employee_id),
        affected_record_count=1,
        movement_id=change.movement_id,
        detected_difference=difference,
        changed_fields=values,
        previous_value=_joined((v.field, v.previous_value) for v in values),
        current_value=_joined((v.field, v.current_value) for v in values),
        evidence_references=_references(_sides(change)),
        business_impact=impact,
        recommended_action=action,
        limitations=limitations,
    )


def _movement_findings(movement: Movement, query: DataQualityQuery) -> list[DataQualityFinding]:
    """A movement itself is information; only a contradiction is an issue."""
    before, after = movement.external_id_before, movement.external_id_after
    common = {
        "affected_entity": _entity(
            "DIRECTORY_RECORD", after or before or movement.movement_id, movement.employee_id
        ),
        "affected_record_count": 1,
        "movement_id": movement.movement_id,
        "evidence_references": [source_id(movement.source)],
    }
    findings = []
    if before and after and before != after:
        findings.append(
            DataQualityFinding(
                issue_id=f"{movement.movement_id}-IDENTITY",
                issue_type=T.IDENTITY_MISMATCH,
                severity=S.CRITICAL,
                detected_difference="The ExternalId differs before and after the movement",
                previous_value=before,
                current_value=after,
                business_impact=_potential(
                    "The earlier history may no longer be linked to the person"
                ),
                recommended_action="Verify the identity before the movement is used in reports",
                **common,
            )
        )
    if not movement.applied and movement.effective_date <= query.reference_date:
        findings.append(
            DataQualityFinding(
                issue_id=f"{movement.movement_id}-PENDING",
                issue_type=T.DIRECTORY_CHANGE,
                severity=S.MEDIUM,
                detected_difference="An effective movement has not been applied to the directory",
                business_impact=_potential("The directory may show earlier values"),
                recommended_action="Review the movement in the synchronization exceptions",
                **common,
            )
        )
    return findings


def _continuity_findings(
    movement: Movement, continuity: IdentityContinuity
) -> list[DataQualityFinding]:
    total, linked = continuity.history_records_before, continuity.history_records_linked
    if linked == total:
        return []
    return [
        DataQualityFinding(
            issue_id=f"{movement.movement_id}-HISTORY",
            issue_type=T.IDENTITY_MISMATCH,
            severity=S.HIGH,
            affected_entity=_entity(
                "DIRECTORY_RECORD",
                movement.external_id_after or movement.movement_id,
                movement.employee_id,
            ),
            affected_record_count=total - linked,
            movement_id=movement.movement_id,
            detected_difference="Earlier learning records are not linked to the current identity",
            previous_value=f"{total} records",
            current_value=f"{linked} linked",
            evidence_references=[source_id(continuity.source)],
            business_impact=_confirmed("The learning history of the person is incomplete"),
            recommended_action="Review the unlinked records in the identity reconciliation",
        )
    ]


def _diagnostic_finding(diagnostic: ImportDiagnostic) -> DataQualityFinding:
    entity = _entity(
        "DIRECTORY_RECORD" if diagnostic.external_id else "IMPORT",
        diagnostic.external_id or diagnostic.diagnostic_id,
        diagnostic.employee_id,
    )
    limitations: list[str] = []
    previous = current = None
    if diagnostic.code is DiagnosticCode.MISSING_FIELD:
        is_email = "email" in _key(diagnostic.field or "")
        issue_type, severity = T.MISSING_INFORMATION, S.MEDIUM
        label = "email address" if is_email else "value of a directory field"
        difference = f"The {label} is missing"
        impact = _potential(
            "Learning activity identified by email may not be matched to the person"
            if is_email
            else "Reports that use the field may leave out the record"
        )
        action = f"Complete the {label} in the HR register"
        limitations = ["The missing value is unknown and was not completed"]
    elif diagnostic.code is DiagnosticCode.UNSUPPORTED_BUSINESS_UNIT:
        issue_type, severity = T.UNSUPPORTED_BUSINESS_UNIT, S.MEDIUM
        difference = "The primary business unit is not one of the supported business units"
        current = _shown("BusinessUnit", diagnostic.value)
        impact = _potential("Figures by business unit may leave out the record")
        action = "Correct the business unit, or add it to the supported ones"
    else:
        issue_type, severity = T.DATA_COVERAGE_LIMITATION, S.LOW
        entity = _entity("PROVIDER", diagnostic.provider or diagnostic.diagnostic_id)
        difference = "The provider delivered activity for a part of the reporting period only"
        start, end = diagnostic.covered_from, diagnostic.covered_to
        current = f"{start or 'unknown'} to {end or 'unknown'}" if start or end else None
        impact = _potential("Totals for a longer period may be incomplete")
        action = "Request the missing period from the provider before comparing periods"
        limitations = ["Activity outside the covered interval is unknown, not absent"]
    return DataQualityFinding(
        issue_id=diagnostic.diagnostic_id,
        issue_type=issue_type,
        severity=severity,
        affected_entity=entity,
        affected_record_count=diagnostic.affected_records,
        detected_difference=difference,
        previous_value=previous,
        current_value=current,
        evidence_references=[source_id(diagnostic.source)],
        business_impact=impact,
        recommended_action=action,
        limitations=limitations,
    )


def _identity_finding(identity: UnresolvedIdentity) -> DataQualityFinding:
    unmatched = identity.reason is IdentityIssueReason.NO_MATCH
    return DataQualityFinding(
        issue_id=identity.identity_id,
        issue_type=T.UNRESOLVED_IDENTITY,
        severity=S.MEDIUM if unmatched else S.HIGH,
        affected_entity=_entity("SOURCE_IDENTITY", identity.identity_id),
        affected_record_count=identity.affected_records,
        detected_difference=_IDENTITY_TEXTS[identity.reason],
        current_value=None if unmatched else f"{identity.candidate_count} candidates",
        evidence_references=_references(identity.sources),
        business_impact=_confirmed(
            "The records are kept in the diagnostics and attributed to nobody"
        ),
        recommended_action="Confirm the identity with an authorized email address or identifier",
        limitations=[
            "An unresolved identity does not show that a person left",
            "A similar name is not enough to resolve it",
            *_partial_evidence(len(identity.sources), identity.affected_records),
        ],
    )


def _hours_finding(missing: MissingHours) -> DataQualityFinding:
    return DataQualityFinding(
        issue_id=f"HOURS-{missing.provider}",
        issue_type=T.MISSING_TRAINING_HOURS,
        severity=S.MEDIUM,
        affected_entity=_entity("PROVIDER", missing.provider),
        affected_record_count=missing.affected_records,
        detected_difference="1 activity record has no training hours"
        if missing.affected_records == 1
        else f"{missing.affected_records} activity records have no training hours",
        evidence_references=_references(missing.sources),
        business_impact=_confirmed("The hours of these records are unknown, which is not zero"),
        recommended_action="Request the missing hours from the provider",
        limitations=[
            "Observed totals may be lower than the real hours",
            *_partial_evidence(len(missing.sources), missing.affected_records),
        ],
    )


def _manager_finding(issue: ManagerIssue) -> DataQualityFinding:
    return DataQualityFinding(
        issue_id=issue.issue_id,
        issue_type=T.MANAGER_REFERENCE_ERROR,
        severity=S.HIGH,
        affected_entity=_entity("DIRECTORY_RECORD", issue.external_id, issue.employee_id),
        affected_record_count=1,
        detected_difference=_MANAGER_TEXTS[issue.reason],
        current_value=_shown("ManagerExternalId", issue.manager_reference),
        evidence_references=[source_id(issue.source)],
        business_impact=_confirmed("The directory shows a fallback manager")
        if issue.fallback_applied
        else _potential("The record may be missing from the manager's team"),
        recommended_action="Correct the manager reference in the HR register",
        limitations=["A fallback manager in the directory never grants access to data"]
        if issue.fallback_applied
        else [],
    )


# --- Values, evidence and actions ----------------------------------------------------------


def _entity(kind: str, reference: str, employee_id: str | None = None) -> AffectedEntity:
    return AffectedEntity(entity_type=kind, reference=reference, employee_id=employee_id)


def _key(field: str) -> str:
    return re.sub(r"[\W_]", "", field).casefold()


def _shown(field: str, value: str | None) -> str | None:
    """Source text, unless it could be personal. Email domains explain an internalization."""
    if not value:
        return None
    key = _key(field)
    if "email" in key:
        name, at, domain = value.strip().rpartition("@")
        return f"{name[0]}***@{domain[:100]}" if at and name else HIDDEN
    return value[:200] if key in _SHOWN_FIELDS else HIDDEN


def _values(fields: Iterable[FieldChange]) -> list[ValueChange]:
    return [
        ValueChange(
            field=change.field,
            previous_value=_shown(change.field, change.before),
            current_value=_shown(change.field, change.after),
        )
        for change in fields
    ]


def _joined(values: Iterable[tuple[str, str | None]]) -> str | None:
    return "; ".join(f"{field}: {value}" for field, value in values if value) or None


def _has_masked_values(report: DataQualityReport) -> bool:
    changes = [change for finding in report.findings for change in finding.changed_fields]
    if report.history:
        changes += [c for entry in report.history.entries for c in entry.changed_fields]
    return any(_key(change.field) not in _SHOWN_FIELDS for change in changes)


def _partial_evidence(cited: int, affected: int) -> list[str]:
    return [f"{cited} of {affected} source records are cited"] if cited < affected else []


def _sides(change: DirectoryChange) -> list[SourceReference]:
    return [source for source in (change.previous_source, change.current_source) if source]


def _references(sources: Iterable[SourceReference]) -> list[str]:
    return list(dict.fromkeys(source_id(source) for source in sources))


def _sources_of(response: DataQualityResponse) -> list[SourceReference]:
    sources: list[SourceReference] = []
    if isinstance(response, ChangeReport):
        sources.append(response.synchronization.source)
        sources += [source for change in response.changes for source in _sides(change)]
    if isinstance(response, MovementsResponse):
        sources += [movement.source for movement in response.movements]
    if isinstance(response, DiagnosticsResponse):
        sources += [diagnostic.source for diagnostic in response.diagnostics]
    if isinstance(response, IdentitiesResponse):
        sources += [source for identity in response.identities for source in identity.sources]
    if isinstance(response, MissingHoursResponse):
        sources += [source for missing in response.missing_hours for source in missing.sources]
    if isinstance(response, ManagerIssuesResponse):
        sources += [issue.source for issue in response.manager_issues]
    if isinstance(response, ChangeEvidence):
        sources.append(response.movement.source)
        sources += _sides(response.change) if response.change else []
        sources += [response.continuity.source] if response.continuity else []
    if isinstance(response, RecordHistory):
        sources += [event.source for event in response.events]
    return sources


def _one_of_each_kind_first(findings: list[DataQualityFinding]) -> list[DataQualityFinding]:
    """Most severe first, but the first finding of each kind before the second of any kind.

    Hundreds of findings of one kind must not hide the only findings of another, such as the
    missing hours next to directory exceptions.
    """
    seen: dict[object, int] = {}
    ranked = []
    for finding in sorted(findings, key=lambda f: _rank(f.severity)):
        tier = min(seen.get(finding.issue_type, 0), 1)
        seen[finding.issue_type] = seen.get(finding.issue_type, 0) + 1
        ranked.append((tier, _rank(finding.severity), len(ranked), finding))
    return [finding for *_, finding in sorted(ranked, key=lambda entry: entry[:3])]


def _rank(severity: IssueSeverity) -> int:
    return list(IssueSeverity).index(severity)


def _actions(findings: Sequence[DataQualityFinding]) -> list[RecommendedAction]:
    """One entry per distinct action, in the order of the findings: most severe first."""
    grouped: dict[str, list[DataQualityFinding]] = {}
    for finding in findings:
        if finding.recommended_action:
            grouped.setdefault(finding.recommended_action, []).append(finding)
    actions = []
    for priority, (action, causes) in enumerate(grouped.items(), start=1):
        people = {finding.affected_entity.employee_id for finding in causes}
        references = [r for finding in causes for r in finding.evidence_references]
        actions.append(
            RecommendedAction(
                priority=priority,
                action=action,
                employee_id=people.pop() if len(people) == 1 else None,
                evidence_ids=list(dict.fromkeys(references)),
            )
        )
    return actions


def _summarize(report: DataQualityReport) -> str:
    sentences = []
    if totals := report.synchronization:
        sentences.append(
            f"Directory synchronization completed on {totals.completed_on}: {totals.added} added, "
            f"{totals.removed} removed, {totals.modified} modified, {totals.unchanged} unchanged"
        )
    elif len(report.movements) == 1:
        sentences.append(report.movements[0].explanation)
    elif report.movements:
        sentences.append(f"{len(report.movements)} employee movements are recorded")
    if report.history:
        sentences.append(f"{len(report.history.entries)} events are recorded for this record")
    issues = [f for f in report.findings if f.severity is not IssueSeverity.INFO]
    if issues:
        verb = "issue requires" if len(issues) == 1 else "issues require"
        sentences.append(f"{len(issues)} {verb} attention")
    elif report.synchronization or report.movements:
        sentences.append("No issue was found in these results")
    return ". ".join(sentences)
