from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from api.dependencies import services

router = APIRouter()


@router.get("/workbench/artifacts/{artifact_id}")
def artifact(artifact_id: str, request: Request):
    download = services(request).artifacts.download(artifact_id)
    return FileResponse(
        download.path,
        media_type=download.content_type,
        filename=download.filename,
    )
