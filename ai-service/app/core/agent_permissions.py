from app.schemas.agent import AgentType, DataScope, ExecutionPlan, UserRole

ROLE_AGENTS: dict[UserRole, frozenset[AgentType]] = {
    UserRole.EMPLOYEE: frozenset({AgentType.COMPLIANCE, AgentType.LEARNING}),
    UserRole.MANAGER: frozenset(
        {AgentType.COMPLIANCE, AgentType.ANALYTICS, AgentType.LEARNING, AgentType.SIMULATION}
    ),
    UserRole.TRAINING: frozenset(AgentType),
    UserRole.FINANCE: frozenset(),
}

ROLE_SCOPES: dict[UserRole, DataScope] = {
    UserRole.EMPLOYEE: DataScope.PERSONAL,
    UserRole.MANAGER: DataScope.DIRECT_REPORTS,
    UserRole.TRAINING: DataScope.COMPANY,
    UserRole.FINANCE: DataScope.PERSONAL,
}

# From narrowest to widest; each scope includes the previous ones.
_SCOPE_ORDER = [DataScope.PERSONAL, DataScope.DIRECT_REPORTS, DataScope.COMPANY]


def is_scope_authorized(role: UserRole, requested: DataScope) -> bool:
    return _SCOPE_ORDER.index(requested) <= _SCOPE_ORDER.index(ROLE_SCOPES[role])


def is_access_authorized(role: UserRole, agent: AgentType, scope: DataScope | None) -> bool:
    return agent in ROLE_AGENTS[role] and (scope is None or is_scope_authorized(role, scope))


def is_plan_authorized(role: UserRole, plan: ExecutionPlan) -> bool:
    return all(is_access_authorized(role, task.agent, task.scope) for task in plan.tasks)


def effective_scope(role: UserRole, requested: DataScope | None) -> DataScope:
    """Own data, or else everything the role may see. `requested` must be authorized."""
    return DataScope.PERSONAL if requested is DataScope.PERSONAL else ROLE_SCOPES[role]
