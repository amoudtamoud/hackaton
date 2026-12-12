from app.core.config import Settings, get_settings


async def test_status_without_configuration(client):
    response = await client.get("/api/ai/llm/status")

    assert response.status_code == 200
    assert response.json() == {
        "configured": False,
        "provider": "openai_compatible",
        "model": None,
    }


async def test_status_does_not_expose_key_or_url(app, client):
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        llm_model="test-model",
        llm_api_key="sk-secret",
        llm_base_url="http://llm.internal/v1",
    )

    response = await client.get("/api/ai/llm/status")

    assert response.json() == {
        "configured": True,
        "provider": "openai_compatible",
        "model": "test-model",
    }
