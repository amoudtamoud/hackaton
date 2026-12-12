async def test_health_works_without_llm_key_or_backend(client):
    response = await client.get("/api/ai/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "learning-ai-service",
        "environment": "development",
        "mock_backend": True,
    }
