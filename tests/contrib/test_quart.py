import pytest
from quart import Quart

from tests.testmodels import Tournament
from tortoise.context import get_current_context
from tortoise.contrib.quart import register_tortoise


@pytest.mark.asyncio
async def test_register_tortoise_queries_from_requests() -> None:
    # Quart runs before_serving in the lifespan task and requests in other tasks.
    app = Quart(__name__)

    @app.route("/")
    async def index() -> str:
        tournament = await Tournament.create(name="quart")
        return str(await Tournament.filter(pk=tournament.pk).count())

    register_tortoise(
        app,
        db_url="sqlite://:memory:",
        modules={"models": ["tests.testmodels"]},
        generate_schemas=True,
    )

    async with app.test_app() as test_app:
        response = await test_app.test_client().get("/")
        assert response.status_code == 200
        assert await response.get_data(as_text=True) == "1"

    # after_serving releases the context again.
    assert get_current_context() is None
