"""Deterministic course ranking. Every point and every exclusion can be explained.

Hard constraints are applied first and never relaxed; the score only orders what is left.
Explanations are written here and never quote catalogue text, which is untrusted.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from app.core.text import normalize_text
from app.schemas.agent import LearningConstraints
from app.schemas.compliance import SourceReference
from app.schemas.learning import (
    AccessStatus,
    ApprovalPolicy,
    CatalogueCourse,
    CatalogueResponse,
    CertificationState,
    CourseRecommendation,
    LearningContext,
    LearningProfile,
    LearningStatus,
    RankingWeights,
    ScoreComponent,
)

Identity = tuple[str, str]
Cite = Callable[[SourceReference], str]

# How much of the goal criterion a match is worth, by where it is found.
_TITLE_OR_SKILL, _CATEGORY, _DESCRIPTION = 1.0, 0.8, 0.6
# The goal itself counts more than a synonym proposed by the planner.
_SYNONYM = 0.8
_ACCESS_SHARE = {AccessStatus.ACTIVE: 1.0, AccessStatus.UNKNOWN: 0.5, AccessStatus.INACTIVE: 0.0}
_ACCESS_NOTES = {
    AccessStatus.ACTIVE: "an active entitlement to its platform is recorded",
    AccessStatus.UNKNOWN: "access to its platform is not confirmed",
    AccessStatus.INACTIVE: "access to its platform is inactive",
}
_WORD = re.compile(r"[^\W_]+")
_TERM_SEPARATOR = re.compile(r"[(),;/&]|\b(?:and|or|et|ou|und|oder|y|e)\b")
_FILLER = frozenset(
    "with using avec com a an the of in on to for about my i want learn course courses "
    "training trainings free "
    "basic basics introduction "
    "un une le la les l de des du d en au aux pour sur dans je veux apprendre cours formation "
    "formations gratuit gratuite gratuits gratuites base bases notions "
    "um uma o os as do da dos das em no na para sobre quero aprender curso cursos formacao "
    "formacoes gratuito gratuita gratuitos gratuitas nocoes introducao "
    "base nocoe formacoe basic".split()
)
_ROUNDING = 1e-9


# Groups of words for the same subject, in any language.
Synonyms = Sequence[Sequence[str]]


@dataclass(frozen=True)
class _Term:
    words: frozenset[str]
    weight: float


@dataclass(frozen=True)
class _Gap:
    """Recorded need for a course, such as an incomplete assignment."""

    share: float
    explanation: str
    source: SourceReference


@dataclass
class _Learner:
    """What is recorded about the employee. Everything is unknown for a catalogue search."""

    profile: LearningProfile | None = None
    completed: set[Identity] = field(default_factory=set)
    gaps: dict[Identity, _Gap] = field(default_factory=dict)
    has_gap_data: bool = False
    access: dict[str, tuple[AccessStatus, SourceReference | None]] = field(default_factory=dict)

    @classmethod
    def from_context(cls, context: LearningContext) -> "_Learner":
        modules = [m for path in context.paths for m in path.modules]
        learner = cls(
            profile=context.profile,
            completed={r.identity for r in context.records if r.status is LearningStatus.COMPLETED}
            | {item.identity for item in [*context.assignments, *modules] if item.completed},
            has_gap_data=bool(context.assignments or modules or context.certifications),
            access={normalize_text(a.provider): (a.status, a.source) for a in context.access},
        )
        for assignment in context.assignments:
            learner._add_gap(assignment.identity, assignment.mandatory, "assigned", assignment)
        for module in modules:
            learner._add_gap(module.identity, module.mandatory, "learning path module", module)
        courses = {course.course_id: course for course in context.courses}
        for certification in context.certifications:
            course = courses.get(certification.renewal_course_id or "")
            due = certification.state in (CertificationState.EXPIRING, CertificationState.EXPIRED)
            if course and due and certification.superseded_by is None:
                learner._add_gap(course.identity, True, "certification renewal", certification)
        return learner

    def _add_gap(self, identity: Identity, strong: bool, kind: str, record: object) -> None:
        if identity in self.completed:
            return
        text = f"it is an incomplete {'mandatory' if strong else 'optional'} {kind}"
        if kind == "assigned":
            text = f"it is assigned as {'mandatory' if strong else 'optional'} and not completed"
        elif kind == "certification renewal":
            text = "it renews a certification that expired or expires soon"
        gap = _Gap(1.0 if strong else 0.5, text, record.source)
        current = self.gaps.get(identity)
        if current is None or gap.share > current.share:
            self.gaps[identity] = gap

    def access_to(self, provider: str) -> tuple[AccessStatus, SourceReference | None]:
        # A missing entitlement is unknown, whatever learning activity exists.
        return self.access.get(normalize_text(provider), (AccessStatus.UNKNOWN, None))


@dataclass(frozen=True)
class _Scored:
    course: CatalogueCourse
    score: float
    components: list[ScoreComponent]
    sources: list[SourceReference]


@dataclass
class Advice:
    """Courses in the order to take them, and why the others were left out."""

    courses: list[CourseRecommendation]
    considered: int
    excluded: Counter[str]
    limitations: list[str]


@lru_cache
def load_synonyms(file: Path) -> Synonyms:
    """Read the configured groups; a malformed file is refused."""
    groups = TypeAdapter(list[list[str]]).validate_json(file.read_bytes())
    if any(len(group) < 2 or not all(_split(text, 1.0) for text in group) for group in groups):
        raise ValueError("each synonym group needs at least two terms with a meaning")
    return groups


def search_terms(constraints: LearningConstraints, synonyms: Synonyms) -> list[str]:
    """Goal and keywords with their equivalents, for the catalogue search of the backend."""
    terms = [t for t in (constraints.learning_goal, *constraints.keywords) if t]
    for term in list(terms):
        words = _meaning(term)
        for group in synonyms:
            if any(_meaning(text) <= words for text in group):
                terms += group
    unique: dict[str, str] = {}
    for term in terms:
        unique.setdefault(normalize_text(term), term)
    return list(unique.values())


def goal_from_titles(
    titles: Sequence[str], courses: Iterable[CatalogueCourse]
) -> dict[str, object]:
    """Goal made of required trainings: each title as a whole, then the skills recorded for it.

    The skills come from the catalogue entry with the same title, even if it is inactive.
    """
    wanted = {normalize_text(title) for title in titles}
    skills = [s for c in courses if normalize_text(c.title) in wanted for s in c.skills]
    # A title such as "Health and Safety" is one subject, not two.
    subjects = [_TERM_SEPARATOR.sub(" ", normalize_text(title)) for title in titles]
    return {"learning_goal": "; ".join(subjects), "keywords": list(dict.fromkeys(skills))}


def related_courses(
    title: str, courses: Sequence[CatalogueCourse], synonyms: Synonyms
) -> set[str]:
    """Identifiers of the courses about the subject of a required training."""
    goal = LearningConstraints.model_construct(**goal_from_titles([title], courses))
    scorer = _Scorer(goal, RankingWeights(), _Learner(), synonyms)
    return {course.course_id for course in courses if scorer.concerns(course)}


def recommend(
    catalogue: CatalogueResponse,
    constraints: LearningConstraints,
    weights: RankingWeights,
    cite: Cite,
    *,
    synonyms: Synonyms = (),
    as_plan: bool = True,
) -> Advice:
    """Rank the eligible courses. In a plan, limits also apply to the total.

    Personal criteria are used when `catalogue` is a LearningContext.
    """
    learner = (
        _Learner.from_context(catalogue)
        if isinstance(catalogue, LearningContext)
        else _Learner()
    )
    excluded: Counter[str] = Counter()
    eligible = _eligible(catalogue.courses, constraints, learner, excluded)
    has_target_roles = any(course.target_roles for course in catalogue.courses)
    scorer = _Scorer(constraints, weights, learner, synonyms, has_target_roles)
    ranked = sorted(
        (scorer.score(course) for course in eligible),
        key=lambda s: (-s.score, s.course.duration_hours or 0, s.course.course_id),
    )
    relevant = [s for s in ranked if scorer.is_relevant(s)]
    if dropped := len(ranked) - len(relevant):
        excluded["not related to the learning goal"] += dropped

    identities = {course.course_id: course.identity for course in catalogue.courses}
    if as_plan:
        selected = _fit_plan(relevant, ranked, constraints, learner, identities, excluded)
    else:
        selected = relevant[: constraints.max_results]
    in_plan = {s.course.identity for s in selected}

    limitations = scorer.limitations()
    if catalogue.truncated:
        limitations.append("The backend returned only a part of the catalogue")
    return Advice(
        courses=[
            _describe(
                s,
                learner,
                catalogue.approval_policy,
                identities,
                in_plan,
                cite,
                is_support=not scorer.is_relevant(s),
            )
            for s in selected
        ],
        considered=len(catalogue.courses),
        excluded=excluded,
        limitations=limitations,
    )


def _eligible(
    courses: Iterable[CatalogueCourse],
    constraints: LearningConstraints,
    learner: _Learner,
    excluded: Counter[str],
) -> list[CatalogueCourse]:
    kept: dict[Identity, CatalogueCourse] = {}
    for course in sorted(courses, key=_preference):
        reason = _violation(course, constraints, learner)
        if reason is None and course.identity in kept:
            reason = "duplicate content"
        if reason:
            excluded[reason] += 1
        else:
            kept[course.identity] = course
    return list(kept.values())


def _preference(course: CatalogueCourse) -> tuple[int, str]:
    """Among duplicates, keep the entry with the most metadata."""
    missing = [course.duration_hours, course.cost_eur, course.category, course.external_url]
    return missing.count(None), course.course_id


def _violation(
    course: CatalogueCourse, constraints: LearningConstraints, learner: _Learner
) -> str | None:
    """First hard constraint the course breaks. Unknown values cannot satisfy a limit."""
    hours, cost = course.duration_hours, course.cost_eur
    wanted = constraints.preferred_provider
    if not course.active:
        return "no longer active"
    if constraints.exclude_completed and course.identity in learner.completed:
        return "already completed"
    if wanted and not _same_provider(wanted, course.provider):
        return "from another provider"
    if constraints.free_only and cost != 0:
        return "not free" if cost else "without a known cost"
    if constraints.max_cost_eur is not None:
        if cost is None:
            return "without a known cost"
        if cost > constraints.max_cost_eur + _ROUNDING:
            return "over the cost limit"
    if constraints.max_duration_hours is not None:
        if hours is None:
            return "without a known duration"
        if hours > constraints.max_duration_hours + _ROUNDING:
            return "over the duration limit"
    return None


def _same_provider(wanted: str, provider: str) -> bool:
    """"LinkedIn Learning" is the provider LINKEDIN."""
    a, b = _words(wanted), _words(provider)
    return bool(a and b) and (a <= b or b <= a)


class _Scorer:
    def __init__(
        self,
        constraints: LearningConstraints,
        weights: RankingWeights,
        learner: _Learner,
        synonyms: Synonyms,
        has_target_roles: bool = True,
    ) -> None:
        self._constraints = constraints
        self._weights = weights
        self._learner = learner
        profile = learner.profile
        self._roles: set[frozenset[str]] = set()
        self._skills: set[frozenset[str]] = set()
        if profile:
            # A professional profile says which courses are intended for it, not which
            # skills the person has: missing skills stay unknown.
            titles = [profile.role or "", profile.job_title or "", profile.profile or ""]
            skills = [*(profile.hard_skills or []), *(profile.soft_skills or [])]
            self._roles = {words for title in titles if (words := _words(title))}
            self._skills = {words for skill in skills if (words := _words(skill))}
        terms = _goal_terms(constraints, self._skills, self._roles)
        # Target roles are optional: without any, the role says nothing about the courses.
        self._role_is_comparable = bool(self._roles) and has_target_roles
        self._terms = _with_equivalents(terms, synonyms)

    def is_relevant(self, scored: _Scored) -> bool:
        """With a stated goal, unrelated courses are not recommended to fill the plan."""
        return not self._terms or self.concerns(scored.course)

    def concerns(self, course: CatalogueCourse) -> bool:
        return self._goal_share(course)[0] > 0

    def limitations(self) -> list[str]:
        notes = []
        if not self._terms:
            notes.append("No learning goal was given, so relevance was not scored")
        if not self._roles and not self._skills:
            notes.append("No role or skill is recorded, so they were not used in the ranking")
        elif self._roles and not self._role_is_comparable:
            notes.append("The catalogue names no target roles, so the role was not used")
        if self._learner.profile and not self._learner.has_gap_data:
            notes.append("No assignment, learning path or certification shows a learning gap")
        return notes

    def score(self, course: CatalogueCourse) -> _Scored:
        weights = self._weights
        sources = [course.source]
        shares = [
            ("GOAL_RELEVANCE", weights.goal_relevance, self._goal(course)),
            ("ROLE_AND_SKILLS", weights.role_skill_relevance, self._role_skills(course, sources)),
            ("LEARNING_GAP", weights.learning_gap, self._gap(course, sources)),
            ("PLATFORM_ACCESS", weights.platform_access, self._access(course, sources)),
            ("DURATION", weights.duration, self._duration(course)),
            ("COST", weights.cost, self._cost(course)),
        ]
        components = [
            ScoreComponent(
                criterion=name,
                weight=weight,
                points=None if share is None else round(weight * share, 2),
                explanation=explanation,
            )
            for name, weight, (share, explanation) in shares
        ]
        # A criterion is unavailable for every course alike, so scores stay comparable.
        available = sum(weight for _, weight, (share, _) in shares if share is not None)
        earned = sum(weight * share for _, weight, (share, _) in shares if share is not None)
        score = round(100 * earned / available, 2) if available else 0.0
        return _Scored(course, score, components, sources)

    def _goal(self, course: CatalogueCourse) -> tuple[float | None, str]:
        if not self._terms:
            return None, "not evaluated: no learning goal was given"
        share, place = self._goal_share(course)
        if not share:
            return 0.0, "nothing in the catalogue entry matches the learning goal"
        return share, f"the learning goal appears in its {place}"

    def _goal_share(self, course: CatalogueCourse) -> tuple[float, str]:
        places = [
            (_TITLE_OR_SKILL, "title", [_words(course.title)]),
            (_TITLE_OR_SKILL, "skills", [_words(skill) for skill in course.skills]),
            (_CATEGORY, "category", [_words(course.category or "")]),
            (_DESCRIPTION, "description", [_words(course.description or "")]),
        ]
        best = (0.0, "")
        for strength, place, texts in places:
            for term in self._terms:
                share = strength * term.weight
                if share > best[0] and any(term.words <= text for text in texts):
                    best = (share, place)
        return best

    def _role_skills(
        self, course: CatalogueCourse, sources: list[SourceReference]
    ) -> tuple[float | None, str]:
        if not self._roles and not self._skills:
            return None, "not evaluated: no role or skill is recorded"
        if not self._role_is_comparable and not self._skills:
            return None, "not evaluated: the catalogue names no target roles"
        shares, reasons = [], []
        if self._role_is_comparable:
            matches = any(_words(role) in self._roles for role in course.target_roles)
            shares.append(float(matches))
            reasons += ["it is intended for the recorded role or profile"] if matches else []
        if self._skills:
            taught = [_words(skill) for skill in course.skills]
            matches = any(skill in taught for skill in self._skills)
            shares.append(float(matches))
            reasons += ["it builds on a recorded skill"] if matches else []
        if not reasons:
            return 0.0, "no link with the recorded role or skills"
        sources.append(self._learner.profile.source)
        return sum(shares) / len(shares), " and ".join(reasons)

    def _gap(
        self, course: CatalogueCourse, sources: list[SourceReference]
    ) -> tuple[float | None, str]:
        if not self._learner.has_gap_data:
            return None, "not evaluated: no assignment, path or certification is known"
        gap = self._learner.gaps.get(course.identity)
        if gap is None:
            return 0.0, "no recorded learning gap concerns it"
        sources.append(gap.source)
        return gap.share, gap.explanation

    def _access(
        self, course: CatalogueCourse, sources: list[SourceReference]
    ) -> tuple[float | None, str]:
        if self._learner.profile is None:
            return None, "not evaluated: the search is not about an employee"
        status, source = self._learner.access_to(course.provider)
        if source:
            sources.append(source)
        return _ACCESS_SHARE[status], _ACCESS_NOTES[status]

    def _duration(self, course: CatalogueCourse) -> tuple[float | None, str]:
        limit = self._constraints.max_duration_hours
        if limit is None or course.duration_hours is None:
            return None, "not evaluated: no time limit was given"
        hours = course.duration_hours
        return 1 - hours / (2 * limit), f"it uses {hours:g} of {limit:g} hours"

    def _cost(self, course: CatalogueCourse) -> tuple[float, str]:
        cost, limit = course.cost_eur, self._constraints.max_cost_eur
        if cost is None:
            return 0.0, "its cost is unknown"
        if cost == 0:
            return 1.0, "it is free"
        if limit:
            return 1 - cost / (2 * limit), f"it costs {cost:g} of {limit:g} EUR"
        return 0.5, "it is paid"


def _goal_terms(
    constraints: LearningConstraints, skills: set[frozenset[str]], roles: set[frozenset[str]]
) -> list[_Term]:
    goal = _split(constraints.learning_goal or "", 1.0)
    if not goal:
        return [term for keyword in constraints.keywords for term in _split(keyword, 1.0)]
    # What the employee already does is background, not the goal.
    stated = {term.words for term in goal}
    synonyms = [t for keyword in constraints.keywords for t in _split(keyword, _SYNONYM)]
    return goal + [
        term
        for term in synonyms
        if term.words in stated
        or term.words not in skills
        and not any(term.words <= role for role in roles)
    ]


def _with_equivalents(terms: Sequence[_Term], synonyms: Synonyms) -> list[_Term]:
    """Add each term in the other words of its groups, such as its translations."""
    found = {}
    for term in terms:
        variants = {term.words}
        for group in synonyms:
            meanings = {_meaning(text) for text in group}
            for known in meanings:
                if known <= term.words:
                    variants |= {(term.words - known) | other for other in meanings}
        for words in variants:
            found[words] = max(found.get(words, 0.0), term.weight)
    return [_Term(words, weight) for words, weight in found.items()]


def _meaning(text: str) -> frozenset[str]:
    return _words(text) - _FILLER


def _split(text: str, weight: float) -> list[_Term]:
    parts = (_meaning(part) for part in _TERM_SEPARATOR.split(normalize_text(text)))
    return [_Term(words, weight) for words in parts if words]


def _words(text: str) -> frozenset[str]:
    """Comparable words; plurals match their singular."""
    words = _WORD.findall(normalize_text(text))
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words)


def _fit_plan(
    relevant: Sequence[_Scored],
    eligible: Sequence[_Scored],
    constraints: LearningConstraints,
    learner: _Learner,
    identities: dict[str, Identity],
    excluded: Counter[str],
) -> list[_Scored]:
    """Best courses first, each with the prerequisites it needs, within the total limits."""
    available = {s.course.identity: s for s in eligible}
    plan: dict[Identity, _Scored] = {}

    def bundle(scored: _Scored, seen: set[Identity]) -> list[_Scored]:
        """The course after its missing prerequisites. `seen` stops circular data."""
        seen.add(scored.course.identity)
        needed = []
        for course_id in scored.course.prerequisites:
            identity = identities.get(course_id)
            if identity in learner.completed or identity in seen or identity in plan:
                continue
            if identity in available:
                needed += bundle(available[identity], seen)
        return [*needed, scored]

    for candidate in relevant:
        if len(plan) >= constraints.max_results:
            break
        if candidate.course.identity in plan:
            continue
        added = bundle(candidate, set())
        if len(plan) + len(added) > constraints.max_results:
            continue
        if not _fits([*plan.values(), *added], constraints):
            excluded["not fitting in the remaining time or budget"] += 1
            continue
        plan.update((s.course.identity, s) for s in added)
    return list(plan.values())


def _fits(courses: Sequence[_Scored], constraints: LearningConstraints) -> bool:
    if constraints.limits_per_course:
        return True
    hours = sum(s.course.duration_hours or 0 for s in courses)
    cost = sum(s.course.cost_eur or 0 for s in courses)
    limits = [(hours, constraints.max_duration_hours), (cost, constraints.max_cost_eur)]
    return all(limit is None or total <= limit + _ROUNDING for total, limit in limits)


def _describe(
    scored: _Scored,
    learner: _Learner,
    policy: ApprovalPolicy,
    identities: dict[str, Identity],
    in_plan: set[Identity],
    cite: Cite,
    *,
    is_support: bool,
) -> CourseRecommendation:
    course = scored.course
    access, _ = learner.access_to(course.provider)
    unmet = [p for p in course.prerequisites if identities.get(p) not in learner.completed]
    limitations = []
    if course.duration_hours is None:
        limitations.append("The catalogue gives no duration")
    if course.cost_eur is None:
        limitations.append("The catalogue gives no cost, so the approval need is unknown")
    if learner.profile and access is not AccessStatus.ACTIVE:
        limitations.append(f"{_ACCESS_NOTES[access].capitalize()}: confirm it before starting")
    if any(identities.get(p) not in in_plan for p in unmet):
        limitations.append("A prerequisite is neither completed nor part of this answer")
    url = _safe_url(course.external_url)
    if course.external_url and url is None:
        limitations.append("The link of the catalogue is not a web address and was left out")

    needs_approval = None if course.cost_eur is None else course.cost_eur > 0
    sources = [*scored.sources, *([policy.source] if needs_approval is not None else [])]
    doubts = {_ACCESS_NOTES[AccessStatus.UNKNOWN], _ACCESS_NOTES[AccessStatus.INACTIVE]}
    reasons = [c.explanation for c in scored.components if c.points]
    reasons = [reason for reason in reasons if reason not in doubts]
    if is_support:
        reasons.insert(0, "it is a prerequisite of another course of the plan")
    return CourseRecommendation(
        course_id=course.course_id,
        title=course.title,
        provider=course.provider,
        duration_hours=course.duration_hours,
        cost_eur=course.cost_eur,
        platform_access=access,
        relevance_score=scored.score,
        score_breakdown=scored.components,
        recommendation_reason=f"Recommended because {', '.join(reasons)}"
        if reasons
        else "Eligible, but no criterion supports it",
        approval_required=needs_approval,
        approval_steps=policy.paid_training_steps if needs_approval else [],
        external_url=url,
        unmet_prerequisites=unmet,
        evidence_references=list(dict.fromkeys(cite(source) for source in sources)),
        limitations=limitations,
    )


def _safe_url(url: str | None) -> str | None:
    """Only web links: catalogue text must not be able to run a script when clicked."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    return url.strip() if parts.scheme in ("http", "https") and parts.netloc else None
