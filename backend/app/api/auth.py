"""Opt-in, same-origin account endpoints for the demo."""
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, SecretStr

from app.accounts import SESSION_TTL, AccountStore
from app.account_mfa import MfaRequired
from app.core.config import get_settings
from app.core.public_demo import PILOT_COOKIE, PublicDemoGate

ACCOUNT_COOKIE = "__Host-datapeak-account"
_gate = PublicDemoGate(per_session=5, total=30, concurrency=2)


class AccountRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            settings = get_settings()
            if not settings.public_demo or settings.account_db_path is None:
                raise HTTPException(status_code=404, detail="账号功能未启用")
            if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin") != settings.public_demo_origin:
                raise HTTPException(status_code=403, detail="请从本站操作账号")
            try:
                response = await handler(request)
            except RequestValidationError:
                raise HTTPException(status_code=422, detail="请检查请求格式") from None
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


router = APIRouter(prefix="/api/auth", route_class=AccountRoute)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_]+$")
    password: SecretStr = Field(min_length=12, max_length=128)


class Registration(Credentials):
    invitation: SecretStr = Field(min_length=43, max_length=43)


class Login(Credentials):
    mfa_code: SecretStr = Field(default=SecretStr(""), max_length=22)


class MfaSetup(BaseModel):
    password: SecretStr = Field(min_length=12, max_length=128)


class MfaConfirmation(BaseModel):
    code: SecretStr = Field(min_length=6, max_length=6)


class PasswordReset(BaseModel):
    code: SecretStr = Field(min_length=43, max_length=43)
    password: SecretStr = Field(min_length=12, max_length=128)


def account_store() -> AccountStore:
    settings = get_settings()
    return AccountStore(settings.account_db_path, settings.admin_mfa_key)


def _cookie(request: Request) -> str:
    return request.cookies.get(ACCOUNT_COOKIE, "")


def _start_browser_session(response: Response, user: dict, token: str) -> dict:
    response.set_cookie(ACCOUNT_COOKIE, token, max_age=SESSION_TTL, secure=True, httponly=True)
    response.delete_cookie(PILOT_COOKIE, secure=True, httponly=True)
    return {"user": user}


def signed_in_user(request: Request) -> dict | None:
    token = _cookie(request)
    return account_store().current_user(token) if token else None


@router.get("/me")
def current_user(request: Request):
    return {"user": signed_in_user(request)}


@router.post("/register", status_code=201)
def register(body: Registration, request: Request, response: Response):
    username = body.username.lower()
    with _gate.admit(username):
        result = account_store().register(
            username, body.password.get_secret_value(), body.invitation.get_secret_value(), _cookie(request),
        )
    if result is None:
        raise HTTPException(status_code=400, detail="无法开通账号，请检查邀请码或更换用户名")
    return _start_browser_session(response, *result)


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    username = body.username.lower()
    with _gate.admit(username):
        try:
            result = account_store().login(username, body.password.get_secret_value(), _cookie(request),
                                           body.mfa_code.get_secret_value().strip())
        except MfaRequired:
            raise HTTPException(401, {"code": "mfa_required", "message": "请输入验证器动态码或恢复码。"}) from None
    if result is None:
        raise HTTPException(status_code=401, detail="用户名、密码或验证信息不正确")
    return _start_browser_session(response, *result)


def _enrolling_user(request: Request) -> dict:
    user = signed_in_user(request)
    if user is None or request.headers.get("X-DataPeak-Account") != user["id"]:
        raise HTTPException(401, "请重新登录")
    if user["role"] not in ("operator", "owner") or user.get("mfa_enabled"):
        raise HTTPException(403, "当前账号无法绑定验证器")
    return user


@router.post("/mfa/setup")
def start_mfa(body: MfaSetup, request: Request):
    user = _enrolling_user(request)
    with _gate.admit(user["username"]):
        secret = account_store().start_mfa(user, _cookie(request), body.password.get_secret_value())
    if secret is None:
        raise HTTPException(400, "无法开始绑定，请确认当前密码。")
    return {"secret": secret}


@router.post("/mfa/confirm")
def confirm_mfa(body: MfaConfirmation, request: Request, response: Response):
    user = _enrolling_user(request)
    with _gate.admit(user["username"]):
        result = account_store().finish_mfa(user, _cookie(request), body.code.get_secret_value())
    if result is None:
        raise HTTPException(400, "验证码无效或绑定已过期，请检查后重试。")
    current, session, recovery = result
    return {**_start_browser_session(response, current, session), "recovery_codes": recovery}
@router.post("/logout")
def logout(request: Request, response: Response):
    token = _cookie(request)
    if token:
        account_store().logout(token)
    response.delete_cookie(ACCOUNT_COOKIE, secure=True, httponly=True)
    response.delete_cookie(PILOT_COOKIE, secure=True, httponly=True)
    return {"user": None}


@router.post("/reset-password")
def reset_password(body: PasswordReset, response: Response):
    with _gate.admit("password-reset"):
        success = account_store().reset_password(body.code.get_secret_value(), body.password.get_secret_value())
    if not success:
        raise HTTPException(400, "重置码无效或已过期")
    response.delete_cookie(ACCOUNT_COOKIE, secure=True, httponly=True)
    return {"user": None}
