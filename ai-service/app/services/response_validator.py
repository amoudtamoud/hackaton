"""Deterministic check of the model's draft against the facts of the request.

Every text cites facts. Figures, dates, names and identifiers must come from those facts and
stand next to the right subject. A finding or suggestion that fails is replaced by the sentence
code writes for its facts; an answer that fails is replaced as a whole. No model is called.
"""

import logging
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from app.core.language import Language, is_written_in
from app.core.question_words import KNOWN
from app.core.text import normalize_text
from app.schemas.agent import FactType
from app.schemas.chat import (
    ActionType,
    ChatAnswer,
    DraftRecommendation,
    DraftStatement,
    FallbackReason,
    GenerationMode,
    IssueCode,
    KeyFinding,
    SuggestedAction,
    SynthesisDraft,
    ValidationOutcome,
    ValidationReport,
)
from app.schemas.consolidation import ConsolidatedFinding
from app.services.response_templates import (
    MONTHS,
    follow_ups,
    format_date,
    format_value,
    readable,
)
from app.services.synthesis_service import (
    MAX_ACTIONS,
    MAX_KEY_FINDINGS,
    NEEDS_CONFIRMATION,
    Briefing,
    allowed_actions,
    by_importance,
    compose,
    conflicting_facts,
    is_alternative_course,
    key_finding,
    limitation_texts,
    relevant_notes,
    suggest,
    target_of,
)

logger = logging.getLogger(__name__)

I = IssueCode  # noqa: E741
T = FactType

# --- What a figure counts ---------------------------------------------------------------------

# On text without accents or capitals. Approvals first: they are also requests.
_KIND_NOUNS = {
    "APPROVAL": r"approvals?|approved (?:[a-z]+ ){0,2}?requests?|requests? (?:were |have been |are "
    r"|was )?approved|demandes? (?:de formation )?approuvees?|pedidos? (?:de formacao )?aprovados?",
    "REQUEST": r"requests?|demandes?|pedidos?",
    "EMPLOYEE": r"employees?|employes?|people|persons?|staff|colleagues?|learners?|workers?"
    r"|salaries|personnes?|collaborat(?:eurs?|rices?|ores?)|colaboradores?|pessoas?"
    r"|funcionarios?|trabalhadores?",
    "OBLIGATION": r"obligations?|assignments?|trainings?|certifications?|deadlines?|formations?"
    r"|obrigac(?:oes|ao)|formac(?:oes|ao)|certificac(?:oes|ao)",
    "MODULE": r"modules?|modulos?",
    "COURSE": r"courses?|cours|cursos?",
    "PARTICIPATION": r"participations?|enrol?ments?|inscriptions?|participac(?:oes|ao)|attempts?"
    r"|tentatives?|tentativas?",
    "ISSUE": r"issues?|exceptions?|anomal(?:y|ies|ie|ias?)|problems?|errors?|erreurs?|problemes?"
    r"|erros?|problemas?|discrepanc(?:y|ies)",
    "CHANGE": r"changes?|modifications?|changements?|alterac(?:oes|ao)|movements?|mouvements?"
    r"|movimentos?",
    "UNIT": r"(?:business )?units?|unites?|unidades?|departments?",
    "HOURS": r"hours?|heures?|horas?",
    "RECORD": r"records?|enregistrements?|registos?|rows?",
}
_NOUN = "|".join(f"(?P<{kind}>{nouns})" for kind, nouns in _KIND_NOUNS.items())
# Facts of each kind, for severities and counts.
_KIND_TYPES = {
    "ISSUE": {FactType.DATA_QUALITY_ISSUE},
    "CHANGE": {FactType.DATA_QUALITY_ISSUE, FactType.EMPLOYEE_MOVEMENT},
    "OBLIGATION": {FactType.OBLIGATION, FactType.MANDATORY_ITEM, FactType.CERTIFICATION},
    "COURSE": {FactType.COURSE_RECOMMENDATION},
}
_TYPE_KINDS = {
    FactType.OBLIGATION: "OBLIGATION",
    FactType.MANDATORY_ITEM: "OBLIGATION",
    FactType.CERTIFICATION: "OBLIGATION",
    FactType.COURSE_RECOMMENDATION: "COURSE",
    FactType.DATA_QUALITY_ISSUE: "ISSUE",
    FactType.EMPLOYEE_MOVEMENT: "CHANGE",
    FactType.LEARNING_RECORD: "PARTICIPATION",
}
_CHANGES = {"DIRECTORY_CHANGE", "PIFOR_CHANGE"}
# What the value of a metric counts, and what its rate divides.
_METRIC_KINDS = {
    "TRAINING_REQUESTS": "REQUEST",
    "PENDING_REQUESTS": "REQUEST",
    "REJECTED_REQUESTS": "REQUEST",
    "APPROVED_REQUESTS": "APPROVAL",
    "IMPLEMENTED_TRAININGS": "APPROVAL",
    "APPROVED_WITHOUT_QUALIFYING_ACTIVITY": "APPROVAL",
    "APPROVED_WITHOUT_LINKED_ACTIVITY": "APPROVAL",
    "IMPLEMENTATION_RATE": "APPROVAL",
    "STATUS_COMPLETED": "PARTICIPATION",
    "STATUS_NOT_COMPLETED": "PARTICIPATION",
    "STATUS_IN_PROGRESS": "PARTICIPATION",
    "STATUS_NOT_STARTED": "PARTICIPATION",
    "INDIVIDUAL_PARTICIPATIONS": "PARTICIPATION",
    "REPEATED_ATTEMPTS": "PARTICIPATION",
    "DISTINCT_COURSES": "COURSE",
    "ACTIVE_EMPLOYEES": "EMPLOYEE",
    "EMPLOYEES_WITHOUT_ACTIVITY": "EMPLOYEE",
    "UNRESOLVED_EMPLOYEES": "EMPLOYEE",
    "EMPLOYEE_COMPLIANCE_RATE": "EMPLOYEE",
    "TRAINING_COMPLIANCE_RATE": "OBLIGATION",
    "OBLIGATION_COMPLIANCE_RATE": "OBLIGATION",
    "RECORDS_MISSING_HOURS": "RECORD",
    "TOTAL_TRAINING_HOURS": "HOURS",
    "AVERAGE_TRAINING_HOURS": "HOURS",
}
# What a percentage measures.
_RATE_WORDS = {
    "COMPLIANCE": re.compile(r"complian\w*|conformi\w*|cumplimiento"),
    "PROGRESS": re.compile(
        r"progress\w*|complet\w*|implement\w*|realis\w*|conclu\w*|termin\w*|progres\w*"
    ),
}
_ORGANIZATION = re.compile(
    r"\b(?:compan\w*|organi[sz]ation\w*|enterprise|entreprise|organisation|empresa|organizacao)\b"
)
_MANDATORY = re.compile(r"\b(?:mandatory|required|compulsory|obligatoires?|obrigatori[oa]s?)\b")
# "Mandatory" in these qualifies the obligation, not a course.
_MANDATORY_ITEM = re.compile(
    r"\b(?:mandatory|required|compulsory) (?:training|obligation|assignment)s?\b"
    r"|\b(?:formations?|obligations?) obligatoires?\b|\bformac(?:oes|ao) obrigatorias?\b"
)
_OPTIONAL = re.compile(r"\b(?:optional|facultati\w*|opciona\w*)\b")


def _rate_kind(fact: ConsolidatedFinding) -> str | None:
    if (fact.metric or "").endswith("COMPLIANCE_RATE") or (
        fact.finding_type is FactType.COMPLIANCE_SUMMARY
    ):
        return "COMPLIANCE"
    if fact.finding_type is FactType.LEARNING_PATH or fact.metric == "IMPLEMENTATION_RATE":
        return "PROGRESS"
    return None


def _kind_of(fact: ConsolidatedFinding) -> str | None:
    """What a fact is one of, when counted."""
    if fact.category in _CHANGES:
        return "CHANGE"
    if fact.finding_type is FactType.METRIC and fact.category == "BUSINESS_UNIT_DIFFERENCE":
        return "UNIT"
    return _TYPE_KINDS.get(fact.finding_type)


# --- Reading figures -------------------------------------------------------------------------

_MONTH_NUMBERS = {
    normalize_text(name): number
    for names in MONTHS.values()
    for number, name in enumerate(names, 1)
}
_MONTH = "|".join(sorted(_MONTH_NUMBERS, key=len, reverse=True))
# On text without accents or capitals.
_DATES = [
    re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b"),
    re.compile(r"\b(?P<d>\d{1,2})/(?P<m>\d{1,2})/(?P<y>\d{4})\b"),
    re.compile(
        rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th|er|o)?(?: de| of)? (?P<n>{_MONTH})\b"
        r"(?:,?(?: de)? (?P<y>\d{4})\b)?"
    ),
    re.compile(rf"\b(?P<n>{_MONTH}) (?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (?P<y>\d{{4}})\b)?"),
    re.compile(rf"\b(?P<n>{_MONTH})(?: de)? (?P<y>\d{{4}})\b"),
]
_NUMBER = r"\d+(?:[.,]\d+)*"
_POINTS = re.compile(
    rf"{_NUMBER} ?(?:%|percent|per cent)?-? ?(?:percentage points?|points? de pourcentage"
    r"|pontos? percentua(?:l|is)|points?\b|pp\b)"
)
_PERCENT = re.compile(rf"({_NUMBER}) ?(?:%|percent\b|per cent\b|pour ?cent\b|por cento\b)")
_PAIR = re.compile(
    rf"\b({_NUMBER}) (?:out of|of(?: the)?|sur(?: les)?|em|de|dos|das) ({_NUMBER})\b"
)
_AMONG = re.compile(r"\b(\d+) [^.\d]*?among (\d+)\b")
_PLAIN = re.compile(rf"(?<![\w.,]){_NUMBER}(?![\w])")
# "One" is left out: it is also an article or a pronoun.
_NUMBER_WORDS = {
    word: value
    for words in (
        "two three four five six seven eight nine ten eleven twelve",
        "deux trois quatre cinq six sept huit neuf dix onze douze",
        "dois tres quatro cinco seis sete oito nove dez onze doze",
    )
    for value, word in enumerate(words.split(), 2)
} | {"duas": 2}
_WORD_NUMBER = re.compile(rf"\b({'|'.join(_NUMBER_WORDS)})\b")
# A number, up to two words, then what it counts.
_QUANTITY = re.compile(
    rf"(?<![\w.,])(?P<n>{_NUMBER}|{'|'.join(_NUMBER_WORDS)})\s+(?:[a-z-]+\s+){{0,2}}?(?:{_NOUN})\b"
)


def _quantities(text: str) -> list[tuple[set[float], str]]:
    """Numbers of a normalized text with what they count."""
    found = []
    for match in _QUANTITY.finditer(text):
        number = match["n"]
        values = {float(_NUMBER_WORDS[number])} if number in _NUMBER_WORDS else _value(number)
        kind = next(k for k in _KIND_NOUNS if match[k])
        found.append((values, kind))
    return found


def _kind_after(words: str, position: int) -> str | None:
    """What the words right after a position are about, if one of the known kinds."""
    match = re.match(rf"\s*(?:[a-z]+\s+)??(?:{_NOUN})\b", words[position:])
    return next(k for k in _KIND_NOUNS if match[k]) if match else None

_FACT_REFERENCE = re.compile(
    r"\s*[(\[](?:(?:facts?|faits?|factos?)\s*)?[FSLC]\d+(?:\s*[,;&]\s*[FSLC]\d+)*[)\]]"
)
_PLACEHOLDER = re.compile(r"\{+\s*([FS]\d+)\.(\w+)\s*\}+")
_URL = re.compile(r"https?:|www\.|\.csv|@\w", re.I)
_IDENTIFIER = re.compile(r"\b(?=[\w-]*\d)[A-Za-z]\w*(?:-\w+)*\b")
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_QUOTED = re.compile(r"[\"“«]\s*([^\"”»]{4,}?)\s*[\"”»]")
_NAME = re.compile(r"[^\W\d_][\w'’]*(?:-\w+)*")


def _value(text: str) -> set[float]:
    """Both readings of "1,234". A wrong one can only match a fact with that very value."""
    readings = set()
    for candidate in (text.replace(",", "."), re.sub(r"[.,]", "", text)):
        try:
            readings.add(round(float(candidate), 4))
        except ValueError:
            continue
    return readings


@dataclass(frozen=True)
class _Figure:
    kind: str  # "percent", "pair", "date" or "number"
    values: frozenset[object]
    start: int


def _figures(text: str) -> tuple[list[_Figure], bool]:
    """Figures of a normalized text, and whether it states a difference of percentages."""
    found: list[_Figure] = []

    def take(pattern: re.Pattern[str], read) -> None:
        nonlocal text
        for match in pattern.finditer(text):
            kind, values = read(match)
            found.append(_Figure(kind, frozenset(values), match.start()))
        text = pattern.sub(lambda match: " " * len(match[0]), text)

    def read_date(match: re.Match[str]) -> tuple[str, list[object]]:
        parts = match.groupdict()
        month = _MONTH_NUMBERS[parts["n"]] if parts.get("n") else int(parts["m"])
        year, day = parts.get("y"), parts.get("d")
        return "date", [(int(year) if year else None, month, int(day) if day else None)]

    has_points = bool(_POINTS.search(text))
    for pattern in _DATES:
        take(pattern, read_date)
    take(_PERCENT, lambda m: ("percent", _value(m[1])))
    take(
        _PAIR,
        lambda m: ("pair", [(a, b) for a in _value(m[1]) for b in _value(m[2])]),
    )
    take(_PLAIN, lambda m: ("number", _value(m[0])))
    take(_WORD_NUMBER, lambda m: ("number", [float(_NUMBER_WORDS[m[1]])]))
    return sorted(found, key=lambda figure: figure.start), has_points


class _Figures:
    """What one fact allows a text to say."""

    def __init__(self, fact: ConsolidatedFinding) -> None:
        text = readable(fact.statement)
        # A title can contain figures; they say nothing about the situation.
        for name in filter(None, (fact.subject, fact.category)):
            text = text.replace(name, " ")
        self.percents: set[float] = set()
        self.pairs: set[tuple[float, float]] = set()
        self.numbers: set[float] = set()
        self.dates: set[date] = {fact.due_date} if fact.due_date else set()
        # What a number counts, when the fact says it. Other numbers can count anything.
        self.kinds: dict[float, set[str]] = {}
        self.rate_kind = _rate_kind(fact)
        normalized = normalize_text(text)
        for values, kind in _quantities(normalized):
            for value in values:
                self.kinds.setdefault(value, set()).add(kind)
        metric_kind = _METRIC_KINDS.get(fact.metric or "")
        for figure in _figures(normalized)[0]:
            if figure.kind == "percent":
                self.percents |= figure.values
            elif figure.kind == "pair":
                self.pairs |= figure.values
                self.numbers |= {n for pair in figure.values for n in pair}
            elif figure.kind == "number":
                self.numbers |= figure.values
            else:
                self.dates |= {date(*v) for v in figure.values if None not in v}
        self.pairs |= {(float(a), float(b)) for a, b in _AMONG.findall(normalized)}
        if fact.unit == "PERCENT" and fact.value is not None:
            self.percents.add(round(fact.value, 4))
        elif fact.value is not None:
            self.numbers.add(round(fact.value, 4))
        if fact.display_value and fact.unit != "PERCENT":
            self.numbers |= {v for m in re.findall(_NUMBER, fact.display_value) for v in _value(m)}
        if fact.numerator is not None and fact.denominator is not None:
            self.pairs.add((fact.numerator, fact.denominator))
            self.numbers |= {fact.numerator, fact.denominator}
            for value in (fact.numerator, fact.denominator):
                if metric_kind:
                    self.kinds.setdefault(value, set()).add(metric_kind)
        if metric_kind and fact.unit != "PERCENT" and fact.value is not None:
            self.kinds.setdefault(round(fact.value, 4), set()).add(metric_kind)
        if interval := fact.reporting_interval:
            self.dates |= {interval.start_date, interval.end_date}

    def counts(self, values: set[float], kind: str) -> bool:
        """Whether one of the values can count things of this kind."""
        return any(
            value in self.numbers and (value not in self.kinds or kind in self.kinds[value])
            for value in values
        )

    def allows(self, figure: _Figure) -> bool:
        if figure.kind == "date":
            return any(_same_date(known, v) for known in self.dates for v in figure.values)
        known = {"percent": self.percents, "pair": self.pairs, "number": self.numbers}
        return not known[figure.kind].isdisjoint(figure.values)


def _same_date(known: date, stated: tuple[int | None, int, int | None]) -> bool:
    year, month, day = stated
    return known.month == month and year in (None, known.year) and day in (None, known.day)


# --- Wording ---------------------------------------------------------------------------------

# On text without accents, capitals or punctuation.
_NEGATIONS = {
    # "no" is "in the" in Portuguese, so the languages are kept apart.
    Language.ENGLISH: re.compile(r"\b(?:no|not|never|cannot|without|neither|nor|t|nothing)\b"),
    Language.FRENCH: re.compile(r"\b(?:ne|n|pas|aucune?|sans|jamais|ni|rien)\b"),
    Language.PORTUGUESE: re.compile(r"\b(?:nao|nenhuma?|sem|nunca|nem|nada)\b"),
}
# A negation further away belongs to another part of the sentence.
_NEGATION_DISTANCE = 8
_EXECUTED = re.compile(
    r"\b(?:(?:i|we)(?: have| ve| ll| will)? (?:just |already |now )?(?:sent|send|enrol\w*|regist"
    r"\w*|assign\w*|updated?|corrected?|created?|scheduled?|approved?|notified|notify|booked"
    r"|reminded)"
    r"|(?:has|have|was|were) (?:already |now )?(?:been )?(?:sent|enrolled|notified|booked|reminded"
    r"|scheduled)"
    r"|(?:j ai|nous avons|je vais|nous allons) (?:deja )?(?:envoy\w*|inscri\w*|corrig\w*|cre\w*"
    r"|planifi\w*|approuv\w*|notifi\w*|attribu\w*|mis a jour)"
    r"|(?:a|ont) (?:deja )?ete (?:envoye\w*|inscrit\w*|notifie\w*|planifie\w*|reserve\w*)"
    r"|enviei|enviamos|inscrevi|inscrevemos|atualizei|atualizamos|corrigi|corrigimos|aprovei"
    r"|agendei|notifiquei"
    r"|(?:foi|foram) (?:ja )?(?:enviad\w*|inscrit\w*|notificad\w*|agendad\w*|reservad\w*))\b"
)
_EQUIVALENCE = re.compile(
    r"\b(?:satisf\w*|fulfil\w*|equivalen\w*|counts? (?:as|toward"
    r"\w*)|meets? (?:the|your|this) (?:mandatory|requirement|obligation)"
    r"|rempli\w* (?:l|votre|cette) obligation|tient lieu"
    r"|valide\w* (?:l|votre|cette) obligation"
    r"|cumpr\w* (?:a|esta|essa|sua|a sua) obrigacao)\b"
)
# Never supported, whatever the course: no record contains such a rule.
_REPLACEMENT = re.compile(
    r"\b(?:replac\w*|substitut\w*|instead of|rempla\w*|au lieu de|a la place d\w*|substitu\w*"
    r"|em vez d\w*|no lugar d\w*)\b"
)
_TRAINING = (T.OBLIGATION, T.MANDATORY_ITEM, T.COURSE_RECOMMENDATION)
_TREND = re.compile(
    r"\b(?:trends?|year over year|year on year|(?:has|have|is|are) (?:been )?(?:increas|decreas"
    r"|declin|improv|grow|worsen|deteriorat|ris|fall)(?:ed|ing)|increased|decreased|declined"
    r"|improved|worsened|grew"
    r"|en hausse|en baisse|(?:a|ont) (?:augmente|diminue|progresse|baisse)\w*|tendances?"
    r"|s ameliore\w*|se degrade\w*"
    r"|tendencias?|aumentou|diminuiu|melhorou|piorou|cresceu|em (?:alta|queda|crescimento))\b"
)
_CAUSE = re.compile(
    r"\b(?:because of|caused by|due to(?! (?:expire|start|be))|owing to|root causes?|resulted from"
    r"|as a result of|stems? from|explained by|the reason (?:is|for)"
    r"|a cause d\w*|en raison d\w*|caus\w* par|du a|due a|s explique\w* par|provien\w* d\w*"
    r"|por causa d\w*|devido a\w*|causad\w* por|resulta d\w*|explica\w* (?:se )?(?:por|pel\w*))\b"
)
_ALL_GOOD = re.compile(
    r"\b(?:fully compliant|(?:everyone|everybody|all (?:\w+ ){0,3}(?:are|is)) compliant"
    r"|nothing is overdue|(?:no|not any) (?:\w+ ){0,3}overdue|not overdue|(?:is|are) up to date"
    r"|(?:tous|toutes) (?:\w+ ){0,3}conformes|entierement conformes?|(?:est|sont|etes) a jour"
    r"|(?:aucune?|pas de) (?:\w+ ){0,3}(?:en )?retard"
    r"|(?:todos|todas) (?:\w+ ){0,3}conformes|totalmente conformes?|(?:esta|estao) em dia"
    r"|(?:nenhuma?|sem) (?:\w+ ){0,3}(?:em )?atraso)\b"
)
# A severity, possibly with the number of findings that have it.
_LEVELS = {
    "CRITICAL": r"critical|critiques?|critic[ao]s?",
    "HIGH": r"high|elevee?s?|alt[ao]s?|elevad[ao]s?",
    "MEDIUM": r"medium|moyenne|medi[ao]s?",
    "LOW": r"low|faible|baix[ao]s?",
}
_SEVERITY = re.compile(
    r"(?:\b(?P<count>\d+|" + "|".join(_NUMBER_WORDS) + r") (?:\w+ ){0,3}?)?(?:"
    + "|".join(
        rf"(?P<{level}_A>\b(?:{words}) (?:severity|priority|urgency))"
        rf"|(?P<{level}_B>\b(?:gravite|severite|priorite|urgence|gravidade|severidade|prioridade"
        rf"|urgencia) (?:{words})\b)"
        for level, words in _LEVELS.items()
    )
    + ")"
)
_OVERDUE = re.compile(r"\b(?:overdue|past due|en retard|em atraso)\b")
# An overall figure next to the name of one group needs one of these words.
_OVERALL = re.compile(
    r"\b(?:overall|compan\w*|organi[sz]a\w*|global\w*|total\w*|all|average|general\w*|whole"
    r"|entreprise|ensemble|moyenne|tous|toutes|geral|empresa|conjunto|media|todos|todas)\b"
)

_GLOSSARY = KNOWN | frozenset(
    "ai hr rh kpi kpis id ids eur register mock it ok csv "
    "janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro "
    "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()
)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", normalize_text(text)))


# --- Checks ----------------------------------------------------------------------------------


class _Checker:
    """Checks texts against one briefing."""

    def __init__(self, briefing: Briefing, recommendations: int) -> None:
        self.briefing = briefing
        self.facts = {fact.finding_id: fact for fact in briefing.facts}
        self._recommendations = recommendations
        self._figures = {fact.finding_id: _Figures(fact) for fact in briefing.facts}
        self._conflicts = [conflicting_facts(briefing, c) for c in briefing.conflicts]

        # By normalized text. Longer names first, so that they win over their own parts.
        handles: dict[str, str] = {}
        for fact in briefing.facts:
            for name in (fact.subject, fact.employee_id):
                if name and len(name) > 2:
                    handles[normalize_text(name)] = name
        self._handles = sorted(handles, key=len, reverse=True)
        execution = briefing.execution
        identifiers = {
            *(f.category for f in briefing.facts if f.finding_type is T.COURSE_RECOMMENDATION),
            *(f.employee_id for f in briefing.facts),
        } - {None}
        people = {f.employee_id for f in briefing.facts if f.employee_id}
        people.add(execution.user_context.user_id)
        self._people = re.compile(
            "|".join(
                rf"\b{re.escape(prefix)}-\w+"
                for prefix in sorted({p.split("-")[0] for p in people if "-" in p})
            )
            or r"(?!)",
            re.I,
        )
        sources = [
            *(fact.statement for fact in briefing.facts),
            *(fact.subject or "" for fact in briefing.facts),
            *(note.source for note in briefing.notes),
            *identifiers,
        ]
        self._corpus = _words(" ".join([*sources, briefing.question]))
        self._vocabulary = _GLOSSARY | set(self._corpus.split())
        self._identifiers = {
            match[0].casefold() for text in sources for match in _IDENTIFIER.finditer(text)
        } | {identifier.casefold() for identifier in identifiers}
        self._dates = {execution.reference_date}
        for fact in briefing.facts:
            if interval := fact.reporting_interval:
                self._dates |= {interval.start_date, interval.end_date}
        for task in execution.plan.tasks:
            self._dates |= {task.filters.start_date, task.filters.end_date} - {None}

    def read(self, text: str, fact_ids: Iterable[str]) -> tuple[str, list[str], list[IssueCode]]:
        """The rendered text, the facts it relies on, and what is wrong with it."""
        ids = [fact_id for fact_id in dict.fromkeys(i.strip() for i in fact_ids)]
        issues = {I.UNKNOWN_FACT} if any(i not in self.facts for i in ids) else set()
        known = [i for i in ids if i in self.facts]
        text = re.sub(r"\*\*|`", "", _FACT_REFERENCE.sub("", text))
        text = readable(self._render(text, known, issues).strip(), self.briefing.language)
        if not _words(text):
            return text, known, [I.EMPTY]
        # A named subject is evidence too, even when the model forgot to cite it.
        known += [i for i in self._mentioned(text, known) if i not in known]
        if not known:
            issues.add(I.NO_EVIDENCE)
        masked = self._mask(text)
        known += self._sources_of_figures(masked, known)
        facts = [self.facts[i] for i in known]
        self._check_identifiers(text, masked, issues)
        self._check_figures(masked, facts, issues)
        self._check_names(masked, text, issues)
        self._check_wording(masked, facts, issues)
        self._check_conflicts(masked, facts, issues)
        return text, known, sorted(issues)

    def _render(self, text: str, known: list[str], issues: set[IssueCode]) -> str:
        language = self.briefing.language

        def insert(match: re.Match[str]) -> str:
            fact = self.facts.get(match[1])
            if fact is None:
                issues.add(I.UNKNOWN_FACT)
                return match[0]
            value = {
                "value": fact.display_value and format_value(fact.display_value, language),
                "due": fact.due_date and format_date(fact.due_date, language),
                "subject": fact.subject,
                "employee": fact.employee_id,
                "course_id": fact.category
                if fact.finding_type is T.COURSE_RECOMMENDATION
                else None,
            }.get(match[2])
            if value is None and match[2] == "value" and fact.value is not None:
                value = f"{fact.value:g}"
            if value is None:
                issues.add(I.UNKNOWN_FACT)
                return match[0]
            if match[1] not in known:
                known.append(match[1])
            return value

        return _PLACEHOLDER.sub(insert, text)

    def _mentioned(self, text: str, known: Sequence[str]) -> list[str]:
        """Facts of the subjects a text names. Subjects of cited facts need nothing more."""
        normalized = normalize_text(text)
        cited = {normalize_text(self.facts[i].subject or "") for i in known}
        names = {
            name
            for name in self._handles
            if name not in cited and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", normalized)
        }
        covered = {normalize_text(self.facts[i].employee_id or "") for i in known}
        return [
            fact.finding_id
            for fact in self.briefing.facts
            if normalize_text(fact.subject or "") in names
            or normalize_text(fact.employee_id or "") in names - covered
        ]

    def _sources_of_figures(self, masked: str, known: Sequence[str]) -> list[str]:
        """Uncited facts with a rate or date of the text, so that its evidence is complete.

        They are about the whole scope; the subject of any other fact would have been named.
        """
        text = _IDENTIFIER.sub(" ", re.sub(r"§\d+§", " ", masked))
        found: list[str] = []
        for figure in _figures(normalize_text(text))[0]:
            if figure.kind == "number" or any(self._figures[i].allows(figure) for i in known):
                continue
            found += [
                fact.finding_id
                for fact in self.briefing.facts
                if (fact.subject is None or fact.finding_type is T.SYNCHRONIZATION)
                and fact.finding_id not in found
                and self._figures[fact.finding_id].allows(figure)
            ][:1]
        return found

    def _mask(self, text: str) -> str:
        """Replace known subjects by marks. Their words and figures are data, not claims."""
        for number, name in enumerate(self._handles):
            words = r"\s+".join(map(re.escape, name.split()))
            # Compare without accents, but keep the rest of the text as it is.
            plain = "".join(normalize_text(c) if c.strip() else " " for c in text)
            if len(plain) != len(text):
                plain = text.casefold()
            pattern = re.compile(rf"(?<!\w){words}(?!\w)")
            for match in reversed(list(pattern.finditer(plain))):
                text = f"{text[: match.start()]}§{number}§{text[match.end() :]}"
        return text

    def _check_identifiers(self, text: str, masked: str, issues: set[IssueCode]) -> None:
        if _URL.search(text):
            issues.add(I.UNKNOWN_IDENTIFIER)
        for pattern in (_IDENTIFIER, self._people):
            for match in pattern.finditer(masked):
                if match[0].casefold() not in self._identifiers:
                    issues.add(I.UNKNOWN_IDENTIFIER)

    def _check_figures(
        self, masked: str, facts: Sequence[ConsolidatedFinding], issues: set[IssueCode]
    ) -> None:
        codes = {
            "percent": I.UNSUPPORTED_PERCENTAGE,
            "pair": I.UNSUPPORTED_NUMBER,
            "number": I.UNSUPPORTED_NUMBER,
            "date": I.UNSUPPORTED_DATE,
        }
        counts = self._counts(facts)
        # Known identifiers contain digits that are not figures.
        text = _IDENTIFIER.sub(lambda match: " " * len(match[0]), masked)
        for sentence in _SENTENCE.split(text):
            normalized = normalize_text(sentence)
            figures, has_points = _figures(re.sub(r"§\d+§", _blank_mark, normalized))
            if has_points:
                issues.add(I.UNSUPPORTED_PERCENTAGE)
            bound = []
            for figure in figures:
                sources = [f for f in facts if self._figures[f.finding_id].allows(figure)]
                if sources:
                    bound.append((figure, sources))
                elif figure.kind == "number" and (
                    not counts.keys().isdisjoint(figure.values)
                    or any(float(day.year) in figure.values for day in self._dates)
                ):
                    continue
                elif figure.kind != "date" or not any(
                    _same_date(day, value) for day in self._dates for value in figure.values
                ):
                    issues.add(codes[figure.kind])
            # A small number can also be a count; only other ones belong to one obligation.
            bound = [
                (figure, sources)
                for figure, sources in bound
                if figure.kind != "number"
                or (
                    all(fact.status for fact in sources) and counts.keys().isdisjoint(figure.values)
                )
            ]
            if not self._is_bound(normalized, bound):
                issues.add(I.WRONG_SUBJECT)
            plain = re.sub(r"§\d+§", " ", normalized)
            self._check_quantities(plain, facts, counts, issues)
            self._check_rates(plain, figures, facts, issues)
            is_figure = any(figure.kind in ("percent", "pair") for figure in figures)
            if is_figure and self.briefing.scope != "COMPANY" and _ORGANIZATION.search(plain):
                issues.add(I.WRONG_SCOPE)

    def _check_quantities(
        self,
        sentence: str,
        facts: Sequence[ConsolidatedFinding],
        counts: dict[float, set[str]],
        issues: set[IssueCode],
    ) -> None:
        """A figure of the evidence must count what the evidence says it counts."""
        for values, kind in _quantities(sentence):
            if any(kind in counts.get(value, ()) for value in values):
                continue
            if any(self._figures[f.finding_id].counts(values, kind) for f in facts):
                continue
            known = any(values & self._figures[f.finding_id].numbers for f in facts)
            if known or not counts.keys().isdisjoint(values):
                issues.add(I.WRONG_QUANTITY)

    def _check_rates(
        self,
        sentence: str,
        figures: Sequence[_Figure],
        facts: Sequence[ConsolidatedFinding],
        issues: set[IssueCode],
    ) -> None:
        """A percentage called a compliance rate must be one, and so must a completion rate."""
        words = [
            (match.start(), kind)
            for kind, pattern in _RATE_WORDS.items()
            for match in pattern.finditer(sentence)
        ]
        if not words:
            return
        for figure in figures:
            if figure.kind != "percent":
                continue
            # The nearest word says what the percentage is.
            _, said = min(words, key=lambda word: abs(word[0] - figure.start))
            kinds = {
                self._figures[f.finding_id].rate_kind
                for f in facts
                if self._figures[f.finding_id].allows(figure)
            }
            if said not in kinds and kinds - {None}:
                issues.add(I.WRONG_METRIC)

    def _counts(self, facts: Sequence[ConsolidatedFinding]) -> dict[float, set[str]]:
        """Numbers of cited facts, with what they count; suggestions count nothing known."""
        groups: dict[tuple[object, ...], list[ConsolidatedFinding]] = {}
        for fact in facts:
            if fact.finding_id.startswith("S"):
                continue
            for key in (
                ("all",),
                ("type", fact.finding_type),
                ("category", fact.finding_type, fact.category),
                ("severity", fact.finding_type, fact.severity),
                ("status", fact.status),
            ):
                groups.setdefault(key, []).append(fact)
        counts: dict[float, set[str]] = {}

        def add(number: int, kinds: Iterable[str | None]) -> None:
            counts.setdefault(float(number), set()).update(k for k in kinds if k)

        for key, members in groups.items():
            add(len(members), [] if key == ("all",) else {_kind_of(f) for f in members})
        subjects: dict[str, set[str | None]] = {}
        for fact in facts:
            if fact.subject and not fact.finding_id.startswith("S"):
                subjects.setdefault(fact.subject, set()).add(_kind_of(fact))
        add(len(subjects), {k for kinds in subjects.values() for k in kinds})
        # Distinct people, only when every cited fact about a person names them.
        personal = [f for f in facts if f.status or f.finding_type is FactType.OBLIGATION]
        people = {fact.employee_id for fact in personal}
        if personal and None not in people:
            add(len(people), ["EMPLOYEE"])
        add(self._recommendations, [])
        return counts

    def _is_bound(
        self, sentence: str, bound: list[tuple[_Figure, list[ConsolidatedFinding]]]
    ) -> bool:
        """Each figure stands next to a subject it belongs to.

        Figures must all follow their subjects, all precede them, or come in the same order.
        """
        marks = [(m.start(), self._handles[int(m[1])]) for m in re.finditer(r"§(\d+)§", sentence)]
        if not marks:
            return True
        # One person and one title: they must belong to the same fact.
        people = {name for _, name in marks if any(_employee(f) == name for f in self.facts_list)}
        titles = {name for _, name in marks} - people
        if len(people) == 1 and len(titles) == 1:
            person, title = next(iter(people)), next(iter(titles))
            if not any(_employee(f) == person and _subject(f) == title for f in self.facts_list):
                return False

        measured = {_subject(f) for f in self.facts_list if f.finding_type is T.METRIC}
        sequence: list[tuple[int, set[str]]] = []
        for figure, sources in bound:
            if any(fact.subject is None and fact.employee_id is None for fact in sources):
                named = {name for _, name in marks}
                if (
                    figure.kind in ("percent", "pair")
                    and named & measured
                    and not any(_subject(f) in named for f in sources)
                    and not _OVERALL.search(sentence)
                ):
                    return False
                continue
            owners = {owner for f in sources for owner in (_subject(f), _employee(f)) if owner}
            if not sequence or sequence[-1][1] != owners:
                sequence.append((figure.start, owners))
        if not sequence:
            return True

        def nearest(position: int, *, before: bool) -> str | None:
            names = [name for at, name in marks if (at < position) is before]
            return (names[-1] if before else names[0]) if names else None

        # A person and a title can both stand next to a figure.
        relevant = [name for _, name in marks if name in titles] or [name for _, name in marks]
        return (
            all(nearest(at, before=True) in owners for at, owners in sequence)
            or all(nearest(at, before=False) in owners for at, owners in sequence)
            or (
                len(relevant) == len(sequence)
                and all(n in owners for n, (_, owners) in zip(relevant, sequence, strict=True))
            )
        )

    @property
    def facts_list(self) -> list[ConsolidatedFinding]:
        return self.briefing.facts

    def _check_names(self, masked: str, text: str, issues: set[IssueCode]) -> None:
        for quoted in _QUOTED.findall(text):
            if _words(quoted) not in self._corpus:
                issues.add(I.UNKNOWN_NAME)
        for sentence in _SENTENCE.split(masked):
            # The first word of a sentence, list item or quotation is capitalized anyway.
            for part in re.split(r"(?:[:–—•\"“«(]|^-)\s*", sentence):
                for match in list(_NAME.finditer(part))[1:]:
                    word = match[0]
                    if not word[0].isupper() or self._is_known(word):
                        continue
                    issues.add(I.UNKNOWN_NAME)

    def _is_known(self, word: str) -> bool:
        parts = _words(word).split()
        return all(
            len(p) < 2 or p in self._vocabulary or p.rstrip("s") in self._vocabulary for p in parts
        )

    def _check_wording(
        self, masked: str, facts: Sequence[ConsolidatedFinding], issues: set[IssueCode]
    ) -> None:
        sources = _words(" ".join(readable(fact.statement) for fact in facts))
        for sentence in _SENTENCE.split(masked):
            words = _words(sentence)
            if not words:
                continue
            if self._claims(_EXECUTED, words):
                issues.add(I.CLAIMED_EXECUTION)
            if self._claims(_EQUIVALENCE, words) and self._is_about_alternative(sentence, facts):
                issues.add(I.UNPROVEN_EQUIVALENCE)
            self._check_course_type(sentence, words, issues)
            if self._claims(_REPLACEMENT, words) and any(
                fact.finding_type in _TRAINING for fact in facts
            ):
                issues.add(I.UNPROVEN_EQUIVALENCE)
            for pattern, code in ((_TREND, I.UNPROVEN_TREND), (_CAUSE, I.UNPROVEN_CAUSE)):
                match = self._claims(pattern, words)
                if match and match[0] not in sources:
                    issues.add(code)
            self._check_severity(words, facts, issues)
            names = self._names(sentence)
            late = {_subject(f) for f in self.facts_list if f.status == "NON_COMPLIANT"}
            if (
                late
                and _ALL_GOOD.search(words)
                and (not names or names & late)
                and not re.search(r"\b(?:other|autres?|outr[oa]s?)\b", words)
            ):
                issues.add(I.CONTRADICTS_EVIDENCE)
            if self._claims(_OVERDUE, words):
                self._check_overdue(names, issues)
        if not is_written_in(re.sub(r"§\d+§", " ", masked), self.briefing.language):
            issues.add(I.WRONG_LANGUAGE)

    def _claims(self, pattern: re.Pattern[str], words: str) -> re.Match[str] | None:
        """The first match without a negation shortly before it."""
        for match in pattern.finditer(words):
            before = " ".join(words[: match.end()].split()[-_NEGATION_DISTANCE:])
            if not _NEGATIONS[self.briefing.language].search(before):
                return match
        return None

    def _check_severity(
        self, words: str, facts: Sequence[ConsolidatedFinding], issues: set[IssueCode]
    ) -> None:
        """A stated severity, and how many findings have it, must be the recorded ones."""
        for match in _SEVERITY.finditer(words):
            level = next(n for n, text in match.groupdict().items() if text and n != "count")[:-2]
            types = _KIND_TYPES.get(_kind_after(words, match.end()) or "")

            def fits(fact: ConsolidatedFinding, level: str = level) -> bool:
                return fact.severity == level and (types is None or fact.finding_type in types)

            cited = [f for f in facts if fits(f)]
            # A total covers findings of its own kind that are not cited one by one.
            kinds = {f.finding_type for f in facts if f.finding_id.startswith("S")}
            counted = [f for f in self.facts_list if fits(f) and f.finding_type in kinds] or cited
            stated = match["count"]
            number = _NUMBER_WORDS.get(stated) or int(stated) if stated else None
            if not counted or number not in (None, len(cited), len(counted)):
                issues.add(I.CONTRADICTS_EVIDENCE)

    def _check_course_type(self, sentence: str, words: str, issues: set[IssueCode]) -> None:
        """An additional course is never mandatory, and the assigned one never optional."""
        extra = [f for f in self.facts_list if is_alternative_course(f)]
        names = self._names(sentence)
        assigned = {_subject(f) for f in self.facts_list if f.subject}
        assigned -= {_subject(f) for f in extra}
        about_extra = any(_subject(f) in names or (f.category or "?") in sentence for f in extra)
        about_assigned = bool(names & assigned)
        claims_mandatory = self._claims(_MANDATORY, _MANDATORY_ITEM.sub(" ", words))
        if about_extra and not about_assigned and claims_mandatory:
            issues.add(I.WRONG_COURSE_TYPE)
        if about_assigned and not about_extra and self._claims(_OPTIONAL, words):
            issues.add(I.WRONG_COURSE_TYPE)

    def _names(self, sentence: str) -> set[str]:
        return {self._handles[int(number)] for number in re.findall(r"§(\d+)§", sentence)}

    def _is_about_alternative(
        self, sentence: str, facts: Sequence[ConsolidatedFinding]
    ) -> bool:
        """Whether a sentence is about a course that is not the mandatory one."""
        alternatives = [f for f in self.facts_list if is_alternative_course(f)]
        names = self._names(sentence)
        if any(_subject(f) in names or (f.category or "?") in sentence for f in alternatives):
            return True
        required = {_subject(f) for f in self.facts_list} - {_subject(f) for f in alternatives}
        return not names & required and any(is_alternative_course(fact) for fact in facts)

    def _check_overdue(self, names: set[str], issues: set[IssueCode]) -> None:
        """One obligation that is called overdue must be recorded as such."""
        related = [f for f in self.facts_list if f.status and _subject(f) in names]
        if related and len({_subject(f) for f in related}) == 1:
            if not any(f.status == "NON_COMPLIANT" for f in related):
                issues.add(I.CONTRADICTS_EVIDENCE)

    def _check_conflicts(
        self, masked: str, facts: Sequence[ConsolidatedFinding], issues: set[IssueCode]
    ) -> None:
        """Contradictory facts are only used together, with every value."""
        cited = {fact.finding_id for fact in facts}
        figures = _figures(normalize_text(re.sub(r"§\d+§", " ", masked)))[0]
        for group in self._conflicts:
            used = cited & {fact.finding_id for fact in group}
            if not used:
                continue
            stated = {
                fact.finding_id
                for fact in group
                for figure in figures
                if figure.kind != "number" and self._figures[fact.finding_id].allows(figure)
            }
            if len(used) < len(group) or (stated and len(stated) < len(group)):
                issues.add(I.HIDDEN_CONFLICT)


def _blank_mark(match: re.Match[str]) -> str:
    return "§" + "_" * (len(match[0]) - 2) + "§"


def _subject(fact: ConsolidatedFinding) -> str:
    return normalize_text(fact.subject or "")


def _employee(fact: ConsolidatedFinding) -> str:
    return normalize_text(fact.employee_id or "")


# --- Validation ------------------------------------------------------------------------------


class ResponseValidator:
    """Turns a draft into the final answer, or refuses it."""

    def finish(
        self, briefing: Briefing, draft: SynthesisDraft | None, reason: FallbackReason | None
    ) -> ChatAnswer:
        if draft is None:
            return compose(briefing, reason or FallbackReason.INVALID_MODEL_RESPONSE)
        return _Validation(briefing, draft).run()


class _Validation:
    def __init__(self, briefing: Briefing, draft: SynthesisDraft) -> None:
        self._briefing = briefing
        self._draft = draft
        self._checker = _Checker(briefing, len(draft.recommendations))
        self._issues: list[IssueCode] = []
        self._checked = self._replaced = self._removed = 0
        self._action_facts: set[str] = set()

    def run(self) -> ChatAnswer:
        paragraphs = self._paragraphs(self._draft.answer)
        if paragraphs is None:
            return self._reject()
        summary = self._paragraphs(self._draft.executive_summary[:1], optional=True) or []
        findings = self._findings()
        actions = self._actions()
        used = {i for _, ids in [*paragraphs, *summary] for i in ids}
        used |= {i for finding in findings for i in finding.finding_ids}
        findings = self._complete(findings, used)

        used |= {i for finding in findings for i in finding.finding_ids} | self._action_facts
        report = self._report(
            ValidationOutcome.CORRECTED if self._issues else ValidationOutcome.PASSED
        )
        self._log(report)
        facts = self._checker.facts
        cited = [r for _, ids in [*paragraphs, *summary] for i in ids for r in _evidence(facts[i])]
        cited += [r for finding in findings for r in finding.evidence_references]
        cited += [r for action in actions for r in action.supporting_evidence]
        briefing = self._briefing
        return ChatAnswer(
            answer="\n\n".join(text for text, _ in paragraphs),
            executive_summary=summary[0][0] if summary else None,
            key_findings=findings,
            recommended_actions=actions,
            evidence_references=list(dict.fromkeys(cited)),
            data_limitations=limitation_texts(briefing, self._limitations(used)),
            suggested_questions=follow_ups(
                briefing.agents, briefing.role, briefing.question, briefing.language
            ),
            language=briefing.language,
            generation_mode=GenerationMode.LIVE_LLM,
            validation=report,
        )

    def _paragraphs(
        self, parts: Sequence[DraftStatement], *, optional: bool = False
    ) -> list[tuple[str, list[str]]] | None:
        """None when a paragraph is wrong. One without any evidence is only left out."""
        kept = []
        for part in parts:
            self._checked += 1
            text, ids, issues = self._checker.read(part.text, part.fact_ids)
            self._issues += issues
            if not issues:
                kept.append((text, ids))
            elif optional or set(issues) <= {I.NO_EVIDENCE, I.EMPTY}:
                self._removed += 1
            else:
                return None
        return kept or None

    def _findings(self) -> list[KeyFinding]:
        kept: dict[str, KeyFinding] = {}
        facts = self._checker.facts
        for part in self._draft.key_findings[:MAX_KEY_FINDINGS]:
            self._checked += 1
            text, ids, issues = self._checker.read(part.text, part.fact_ids)
            self._issues += issues
            if not issues:
                cited = [facts[i] for i in ids]
                finding = KeyFinding(
                    statement=text,
                    severity=by_importance(cited)[0].severity,
                    finding_ids=ids,
                    evidence_references=list(dict.fromkeys(r for f in cited for r in _evidence(f))),
                )
                kept.setdefault(text, finding)
                continue
            new = [i for i in ids if not any(i in known.finding_ids for known in kept.values())]
            for fact_id in new[:1]:
                finding = key_finding(facts[fact_id], self._briefing.language)
                kept.setdefault(finding.statement, finding)
            self._count(replaced=bool(new))
        return list(kept.values())

    def _complete(self, findings: list[KeyFinding], used: set[str]) -> list[KeyFinding]:
        """Never omit a critical obligation, nor leave the answer without findings."""
        facts = self._briefing.facts
        missing = [
            fact
            for fact in facts
            if fact.severity == "CRITICAL"
            and fact.finding_type is T.OBLIGATION
            and not fact.finding_id.startswith("S")
            and fact.finding_id not in used
        ]
        if not findings and not missing:
            missing = by_importance([f for f in facts if f.finding_id in used])
            missing = missing[:MAX_KEY_FINDINGS]
        added = [key_finding(fact, self._briefing.language) for fact in missing]
        return [*findings, *added]

    def _actions(self) -> list[SuggestedAction]:
        kept: dict[str, tuple[bool, SuggestedAction]] = {}
        facts = self._checker.facts
        for part in self._draft.recommendations[:MAX_ACTIONS]:
            self._checked += 1
            title, title_ids, title_issues = self._checker.read(part.title, part.fact_ids)
            text, ids, issues = self._checker.read(part.explanation, part.fact_ids)
            issues = sorted({*title_issues, *issues})
            cited = [facts[i] for i in dict.fromkeys([*ids, *title_ids])]
            self._issues += issues
            if not issues:
                action = self._suggestion(part, title.rstrip("."), text, cited)
            elif cited:
                action = suggest(cited[0], self._briefing, 1)
                self._count(replaced=True)
            else:
                self._count(replaced=False)
                continue
            self._action_facts |= {fact.finding_id for fact in cited}
            # Mandatory training always comes before additional courses.
            only_extra = all(is_alternative_course(fact) for fact in cited)
            kept.setdefault(action.title, (only_extra, action))
        ordered = sorted(kept.values(), key=lambda entry: entry[0])
        return [
            action.model_copy(update={"priority": number})
            for number, (_, action) in enumerate(ordered, 1)
        ]

    def _suggestion(
        self,
        part: DraftRecommendation,
        title: str,
        text: str,
        cited: Sequence[ConsolidatedFinding],
    ) -> SuggestedAction:
        wanted = ActionType(part.action_type)
        allowed = [allowed_actions(fact, self._briefing.role) for fact in cited]
        if not any(wanted in actions for actions in allowed):
            # The wording is supported; only what the application would open is not.
            self._issues.append(I.UNSUPPORTED_ACTION)
            wanted = allowed[0][0]
        related = [f for f, actions in zip(cited, allowed, strict=True) if wanted in actions]
        return SuggestedAction(
            title=title,
            explanation=text,
            priority=1,
            supporting_evidence=list(dict.fromkeys(r for f in cited for r in _evidence(f))),
            action_type=wanted,
            target=target_of(wanted, related),
            requires_confirmation=wanted in NEEDS_CONFIRMATION,
        )

    def _limitations(self, used: set[str]) -> list[str]:
        """The given limitations. A translation is used only with the same figures."""
        briefing = self._briefing
        notes = relevant_notes(briefing, used)
        translated = {t.limitation_id: t.text.strip() for t in self._draft.limitations}
        texts = []
        for note in notes:
            text = translated.get(note.note_id, "")
            same_figures = Counter(re.findall(r"\d+", text)) == Counter(
                re.findall(r"\d+", readable(note.source))
            )
            usable = same_figures and text and is_written_in(text, briefing.language)
            texts.append(text if usable and not note.is_translated else note.text)
        return texts

    def _count(self, *, replaced: bool) -> None:
        self._replaced += replaced
        self._removed += not replaced

    def _report(self, outcome: ValidationOutcome) -> ValidationReport:
        return ValidationReport(
            outcome=outcome,
            checked_parts=self._checked,
            replaced_parts=self._replaced,
            removed_parts=self._removed,
            issues=list(dict.fromkeys(self._issues)),
        )

    def _reject(self) -> ChatAnswer:
        report = self._report(ValidationOutcome.REJECTED)
        self._log(report)
        return compose(self._briefing, FallbackReason.UNSUPPORTED_CLAIMS, report)

    def _log(self, report: ValidationReport) -> None:
        # Codes only: the refused text can contain anything.
        logger.info(
            "Answer validated",
            extra={
                "request_id": self._briefing.execution.request_id,
                **report.model_dump(mode="json"),
            },
        )


def _evidence(fact: ConsolidatedFinding) -> list[str]:
    return fact.evidence_references

