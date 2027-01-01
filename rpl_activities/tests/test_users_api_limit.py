"""Many requests at once reach the users API a few at a time: see api_lifespan.py."""

import asyncio

import httpx

from rpl_activities.src.config import api_lifespan, env


def test_calls_to_the_users_api_wait_for_their_turn(monkeypatch):
    now = most = 0

    async def users_api(reader, writer):
        nonlocal now, most
        while await reader.readuntil(b"\r\n\r\n"):
            now += 1
            most = max(most, now)
            await asyncio.sleep(0.01)
            now -= 1
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    async def quiet(reader, writer):
        try:
            await users_api(reader, writer)
        except asyncio.IncompleteReadError:
            writer.close()

    async def run():
        server = await asyncio.start_server(quiet, "127.0.0.1", 0)
        monkeypatch.setattr(env, "USERS_API_URL", "http://127.0.0.1:%d" % server.sockets[0].getsockname()[1])
        async with api_lifespan.users_api_conn_lifespan(None) as state:
            answers = await asyncio.gather(*[state["users_api_client"].get("/") for _ in range(150)])
        server.close()
        return answers

    answers = asyncio.run(run())
    assert {answer.status_code for answer in answers} == {httpx.codes.OK}
    assert most <= api_lifespan.MAX_CALLS_TO_USERS_API
