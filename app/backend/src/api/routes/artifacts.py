from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import FileResponse

from api.dependencies import services
from application.artifacts.ports import ArtifactBytes, ArtifactRead

router = APIRouter()


@router.get(
    "/workbench/artifacts/{artifact_id}",
    response_class=Response,
    responses={
        200: {
            "description": "普通附件或 execution_spool 原始字节；末页可短读，offset 等于存储大小时返回空页。",
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            "headers": {"X-Artifact-Size": {"description": "仅受管输出：存储总字节数", "schema": {"type": "integer"}}},
        },
        403: {"description": "无权读取、关联无效或文件校验失败"},
        404: {"description": "产物不存在"},
        416: {"description": "offset 超出已存储字节数或普通产物不支持分页"},
    },
)
def artifact(
    artifact_id: str,
    request: Request,
    conversation_id: Annotated[str | None, Query(description="execution_spool 必填，必须是所属 Run 的会话")] = None,
    offset: Annotated[int | None, Query(ge=0, le=2**63 - 1, description="字节起点，分页默认 0")] = None,
    limit: Annotated[int | None, Query(ge=1, le=65536, description="每页 1–65536 字节，分页默认 65536")] = None,
):
    """下载附件；仅 execution_spool 支持字节分页，指定 offset 或 limit 即分页，否则完整下载。"""
    download = services(request).artifacts.download(artifact_id, ArtifactRead(conversation_id, offset, limit))
    if isinstance(download, ArtifactBytes):
        return Response(
            download.content,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{download.filename}"',
                "Cache-Control": "no-store",
                "X-Artifact-Size": str(download.total_size),
            },
        )
    return FileResponse(
        download.path,
        media_type=download.content_type,
        filename=download.filename,
    )
