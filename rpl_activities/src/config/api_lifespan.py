from contextlib import asynccontextmanager
from fastapi import FastAPI
import httpx
from rpl_activities.src.config import env
from rpl_activities.src.config.shutdown import notice_stop_signals

# Every request asks the users API who is calling. With about 50 at once, the users API runs out of database
# connections and answers nobody for 30 seconds, and that many arrive when everybody who waits for a result
# connects again after a restart. The rest wait here for their turn, a few milliseconds.
MAX_CALLS_TO_USERS_API = 15


@asynccontextmanager
async def users_api_conn_lifespan(app: FastAPI):
    notice_stop_signals()
    async with httpx.AsyncClient(
        base_url=env.USERS_API_URL,
        timeout=httpx.Timeout(60.0),
        limits=httpx.Limits(max_connections=MAX_CALLS_TO_USERS_API),
    ) as client:
        yield {"users_api_client": client}
