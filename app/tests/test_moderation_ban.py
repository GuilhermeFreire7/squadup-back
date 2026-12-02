"""Banimento pela moderação: a conta banida perde o acesso, e não só o status da denúncia."""

from datetime import date, time

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select
from starlette.websockets import WebSocketDisconnect

from app.models.enums import ExperienceLevel, ReportStatus, Sport, UserRole
from app.models.match import Match
from app.models.push_token import PushToken
from app.models.refresh_token import RefreshToken
from app.models.report import Report
from app.models.user import User
from app.tests.test_reports import _make_user, _promote_to_admin

PASSWORD = "senha-super-secreta"


def _register(client: TestClient, email: str) -> dict[str, str]:
    """Cadastra e autentica pela API; devolve o par de tokens e o id do usuário."""
    client.post(
        "/auth/register",
        json={
            "name": "Usuária",
            "email": email,
            "password": PASSWORD,
            "age": 28,
            "location": "Rio de Janeiro, RJ",
            "favorite_sports": ["football"],
        },
    )
    tokens = client.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    user_id = client.get("/users/me", headers=headers).json()["id"]
    return {
        "access": tokens["access_token"],
        "refresh": tokens["refresh_token"],
        "id": user_id,
    }


def _admin_headers(client: TestClient, session: Session) -> dict[str, str]:
    admin = _register(client, "admin@example.com")
    _promote_to_admin(session, admin["id"])
    return {"Authorization": f"Bearer {admin['access']}"}


def _report(session: Session, reported_id: str, reporter_id: str) -> str:
    report = Report(
        id=f"report-{reported_id}",
        reported_user_id=reported_id,
        reporter_user_id=reporter_id,
        reason="violence",
        description="Agressão física durante a partida.",
    )
    session.add(report)
    session.commit()
    return report.id


def _ban(client: TestClient, session: Session, reported_id: str) -> None:
    reporter = _make_user(session, "reporter", "Bob")
    report_id = _report(session, reported_id, reporter.id)
    response = client.patch(
        f"/reports/{report_id}", json={"action": "ban"}, headers=_admin_headers(client, session)
    )
    assert response.status_code == 200
    assert response.json()["status"] == "banned"


def _me(client: TestClient, access_token: str) -> int:
    response = client.get("/users/me", headers={"Authorization": f"Bearer {access_token}"})
    return int(response.status_code)


def test_ban_marks_the_reported_user_as_banned(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")

    _ban(client, session, reported["id"])

    user = session.get(User, reported["id"])
    assert user is not None
    session.refresh(user)
    assert user.is_banned is True


def test_banned_user_access_token_is_rejected_immediately(
    db_client: tuple[TestClient, Session],
) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    assert _me(client, reported["access"]) == 200

    _ban(client, session, reported["id"])

    response = client.get("/users/me", headers={"Authorization": f"Bearer {reported['access']}"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ACCOUNT_BANNED"


def test_banned_user_cannot_log_in(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    _ban(client, session, reported["id"])

    response = client.post(
        "/auth/login", json={"email": "reported@example.com", "password": PASSWORD}
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ACCOUNT_BANNED"


def test_banned_status_is_not_revealed_without_the_right_password(
    db_client: tuple[TestClient, Session],
) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    _ban(client, session, reported["id"])

    response = client.post(
        "/auth/login", json={"email": "reported@example.com", "password": "senha-errada-123"}
    )

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "INVALID_CREDENTIALS"


def test_ban_revokes_sessions_and_push_tokens(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    client.post(
        "/users/me/push-token",
        json={"token": "ExponentPushToken[reported]"},
        headers={"Authorization": f"Bearer {reported['access']}"},
    )

    _ban(client, session, reported["id"])

    active_sessions = session.exec(
        select(RefreshToken).where(
            RefreshToken.user_id == reported["id"], col(RefreshToken.revoked).is_(False)
        )
    ).all()
    push_tokens = session.exec(select(PushToken).where(PushToken.user_id == reported["id"])).all()
    assert active_sessions == []
    assert push_tokens == []
    refresh = client.post("/auth/refresh", json={"refresh_token": reported["refresh"]})
    assert refresh.status_code == 401


def test_refresh_is_refused_for_banned_user_even_with_a_valid_token(
    db_client: tuple[TestClient, Session],
) -> None:
    """Defesa em profundidade: se um refresh token escapar da revogação, a renovação ainda falha."""
    client, session = db_client
    reported = _register(client, "reported@example.com")
    user = session.get(User, reported["id"])
    assert user is not None
    user.is_banned = True
    session.add(user)
    session.commit()

    response = client.post("/auth/refresh", json={"refresh_token": reported["refresh"]})

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ACCOUNT_BANNED"


def test_banned_user_is_treated_as_anonymous_on_public_routes(
    db_client: tuple[TestClient, Session],
) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    _ban(client, session, reported["id"])

    response = client.get("/matches", headers={"Authorization": f"Bearer {reported['access']}"})

    assert response.status_code == 200


def test_banned_user_cannot_open_the_chat_websocket(
    db_client: tuple[TestClient, Session],
) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    match = Match(
        id="match-1",
        sport=Sport.FOOTBALL,
        title="Pelada",
        location="Arena Botafogo",
        date=date(2026, 5, 25),
        time=time(9, 0),
        max_participants=4,
        level=ExperienceLevel.INTERMEDIATE,
        organizer_id=reported["id"],
    )
    session.add(match)
    session.commit()
    _ban(client, session, reported["id"])

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/matches/match-1/ws?token={reported['access']}"):
            pass

    assert exc_info.value.code == 4401


def test_warning_does_not_restrict_the_account(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    reported = _register(client, "reported@example.com")
    reporter = _make_user(session, "reporter", "Bob")
    report_id = _report(session, reported["id"], reporter.id)

    response = client.patch(
        f"/reports/{report_id}", json={"action": "warn"}, headers=_admin_headers(client, session)
    )

    assert response.status_code == 200
    assert _me(client, reported["access"]) == 200


def test_admin_cannot_be_banned(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    other_admin = _make_user(session, "admin-2", "Carla", role=UserRole.ADMIN)
    reporter = _make_user(session, "reporter", "Bob")
    report_id = _report(session, other_admin.id, reporter.id)

    response = client.patch(
        f"/reports/{report_id}", json={"action": "ban"}, headers=_admin_headers(client, session)
    )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "CANNOT_BAN_ADMIN"
    report = session.get(Report, report_id)
    assert report is not None
    session.refresh(report)
    assert report.status == ReportStatus.PENDING
    session.refresh(other_admin)
    assert other_admin.is_banned is False
