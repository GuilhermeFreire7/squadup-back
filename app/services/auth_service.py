from datetime import timedelta

from fastapi import HTTPException, status
from sqlmodel import Session, col, select

from app.core.config import get_settings
from app.core.dependencies import account_banned_error
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    utc_now_naive,
    verify_password,
)
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.services.push_token_service import revoke_all_push_tokens

INVALID_REFRESH_TOKEN = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail={
        "code": "INVALID_REFRESH_TOKEN",
        "message": "Refresh token inválido, expirado ou já utilizado.",
    },
)


def register_user(session: Session, payload: RegisterRequest) -> User:
    existing = session.exec(select(User).where(User.email == payload.email)).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "EMAIL_ALREADY_REGISTERED",
                "message": "Este e-mail já está cadastrado.",
            },
        )

    user = User(
        name=payload.name,
        email=payload.email,
        hashed_password=hash_password(payload.password),
        age=payload.age,
        location=payload.location,
        bio=payload.bio,
        favorite_sports=payload.favorite_sports,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _issue_token_pair(session: Session, user: User) -> TokenResponse:
    settings = get_settings()
    access_token = create_access_token(subject=user.id)
    refresh_token = create_refresh_token()
    expires_at = utc_now_naive() + timedelta(days=settings.refresh_token_expire_days)

    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(refresh_token),
            expires_at=expires_at,
        )
    )
    session.commit()

    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


def authenticate_user(session: Session, payload: LoginRequest) -> TokenResponse:
    invalid_credentials = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": "INVALID_CREDENTIALS", "message": "E-mail ou senha inválidos."},
    )

    user = session.exec(select(User).where(User.email == payload.email)).first()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise invalid_credentials
    # Só depois de conferir a senha: quem não sabe a senha não descobre que a conta foi banida.
    if user.is_banned:
        raise account_banned_error()

    return _issue_token_pair(session, user)


def _get_valid_refresh_token(session: Session, refresh_token: str) -> RefreshToken:
    token_hash = hash_refresh_token(refresh_token)
    stored = session.exec(select(RefreshToken).where(RefreshToken.token_hash == token_hash)).first()
    if stored is None or stored.revoked or stored.expires_at < utc_now_naive():
        raise INVALID_REFRESH_TOKEN
    return stored


def refresh_tokens(session: Session, refresh_token: str) -> TokenResponse:
    stored = _get_valid_refresh_token(session, refresh_token)

    user = session.get(User, stored.user_id)
    if user is None:
        raise INVALID_REFRESH_TOKEN
    if user.is_banned:
        raise account_banned_error()

    stored.revoked = True
    session.add(stored)
    session.commit()

    return _issue_token_pair(session, user)


def revoke_refresh_token(session: Session, refresh_token: str) -> RefreshToken:
    stored = _get_valid_refresh_token(session, refresh_token)
    stored.revoked = True
    session.add(stored)
    session.commit()
    session.refresh(stored)
    return stored


def revoke_all_refresh_tokens(session: Session, user_id: str) -> int:
    """Revoga todos os refresh tokens ativos de um usuário. Retorna quantos foram revogados.

    Também remove todos os push tokens do usuário: `logout-all` encerra sessão em todos os
    dispositivos, então nenhum deles deveria continuar recebendo notificação. O `logout`
    (`revoke_refresh_token`) de um único dispositivo não faz o mesmo — o contrato de
    `POST /users/me/push-token` não associa o token a um refresh token/dispositivo específico,
    então não há como saber qual push token pertence à sessão que está sendo encerrada sem
    arriscar remover o de outro dispositivo ainda ativo do mesmo usuário.
    """
    active_tokens = session.exec(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id,
            col(RefreshToken.revoked).is_(False),
        )
    ).all()
    for token in active_tokens:
        token.revoked = True
        session.add(token)
    session.commit()

    revoke_all_push_tokens(session, user_id)

    return len(active_tokens)


def purge_expired_refresh_tokens(session: Session) -> int:
    """Remove refresh tokens expirados ou revogados. Retorna quantas linhas foram removidas."""
    stale_tokens = session.exec(
        select(RefreshToken).where(
            col(RefreshToken.revoked).is_(True) | (RefreshToken.expires_at < utc_now_naive())
        )
    ).all()
    for token in stale_tokens:
        session.delete(token)
    session.commit()
    return len(stale_tokens)
