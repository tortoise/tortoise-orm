# pylint: disable=E0401,E0611

import asyncio
import logging

from tornado.web import Application, RequestHandler

from models import Users

from tortoise import Tortoise


logging.basicConfig(level=logging.DEBUG)


class MainHandler(RequestHandler):
    async def get(self):
        users = await Users.all()
        self.write({"users": [str(user) for user in users]})


class AddUserHandler(RequestHandler):
    async def post(self):
        user = await Users.create(name="New User")
        self.write({"user": str(user)})


def make_app():
    return Application([(r"/", MainHandler), (r"/user", AddUserHandler)])


async def main():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["models"]})
    await Tortoise.generate_schemas()

    app = make_app()
    app.listen(5000)
    try:
        await asyncio.Event().wait()
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    asyncio.run(main())
