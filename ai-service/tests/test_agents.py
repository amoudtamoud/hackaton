from app.schemas.agent import AgentType


async def test_implemented_specialists_are_executable(client):
    response = await client.get("/api/ai/agents")

    assert response.status_code == 200
    agents = response.json()
    assert {agent["name"] for agent in agents} == set(AgentType)
    assert all(agent["description"] for agent in agents)
    assert [a["name"] for a in agents if a["executable"]] == [
        "COMPLIANCE_AGENT",
        "ANALYTICS_AGENT",
        "LEARNING_AGENT",
        "DATA_QUALITY_AGENT",
    ]
