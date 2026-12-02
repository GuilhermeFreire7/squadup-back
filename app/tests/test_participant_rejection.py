"""Recusa de solicitações de participação pelo organizador."""

from typing import cast

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlmodel import Session

from app.models.enums import ParticipationStatus
from app.models.match import Match
from app.models.participant import Participant
from app.models.user import User
from app.tests.push_helpers import record_push
from app.tests.test_matches import (
    _join,
    _leave,
    _make_match,
    _register_and_login,
    _user_id,
)


def _setup_pending_request(client: TestClient, session: Session) -> tuple[Match, str, str, str]:
    """Partida com aprovação obrigatória e uma solicitação pendente.

    Devolve a partida, o token do organizador, o token do solicitante e o id do solicitante.
    """
    organizer_token = _register_and_login(client, email="organizer@example.com")
    organizer = session.get(User, _user_id(client, organizer_token))
    assert organizer is not None
    match = _make_match(session, "match-1", organizer, max_participants=4)
    match.requires_approval = True
    session.add(match)
    session.commit()

    player_token = _register_and_login(client, email="player@example.com")
    player_id = _user_id(client, player_token)
    assert _join(client, match.id, player_token).status_code == 200
    return match, organizer_token, player_token, player_id


def _reject(client: TestClient, match_id: str, user_id: str, token: str) -> Response:
    return cast(
        Response,
        client.post(
            f"/matches/{match_id}/participants/{user_id}/reject",
            headers={"Authorization": f"Bearer {token}"},
        ),
    )


def test_organizer_can_reject_a_pending_request(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    match, organizer_token, _, player_id = _setup_pending_request(client, session)

    response = _reject(client, match.id, player_id, organizer_token)

    assert response.status_code == 200
    assert response.json()["confirmed_count"] == 0
    participant = session.get(Participant, (match.id, player_id))
    assert participant is not None
    session.refresh(participant)
    assert participant.status == ParticipationStatus.REJECTED


def test_rejected_user_cannot_request_again(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    match, organizer_token, player_token, player_id = _setup_pending_request(client, session)
    _reject(client, match.id, player_id, organizer_token)

    response = _join(client, match.id, player_token)

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "REQUEST_REJECTED"


def test_rejected_user_cannot_leave(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    match, organizer_token, player_token, player_id = _setup_pending_request(client, session)
    _reject(client, match.id, player_id, organizer_token)

    response = _leave(client, match.id, player_token)

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "NOT_PARTICIPATING"


def test_only_the_organizer_can_reject(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    match, _, _, player_id = _setup_pending_request(client, session)
    intruder_token = _register_and_login(client, email="intruder@example.com")

    response = _reject(client, match.id, player_id, intruder_token)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "NOT_MATCH_ORGANIZER"
    assert response.json()["detail"]["message"] == (
        "Apenas o organizador pode recusar participantes."
    )


def test_reject_requires_a_pending_request(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    match, organizer_token, _, player_id = _setup_pending_request(client, session)
    client.post(
        f"/matches/{match.id}/participants/{player_id}/approve",
        headers={"Authorization": f"Bearer {organizer_token}"},
    )

    response = _reject(client, match.id, player_id, organizer_token)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "PENDING_PARTICIPANT_NOT_FOUND"


def test_reject_returns_404_for_unknown_match(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    _, organizer_token, _, player_id = _setup_pending_request(client, session)

    response = _reject(client, "unknown-match", player_id, organizer_token)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "MATCH_NOT_FOUND"


def test_rejected_request_leaves_my_matches(db_client: tuple[TestClient, Session]) -> None:
    client, session = db_client
    match, organizer_token, player_token, player_id = _setup_pending_request(client, session)
    headers = {"Authorization": f"Bearer {player_token}"}
    assert [m["id"] for m in client.get("/users/me/matches", headers=headers).json()] == [match.id]

    _reject(client, match.id, player_id, organizer_token)

    assert client.get("/users/me/matches", headers=headers).json() == []


def test_reject_sends_push_to_the_requester(
    db_client: tuple[TestClient, Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, session = db_client
    match, organizer_token, player_token, player_id = _setup_pending_request(client, session)
    client.post(
        "/users/me/push-token",
        json={"token": "player-token"},
        headers={"Authorization": f"Bearer {player_token}"},
    )
    sent_tokens: list[str] = []
    monkeypatch.setattr(
        "app.services.notification_service.httpx.post",
        lambda url, json, timeout: record_push(sent_tokens, json),
    )

    response = _reject(client, match.id, player_id, organizer_token)

    assert response.status_code == 200
    assert sent_tokens == ["player-token"]
