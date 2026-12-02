from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from app.core.config import get_settings
from app.core.database import get_session
from app.core.dependencies import get_current_user
from app.core.rate_limit import (
    RATE_LIMITED_MESSAGE,
    limit_login_by_ip,
    limit_register_by_ip,
    login_failure_limiter,
    rate_limited_error,
)
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
)
from app.schemas.errors import ACCOUNT_BANNED_ERROR, AUTH_ERRORS, error_responses
from app.schemas.user import UserRead
from app.services.auth_service import (
    authenticate_user,
    refresh_tokens,
    register_user,
    revoke_all_refresh_tokens,
    revoke_refresh_token,
)
from app.services.push_token_service import revoke_push_token_by_device

router = APIRouter(prefix="/auth", tags=["auth"])

RATE_LIMIT_ERROR = (429, "RATE_LIMITED", RATE_LIMITED_MESSAGE)


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Cadastrar novo usuário",
    description="Cria um novo usuário com senha criptografada. Limitado a 10 cadastros por hora "
    "por IP.",
    dependencies=[Depends(limit_register_by_ip)],
    responses=error_responses(
        (409, "EMAIL_ALREADY_REGISTERED", "Este e-mail já está cadastrado."),
        RATE_LIMIT_ERROR,
    ),
)
def register(payload: RegisterRequest, session: Session = Depends(get_session)) -> User:
    return register_user(session, payload)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Autenticar usuário",
    description="Valida e-mail e senha, retornando um token JWT de acesso. Limitado a 20 "
    "tentativas por minuto por IP e a 10 falhas a cada 15 minutos por e-mail.",
    dependencies=[Depends(limit_login_by_ip)],
    responses=error_responses(
        (401, "INVALID_CREDENTIALS", "E-mail ou senha inválidos."),
        ACCOUNT_BANNED_ERROR,
        RATE_LIMIT_ERROR,
    ),
)
def login(payload: LoginRequest, session: Session = Depends(get_session)) -> TokenResponse:
    settings = get_settings()
    email_key = payload.email.lower()
    if settings.rate_limit_enabled:
        # Barrado antes do bcrypt: tentativas contra uma conta já bloqueada não gastam CPU.
        retry_after = login_failure_limiter.retry_after(email_key)
        if retry_after is not None:
            raise rate_limited_error(retry_after)

    try:
        return authenticate_user(session, payload)
    except HTTPException as exc:
        if settings.rate_limit_enabled and exc.status_code == status.HTTP_401_UNAUTHORIZED:
            login_failure_limiter.record(email_key)
        raise


@router.get(
    "/me",
    response_model=UserRead,
    summary="Usuário autenticado",
    description="Retorna os dados do usuário associado ao token JWT informado.",
    responses=error_responses(*AUTH_ERRORS),
)
def read_me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Renovar sessão",
    description="Troca um refresh token válido por um novo par de access/refresh token "
    "(rotação: o refresh token usado é invalidado).",
    responses=error_responses(
        (401, "INVALID_REFRESH_TOKEN", "Refresh token inválido, expirado ou já utilizado."),
        ACCOUNT_BANNED_ERROR,
    ),
)
def refresh(payload: RefreshRequest, session: Session = Depends(get_session)) -> TokenResponse:
    return refresh_tokens(session, payload.refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Encerrar sessão",
    description="Revoga o refresh token informado, impedindo seu uso futuro. Se `device_id` "
    "for informado (mesmo valor enviado em `POST /users/me/push-token`), revoga também só o "
    "push token deste dispositivo, sem afetar outras sessões ativas do mesmo usuário.",
    responses=error_responses(
        (401, "INVALID_REFRESH_TOKEN", "Refresh token inválido, expirado ou já utilizado."),
    ),
)
def logout(payload: LogoutRequest, session: Session = Depends(get_session)) -> None:
    stored = revoke_refresh_token(session, payload.refresh_token)
    if payload.device_id:
        revoke_push_token_by_device(session, stored.user_id, payload.device_id)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Encerrar todas as sessões",
    description="Revoga todos os refresh tokens ativos do usuário autenticado, encerrando "
    "todas as sessões (ex.: em caso de suspeita de dispositivo comprometido).",
    responses=error_responses(*AUTH_ERRORS),
)
def logout_all(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    revoke_all_refresh_tokens(session, current_user.id)
