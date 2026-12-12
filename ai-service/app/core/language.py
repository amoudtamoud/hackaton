"""Language of a text, from its most common words. No model is involved."""

import re
from enum import StrEnum


class Language(StrEnum):
    """Languages the service answers in."""

    ENGLISH = "en"
    FRENCH = "fr"
    PORTUGUESE = "pt"


LANGUAGE_NAMES = {
    Language.ENGLISH: "English",
    Language.FRENCH: "French",
    Language.PORTUGUESE: "European Portuguese",
}

# Compared with accents, which separate these languages well.
_WORDS = {
    "en": "the is are my our your of to and in what which who how many much show me for with "
    "does do has have on from by not this that these those was be its it at than need needs "
    "should compare identify investigate recommend list give explain employees",
    "fr": "le la les l un une des du de est sont mon ma mes notre nos votre vos quel quelle "
    "quels quelles qui combien comment et à au aux pour avec dans sur en ne pas ce cette ces "
    "d qu je j nous il elle par plus ai a été montre compare identifie donne affiche où",
    "pt": "o a os as um uma de do da dos das é são meu minha meus minhas nosso nossa qual "
    "quais quem quantos quantas como e em no na nos nas para com por não que este esta estes "
    "estas ao aos à às eu foi está estão tem têm seu sua mais mostra mostre compare identifique "
    "formação formações obrigatória obrigatórias conformidade",
    # Only so that these are not taken for one of the languages above.
    "es": "el la los las un una de del y en mi mis qué cuál cuáles quién cuántos cuántas cómo "
    "es son para con por no que este esta estos estas al yo fue está están tiene su más "
    "muestra nuestra nuestro formación formaciones obligatoria obligatorias cumplimiento",
    "de": "der die das ist sind mein meine unser unsere welche welcher wie viele und in zu für "
    "mit von dem den nicht ein eine im auf wer was zeige",
}
_WORDS = {language: frozenset(words.split()) for language, words in _WORDS.items()}


def _scores(text: str) -> dict[str, int]:
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return {code: sum(word in known for word in words) for code, known in _WORDS.items()}


def detect_language(text: str) -> Language:
    """The language to answer in. English when it is another one, or cannot be told."""
    scores = _scores(text)
    best = max(scores, key=lambda code: scores[code])
    if not scores[best] or best not in set(Language):
        return Language.ENGLISH
    return Language(best)


def is_written_in(text: str, language: Language) -> bool:
    """False only when another language clearly fits better."""
    scores = _scores(text)
    best = max(scores.values())
    return best < 4 or scores[language] * 2 > best
