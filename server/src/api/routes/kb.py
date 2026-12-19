"""Knowledge-base routes remain unavailable until tenant isolation and safe indexing are qualified."""
from fastapi import APIRouter, HTTPException, status
from src.api.auth import User, require_roles

router = APIRouter()
_UNAVAILABLE = HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Knowledge-base features are unavailable pending safe index and tenant qualification.")

@router.post("/ingest")
async def kb_ingest(current_user: User = require_roles("admin")):
    raise _UNAVAILABLE

@router.post("/extract-image")
async def kb_extract_image(current_user: User = require_roles("admin")):
    raise _UNAVAILABLE

@router.post("/ingest-image")
async def kb_ingest_image(current_user: User = require_roles("admin")):
    raise _UNAVAILABLE

@router.get("/stats")
async def kb_stats(current_user: User = require_roles("admin")):
    raise _UNAVAILABLE

@router.delete("/reset")
async def kb_reset(current_user: User = require_roles("admin")):
    raise _UNAVAILABLE
