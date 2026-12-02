"""Trava de vaga: participar e aprovar leem a partida com bloqueio de linha.

O SQLite dos testes ignora `FOR UPDATE`, então a concorrência real só existe no PostgreSQL. Aqui se
verifica (1) que o SQL gerado para o PostgreSQL contém o bloqueio e (2) que os dois fluxos que
ocupam vaga passam por ele antes de contar os confirmados.
"""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlmodel import Session
from sqlmodel.sql.expression import SelectOfScalar

from app.models.match import Match
from app.models.user import User
from app.services import match_service
from app.tests.test_matches import _join, _make_match, _register_and_login, _user_id


def test_lock_statement_emits_select_for_update_on_postgres() -> None:
    statement = match_service.match_for_update_statement("match-1")

    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    sql = str(statement.compile(dialect=dialect))

    assert "FOR UPDATE" in sql
    assert "matches.id = " in sql


def _spy_on_lock(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    locked_ids: list[str] = []
    original: Callable[[str], SelectOfScalar[Match]] = match_service.match_for_update_statement

    def spy(match_id: str) -> SelectOfScalar[Match]:
        locked_ids.append(match_id)
        return original(match_id)

    monkeypatch.setattr(match_service, "match_for_update_statement", spy)
    return locked_ids


def test_join_reads_the_match_with_a_lock(
    db_client: tuple[TestClient, Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, session = db_client
    organizer_token = _register_and_login(client, email="organizer@example.com")
    organizer = session.get(User, _user_id(client, organizer_token))
    assert organizer is not None
    match = _make_match(session, "match-1", organizer, max_participants=4)
    player_token = _register_and_login(client, email="player@example.com")
    locked_ids = _spy_on_lock(monkeypatch)

    response = _join(client, match.id, player_token)

    assert response.status_code == 200
    assert locked_ids == [match.id]


def test_approve_reads_the_match_with_a_lock(
    db_client: tuple[TestClient, Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, session = db_client
    organizer_token = _register_and_login(client, email="organizer@example.com")
    organizer = session.get(User, _user_id(client, organizer_token))
    assert organizer is not None
    match = _make_match(session, "match-1", organizer, max_participants=4)
    match.requires_approval = True
    session.add(match)
    session.commit()
    player_token = _register_and_login(client, email="player@example.com")
    player_id = _user_id(client, player_token)
    _join(client, match.id, player_token)
    locked_ids = _spy_on_lock(monkeypatch)

    response = client.post(
        f"/matches/{match.id}/participants/{player_id}/approve",
        headers={"Authorization": f"Bearer {organizer_token}"},
    )

    assert response.status_code == 200
    assert locked_ids == [match.id]


def test_lock_returns_404_for_unknown_match(db_client: tuple[TestClient, Session]) -> None:
    client, _ = db_client
    token = _register_and_login(client, email="player@example.com")

    response = _join(client, "unknown-match", token)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "MATCH_NOT_FOUND"
