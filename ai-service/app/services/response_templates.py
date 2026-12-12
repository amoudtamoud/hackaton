"""Sentences written by code from validated facts, in English, French and European Portuguese.

They are used when no model is needed or available. Names, titles and identifiers are copied.
"""

import re
from collections.abc import Sequence
from datetime import date

from app.core.language import Language
from app.schemas.agent import AgentType, ClarificationReason, FactType, UserRole
from app.schemas.chat import ActionType, FallbackReason
from app.schemas.consolidation import ConsolidatedFinding

# English, French, Portuguese.
Text = tuple[str, str, str]
_INDEX = {Language.ENGLISH: 0, Language.FRENCH: 1, Language.PORTUGUESE: 2}

MONTHS: dict[Language, list[str]] = {
    Language.ENGLISH: "January February March April May June July August September October "
    "November December".split(),
    Language.FRENCH: "janvier février mars avril mai juin juillet août septembre octobre "
    "novembre décembre".split(),
    Language.PORTUGUESE: "janeiro fevereiro março abril maio junho julho agosto setembro "
    "outubro novembro dezembro".split(),
}

_ISO = re.compile(r"(?<![-\w])(\d{4})-(\d{2})-(\d{2})(?![-\w])")


def pick(text: Text, language: Language) -> str:
    return text[_INDEX[language]]


def format_date(day: date, language: Language) -> str:
    month = MONTHS[language][day.month - 1]
    if language is Language.PORTUGUESE:
        return f"{day.day} de {month} de {day.year}"
    return f"{day.day} {month} {day.year}"


def format_value(display: str, language: Language) -> str:
    """The same figure, with the decimal separator of the language."""
    if language is Language.ENGLISH:
        return display
    display = re.sub(r"(\d)\.(\d)", r"\1,\2", display)
    # A no-break space keeps the sign on the line of its number.
    return display.replace("%", "\u00a0%") if language is Language.FRENCH else display


def readable(text: str, language: Language = Language.ENGLISH) -> str:
    """Resolve "day(s)" from the number before it, and write dates in full."""

    # French also uses the singular after zero.
    singular = ("0", "1") if language is Language.FRENCH else ("1",)

    def plural(match: re.Match[str]) -> str:
        numbers = re.findall(r"\d+", text[: match.start()])
        return "" if numbers and numbers[-1] in singular else "s"

    text = re.sub(r"\(s\)", plural, text)

    def full(match: re.Match[str]) -> str:
        try:
            return format_date(date(*map(int, match.groups())), language)
        except ValueError:
            return match[0]

    # Identifiers that contain a date, such as a synchronization, stay as they are.
    return _ISO.sub(full, text)


# --- Known sentences of the specialists -----------------------------------------------------

_PATTERNS: list[tuple[str, str, str]] = [
    (
        r"Mandatory training overdue by (\d+) day\(s\)",
        r"formation obligatoire en retard de \1 jour(s)",
        r"formação obrigatória em atraso há \1 dia(s)",
    ),
    (
        r"Mandatory training due today",
        "formation obligatoire à terminer aujourd'hui",
        "formação obrigatória a concluir hoje",
    ),
    (
        r"Mandatory training due in (\d+) day\(s\)",
        r"formation obligatoire à terminer dans \1 jour(s)",
        r"formação obrigatória a concluir dentro de \1 dia(s)",
    ),
    (
        r"Compliance rate (\S+) for an active headcount of (\d+): (\d+) compliant, (\d+) at risk, "
        r"(\d+) non-compliant, (\d+) unresolved, (\d+) not applicable\..*",
        r"taux de conformité de \1 pour un effectif actif de \2 : \3 conforme(s), \4 à risque, "
        r"\5 non conforme(s), \6 non résolu(s), \7 non concerné(s)",
        r"taxa de conformidade de \1 para um efetivo ativo de \2: \3 conforme(s), \4 em risco, "
        r"\5 não conforme(s), \6 por resolver, \7 sem obrigação aplicável",
    ),
    (
        r"The (?:business unit with the lowest employee compliance rate|selected population) has "
        r"(\d+) non-compliant employee\(s\) among (\d+) evaluated: (\S+)",
        r"\1 employé(s) non conforme(s) sur \2 évalué(s) : \3",
        r"colaboradores não conformes: \1 em \2 avaliados (\3)",
    ),
    (
        r"Directory synchronization completed on (\S+): (\d+) added, (\d+) removed, "
        r"(\d+) modified, (\d+) unchanged",
        r"synchronisation de l'annuaire terminée le \1 : \2 ajout(s), \3 suppression(s), "
        r"\4 modification(s), \5 inchangé(s)",
        r"sincronização do diretório concluída em \1: \2 adicionado(s), \3 removido(s), "
        r"\4 modificado(s), \5 sem alterações",
    ),
    (
        r"(\d+) data issue\(s\) need attention: .*",
        r"\1 anomalie(s) de données à traiter",
        r"\1 anomalia(s) de dados a tratar",
    ),
    (
        r"(\d+) recorded directory change\(s\), for information only",
        r"\1 changement(s) d'annuaire enregistré(s), pour information",
        r"\1 alterações do diretório registadas, para informação",
    ),
    (
        r"(\d+) open obligation\(s\) are overdue or expired, for (\d+) employee\(s\)",
        r"\1 obligation(s) ouverte(s) en retard ou expirée(s), pour \2 employé(s)",
        r"\1 obrigações em aberto estão em atraso ou expiradas, para \2 colaborador(es)",
    ),
    (
        r"(\d+) open obligation\(s\) are overdue or expired",
        r"\1 obligation(s) ouverte(s) en retard ou expirée(s)",
        r"\1 obrigações em aberto estão em atraso ou expiradas",
    ),
    (
        r"Open mandatory training, to complete before any recommended course",
        "formation obligatoire ouverte, à terminer avant tout cours recommandé",
        "formação obrigatória em aberto, a concluir antes de qualquer curso recomendado",
    ),
    (
        r"(\d+) of (\d+) mandatory modules completed \((\S+)\)",
        r"\1 module(s) obligatoire(s) terminé(s) sur \2 (\3)",
        r"\1 de \2 módulos obrigatórios concluídos (\3)",
    ),
    (
        r"Partial activity data from (.+): only (\S+) to (\S+)",
        r"Données d'activité partielles pour \1 : seulement du \2 au \3",
        r"Dados de atividade parciais de \1: apenas de \2 a \3",
    ),
    (
        r"Partial data: only (\S+) to (\S+)",
        r"données partielles : seulement du \1 au \2",
        r"dados parciais: apenas de \1 a \2",
    ),
    (
        r"The figures measure the gap; they do not establish its cause",
        "Les chiffres mesurent l'écart ; ils n'en établissent pas la cause",
        "Os valores medem o desvio; não estabelecem a sua causa",
    ),
    (
        r"The records show what differs; they do not establish the cause",
        "Les enregistrements montrent les différences ; ils n'en établissent pas la cause",
        "Os registos mostram as diferenças; não estabelecem a sua causa",
    ),
    (
        r"Names and contact details are masked; the cited source records contain them",
        "Les noms et coordonnées sont masqués ; les enregistrements cités les contiennent",
        "Os nomes e contactos estão ocultos; constam dos registos de origem citados",
    ),
    (
        r"The compliance rates use different definitions .*",
        "Les taux de conformité ont des définitions différentes : il ne faut ni les additionner "
        "ni en faire la moyenne",
        "As taxas de conformidade têm definições diferentes: não devem ser somadas nem usadas "
        "numa média",
    ),
    (
        r"It is related to an open obligation, but no business rule shows that it fulfils it",
        "Ce cours est lié à une obligation ouverte, mais aucune règle métier ne montre qu'il la "
        "remplit",
        "Este curso está relacionado com uma obrigação em aberto, mas nenhuma regra de negócio "
        "mostra que a cumpre",
    ),
    (
        r"Ranked by rate: another business unit can have more non-compliant employees",
        "Classement par taux : une autre unité peut compter plus d'employés non conformes",
        "Ordenação por taxa: outra unidade pode ter mais colaboradores não conformes",
    ),
    (
        r"Business unit, population and (?:date|period) filters are not applied .*",
        "Les filtres d'unité, de population et de dates ne sont pas appliqués ici",
        "Os filtros de unidade, população e datas não são aplicados aqui",
    ),
    (
        r"Courses left out: .*",
        "Certains cours du catalogue ont été écartés (déjà suivis, inactifs, en double ou sans "
        "rapport)",
        "Alguns cursos do catálogo foram excluídos (já concluídos, inativos, duplicados ou sem "
        "relação)",
    ),
]
_COMPILED = [(re.compile(en), fr, pt) for en, fr, pt in _PATTERNS]


def translate(text: str, language: Language) -> str | None:
    """A known sentence in another language, or None. Figures are copied from the text."""
    if language is Language.ENGLISH:
        return readable(text)
    for pattern, french, portuguese in _COMPILED:
        if match := pattern.fullmatch(text):
            groups = [format_value(group, language) for group in match.groups()]
            template = french if language is Language.FRENCH else portuguese
            filled = re.sub(r"\\(\d)", lambda m: groups[int(m[1]) - 1], template)
            return readable(filled, language)
    return None


# --- Labels ----------------------------------------------------------------------------------

_METRICS: dict[str, Text] = {
    "TRAINING_REQUESTS": ("Training requests", "Demandes de formation", "Pedidos de formação"),
    "APPROVED_REQUESTS": ("Approved requests", "Demandes approuvées", "Pedidos aprovados"),
    "PENDING_REQUESTS": ("Pending requests", "Demandes en attente", "Pedidos pendentes"),
    "REJECTED_REQUESTS": ("Rejected requests", "Demandes refusées", "Pedidos recusados"),
    "IMPLEMENTED_TRAININGS": (
        "Approved requests with qualifying activity",
        "Demandes approuvées avec activité éligible",
        "Pedidos aprovados com atividade elegível",
    ),
    "IMPLEMENTATION_RATE": (
        "Implementation rate of approved requests",
        "Taux de réalisation des demandes approuvées",
        "Taxa de realização dos pedidos aprovados",
    ),
    "APPROVED_WITHOUT_QUALIFYING_ACTIVITY": (
        "Approved requests without qualifying activity",
        "Demandes approuvées sans activité éligible",
        "Pedidos aprovados sem atividade elegível",
    ),
    "APPROVED_WITHOUT_LINKED_ACTIVITY": (
        "Approved requests without any linked activity",
        "Demandes approuvées sans activité liée",
        "Pedidos aprovados sem atividade associada",
    ),
    "STATUS_COMPLETED": (
        "Completed participations",
        "Participations terminées",
        "Participações concluídas",
    ),
    "STATUS_NOT_COMPLETED": (
        "Participations ended without completion",
        "Participations terminées sans réussite",
        "Participações terminadas sem conclusão",
    ),
    "STATUS_IN_PROGRESS": (
        "Participations in progress",
        "Participations en cours",
        "Participações em curso",
    ),
    "STATUS_NOT_STARTED": (
        "Participations not started",
        "Participations non commencées",
        "Participações por iniciar",
    ),
    "TOTAL_TRAINING_HOURS": (
        "Observed training hours",
        "Heures de formation observées",
        "Horas de formação observadas",
    ),
    "AVERAGE_TRAINING_HOURS": (
        "Observed training hours per active employee",
        "Heures de formation observées par employé actif",
        "Horas de formação observadas por colaborador ativo",
    ),
    "ACTIVE_EMPLOYEES": ("Active employees", "Employés actifs", "Colaboradores ativos"),
    "EMPLOYEES_WITHOUT_ACTIVITY": (
        "Active employees without eligible activity",
        "Employés actifs sans activité éligible",
        "Colaboradores ativos sem atividade elegível",
    ),
    "RECORDS_MISSING_HOURS": (
        "Activity records without observed hours",
        "Activités sans heures observées",
        "Atividades sem horas observadas",
    ),
    "DISTINCT_COURSES": (
        "Distinct courses with participation",
        "Cours distincts avec participation",
        "Cursos distintos com participação",
    ),
    "INDIVIDUAL_PARTICIPATIONS": (
        "Individual participations",
        "Participations individuelles",
        "Participações individuais",
    ),
    "REPEATED_ATTEMPTS": ("Repeated attempts", "Tentatives répétées", "Tentativas repetidas"),
    "EMPLOYEE_COMPLIANCE_RATE": (
        "Employee compliance rate",
        "Taux de conformité des employés",
        "Taxa de conformidade dos colaboradores",
    ),
    "TRAINING_COMPLIANCE_RATE": (
        "Mandatory training compliance rate",
        "Taux de conformité des formations obligatoires",
        "Taxa de conformidade das formações obrigatórias",
    ),
    "OBLIGATION_COMPLIANCE_RATE": (
        "Obligation compliance rate (training and certifications)",
        "Taux de conformité des obligations (formations et certifications)",
        "Taxa de conformidade das obrigações (formações e certificações)",
    ),
    "UNRESOLVED_EMPLOYEES": (
        "Employees whose compliance could not be evaluated",
        "Employés dont la conformité n'a pas pu être évaluée",
        "Colaboradores cuja conformidade não pôde ser avaliada",
    ),
}

# By fact category, for facts without a translated sentence.
_CATEGORIES: dict[str, Text] = {
    "MISSING_DATA": ("Missing data", "Données manquantes", "Dados em falta"),
    "COVERAGE_LIMITATION": ("Partial data", "Données partielles", "Dados parciais"),
    "IDENTITY_MISMATCH": ("Identity mismatch", "Identité incohérente", "Identidade incoerente"),
    "UNRESOLVED_IDENTITY": (
        "Unresolved identity",
        "Identité non résolue",
        "Identidade por resolver",
    ),
    "MISSING_INFORMATION": ("Missing information", "Information manquante", "Informação em falta"),
    "DIRECTORY_CHANGE": (
        "Directory change",
        "Changement dans l'annuaire",
        "Alteração no diretório",
    ),
    "MANAGER_REFERENCE_ERROR": (
        "Invalid manager reference",
        "Référence de responsable invalide",
        "Referência de responsável inválida",
    ),
    "UNSUPPORTED_BUSINESS_UNIT": (
        "Unsupported business unit",
        "Unité non prise en charge",
        "Unidade não suportada",
    ),
    "MISSING_TRAINING_HOURS": (
        "Missing training hours",
        "Heures de formation manquantes",
        "Horas de formação em falta",
    ),
    "DATA_COVERAGE_LIMITATION": (
        "Partial provider data",
        "Données partielles du fournisseur",
        "Dados parciais do fornecedor",
    ),
    "PIFOR_CHANGE": (
        "Change of mandatory training codes",
        "Changement des codes de formation obligatoire",
        "Alteração dos códigos de formação obrigatória",
    ),
}
_TYPES: dict[FactType, Text] = {
    FactType.OBLIGATION: ("obligation", "obligation", "obrigação"),
    FactType.COMPLIANCE_SUMMARY: ("compliance", "conformité", "conformidade"),
    FactType.METRIC: ("indicator", "indicateur", "indicador"),
    FactType.COURSE_RECOMMENDATION: ("recommended course", "cours recommandé", "curso recomendado"),
    FactType.MANDATORY_ITEM: (
        "mandatory training",
        "formation obligatoire",
        "formação obrigatória",
    ),
    FactType.LEARNING_PATH: ("learning path", "parcours", "percurso de formação"),
    FactType.CERTIFICATION: ("certification", "certification", "certificação"),
    FactType.PLATFORM_ACCESS: ("platform access", "accès à la plateforme", "acesso à plataforma"),
    FactType.LEARNING_RECORD: (
        "recorded learning activity",
        "activité enregistrée",
        "atividade registada",
    ),
    FactType.SYNCHRONIZATION: ("synchronization", "synchronisation", "sincronização"),
    FactType.DATA_QUALITY_ISSUE: ("data issue", "anomalie de données", "anomalia de dados"),
    FactType.EMPLOYEE_MOVEMENT: ("directory movement", "mouvement", "movimento"),
}
_AGENTS: dict[AgentType, Text] = {
    AgentType.COMPLIANCE: ("Compliance", "Conformité", "Conformidade"),
    AgentType.ANALYTICS: ("Indicators", "Indicateurs", "Indicadores"),
    AgentType.LEARNING: ("Learning", "Formation", "Formação"),
    AgentType.DATA_QUALITY: ("Data quality", "Qualité des données", "Qualidade dos dados"),
    AgentType.SIMULATION: ("Simulation", "Simulation", "Simulação"),
}
_OF: Text = ("of", "sur", "de")
_DEADLINE: Text = ("deadline", "échéance", "prazo")
_EMPLOYEE: Text = ("Employee", "Employé", "Colaborador")
_COLON: Text = (": ", " : ", ": ")


def agent_label(agent: AgentType, language: Language) -> str:
    return pick(_AGENTS[agent], language)


def with_subject(subject: str, text: str, language: Language) -> str:
    return f"{subject}{pick(_COLON, language)}{text}" if subject else text


def _label(fact: ConsolidatedFinding, language: Language) -> str:
    if fact.metric:
        return pick(_METRICS[fact.metric], language)
    return pick(_CATEGORIES.get(fact.category or "", _TYPES[fact.finding_type]), language)


def fact_text(fact: ConsolidatedFinding, language: Language) -> str:
    """One fact as a sentence. Its figures come from the fact, never from a model."""
    colon = pick(_COLON, language)
    if fact.metric and fact.category in ("KPI_VALUE", "BUSINESS_UNIT_DIFFERENCE"):
        text = f"{_label(fact, language)}{f' - {fact.subject}' if fact.subject else ''}{colon}"
        text += format_value(fact.display_value or "N/A", language)
        if fact.unit == "PERCENT" and fact.denominator is not None:
            text += f" ({fact.numerator or 0:g} {pick(_OF, language)} {fact.denominator:g})"
        return f"{text}."
    if fact.finding_type is FactType.COURSE_RECOMMENDATION:
        text = f"{_label(fact, language)} ({fact.category})"
        if language is Language.ENGLISH:
            text += f". {readable(fact.statement)}"
    elif (text := translate(fact.statement, language)) is None:
        text = _label(fact, language)
        if fact.metric:
            text += f"{colon}{format_value(fact.display_value or 'N/A', language)}"
    if fact.due_date and fact.finding_type is not FactType.CERTIFICATION:
        text += f" ({pick(_DEADLINE, language)}{colon}{format_date(fact.due_date, language)})"
    if fact.subject and fact.finding_type is not FactType.SYNCHRONIZATION:
        text = f"{fact.subject}{colon}{text[:1].lower()}{text[1:]}"
    else:
        text = text[:1].upper() + text[1:]
    if fact.employee_id and fact.status:
        # Only for other people: the caller leaves out the identifier of the user.
        text = f"{pick(_EMPLOYEE, language)} {fact.employee_id} - {text}"
    return text if text.endswith(".") else f"{text}."


# --- Messages ---------------------------------------------------------------------------------

MESSAGES: dict[str, Text] = {
    "FORBIDDEN": (
        "You are not authorized to see this information, so nothing was retrieved.",
        "Vous n'êtes pas autorisé à consulter ces informations ; rien n'a été recherché.",
        "Não tem autorização para consultar esta informação; nada foi pesquisado.",
    ),
    "OUT_OF_SCOPE": (
        "This question is not about training, compliance, learning or their data, so it cannot "
        "be answered here.",
        "Cette question ne concerne ni la formation, ni la conformité, ni leurs données ; il "
        "n'est pas possible d'y répondre ici.",
        "Esta questão não diz respeito à formação, à conformidade nem aos seus dados; não é "
        "possível responder aqui.",
    ),
    "EXECUTION_FAILED": (
        "The information could not be retrieved at the moment. Please try again later.",
        "Les informations n'ont pas pu être récupérées pour le moment. Veuillez réessayer plus "
        "tard.",
        "Não foi possível obter a informação neste momento. Tente novamente mais tarde.",
    ),
    "NO_DATA": (
        "No matching record was found for this question within your authorized scope.",
        "Aucun enregistrement ne correspond à cette question dans votre périmètre autorisé.",
        "Não foi encontrado nenhum registo para esta questão no seu âmbito autorizado.",
    ),
    "SUMMARY": (
        "Here is what the verified records show.",
        "Voici ce que montrent les enregistrements vérifiés.",
        "Eis o que mostram os registos verificados.",
    ),
    "UNAVAILABLE": (
        "{agent}: the information could not be retrieved, so this answer is incomplete",
        "{agent} : les informations n'ont pas pu être récupérées, la réponse est donc incomplète",
        "{agent}: não foi possível obter a informação, pelo que a resposta está incompleta",
    ),
    "NOT_FOUND": (
        "{agent}: no matching record was found",
        "{agent} : aucun enregistrement correspondant",
        "{agent}: nenhum registo correspondente",
    ),
    "CONFLICT": (
        "Contradictory records, none of which is preferred: {values}. Check the sources",
        "Enregistrements contradictoires, aucun n'est privilégié : {values}. Vérifiez les sources",
        "Registos contraditórios, sem preferência por nenhum: {values}. Verifique as fontes",
    ),
    "FALLBACK": (
        "This answer was written automatically from the verified records, without the language "
        "model",
        "Cette réponse a été rédigée automatiquement à partir des enregistrements vérifiés, sans "
        "le modèle de langage",
        "Esta resposta foi redigida automaticamente a partir dos registos verificados, sem o "
        "modelo de linguagem",
    ),
    "PRIORITY": (
        "Most urgent action: {title}.",
        "Action la plus urgente : {title}.",
        "Ação mais urgente: {title}.",
    ),
}

# The model was not needed for these, so the answer is complete without it.
PLANNED_REASONS = frozenset(
    {
        FallbackReason.SIMPLE_ANSWER,
        FallbackReason.NO_DATA,
        FallbackReason.CLARIFICATION_REQUIRED,
        FallbackReason.FORBIDDEN,
        FallbackReason.OUT_OF_SCOPE,
        FallbackReason.EXECUTION_FAILED,
    }
)


def message(key: str, language: Language, **values: str) -> str:
    return pick(MESSAGES[key], language).format(**values)


_WHICH_EMPLOYEE: Text = (
    "Which employee do you mean? Please give one full name or identifier.",
    "De quel employé s'agit-il ? Indiquez un seul nom complet ou identifiant.",
    "A que colaborador se refere? Indique um único nome completo ou identificador.",
)
_WHOSE_DATA: Text = (
    "Whose data do you mean: your own, your team's, the organization's, or one employee's?",
    "De quelles données s'agit-il : les vôtres, celles de votre équipe, de l'organisation ou "
    "d'un employé ?",
    "A que dados se refere: aos seus, aos da sua equipa, aos da organização ou aos de um "
    "colaborador?",
)
_R = ClarificationReason
_CLARIFICATIONS: dict[ClarificationReason, Text] = {
    _R.SCOPE_UNCERTAIN: _WHOSE_DATA,
    _R.UNREPORTED_NAME: _WHOSE_DATA,
    _R.GROUP_NOT_STATED: _WHOSE_DATA,
    _R.SEVERAL_RECORDS: (
        "Which movement or directory record do you mean? Please give one identifier.",
        "De quel mouvement ou enregistrement s'agit-il ? Indiquez un seul identifiant.",
        "A que movimento ou registo se refere? Indique um único identificador.",
    ),
    _R.BUSINESS_UNIT_NOT_IN_QUESTION: (
        "Which business unit do you mean? Please give its exact name.",
        "De quelle unité s'agit-il ? Indiquez son nom exact.",
        "A que unidade se refere? Indique o nome exato.",
    ),
}


def clarification(reason: ClarificationReason | None, language: Language) -> str:
    """Without a known reason, several people match or the person is missing."""
    return pick(_CLARIFICATIONS.get(reason, _WHICH_EMPLOYEE), language)


# --- Suggestions ------------------------------------------------------------------------------

_ACTION_TITLES: dict[str, Text] = {
    "OBLIGATION": (
        "Complete the mandatory item: {subject}",
        "Terminer l'élément obligatoire : {subject}",
        "Concluir o item obrigatório: {subject}",
    ),
    "REMINDER": (
        "Prepare a reminder to {employee} about: {subject}",
        "Préparer un rappel pour {employee} au sujet de : {subject}",
        "Preparar um lembrete para {employee} sobre: {subject}",
    ),
    "COURSE_RECOMMENDATION": (
        "Look at the course: {subject} ({category})",
        "Consulter le cours : {subject} ({category})",
        "Consultar o curso: {subject} ({category})",
    ),
    "LEARNING_PATH": (
        "Continue the learning path: {subject}",
        "Poursuivre le parcours : {subject}",
        "Continuar o percurso de formação: {subject}",
    ),
    "METRIC": (
        "Review the indicator: {label}",
        "Examiner l'indicateur : {label}",
        "Analisar o indicador: {label}",
    ),
    "DATA_QUALITY_ISSUE": (
        "Review the exception: {label}, {subject}",
        "Examiner l'anomalie : {label}, {subject}",
        "Analisar a anomalia: {label}, {subject}",
    ),
    "OTHER": ("Review: {subject}", "Examiner : {subject}", "Analisar: {subject}"),
}


def action_title(fact: ConsolidatedFinding, action: ActionType, language: Language) -> str:
    kind = fact.finding_type.value
    if action is ActionType.PREPARE_REMINDER and fact.employee_id:
        kind = "REMINDER"
    elif fact.finding_type is FactType.MANDATORY_ITEM:
        kind = "OBLIGATION"
    label = _label(fact, language)
    if fact.metric and fact.subject:
        label += f" ({fact.subject})"
    return pick(_ACTION_TITLES.get(kind, _ACTION_TITLES["OTHER"]), language).format(
        subject=fact.subject or label,
        employee=fact.employee_id or "",
        category=fact.category or "",
        label=label,
    )


_FOLLOW_UPS: dict[tuple[AgentType, UserRole], Sequence[Text]] = {
    (AgentType.COMPLIANCE, UserRole.EMPLOYEE): (
        (
            "Which of my mandatory trainings are due soon?",
            "Quelles sont mes formations obligatoires à échéance proche ?",
            "Quais das minhas formações obrigatórias têm prazo próximo?",
        ),
        (
            "Which of my certifications expire soon?",
            "Lesquelles de mes certifications expirent bientôt ?",
            "Quais das minhas certificações expiram em breve?",
        ),
    ),
    (AgentType.LEARNING, UserRole.EMPLOYEE): (
        (
            "What is my learning path progress?",
            "Quelle est ma progression dans mon parcours de formation ?",
            "Qual é o meu progresso no percurso de formação?",
        ),
        (
            "Which learning platforms can I access?",
            "À quelles plateformes de formation ai-je accès ?",
            "A que plataformas de formação tenho acesso?",
        ),
    ),
    (AgentType.COMPLIANCE, UserRole.MANAGER): (
        (
            "Which overdue mandatory trainings does my team have?",
            "Quelles formations obligatoires sont en retard dans mon équipe ?",
            "Que formações obrigatórias estão em atraso na minha equipa?",
        ),
        (
            "Which certifications expire soon in my team?",
            "Quelles certifications expirent bientôt dans mon équipe ?",
            "Que certificações expiram em breve na minha equipa?",
        ),
    ),
    (AgentType.ANALYTICS, UserRole.MANAGER): (
        (
            "What is the implementation rate of my team's training requests?",
            "Quel est le taux de réalisation des demandes de formation de mon équipe ?",
            "Qual é a taxa de realização dos pedidos de formação da minha equipa?",
        ),
    ),
    (AgentType.ANALYTICS, UserRole.TRAINING): (
        (
            "What is the implementation rate of approved training requests in the organization?",
            "Quel est le taux de réalisation des demandes approuvées dans l'organisation ?",
            "Qual é a taxa de realização dos pedidos aprovados na organização?",
        ),
        (
            "How complete is the learning activity data of each provider?",
            "Les données d'activité de chaque fournisseur sont-elles complètes ?",
            "Os dados de atividade de cada fornecedor estão completos?",
        ),
    ),
    (AgentType.DATA_QUALITY, UserRole.TRAINING): (
        (
            "Which imported training records have unresolved identities?",
            "Quels enregistrements de formation importés ont une identité non résolue ?",
            "Que registos de formação importados têm a identidade por resolver?",
        ),
        (
            "Which directory records have an invalid manager reference?",
            "Quels enregistrements de l'annuaire ont une référence de responsable invalide ?",
            "Que registos do diretório têm uma referência de responsável inválida?",
        ),
    ),
    (AgentType.COMPLIANCE, UserRole.TRAINING): (
        (
            "Which mandatory trainings are overdue in the organization?",
            "Quelles formations obligatoires sont en retard dans l'organisation ?",
            "Que formações obrigatórias estão em atraso na organização?",
        ),
    ),
}


def follow_ups(
    agents: Sequence[AgentType], role: UserRole, question: str, language: Language
) -> list[str]:
    """At most three questions the role may ask, about the same subjects first."""
    ordered = list(dict.fromkeys([*agents, *(agent for agent, _ in _FOLLOW_UPS)]))
    texts = [
        pick(text, language)
        for position in range(2)
        for agent in ordered
        for text in _FOLLOW_UPS.get((agent, role), ())[position : position + 1]
    ]
    return [text for text in texts if text.casefold() != question.casefold()][:3]
