from __future__ import annotations

from fastapi import APIRouter, Request, Response

from api.dependencies import services
from schemas import BootstrapResponse, LocalTokenResponse

router = APIRouter()


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/workbench/local-token", response_model=LocalTokenResponse)
def local_token(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return LocalTokenResponse(token=request.app.state.local_security.token)


@router.get("/workbench/bootstrap", response_model=BootstrapResponse)
def bootstrap(request: Request):
    return services(request).bootstrap.load()
