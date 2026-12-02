from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlmodel import Session

from app.core.database import get_session
from app.core.dependencies import get_current_user, get_optional_current_user
from app.models.enums import ExperienceLevel, Sport
from app.models.user import User
from app.schemas.errors import AUTH_ERRORS, error_responses
from app.schemas.match import MatchCreate, MatchDetailRead, MatchRead
from app.services.match_service import (
    DEFAULT_SEARCH_RADIUS_KM,
    approve_participant,
    close_match,
    create_match,
    get_match_detail,
    join_match,
    leave_match,
    list_matches,
    reject_participant,
)

router = APIRouter(prefix="/matches", tags=["matches"])


@router.post(
    "",
    response_model=MatchRead,
    status_code=status.HTTP_201_CREATED,
    summary="Criar partida",
    description="Cria uma nova partida com o usuário autenticado como organizador. O "
    "organizador entra automaticamente como participante confirmado e ocupa uma vaga.",
    responses=error_responses(*AUTH_ERRORS),
)
def create_new_match(
    payload: MatchCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MatchRead:
    return create_match(session, payload, current_user)


@router.get(
    "",
    response_model=list[MatchRead],
    summary="Listar partidas",
    description="Lista partidas com filtros opcionais por esporte, data, local, nível e "
    "disponibilidade de vagas. Quando `lat`/`lng` são informados, filtra por raio (`radius_km`, "
    "default 20km) e ordena por distância; sem eles, o comportamento é o de sempre. "
    "Partidas abertas ou lotadas com data já passada (fuso de Brasília) ficam fora da lista, "
    "exceto para o organizador e os participantes, identificados pelo token quando enviado. "
    "A rota continua pública: sem token, ou com token inválido, a lista é a anônima.",
)
def read_matches(
    sport: Sport | None = Query(default=None, examples=[Sport.FOOTBALL]),
    match_date: date | None = Query(default=None, alias="date", examples=["2026-05-25"]),
    location: str | None = Query(default=None, examples=["Botafogo"]),
    level: ExperienceLevel | None = Query(default=None, examples=[ExperienceLevel.INTERMEDIATE]),
    has_open_slots: bool = Query(default=False, examples=[True]),
    lat: float | None = Query(default=None, ge=-90, le=90, examples=[-22.9519]),
    lng: float | None = Query(default=None, ge=-180, le=180, examples=[-43.1889]),
    radius_km: float = Query(default=DEFAULT_SEARCH_RADIUS_KM, gt=0, examples=[20.0]),
    viewer: User | None = Depends(get_optional_current_user),
    session: Session = Depends(get_session),
) -> list[MatchRead]:
    return list_matches(
        session,
        sport=sport,
        match_date=match_date,
        location=location,
        level=level,
        has_open_slots=has_open_slots,
        lat=lat,
        lng=lng,
        radius_km=radius_km,
        viewer_id=viewer.id if viewer is not None else None,
    )


@router.get(
    "/{match_id}",
    response_model=MatchDetailRead,
    summary="Detalhes da partida",
    description="Retorna os detalhes de uma partida, com organizador e participantes "
    "expandidos. Exige autenticação, porque expõe o perfil público de cada participante "
    "(a listagem `GET /matches` continua pública e não traz perfis).",
    dependencies=[Depends(get_current_user)],
    responses=error_responses(
        *AUTH_ERRORS,
        (404, "MATCH_NOT_FOUND", "Partida não encontrada."),
    ),
)
def read_match_detail(
    match_id: str,
    session: Session = Depends(get_session),
) -> MatchDetailRead:
    return get_match_detail(session, match_id)


@router.post(
    "/{match_id}/join",
    response_model=MatchRead,
    summary="Participar de partida",
    description="Cria uma participação para o usuário autenticado: confirmada de imediato, "
    "ou pendente se a partida exigir aprovação do organizador. O organizador é avisado por "
    "push: novo participante, no primeiro caso, ou nova solicitação, no segundo.",
    responses=error_responses(
        *AUTH_ERRORS,
        (404, "MATCH_NOT_FOUND", "Partida não encontrada."),
        (400, "MATCH_NOT_JOINABLE", "Esta partida não está mais aceitando participantes."),
        (400, "ALREADY_PARTICIPATING", "Você já participa desta partida."),
        (400, "REQUEST_REJECTED", "O organizador recusou sua solicitação para esta partida."),
        (400, "MATCH_FULL", "Esta partida não tem mais vagas."),
    ),
)
def join_match_route(
    match_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MatchRead:
    return join_match(session, match_id, current_user, background_tasks)


@router.post(
    "/{match_id}/leave",
    response_model=MatchRead,
    summary="Cancelar participação",
    description="Cancela a participação do usuário autenticado na partida. Não é permitido "
    "em partida encerrada ou cancelada, nem para o organizador.",
    responses=error_responses(
        *AUTH_ERRORS,
        (404, "MATCH_NOT_FOUND", "Partida não encontrada."),
        (
            400,
            "MATCH_NOT_LEAVABLE",
            "Não é possível sair de uma partida encerrada ou cancelada.",
        ),
        (400, "ORGANIZER_CANNOT_LEAVE", "O organizador não pode sair da própria partida."),
        (400, "NOT_PARTICIPATING", "Você não participa desta partida."),
    ),
)
def leave_match_route(
    match_id: str,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MatchRead:
    return leave_match(session, match_id, current_user)


@router.post(
    "/{match_id}/close",
    response_model=MatchRead,
    summary="Encerrar partida",
    description="Encerra a partida (status → closed). Apenas o organizador pode encerrar, e "
    "somente enquanto ela ainda não estiver encerrada ou cancelada. Pré-requisito para o "
    "fluxo de avaliação pós-partida.",
    responses=error_responses(
        *AUTH_ERRORS,
        (404, "MATCH_NOT_FOUND", "Partida não encontrada."),
        (403, "NOT_MATCH_ORGANIZER", "Apenas o organizador pode encerrar a partida."),
        (400, "MATCH_ALREADY_RESOLVED", "Esta partida já foi encerrada ou cancelada."),
    ),
)
def close_match_route(
    match_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MatchRead:
    return close_match(session, match_id, current_user, background_tasks)


@router.post(
    "/{match_id}/participants/{user_id}/approve",
    response_model=MatchRead,
    summary="Aprovar solicitação de participação",
    description="Confirma a participação pendente de um usuário. Apenas o organizador da "
    "partida pode aprovar.",
    responses=error_responses(
        *AUTH_ERRORS,
        (404, "MATCH_NOT_FOUND", "Partida não encontrada."),
        (403, "NOT_MATCH_ORGANIZER", "Apenas o organizador pode aprovar participantes."),
        (404, "PENDING_PARTICIPANT_NOT_FOUND", "Não há solicitação pendente para este usuário."),
        (400, "MATCH_FULL", "Esta partida não tem mais vagas."),
    ),
)
def approve_participant_route(
    match_id: str,
    user_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MatchRead:
    return approve_participant(session, match_id, user_id, current_user, background_tasks)


@router.post(
    "/{match_id}/participants/{user_id}/reject",
    response_model=MatchRead,
    summary="Recusar solicitação de participação",
    description="Recusa a solicitação pendente de um usuário. Apenas o organizador da partida "
    "pode recusar. O solicitante é avisado por push e não pode pedir para entrar de novo na "
    "mesma partida.",
    responses=error_responses(
        *AUTH_ERRORS,
        (404, "MATCH_NOT_FOUND", "Partida não encontrada."),
        (403, "NOT_MATCH_ORGANIZER", "Apenas o organizador pode recusar participantes."),
        (404, "PENDING_PARTICIPANT_NOT_FOUND", "Não há solicitação pendente para este usuário."),
    ),
)
def reject_participant_route(
    match_id: str,
    user_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> MatchRead:
    return reject_participant(session, match_id, user_id, current_user, background_tasks)
