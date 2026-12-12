"""Movements and directory records that a question names.

The model may copy an identifier, but only one that is really in the question is used. It can
narrow the data the role may already see, never widen it.
"""

import re
from collections.abc import Iterable

from app.schemas.agent import RecordReference

_MOVEMENT = re.compile(r"(?<![\w-])M\d{3,}(?![\w-])", re.IGNORECASE)
_IDENTIFIER = re.compile(r"(?:NEW-|(?=[\w.-]*\d)\w)[\w.-]{1,49}", re.IGNORECASE)
_PERIOD = re.compile(r"(?:19|20)\d\d(?:-\d\d){0,2}|(?:q|t|h|s|fy)\d{1,4}", re.IGNORECASE)


def find_records(question: str, proposed: Iterable[str]) -> list[RecordReference]:
    """Distinct movements, or else the directory records that the model pointed out."""
    movements = dict.fromkeys(match.upper() for match in _MOVEMENT.findall(question))
    if movements:
        return [RecordReference(movement_id=movement) for movement in movements]
    identifiers = dict.fromkeys(text.strip() for text in proposed)
    return [
        RecordReference(external_id=text)
        for text in identifiers
        if _IDENTIFIER.fullmatch(text)
        and not _PERIOD.fullmatch(text)
        and re.search(rf"(?<![\w-]){re.escape(text)}(?![\w-])", question, re.IGNORECASE)
    ]
