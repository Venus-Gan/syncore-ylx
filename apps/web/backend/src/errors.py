from __future__ import annotations


class WorkbenchError(RuntimeError):
    """应用层可映射到 HTTP 的业务错误。"""

    def __init__(self, code: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class NotFoundError(WorkbenchError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, 404)


class ConflictError(WorkbenchError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, 409)


class ValidationError(WorkbenchError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, 422)
