import logging
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI

from router.api import health, messages
from router.config import load_settings
from router.services.upstream import Upstream

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("router")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    app.state.settings = settings
    app.state.upstream = Upstream(settings.upstream_base_url, timeout=settings.request_timeout)

    log.info("proxying to %s (routing %s)", settings.upstream_base_url,
             "disabled" if settings.disabled else "enabled")
    try:
        yield
    finally:
        await app.state.upstream.aclose()


app = FastAPI(title="Adaptive Model Router", lifespan=lifespan)
app.include_router(health.router)
app.include_router(messages.router)
