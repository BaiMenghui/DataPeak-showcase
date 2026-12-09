"""Correlate user-visible failures with server logs using server-generated IDs."""
import logging
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)
REQUEST_ID_HEADER = "X-Request-ID"


def request_id(request: Request) -> str:
    if not hasattr(request.state, "request_id"):
        request.state.request_id = uuid4().hex
    return request.state.request_id


async def attach_request_id(request: Request, call_next):
    identifier = request_id(request)
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error("request_id=%s | unhandled_error=%s", identifier, type(exc).__name__)
        response = JSONResponse({"detail": "服务暂时无法处理请求，请稍后重试。"}, status_code=500)
    response.headers[REQUEST_ID_HEADER] = identifier
    if response.status_code >= 400:
        route = request.scope.get("route")
        logger.info("request_id=%s | route=%s | status=%d", identifier,
                    getattr(route, "path", "unmatched"), response.status_code)
    return response
