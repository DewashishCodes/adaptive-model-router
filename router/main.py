import logging
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI

from router.api import health, messages
from router.config import load_settings
from router.core.session import SessionStore
from router.services.logstore import LogStore
from router.services.upstream import Upstream

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("router")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    routing = settings.routing

    app.state.settings = settings
    app.state.upstream = Upstream(settings.upstream_base_url, timeout=settings.request_timeout)
    app.state.logstore = LogStore(settings.db_path)
    app.state.sessions = SessionStore(
        sticky_turns=routing.hysteresis_sticky_turns if routing else 6,
        ttl_seconds=routing.hysteresis_ttl_seconds if routing else 1800,
    )

    if settings.disabled:
        log.warning("ROUTER_DISABLED=1 — pure passthrough, no routing")
    elif routing is None:
        log.warning("no routing config at %s — pure passthrough", settings.routing_config_path)
    else:
        log.info("routing %s → %s", list(routing.buckets), [t.model for t in routing.tiers.values()])
    log.info("upstream: %s | log: %s", settings.upstream_base_url, settings.db_path)

    try:
        yield
    finally:
        await app.state.upstream.aclose()
        app.state.logstore.close()


app = FastAPI(title="Adaptive Model Router", lifespan=lifespan)
app.include_router(health.router)
app.include_router(messages.router)
