from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Annotated

import anyio
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import FileResponse

from api.dependencies import services
from application.artifacts.ports import ArtifactBytes, ArtifactFile, ArtifactRead

router = APIRouter()


class _ArtifactFileResponse(FileResponse):
    """保留 FileResponse 的 Range 和附件头；所有分支只使用已验证的描述符。"""

    def __init__(self, download: ArtifactFile):
        self._file = download.file
        try:
            super().__init__(
                "", media_type=download.content_type, filename=download.filename, stat_result=download.info
            )
        except BaseException:
            self._file.close()
            raise

    @asynccontextmanager
    async def _open_file(self):
        yield anyio.wrap_file(self._file)

    async def __call__(self, scope, receive, send):
        # pathsend 会绕过 _open_file；无效 Range、断连等也必须关闭已打开的文件。
        extensions = dict(scope.get("extensions", {}))
        extensions.pop("http.response.pathsend", None)
        with self._file:
            await super().__call__({**scope, "extensions": extensions}, receive, send)


@router.get(
    "/workbench/artifacts/{artifact_id}",
    response_class=Response,
    responses={
        200: {
            "description": (
                "普通附件保留实际媒体类型；execution_spool 为 application/octet-stream，"
                "change_set_patch 为 text/x-diff；两类受管产物均支持 offset/limit 分页，"
                "末页可短读，offset 等于存储大小时返回空页。"
            ),
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
                "text/x-diff": {"schema": {"type": "string", "format": "binary"}},
                "*/*": {"schema": {"type": "string", "format": "binary"}},
            },
            "headers": {"X-Artifact-Size": {"description": "仅受管输出：存储总字节数", "schema": {"type": "integer"}}},
        },
        403: {"description": "无权读取、关联无效或文件校验失败"},
        404: {"description": "产物不存在；change_set_patch 已登记但文件缺失且非 finalize_failed"},
        409: {"description": "change_set_patch 只有 finalize_failed 元数据、无可下载文件"},
        416: {"description": "offset 超出受管产物字节数、分页参数越界或普通产物不支持分页"},
    },
)
def artifact(
    artifact_id: str,
    request: Request,
    conversation_id: Annotated[
        str | None,
        Query(description="execution_spool/change_set_patch 必填，必须是所属 Run 的会话"),
    ] = None,
    offset: Annotated[int | None, Query(ge=0, le=2**63 - 1, description="字节起点，分页默认 0")] = None,
    limit: Annotated[int | None, Query(ge=1, le=65536, description="每页 1–65536 字节，分页默认 65536")] = None,
):
    """下载附件；execution_spool/change_set_patch 支持字节分页，普通附件保持整份下载。"""
    download = services(request).artifacts.download(artifact_id, ArtifactRead(conversation_id, offset, limit))
    if isinstance(download, ArtifactBytes):
        return Response(
            download.content,
            media_type=download.content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{download.filename}"',
                "Cache-Control": "no-store",
                "X-Artifact-Size": str(download.total_size),
            },
        )
    return _ArtifactFileResponse(download)
