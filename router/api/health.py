from fastapi import APIRouter

from router import __version__

router = APIRouter()


@router.get("/health")
async def health() -> dict:
    return {"ok": True, "service": "model-router", "version": __version__}
