"""O seed só pode conter estados que o próprio app produziria em uso real.

Cada teste abaixo espelha uma regra da API. Se um dado de demonstração violar uma delas, ele
aparece no app como algo impossível (ex.: um lembrete que ninguém envia, uma partida cancelada
sem rota de cancelamento).
"""

import re
from datetime import datetime

from sqlmodel import Session, select

from app.models import Match, Message, Participant, Rating, Report, User
from app.models.enums import MatchStatus, MessageType, ParticipationStatus, ReportStatus
from app.seed import seed
from app.services.match_service import MATCH_CREATED_SYSTEM_MESSAGE

RELATIVE_DATE_WORDS = re.compile(r"\b(amanhã|hoje|ontem)\b", re.IGNORECASE)


def _confirmed_ids(session: Session, match_id: str) -> set[str]:
    return {
        p.user_id
        for p in session.exec(select(Participant).where(Participant.match_id == match_id)).all()
        if p.status == ParticipationStatus.CONFIRMED
    }


def _creation_message(session: Session, match_id: str) -> Message:
    return session.exec(
        select(Message).where(Message.match_id == match_id, Message.type == MessageType.SYSTEM)
    ).one()


def _match_start(match: Match) -> datetime:
    return datetime.combine(match.date, match.time)


def test_seed_populates_expected_row_counts(session: Session) -> None:
    seed(session)

    assert len(session.exec(select(User)).all()) == 6
    assert len(session.exec(select(Match)).all()) == 12
    assert len(session.exec(select(Participant)).all()) == 41
    assert len(session.exec(select(Message)).all()) == 25
    assert len(session.exec(select(Rating)).all()) == 7
    assert len(session.exec(select(Report)).all()) == 7


def test_seed_match_3_is_full_when_confirmed_equals_max(session: Session) -> None:
    seed(session)

    match = session.get(Match, "match-3")
    assert match is not None
    confirmed = [p for p in match.participants if p.status.value == "confirmed"]
    assert len(confirmed) == match.max_participants


def test_seed_has_no_cancelled_match(session: Session) -> None:
    """A API não tem rota para cancelar partida: só encerrar."""
    seed(session)

    statuses = {m.status for m in session.exec(select(Match)).all()}
    assert MatchStatus.CANCELLED not in statuses


def test_seed_organizer_is_a_confirmed_participant(session: Session) -> None:
    seed(session)

    for match in session.exec(select(Match)).all():
        assert match.organizer_id in _confirmed_ids(session, match.id), match.id


def test_seed_status_matches_confirmed_count(session: Session) -> None:
    seed(session)

    for match in session.exec(select(Match)).all():
        if match.status not in (MatchStatus.OPEN, MatchStatus.FULL):
            continue
        is_full = len(_confirmed_ids(session, match.id)) >= match.max_participants
        expected = MatchStatus.FULL if is_full else MatchStatus.OPEN
        assert match.status == expected, match.id


def test_seed_pending_requests_only_in_matches_that_require_approval(session: Session) -> None:
    seed(session)

    pending = session.exec(
        select(Participant).where(Participant.status == ParticipationStatus.PENDING)
    ).all()
    assert pending
    for participant in pending:
        match = session.get(Match, participant.match_id)
        assert match is not None
        assert match.requires_approval, match.id


def test_seed_every_match_has_exactly_the_api_creation_message(session: Session) -> None:
    """`create_match` grava uma única mensagem de sistema, com o organizador como remetente."""
    seed(session)

    for match in session.exec(select(Match)).all():
        creation = _creation_message(session, match.id)
        assert creation.text == MATCH_CREATED_SYSTEM_MESSAGE
        assert creation.sender_id == match.organizer_id


def test_seed_chat_happens_after_creation_and_before_the_match(session: Session) -> None:
    seed(session)

    for match in session.exec(select(Match)).all():
        creation = _creation_message(session, match.id)
        messages = session.exec(select(Message).where(Message.match_id == match.id)).all()
        for message in messages:
            assert creation.created_at <= message.created_at < _match_start(match), message.id


def test_seed_message_senders_are_confirmed_participants(session: Session) -> None:
    seed(session)

    for message in session.exec(select(Message)).all():
        assert message.sender_id in _confirmed_ids(session, message.match_id), message.id


def test_seed_messages_have_no_relative_dates(session: Session) -> None:
    """ "Amanhã" fica errado quando as datas da demo são deslocadas e o chat mostra só a hora."""
    seed(session)

    for message in session.exec(select(Message)).all():
        assert not RELATIVE_DATE_WORDS.search(message.text), message.id


def test_seed_ratings_follow_the_api_rules(session: Session) -> None:
    """Avaliação só em partida encerrada, entre participantes confirmados, depois do jogo."""
    seed(session)

    for rating in session.exec(select(Rating)).all():
        match = session.get(Match, rating.match_id)
        assert match is not None
        assert match.status == MatchStatus.CLOSED, rating.id
        assert {rating.rater_user_id, rating.rated_user_id} <= _confirmed_ids(session, match.id)
        assert rating.rater_user_id != rating.rated_user_id, rating.id
        assert rating.created_at > _match_start(match), rating.id


def test_seed_has_pending_and_resolved_reports(session: Session) -> None:
    """O painel de moderação tem as abas "Pendentes" e "Resolvidas": a demo precisa das duas."""
    seed(session)

    statuses = [r.status for r in session.exec(select(Report)).all()]
    assert statuses.count(ReportStatus.PENDING) >= 3
    assert any(s != ReportStatus.PENDING for s in statuses)


def test_seed_reports_about_a_match_involve_its_participants(session: Session) -> None:
    """Quem denuncia algo de uma partida estava nela, e a denúncia vem depois da criação."""
    seed(session)

    for report in session.exec(select(Report)).all():
        assert report.reporter_user_id != report.reported_user_id, report.id
        if report.match_id is None:
            continue
        confirmed = _confirmed_ids(session, report.match_id)
        assert {report.reporter_user_id, report.reported_user_id} <= confirmed, report.id
        assert report.created_at > _creation_message(session, report.match_id).created_at
