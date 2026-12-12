async def test_unknown_route_uses_error_format(client):
    response = await client.get("/api/ai/unknown")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "http_error", "message": "Not Found"}}


async def test_validation_error_does_not_echo_input(app, client):
    @app.get("/typed")
    async def typed(value: int): ...

    response = await client.get("/typed", params={"value": "secret-value"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert "secret-value" not in response.text


async def test_unexpected_error_hides_details(app, client):
    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret-value")

    response = await client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
