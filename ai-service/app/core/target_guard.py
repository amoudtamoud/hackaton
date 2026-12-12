"""Deterministic check of who a question is about, independent of the planning model.

It can only ask for clarification or confirm a group that the question states, so a false
alarm costs one question while a missed name could return a whole team's data.
"""

import re
from collections.abc import Iterable

from app.core.question_words import (
    BEFORE_NAME,
    COURSES,
    GROUP,
    KNOWN,
    ONE_GROUP,
    ONE_PERSON,
    ORGANIZATION,
    OWN,
    PREPOSITIONS,
    TEAM,
)
from app.core.text import normalize_text
from app.schemas.agent import DataScope

_WORD = re.compile(r"[^\W_][\w'’-]*")
_TOKEN = re.compile(r"[^\W_]+|[.?!:;]")
_POSSESSIVE = re.compile(r"([^\W_]+)['’]s\b")
# Letters followed by at least two digits, such as emp-003 or E1234.
_IDENTIFIER = re.compile(r"[^\W\d_]+[-_]?\w*\d{2,}$")
_PERIOD = re.compile(r"(?:[qthsfy]{0,2}\d+)$")  # 2026, Q3, FY26
_SENTENCE_START = re.compile(r"(?:^|[.?!:;\n])\W*$")
# German capitalizes every noun, so only adjacent capitalized words are suspicious there.
_GERMAN = frozenset(
    "der die das ist sind und wie wer welche welcher welches mein meine meinem meinen "
    "unser unsere unserem im für mit".split()
)
_ORDINARY = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday english french german spanish "
    "business unit units team training trainings compliance rate rates kpi kpis implementation "
    "request requests hours status course courses certification certifications employee "
    "employees manager mandatory overdue deadline deadlines dashboard report directory "
    "synchronization movement movements identity import externalid movementid pifor".split()
)


def states_group(question: str) -> bool:
    """Whether the question says in words that it is about several people."""
    text = normalize_text(question)
    return any(pattern.search(text) for pattern in (TEAM, ORGANIZATION, GROUP))


def stated_scope(text: str) -> DataScope | None:
    """Scope that the words state, or None if they state none, several or one person."""
    text = normalize_text(text)
    team, organization = TEAM.search(text), ORGANIZATION.search(text)
    if ONE_PERSON.search(text) or bool(team) == bool(organization):
        return None
    return DataScope.DIRECT_REPORTS if team else DataScope.COMPANY


def is_group_phrase(text: str) -> bool:
    """Whether a supposed name is only ordinary words for a group, such as 'business units'."""
    text = normalize_text(text)
    mentions_group = any(p.search(text) for p in (TEAM, ORGANIZATION, ONE_GROUP))
    is_person = ONE_PERSON.search(text) is not None
    return mentions_group and not is_person and all(map(_is_known, _TOKEN.findall(text)))


def is_ordinary_phrase(text: str) -> bool:
    """Whether a supposed name only consists of ordinary words, such as 'the employee'."""
    return all(map(_is_known, _TOKEN.findall(normalize_text(text))))


def mentions_one_person(question: str) -> bool:
    """Whether the question speaks of one person without naming them."""
    return ONE_PERSON.search(normalize_text(question)) is not None


def mentions_own_data(question: str) -> bool:
    return OWN.search(normalize_text(question)) is not None


def has_unreported_name(
    question: str, explained: Iterable[str], *, subject_stated: bool = False
) -> bool:
    """Whether the question may contain a name that the model did not report.

    `subject_stated` means that the question already says what it is about, as a group does.
    """
    explained = list(explained)
    return has_capitalized_name(question, explained) or _has_unknown_subject(
        question, explained, subject_stated
    )


def is_quoted(question: str, quote: str | None) -> bool:
    """Whether the text really appears in the question."""
    return bool(quote and quote.strip()) and normalize_text(quote) in normalize_text(question)


def _is_known(word: str) -> bool:
    # Simple plurals and endings, such as "unit" for "units".
    forms = {word, *(word.removesuffix(end) for end in ("s", "es", "e", "en"))}
    return len(word) == 1 or not KNOWN.isdisjoint(forms) or bool(_PERIOD.match(word))


def _words_of(texts: Iterable[str]) -> set[str]:
    return {word for text in texts for word in _TOKEN.findall(normalize_text(text))}


def _has_unknown_subject(
    question: str, explained: Iterable[str], subject_stated: bool
) -> bool:
    """Find names by their position, whatever their case.

    If the question states no group, any unknown word may be the person it is about.
    """
    text = normalize_text(question)
    reported = _words_of(explained)
    owners = set(_POSSESSIVE.findall(text))
    group_stated = subject_stated or states_group(question)
    words = _TOKEN.findall(text)
    for index, word in enumerate(words):
        if not word[0].isalnum() or word in reported or _is_known(word):
            continue
        if not group_stated or word in owners:
            return True
        previous = words[index - 1] if index else "."
        following = words[index + 1] if index + 1 < len(words) else ""
        at_start = not previous[0].isalnum()
        describes_course = following in COURSES and (at_start or previous in PREPOSITIONS)
        if (at_start or previous in BEFORE_NAME) and not describes_course:
            return True
    return False


def has_capitalized_name(question: str, explained: Iterable[str]) -> bool:
    """Capitalized words and identifiers that the model did not report."""
    reported = _words_of(explained)
    words = list(_WORD.finditer(question))
    german = bool(_GERMAN & {word[0].casefold() for word in words})
    previous_capitalized = False
    for word in words:
        text = word[0]
        capitalized = len(text) > 1 and text[0].isupper() and any(c.islower() for c in text)
        suspicious = _IDENTIFIER.match(text) is not None and not text.upper().startswith("FY")
        if capitalized and not text.startswith(("I'", "I’")):
            at_start = _SENTENCE_START.search(question[: word.start()]) is not None
            suspicious |= previous_capitalized if german else not at_start
        # "Welche Schulungen" is a question word and a noun, not a name.
        previous_capitalized = capitalized and text.casefold() not in _GERMAN
        # Parts of a name are explained one by one: "Sam's", "emp-003".
        parts = [p for p in _TOKEN.findall(normalize_text(text)) if len(p) > 1]
        if suspicious and not all(p in reported or p in _ORDINARY for p in parts):
            return True
    return False
