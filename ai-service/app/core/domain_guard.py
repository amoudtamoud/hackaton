"""Which domain a question mentions, when two specialists could be confused.

"Mandatory" belongs to two: an obligation is compliance, a module of a path is learning. Data
quality borrows words from all the others, such as a "learning identity".
The check can only remove a specialist that the question does not call for.
"""

import re
from collections.abc import Iterable

from app.core.text import normalize_text
from app.schemas.agent import AgentType

# English, French, German, Spanish and Portuguese, without accents.
_DOMAINS = {
    AgentType.LEARNING: re.compile(
        r"\b(?:paths?|modules?|recommend\w*|catalog\w*|courses?|learn"
        r"|learning(?! identit)|career|platforms?"
        r"|parcours|recommand\w*|cours|apprendre|carriere|plateformes?|certifi\w*"
        r"|lernpfade?\w*|modulen?|kurse?|empfehl\w*|lernen|karriere|zertifi\w*"
        r"|rutas?|modulos?|cursos?|recomend\w*|aprender|carrera|plataformas?"
        r"|percursos?|trilhas?|carreira)\b"
    ),
    AgentType.COMPLIANCE: re.compile(
        r"\b(?:complian\w*|obligations?|regulat\w*|deadlines?|due|overdue|late|at risk|expir\w*"
        r"|certifi\w*|assignments?|mandatory trainings?"
        r"|conform\w*|reglement\w*|echeances?|retards?|risques?|formations? obligatoires?"
        r"|pflichtschulung\w*|fristen?|uberfallig\w*|risiko|ablauf\w*|zertifi\w*"
        r"|cumpl\w*|obligaci\w*|plazos?|atras\w*|riesgos?|venc\w*"
        r"|obrigac\w*|prazos?|riscos?|formac\w* obrigatori\w*)\b"
    ),
    AgentType.ANALYTICS: re.compile(
        r"\b(?:kpis?|rates?|ratios?|percent\w*|share|averages?|totals?|how many|how much|number"
        r"|compar\w*|trends?|statistic\w*|figures?|metrics?|performance|hours|requests?"
        r"|implement\w*|participation\w*|coverage|business units?|dashboard"
        r"|taux|pourcentage|moyennes?|combien|nombre|chiffres?|indicateurs?|heures|demandes?"
        r"|quoten?|anteil|durchschnitt\w*|wie viele?|anzahl|vergleich\w*|kennzahl\w*|stunden"
        r"|antrage?|tasas?|porcentaje|promedios?|cuant[oa]s?|indicador\w*|horas|solicitud\w*"
        r"|taxas?|medias?|quant[oa]s)\b"
    ),
    AgentType.DATA_QUALITY: re.compile(
        r"\b(?:director(?:y|ies)|sync\w*|synchroni\w*|imports?|imported|movements?|m\d{3,}"
        r"|identit\w*|externalid|internali[sz]\w*|reconcil\w*|unresolved|unmatched"
        r"|discrepanc\w*|data quality|source (?:data|files?|records?)|missing|duplicates?"
        r"|annuaires?|mouvements?|importations?|rapproch\w*|qualite des donnees|manquant\w*"
        r"|verzeichnis\w*|bewegung\w*|datenqualitat|fehlend\w*|abgleich\w*"
        r"|directorio|sincroniz\w*|movimientos?|importacion\w*|calidad de (?:los )?datos"
        r"|diretorio|movimentos?|importac\w*|qualidade dos dados|faltantes?)\b"
    ),
}


# Advice about what to do is not a request for courses.
_ADVICE = re.compile(
    r"\b(?:recommend\w*|recommand\w*|empfehl\w*|recomend\w*) (?:\w+ ){0,4}?"
    r"(?:actions?|measures?|steps?|priorit\w*|mesures?|etapes?|massnahmen?|schritte?"
    r"|acciones|accion|medidas?|pasos?|acoes|acao|passos?)\b"
)


# What only the compliance specialist gives: obligations of people, not rates of groups.
_OBLIGATION_DETAIL = re.compile(
    r"\b(?:obligations?|deadlines?|due|overdue|late|at risk|expir\w*|certifi\w*|assignments?"
    r"|mandatory|who|which employees?|outstanding"
    r"|echeances?|retards?|obligatoires?|qui|quels employes"
    r"|fristen?|uberfallig\w*|pflicht\w*|wer|ablauf\w*"
    r"|plazos?|venc\w*|atras\w*|obligaci\w*|obligatori\w*|quien\w*"
    r"|obrigac\w*|prazos?|obrigatori\w*|quem)\b"
)


def asks_for_obligations(question: str) -> bool:
    """Whether the question asks about obligations, beyond a compliance rate."""
    return bool(_OBLIGATION_DETAIL.search(normalize_text(question)))


def unmentioned_domain(question: str, agents: Iterable[str]) -> AgentType | None:
    """The selected specialist whose domain the question does not mention.

    Learning, with any other specialist that is mentioned: advice about what to do is not a
    request for courses. Otherwise only one of two confusable specialists.
    """
    selected = set(agents)
    confusable = AgentType.DATA_QUALITY in selected or selected == {
        AgentType.LEARNING,
        AgentType.COMPLIANCE,
    }
    if len(selected) < 2 or not selected <= set(_DOMAINS):
        return None
    text = _ADVICE.sub(" ", normalize_text(question))
    missing = [AgentType(agent) for agent in selected if not _DOMAINS[agent].search(text)]
    if len(missing) != 1:
        return None
    if missing[0] is AgentType.LEARNING or (len(selected) == 2 and confusable):
        return missing[0]
    return None
