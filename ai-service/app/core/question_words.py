"""Vocabulary for telling groups from people in English, French, German and Spanish questions.

Words are compared without case or accents. A missing word costs at most one clarification;
it can never give access to data.
"""

import re

# Groups whose extent is clear. Plural "units": one unit can be somebody's own.
TEAM = re.compile(
    r"\b(?:teams?|direct reports?|equipes?|collaborateurs directs|equipos?|direkte[nr]? berichte)\b"
)
ORGANIZATION = re.compile(
    r"\b(?:company|organi[sz]ation(?:al|s)?|(?:business )?units|departments|divisions|workforce"
    r"|entreprise|societe|unites|departements|directions"
    r"|unternehmen\w*|firma|organisationseinheiten|geschaftsbereiche\w*|bereiche\w*|abteilungen"
    r"|empresa|organizacion|unidades|departamentos)\b"
)
# Groups that do not say whether the team or the organization is meant.
GROUP = re.compile(
    r"\b(?:our|ours|we|us|who|everyone|everybody|employees|people|staff|colleagues|learners"
    r"|notre|nos|nous|qui|employes|salaries|collaborateurs|collegues|tous"
    r"|unser\w*|wir|wer|alle|mitarbeitenden?|beschaftigten?|kollegen"
    r"|nuestr[oa]s?|nosotros|quien|quienes|empleados|todos)\b"
)
# One unit. It is a group, but does not say which one.
ONE_GROUP = re.compile(
    r"\b(?:unit|department|division|unite|departement|direction|geschaftsbereich|bereich"
    r"|abteilung|unidad|departamento)\b"
)
# One person who is not named.
ONE_PERSON = re.compile(
    r"\b(?:employee|colleague|person|someone|somebody|he|she|him|her|his"
    r"|employe|employee|salariee?|collegue|collaborateur|collaboratrice|personne|il|elle|lui"
    r"|mitarbeiter|mitarbeiterin|kollege|kollegin|er|sie|ihn|ihm"
    r"|empleado|empleada|colega|persona|ella)\b"
)
# The user's own data.
OWN = re.compile(r"\b(?:my|mine|myself|mon|ma|mes|mein\w*|mi|mis|meus?|minhas?)\b")
# One part of the question builds on the answer to another part.
BUILDS_ON = re.compile(
    r"\b(?:based on|(?:those|these) gaps|for (?:them|those|these)|accordingly"
    r"|en fonction de|a partir de|base[es]* sur|ces (?:lacunes|ecarts|retards)"
    r"|basierend auf|auf (?:dieser )?(?:basis|grundlage)|diese lucken"
    r"|basad[oa]s? en|en base a|esas (?:brechas|lagunas)|com base|basead[oa]s? (?:em|n)\w*)\b"
)

PREPOSITIONS = frozenset("of for about by from de du pour sur von fur uber bei para sobre".split())
# A word that usually comes right before the name of a person.
BEFORE_NAME = PREPOSITIONS | frozenset(
    "is are was has have had does did do can could should must will would and or vs versus with "
    "than show give list check compare tell find employee colleague named called mr mrs ms "
    "est a ont doit peut et ou avec que montre affiche donne liste compare verifie employe "
    "salarie collegue collaborateur m mme monsieur madame "
    "ist hat hatte muss kann soll und oder mit als zeige zeig gib vergleiche prufe mitarbeiter "
    "kollege kollegin herr frau "
    "es esta ha tiene debe puede y o con muestra dame compara empleado colega senor senora".split()
)
# "for cybersecurity training": the unknown word describes a course.
COURSES = frozenset(
    "training trainings course courses certification certifications certificate certificates "
    "module modules schulung schulungen kurs kurse zertifizierung zertifizierungen".split()
)

KNOWN = (
    BEFORE_NAME
    | COURSES
    | frozenset(
        # English
        "the an this that these those it its they them their there i me my mine you your we our "
        "ours us he she him her his what which who whom whose when where why how much many more "
        "most less least few fewer all any each every everyone everybody some no not never yet "
        "still already only also just both other another than then if in on at to into as per "
        "across between among within during since until before after over under above below "
        "through without against out up down be been being am were may might shall need needs "
        "needed please get see know want make take go went want let lets now today currently "
        "current year years month months week weeks day days quarter quarterly monthly yearly "
        "annual date dates period last next previous past latest recent new old first second "
        "compliance compliant noncompliant non rate rates ratio percentage percent share number "
        "numbers total totals count counts average averages mean sum figure figures metric "
        "individual main approaching approach expiry expiring expire expires expired expiration "
        "metrics kpi kpis indicator indicators statistics stats analytics overview summary "
        "summarize report reports dashboard data coverage quality missing incomplete complete "
        "completed completes completion unfinished finish finished started start starts begin "
        "progress pending approved approve rejected request requests requested implementation "
        "implemented implement activity activities active inactive recorded record records "
        "status statuses state distribution breakdown hour hours minutes time spent duration "
        "participation participations participant participants participate participated learner "
        "learners learning learn mandatory required requirement requirements optional "
        "obligation obligations deadline deadlines due overdue late risk risks risky expired "
        "expire expires expiring expiration upcoming outstanding assigned assignment assignments "
        "catalogue catalog provider providers content skill skills development level team teams "
        "employees colleagues person people persons staff workforce manager managers direct "
        "company wide organization organisation organizational business unit units department "
        "departments division divisions group groups population internal external unknown "
        "identify identifies explain describe display analyze analyse rank ranking ranked sort "
        "order highest lowest high low higher lower best worst better worse top bottom good bad "
        "performance perform performing performs performer performers gap gaps difference "
        "differences trend trends evolution improve improvement attention requiring requires "
        "require priority priorities urgent action actions recommend recommended recommendation "
        "suggest suggests suggested suggestion suggestions propose proposed advise advice step "
        "steps measures immediate important "
        "recommendations focus attended taken done doing far so against target targets expected "
        "actual results result evidence details detail list lists stand stands s t re ve ll d "
        "compared comparison comparing highlight calculate evaluate measure provide "
        "question questions think believe wonder work works working help look "
        "gdpr hr bu ifcam linkedin pluralsight supplementary fy ytd "
        "january february march april june july august september october november december "
        # English, about the directory and its sources
        "directory directories synchronization synchronisation sync synchronized synchronised "
        "import imports imported importing movement movements moved identity identities record "
        "reference references referenced exception exceptions investigate investigation "
        "investigating preserved preserve preserves kept keep lost history historical earlier "
        "original change changes changed changing added removed modified deleted field fields "
        "value values column columns source sources file files row rows matched match matches "
        "matching unmatched unresolved resolved resolve ambiguous conflicting conflict conflicts "
        "reconciliation reconcile reconciled discrepancy discrepancies inconsistency "
        "inconsistencies inconsistent issue issues error errors problem problems diagnostic "
        "diagnostics information email emails alias aliases address externalid movementid "
        "identifier identifiers internalization internalisation internalized joiner joiners "
        "departure departures leaver leavers mobility recalculation recalculated pifor unchanged "
        "invalid valid unsupported supported empty fallback duplicate duplicates duplicated "
        "happened happen happens affected affect affects impact impacts caused cause reason "
        "reasons applied apply latest linked link register previously correct corrected "
        "correction corrective trace traceability trusted reliable limitation limitations "
        "because whether again effective "
        # French
        "annuaire synchronisation importation importations mouvement mouvements identite "
        "identites enregistrement enregistrements anomalie anomalies enquete analyser explique "
        "expliquer conserve conservee conservees preserve preservee historique changement "
        "changements change modifie modifiee modifies modifiees ajoute ajoutes supprime supprimes "
        "champ champs valeur valeurs fichier fichiers ligne lignes rapproche rapprochement non "
        "resolue resolues resolus ambigue ambigues erreur erreurs probleme problemes diagnostics "
        "information informations adresse adresses email courriel identifiant identifiants "
        "applique appliquee appliques appliquees concerne concernes resoudre "
        "internalisation arrivee arrivees depart departs mobilite derniere qualite incoherence "
        "incoherences exigent "
        "le la les l un une des au aux ce cet cette ces c j je mon ma mes tu ton ta tes vous "
        "votre vos nous notre nos il elle ils elles on se sa son ses leur leurs lui en y dans par "
        "entre chez sans sous plus moins ne n pas qu quoi quel quelle quels quelles qui quand "
        "comment combien pourquoi sont ete etre avoir avons as ai doivent faut t depuis jusqu "
        "avant apres pendant tous toutes tout toute chaque aujourd hui actuel actuelle annee "
        "annees mois semaine semaines jour jours trimestre dernier derniere derniers prochain "
        "prochaine conformite conforme conformes taux moyenne moyen nombre pourcentage chiffre "
        "chiffres indicateur indicateurs synthese resume rapport tableau bord donnees couverture "
        "manquantes manquant manquants formation formations cours obligatoire obligatoires "
        "demande demandes approuvee approuvees approuve refusee refusees attente mise oeuvre "
        "realisation realisee realisees activite activites enregistree enregistrees statut "
        "statuts repartition heure heures participations retard retards echeance echeances "
        "risque risques expire expiree expirees bientot prochainement termine terminee terminees "
        "suivi suivie suivies commence equipe equipes entreprise societe organisation unite "
        "unites metier affaires departement departements direction directions groupe groupes "
        "employes salaries collaborateurs collegues directs internes externes personnes personne "
        "comparer identifie identifier necessitant attention plus elevee eleve faible "
        "meilleure meilleur pire ecart ecarts priorite prioritaire completer reste restent faire "
        # German
        "der die das den dem des ein eine einen einem einer eines kein keine ich mein meine "
        "meinem meinen meiner du dein wir uns unser unsere unserem unseren unserer er sie ihr "
        "ihre ihren ihm ihn es sich was wer wie wo wann warum viel viele welche welcher welches "
        "welchen sind war waren haben noch nicht schon im in am an auf aus zu zum zur nach vor "
        "seit bis zwischen pro durch ohne alle aller allen jede jeder heute aktuell jahr jahre "
        "monat woche tage letzte letzten nachste nachsten compliance quote rate anteil anzahl "
        "durchschnitt durchschnittliche gesamt kennzahl kennzahlen ubersicht bericht daten "
        "abdeckung fehlende pflichtschulung pflichtschulungen verpflichtend antrag antrage "
        "genehmigt genehmigte genehmigten abgelehnt umsetzung umsetzungsquote umgesetzt "
        "aktivitat aktivitaten status verteilung stunde stunden schulungsstunden teilnahme "
        "teilnahmen uberfallig uberfallige frist fristen risiko abgelaufen ablaufen "
        "abgeschlossen offen offene stand machen team teams unternehmen firma organisation "
        "geschaftsbereich geschaftsbereiche geschaftsbereichen bereich bereiche bereichen "
        "abteilung abteilungen gruppe mitarbeitende mitarbeitenden beschaftigte beschaftigten "
        "kollegen interne externe hochste niedrigste beste schlechteste meisten wenigsten "
        "verzeichnis verzeichnisses synchronisierung synchronisation import importe bewegung "
        "bewegungen identitat identitaten datensatz datensatze abweichung abweichungen ausnahme "
        "ausnahmen untersuche erklare erhalten geandert anderung anderungen hinzugefugt entfernt "
        "feld felder wert werte datei quelle quellen ungeklart ungeklarte zugeordnet fehler "
        "problem probleme diagnose adresse kennung letzter qualitat datenqualitat wurde wurden "
        "ob passiert historische aufmerksamkeit erfordern "
        # Spanish
        "directorio sincronizacion importacion importaciones movimiento movimientos identidad "
        "identidades registro registros excepcion excepciones investiga explica conservo "
        "conservada historial historica cambio cambios cambiado anadidos eliminados modificados "
        "campo campos valor valores archivo fuente fuentes resueltas error errores problema "
        "problemas diagnostico correo identificador calidad durante requieren fue si "
        "el los las lo una unos unas del al mi mis tu su sus nuestro nuestra nuestros nuestras "
        "nosotros se me no ni cual cuales quien quienes cuando como cuanto cuantos cuanta "
        "cuantas donde son han estan tienen hay entre sin por en cada todo toda todos todas hoy "
        "actual ano mes semana dia ultimo ultima proximo proxima cumplimiento cumple cumplen tasa "
        "porcentaje promedio media numero total resumen informe datos cobertura faltantes "
        "formacion formaciones curso cursos obligatorio obligatoria obligatorias capacitacion "
        "solicitud solicitudes aprobada aprobadas rechazadas pendiente pendientes implementacion "
        "actividad actividades estado distribucion hora horas participacion atrasado atrasada "
        "atrasados retraso vencido vencida vencidas plazo plazos riesgo completado completar "
        "equipo equipos empresa organizacion unidad unidades negocio departamento departamentos "
        "grupo empleados personas internos externos identifica mas menos mayor menor mejor peor "
        "atencion requiere brecha prioridad "
        # Advice, in French, German, Spanish and Portuguese
        "recommande recommander recommandez propose proposer suggere conseille mesures etapes "
        "empfiehl empfehle empfehlen massnahmen schritte recomienda recomendar sugiere propon "
        "acciones medidas pasos recomenda recomende sugere sugira proponha acoes passos".split()
    )
)
