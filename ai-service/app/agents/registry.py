from app.schemas.agent import AgentInfo, AgentType, FactType

# Specialists that are not executable can be planned but not run yet.
AGENT_REGISTRY: dict[AgentType, AgentInfo] = {
    agent.name: agent
    for agent in (
        AgentInfo(
            name=AgentType.COMPLIANCE,
            executable=True,
            description="Compliance status, mandatory training obligations and which to complete "
            "first, regulatory deadlines, overdue training, employees at risk and certification "
            "expiration. Not for learning paths, their modules, or comparisons between business "
            "units.",
            provides=[FactType.OBLIGATION],
        ),
        AgentInfo(
            name=AgentType.ANALYTICS,
            executable=True,
            description="Aggregated KPIs: training requests, implementation rate, training "
            "status, hours and participation, compliance rates and their comparison between "
            "business units, data coverage of these figures and executive insights.",
        ),
        AgentInfo(
            name=AgentType.LEARNING,
            executable=True,
            description="Learning path progress and its remaining, mandatory or next modules, "
            "course recommendations and learning plans, career development, training catalogue, "
            "learning history, choice of certifications, platform access, course cost and "
            "approval.",
            consumes=[FactType.OBLIGATION],
        ),
        AgentInfo(
            name=AgentType.DATA_QUALITY,
            executable=True,
            description="Directory changes and synchronization exceptions, employee movements "
            "(such as M001) and whether an identity was preserved, import diagnostics, missing "
            "information, unresolved identities and other source discrepancies. Not for KPIs.",
        ),
        AgentInfo(
            name=AgentType.SIMULATION,
            executable=False,
            description="Hypothetical scenarios, future compliance projections and impact of "
            "corrective actions.",
        ),
    )
}
