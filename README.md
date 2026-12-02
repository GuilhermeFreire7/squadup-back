# SquadUp — Backend

API do **SquadUp**, app mobile para conectar pessoas interessadas em praticar esportes coletivos (futebol, vôlei, basquete). Este repositório é o backend que substitui os dados mockados do front-end (React Native + Expo) por persistência e autenticação reais.

Contexto completo do produto e do roadmap técnico em [`.status/`](.status/):
- [`vision.md`](.status/vision.md) — visão do produto e modelo de dados
- [`roadmap.md`](.status/roadmap.md) — fases de desenvolvimento e status de execução
- [`queue.md`](.status/queue.md) — tarefas ativas e próximos passos
- [`progress.md`](.status/progress.md) — histórico de tarefas concluídas

> **Branch de trabalho principal: `dev`.** A branch `main` recebe merges apenas quando o time decidir promover uma versão estável — promovida pela primeira vez em 2026-07-28 (fast-forward, sem divergência) e mantida em dia com `dev` desde então.

## Stack

- **API:** Python 3.12 + [FastAPI](https://fastapi.tiangolo.com/)
- **ORM / Schemas:** [SQLModel](https://sqlmodel.tiangolo.com/) (SQLAlchemy + Pydantic v2)
- **Banco de dados:** SQLite em desenvolvimento, PostgreSQL previsto para produção
- **Migrations:** [Alembic](https://alembic.sqlalchemy.org/)
- **Autenticação:** JWT (`PyJWT`) + hashing de senha com `passlib[bcrypt]`
- **Chat em tempo real:** WebSocket nativo do FastAPI/Starlette (sem broker externo)
- **Storage:** `boto3` (cliente S3-compatible genérico — AWS S3, Cloudflare R2, Backblaze B2 etc.)
- **Observabilidade:** `structlog` (logs em JSON), `prometheus-client` (métricas em `/metrics`)
- **Testes:** `pytest` + `pytest-cov` + `httpx`/`TestClient`; `locust` para teste de carga
- **Qualidade:** `ruff` (lint), `black` (format), `mypy` (type-check estrito)
- **Segurança:** `bandit` (SAST), `pip-audit` (CVEs em dependências), CodeQL e gitleaks no CI

## Setup local

```bash
python -m venv venv
source venv/Scripts/activate   # Windows (Git Bash) — use `venv\Scripts\activate` no cmd/PowerShell
pip install -r requirements.txt
cp .env.example .env
```

### CORS

Os origins liberados vêm de `CORS_ORIGINS` (`.env`), lista separada por vírgula. Se a
variável não for definida, a API usa os defaults de desenvolvimento (`localhost:8081`,
`localhost:19006`, `exp://localhost:19000` — ver `app/core/config.py::DEFAULT_CORS_ORIGINS`).
Em produção, definir `CORS_ORIGINS` com a URL real do app publicado (Expo/EAS) assim que
existir.

## Rodando a aplicação

```bash
uvicorn app.main:app --reload
```

- Healthcheck: `GET http://127.0.0.1:8000/health`
- Documentação interativa: `http://127.0.0.1:8000/docs` (Swagger) e `/redoc`

## Autenticação

JWT (`PyJWT`, HS256) com senha hasheada via `passlib[bcrypt]`:

- `POST /auth/register` — cadastra um usuário (`name`, `email`, `password`, `age`, `location`, `bio?`, `favorite_sports`); retorna `409 EMAIL_ALREADY_REGISTERED` se o e-mail já existir.
- `POST /auth/login` — valida e-mail/senha e retorna `{ access_token, refresh_token, token_type }`; `401 INVALID_CREDENTIALS` em caso de falha.
- `GET /auth/me` — retorna o usuário autenticado a partir do header `Authorization: Bearer <token>`.
- `POST /auth/refresh` — troca um `refresh_token` válido por um novo par `{ access_token, refresh_token }` (rotação: o refresh token usado é revogado); `401 INVALID_REFRESH_TOKEN` se estiver inválido, expirado, revogado ou já utilizado.
- `POST /auth/logout` — revoga um `refresh_token`, encerrando a sessão correspondente; `204` em caso de sucesso, `401 INVALID_REFRESH_TOKEN` se o token já não for válido. Se `device_id` for informado (mesmo valor enviado em `POST /users/me/push-token`), revoga também só o push token daquele dispositivo, sem afetar outras sessões ativas do mesmo usuário.
- `POST /auth/logout-all` — revoga **todos** os refresh tokens ativos do usuário autenticado (`Authorization: Bearer <token>`), encerrando todas as sessões de uma vez (ex.: suspeita de dispositivo comprometido); `204` em caso de sucesso.

**Limite de tentativas** (`app/core/rate_limit.py`): `POST /auth/login` aceita 20 tentativas por
minuto por IP e, por e-mail, 10 falhas a cada 15 minutos (vindas de qualquer IP; login bem-sucedido
não conta). `POST /auth/register` aceita 10 cadastros por hora por IP. Acima disso, a resposta é
`429 RATE_LIMITED` com o header `Retry-After`. O e-mail bloqueado é recusado antes do bcrypt, sem
gastar CPU. Os limites são folgados porque, numa demonstração, várias pessoas na mesma rede saem
pelo mesmo IP.

- **IP do cliente:** vem do header `CLIENT_IP_HEADER` (padrão `True-Client-IP`, preenchido e
  sobrescrito pelo Cloudflare que fica na frente do Render). O `X-Forwarded-For` não é usado
  porque o proxy do Render anexa ao valor do cliente, o que permite forjá-lo. Sem o header, usa o
  IP da conexão. Cada checagem gera o log `rate_limit_key` com `ip_source` (`header` ou
  `connection`, nunca o IP): em produção deve aparecer sempre `header`.
- **Estado em memória:** o deploy atual tem um único processo. Com várias réplicas, cada uma teria
  seu próprio contador, e o estado precisaria ir para um armazenamento compartilhado (ex.: Redis).
- `RATE_LIMIT_ENABLED=false` desliga o limite.

A dependency `app.core.dependencies.get_current_user` decodifica o JWT e carrega o `User`; routers futuros que exigirem autenticação devem reutilizá-la via `Depends`.

O `access_token` tem vida curta (`access_token_expire_minutes`, padrão 24h); o `refresh_token` é um valor aleatório opaco (`secrets.token_urlsafe`), armazenado apenas como hash SHA-256 na tabela `refresh_tokens` (`token_hash`), com vida longa (`refresh_token_expire_days`, padrão 30 dias) e rotação a cada uso — o token anterior é sempre marcado como `revoked` ao ser trocado por um novo par, então reutilizar um refresh token já trocado ou revogado retorna `401 INVALID_REFRESH_TOKEN`.

Linhas expiradas ou revogadas de `refresh_tokens` são removidas automaticamente a cada
inicialização da API (`purge_expired_refresh_tokens`, chamado no `lifespan` de `app/main.py`) —
evita que a tabela cresça indefinidamente sem exigir infraestrutura de scheduler dedicada.

## Perfil de usuário

- `GET /users/me` — perfil completo do usuário autenticado (`Authorization: Bearer <token>`), incluindo `average_rating` e `matches_played`.
- `PATCH /users/me` — atualiza campos do próprio perfil (`name`, `photo_url`, `age`, `location`, `bio`, `favorite_sports`, `level`); aceita atualização parcial.
- `GET /users/{id}` — perfil público de qualquer usuário (sem `email`/`role`), com as mesmas métricas derivadas. Exige autenticação (`401` sem token): o perfil traz idade, bairro, bio e foto, que não devem ficar abertos na internet.
- `POST /users/me/avatar` — envia uma imagem (`multipart/form-data`, campo `file`; JPEG/PNG/WebP, até 5MB) como avatar do usuário autenticado, atualizando `photo_url`. `400 INVALID_IMAGE_TYPE` se o tipo não for suportado, `400 IMAGE_TOO_LARGE` se exceder 5MB, `503 STORAGE_NOT_CONFIGURED` se o storage S3-compatible não estiver configurado no ambiente (ver `.env.example`).

`average_rating` (média de `Rating.overall`) e `matches_played` (contagem de `Participant.status == confirmed`) são sempre calculados na consulta em `app/services/user_service.py` — nunca armazenados como coluna solta, para não divergirem dos dados reais.

O upload de avatar (`app/services/storage_service.py`) é genérico por design: fala com qualquer
provedor S3-compatible (AWS S3, Cloudflare R2, Backblaze B2 etc.) via `endpoint_url`
configurável — só as variáveis de ambiente mudam entre provedores, sem alterar código (ver
`.env.example`, seção storage).

## Partidas

- `GET /matches` — lista partidas com filtros opcionais via query string: `sport`, `date`, `location` (busca parcial, case-insensitive), `level`, `has_open_slots` (só partidas com vagas disponíveis), e busca geográfica opcional via `lat`/`lng`/`radius_km` (default `20`km) — quando `lat`/`lng` são informados juntos, a listagem é filtrada por raio e ordenada por distância (`distance_km` no corpo da resposta); sem eles, comportamento inalterado.
- `GET /matches/{id}` — detalhes de uma partida, com `organizer` e `participants` expandidos (perfil público de cada um); exige autenticação (`401` sem token); `404 MATCH_NOT_FOUND` se não existir. A listagem `GET /matches` continua pública: não traz perfis, só `organizer_id`.
- `POST /matches` — cria uma partida com o usuário autenticado (`Authorization: Bearer <token>`) como `organizer`; requer `sport`, `title`, `location`, `date`, `time`, `max_participants` (> 0), `level`; `allow_beginners`, `requires_approval` e `latitude`/`longitude` são opcionais. O organizador entra automaticamente como `Participant` `confirmed` e ocupa uma vaga (com `max_participants: 1`, a partida já nasce `full`). Sem isso, ele não acessaria chat/encerramento pela tela de detalhes do app nem poderia avaliar ou ser avaliado.

`confirmed_count` e `available_slots` são sempre calculados em `app/services/match_service.py` a partir de `Participant.status == confirmed` — nunca um campo solto no model `Match`, para não divergir da contagem real de participantes.

`latitude`/`longitude` são opcionais nos dois lados (sem geocoding de endereço — só coordenadas reais capturadas via GPS no cliente); a busca por proximidade usa a fórmula de Haversine calculada em Python (`app/services/geo.py`), suficiente para o volume esperado do MVP — não há PostGIS nem índice espacial.

## Participação em partida

- `POST /matches/{id}/join` — usuário autenticado solicita participação; cria `Participant` como `confirmed` (partidas sem `requires_approval`) ou `pending` (aguardando aprovação do organizador); `400 MATCH_NOT_JOINABLE` se a partida estiver `closed`/`cancelled`, `400 MATCH_FULL` se não houver vagas e a partida não exigir aprovação, `400 ALREADY_PARTICIPATING` se já houver participação ativa, `400 REQUEST_REJECTED` se o organizador já tiver recusado uma solicitação deste usuário para a partida.
- `POST /matches/{id}/leave` — cancela a participação do usuário autenticado; `400 MATCH_NOT_LEAVABLE` se a partida estiver `closed`/`cancelled` (depois do encerramento, sair permitiria escapar da avaliação), `400 ORGANIZER_CANNOT_LEAVE` se quem chama for o organizador, `400 NOT_PARTICIPATING` se não houver participação ativa.
- `POST /matches/{id}/participants/{userId}/approve` — organizador confirma uma solicitação `pending`; `403 NOT_MATCH_ORGANIZER` se o autenticado não for o organizador, `404 PENDING_PARTICIPANT_NOT_FOUND` se não houver solicitação pendente para o usuário, `400 MATCH_FULL` se as vagas já tiverem sido preenchidas.
- `POST /matches/{id}/participants/{userId}/reject` — organizador recusa uma solicitação `pending` (`status → rejected`) e o solicitante recebe um push. O usuário recusado não pode pedir de novo na mesma partida e a partida deixa de aparecer em `GET /users/me/matches` para ele. Mesmos erros de `approve`, exceto `MATCH_FULL`.
- `POST /matches/{id}/close` — organizador encerra a partida manualmente (`status → closed`), pré-requisito para o fluxo de avaliação pós-partida; `403 NOT_MATCH_ORGANIZER` se o autenticado não for o organizador, `400 MATCH_ALREADY_RESOLVED` se a partida já estiver `closed`/`cancelled`.

**Trava de vaga:** `join` e `approve` leem a partida com `SELECT ... FOR UPDATE` (`match_for_update_statement` em `match_service.py`) antes de contar os confirmados. No PostgreSQL, duas requisições simultâneas pela última vaga são serializadas: a segunda espera a primeira confirmar e já conta a vaga ocupada, então a partida nunca passa de `max_participants`. O SQLite dos testes ignora o `FOR UPDATE`; o teste `test_match_locking.py` confere o SQL gerado para o PostgreSQL.

O `status` da partida (`open`/`full`) é recalculado automaticamente a cada join/leave/approve a partir da contagem real de `Participant.status == confirmed` — nunca definido manualmente. `closed` é a única transição manual, disparada exclusivamente pelo organizador via `POST /matches/{id}/close`.

## Mensagens (chat da partida)

- `GET /matches/{id}/messages` — histórico de mensagens paginado via `skip`/`limit` (padrão `limit=50`, máximo `100`). Por padrão vem em ordem cronológica (`order=asc`). Com `order=desc`, as mais recentes vêm primeiro: é o modo que o app usa, para que a primeira página traga as últimas mensagens e as páginas seguintes, as mais antigas.
- `POST /matches/{id}/messages` — envia uma nova mensagem (`text`, não vazio); `created_at` é gerado pelo servidor.

Ambos os endpoints exigem `Authorization: Bearer <token>` e são restritos ao organizador da partida ou a participantes com `Participant.status == confirmed` — `403 NOT_MATCH_PARTICIPANT` caso contrário, `404 MATCH_NOT_FOUND` se a partida não existir.

Ao criar uma partida (`POST /matches`), o servidor emite automaticamente uma primeira `Message` com `type: "system"` (`sender` = organizador, texto fixo "Partida criada. Bem-vindos!") — o chat da partida nunca começa vazio.

### Chat em tempo real (WebSocket)

- `WS /matches/{id}/ws?token=<jwt>` — conexão WebSocket para o chat da partida, complementar ao REST acima (que continua funcionando sem mudança, útil para histórico/poll). Autenticação via `token` na query string (não em header — o front/Expo não tem controle fino de headers em WebSocket nativo). Mesmo critério de acesso do REST (organizador ou participante `confirmed`); a conexão é recusada com o código de fechamento `4401` (token inválido), `4403` (sem acesso ao chat) ou `4404` (partida inexistente).
- Mensagens enviadas via REST (`POST /matches/{id}/messages`) são propagadas (broadcast) para todos os clientes conectados no WebSocket da mesma partida, e vice-versa: uma mensagem enviada pelo WebSocket (`{"text": "..."}`) é persistida e propagada da mesma forma, incluindo o disparo de push nos mesmos eventos do REST.
- Estado das conexões ativas fica em memória de um único processo (`app/core/ws_manager.py`) — suficiente para o volume esperado do MVP; múltiplas réplicas simultâneas exigiriam um broker externo (ex.: Redis pub/sub), fora do escopo desta fase.

## Avaliação pós-partida

- `POST /matches/{id}/ratings/{userId}` — usuário autenticado avalia outro usuário com os 5 critérios (`punctuality`, `respect`, `behavior`, `presence`, `overall`, cada um de 1 a 5) e `comment` opcional. Regras de negócio aplicadas no servidor: `400 MATCH_NOT_CLOSED` se `match.status != closed`; `400 CANNOT_RATE_SELF` se tentar avaliar a si mesmo; `403 NOT_MATCH_PARTICIPANT` se o avaliador não tinha `Participant.status == confirmed` nessa partida; `400 RATED_USER_NOT_PARTICIPANT` se o avaliado não tinha `confirmed` nessa partida; `400 ALREADY_RATED` se o mesmo par avaliador/avaliado já tiver uma avaliação para essa partida.
- `GET /users/{id}/ratings` — exige autenticação (`401` sem token); lista as avaliações recebidas por um usuário, mais recentes primeiro, com `rater` e `rated_user` expandidos como perfil público (mesmo padrão de `MessageRead.sender`/`ParticipantRead.user`; `RatingRead` não expõe mais `rated_user_id` solto). `RatingRead.match` também é expandido como `MatchRef` (`id, title, sport, date`) em vez de um `match_id` solto, para o front não precisar de uma segunda chamada para saber a que partida a avaliação se refere.

`average_rating` do perfil (`GET /users/{id}`, `GET /users/me`) é sempre recalculado a partir das linhas de `ratings` — nenhuma avaliação é somada manualmente a um total solto.

Para chegar a `match.status == closed` sem manipular o banco diretamente, use `POST /matches/{id}/close` (ver seção "Participação em partida").

## Denúncia e moderação

- `POST /reports` — usuário autenticado denuncia outro usuário (`reported_user_id`, `reason`, `description`, `match_id` opcional). `400 CANNOT_REPORT_SELF` se tentar denunciar a si mesmo; `404 USER_NOT_FOUND`/`404 MATCH_NOT_FOUND` se o usuário denunciado ou a partida referenciada não existirem. Na resposta (`ReportRead`), o `match_id` de entrada vira `match: MatchRef | null` (`id, title, sport, date`), `null` quando a denúncia não referencia nenhuma partida.
- `GET /reports` — lista todas as denúncias, mais recentes primeiro. Requer `role == admin`; `403 ADMIN_ONLY` caso contrário.
- `PATCH /reports/{id}` — aplica uma ação de moderação (`action`: `archive`, `warn` ou `ban`), atualizando `status` da denúncia (`archived`, `warned`, `banned`). Requer `role == admin`; `400 REPORT_ALREADY_RESOLVED` se a denúncia não estiver mais `pending`; `404 REPORT_NOT_FOUND` se não existir; `400 CANNOT_BAN_ADMIN` se a ação for `ban` e o denunciado for administrador.

RBAC mínimo via campo `role` (`user`/`admin`) em `User`, checado pela dependency `app.core.dependencies.get_current_admin` (reutiliza `get_current_user` e adiciona a verificação de papel).

**Banimento:** a ação `ban` marca `User.is_banned = true` e revoga todos os refresh tokens e push tokens do usuário. A partir daí a conta recebe `403 ACCOUNT_BANNED` em `POST /auth/login` (só depois de a senha conferir, para não revelar o banimento a quem não a sabe), em `POST /auth/refresh` e em qualquer rota autenticada: `get_current_user` checa o campo a cada requisição, então o token de acesso ainda não expirado também deixa de valer. Em rotas públicas com autenticação opcional, a conta banida é tratada como anônima, e o WebSocket do chat fecha com `4401`. `warn` e `archive` não restringem a conta.

## Notificações push

- `POST /users/me/push-token` — registra (ou realoca, se o token já pertencer a outro usuário — mesmo dispositivo, conta diferente) o Expo Push Token do dispositivo do usuário autenticado. Aceita um `device_id` opcional (identificador estável do dispositivo/instalação), que permite revogar só aquele token num logout de um único dispositivo (ver abaixo). Idempotente por `token` (unique); `204 No Content`.

Push é enviado via Expo Push API (`https://exp.host/--/api/v2/push/send`, chamada direta por `httpx` — sem SDK dedicado) em `app/services/notification_service.py::send_push`, disparado em `BackgroundTasks` (depois que a transação principal já commitou) para 3 eventos: nova mensagem no chat (destinatários: organizador + participantes `confirmed`, exceto quem enviou — inclusive as enviadas via WebSocket), participação aprovada (o usuário aprovado) e partida encerrada (participantes `confirmed`, exceto o organizador que encerrou). Falha de entrega (rede fora do ar, token inválido/expirado) nunca propaga erro para o endpoint que originou o evento — só é logada.

`POST /auth/logout-all` remove todos os push tokens do usuário (encerra sessão em todos os dispositivos, nenhum deveria continuar recebendo notificação). `POST /auth/logout` (um único dispositivo), se o cliente informar `device_id` (mesmo valor enviado em `POST /users/me/push-token`), revoga só o push token daquele dispositivo, sem afetar outras sessões ativas do mesmo usuário; sem `device_id`, o comportamento permanece o mesmo de antes (nenhum push token é tocado).

## Observabilidade

- **Logs estruturados em JSON** (`structlog`, configurado em `app/core/logging.py`) — cada linha inclui `request_id`, injetado automaticamente via `structlog.contextvars` por `app.core.middleware.RequestContextMiddleware`.
- **Request ID por requisição** — gerado (ou propagado, se o cliente já enviar `X-Request-ID`) pelo middleware acima e devolvido no header `X-Request-ID` da resposta, permitindo correlacionar logs de uma mesma requisição ponta a ponta.
- **Métricas Prometheus** — `GET /metrics` expõe `http_requests_total` (contador por método/rota/status) e `http_request_duration_seconds` (histograma de latência por método/rota), via `prometheus-client`. Protegido por `X-Metrics-Token` se a variável `METRICS_TOKEN` estiver configurada; aberto em dev/CI sem ela.

### Teste de carga

Script básico de carga em [`loadtest/locustfile.py`](loadtest/locustfile.py) (cadastro/login, listagem de partidas, perfil):

```bash
locust -f loadtest/locustfile.py --host http://127.0.0.1:8000        # UI web em :8089
locust -f loadtest/locustfile.py --host <url> --headless -u 50 -r 5 -t 2m   # sem UI
```

## Testes e qualidade

```bash
pytest                                    # testes + relatório de cobertura (gate mínimo: 80%)
ruff check .                              # lint
black --check .                           # formatação
mypy app                                  # checagem de tipos estrita
```

## Segurança

```bash
bandit -c pyproject.toml -r app --exclude app/tests -ll   # SAST
pip-audit -r requirements.txt                              # vulnerabilidades em dependências
```

Todas essas checagens (qualidade + segurança) também rodam automaticamente em CI a cada push/PR — ver [`.github/workflows/`](.github/workflows/).

### Gate de qualidade antes do deploy

O job `quality-gate` (`.github/workflows/ci.yml`) consolida os resultados de `quality` (lint +
type-check + testes) e `alembic-check` (migrations) num único status check — pensado para ser
o **único** check exigido na branch protection de `main`/`dev` no GitHub (Settings → Branches →
Require status checks to pass → "Quality Gate (required for merge)"), em vez de precisar listar
múltiplos checks individualmente. **Ação manual pendente:** configurar essa branch protection no
GitHub (não foi possível automatizar aqui por falta de acesso à API do GitHub neste ambiente) —
sem isso, o gate roda e reporta, mas ainda não bloqueia merge de código quebrado.

## Deploy

**Hospedagem atual (2026-10): API no [Render](https://render.com) (plano free) + Postgres no
[Neon](https://neon.tech) (plano free).** O trial do Railway expirou em 2026-09; a VPS na Oracle
Cloud (abaixo) foi preparada como alternativa, mas Render + Neon reproduz o fluxo do Railway
(deploy automático a partir do GitHub, HTTPS e banco gerenciado) sem precisar administrar uma VM.
O Postgres gratuito do próprio Render não é usado porque expira em ~30 dias.

Trade-offs do plano free: a API **hiberna após ~15 min sem tráfego** e leva cerca de 1 min para
acordar na requisição seguinte (antes de uma demo, acessar `/health` com antecedência); o compute
do Neon também suspende quando ocioso — `pool_pre_ping=True` em `app/core/database.py` descarta
conexões derrubadas por isso.

**Keep-alive:** o workflow `.github/workflows/keep-alive.yml` chama `GET /health` a cada 10 min
(agendamento do GitHub Actions, gratuito em repositório público), o que mantém a API acordada.
Um serviço ligado o mês todo cabe nas 750 h/mês do plano free. `/health` não consulta o banco, então o
Neon continua suspendendo quando ocioso. O agendamento do GitHub pode atrasar alguns minutos em
horários de pico, então um cold start ocasional ainda é possível. O GitHub também desativa
agendamentos depois de 60 dias sem atividade no repositório; se isso acontecer, reative em
Actions → "Keep alive (Render)".

### Render + Neon (ação manual, feita uma vez)

1. No Neon, criar um projeto na região **AWS us-east-1** (mesma região do serviço no Render) e
   copiar a connection string (`postgresql://...?sslmode=require`). Pode colar como veio:
   `Settings` troca o prefixo `postgres://`/`postgresql://` por `postgresql+psycopg://`
   automaticamente (o driver instalado é o `psycopg` v3, não o `psycopg2`).
2. No Render, **New → Blueprint**, apontar para este repositório. O `render.yaml` cria o serviço
   `squadup-api` (branch `dev`, build `pip install -r requirements.txt`, start com
   `alembic upgrade head` + `uvicorn`, health check em `/health`) e gera `SECRET_KEY` e
   `METRICS_TOKEN`; só `DATABASE_URL` precisa ser preenchida (a string do Neon).
3. Validar `https://<serviço>.onrender.com/health` (200). Push em `dev` dispara deploy automático.
4. Opcional: popular o banco com dados de exemplo rodando `python -m app.seed` localmente com
   `DATABASE_URL` apontando para o Neon (o shell do Render não está disponível no plano free).

### Alternativa: VPS na Oracle Cloud

**VPS própria via [Oracle Cloud "Always Free"](https://www.oracle.com/cloud/free/)
(Ampere A1, arm64).** Preparada após o fim do trial do Railway (2026-09). Motivo: tier gratuito sem
prazo de validade (diferente do trial do Railway), com recursos generosos (até 4 OCPU/24GB RAM
"Always Free", sem custo) — em troca de gerenciar a infraestrutura (Postgres, TLS, deploy) que
antes era responsabilidade do Railway. Empacotado com **Docker Compose** (`api` + `db` Postgres +
`caddy` como reverse proxy com HTTPS automático via Let's Encrypt), único jeito prático de
reproduzir "Postgres gerenciado + deploy automático" fora de uma plataforma paga.

Arquivos relevantes: `Dockerfile` (imagem da API, multi-stage, `python:3.12-slim`, compatível
com arm64), `docker-compose.yml` (`api`/`db`/`caddy`), `Caddyfile` (reverse proxy, lê o hostname
de `SITE_ADDRESS`), `.env.example` (todas as variáveis, incluindo as só usadas em produção —
`POSTGRES_PASSWORD`, `SITE_ADDRESS`), `.github/workflows/deploy.yml` (CD via SSH, dispara em
push para `dev`).

#### Provisionar a VPS (ação manual, feita uma vez)

1. Criar conta na [Oracle Cloud](https://signup.oraclecloud.com/) (cartão de crédito exigido só
   para verificação de identidade — o tier "Always Free" não cobra).
2. Criar uma instância **Compute** com shape **VM.Standard.A1.Flex** (Ampere/arm64, Always
   Free — recomendado: 4 OCPU / 24GB RAM, o máximo gratuito), imagem **Ubuntu** (22.04 ou mais
   recente), e gerar/baixar o par de chaves SSH na criação. **A capacidade do shape A1 esgota com
   frequência** ("Out of host capacity") — se acontecer, tentar de novo (outro Availability
   Domain, ou aguardar e tentar em outro horário) antes de cair para o shape x86 Always Free
   (`VM.Standard.E2.1.Micro`, só 1GB RAM — apertado para rodar API+Postgres+Caddy juntos).
3. Abrir as portas **80 e 443** na Security List/NSG da VCN (rede) — sem isso, o tráfego nem
   chega na VM. **Abrir também no firewall local da VM** (imagens Ubuntu da Oracle vêm com
   `iptables`/`netfilter-persistent` bloqueando tudo exceto SSH por padrão) — o passo mais comum
   de ser esquecido nesse provedor especificamente.
4. Instalar Docker + plugin `docker-compose` na VM (`curl -fsSL https://get.docker.com | sh` +
   `apt-get install -y docker-compose-plugin`), clonar este repositório, copiar
   `.env.example` → `.env` e preencher os valores reais.
5. `docker compose up -d --build` na VM. Validar `GET /health` (200) através de
   `https://<SITE_ADDRESS>/health`.

#### Deploy contínuo (VPS)

`.github/workflows/deploy.yml` (hoje só com disparo manual, `workflow_dispatch`, já que a
hospedagem ativa é o Render; restaurar o gatilho `push` em `dev` se voltar para a VPS) conecta
via SSH na VM e roda
`git pull && docker compose up -d --build` — precisa de 3 secrets no GitHub (Settings → Secrets
and variables → Actions): `DEPLOY_HOST` (IP público da VM), `DEPLOY_USER` (usuário SSH, ex.
`ubuntu`), `DEPLOY_SSH_KEY` (chave privada correspondente à chave pública autorizada na VM).
Sem esses secrets configurados, o job falha (mas não bloqueia CI/merge — é um workflow
independente).

Rodar `python -m app.seed` manualmente (via `docker compose exec api python -m app.seed`) apenas
se for necessário um banco de produção com dados de exemplo — não faz parte do fluxo automático
de deploy.

## Modelo de dados

Tabelas definidas em `app/models/` (SQLModel), seguindo o modelo descrito em `vision.md` §6: `User`, `Match`, `Participant` (associativa Match↔User), `Message`, `Rating`, `Report`. `RefreshToken` foi adicionado na Fase 11 (fora do `vision.md` original, que não previa rotação de sessão) para suportar `POST /auth/refresh`/`POST /auth/logout`. `PushToken` foi adicionado na Fase 13 (geolocalização real + push) para suportar `POST /users/me/push-token` — múltiplos tokens ativos por usuário (múltiplos dispositivos), sem vínculo com `RefreshToken`; ganhou o campo opcional `device_id` na Fase 15 (T2), usado para revogar só o token de um dispositivo específico num logout single-device. Enums compartilhados (esporte, nível, status, etc.) ficam em `app/models/enums.py`.

Regras de negócio que devem ser aplicadas na camada de serviço (não como colunas soltas): vagas/`status` de partida sempre derivados da contagem de `Participant.status == confirmed`; avaliação só válida com `match.status == closed` e ambos usuários `confirmed`.

## Migrations

```bash
alembic revision --autogenerate -m "descrição da mudança"
alembic upgrade head
```

A URL do banco é lida de `DATABASE_URL` (`.env`), a mesma fonte de verdade usada pela aplicação — ver `alembic/env.py` e `app/core/config.py`.

## Roadmap

Fases 1 a 12 concluídas (auth, partidas, participação, mensagens, avaliações, denúncias, hardening e refinamentos de contrato — ver [`.status/roadmap.md`](.status/roadmap.md) para o detalhe completo). **Fase 13 — geolocalização real e notificações push** (`.status/roadmap.md` §19): as 4 tarefas deste repositório (migration de coordenadas, filtro/ordenação por distância em `GET /matches`, tabela `push_tokens` + endpoint de registro, `notification_service` + disparo nos 3 eventos essenciais) estão concluídas. Falta a etapa conjunta de hardening ponta a ponta em dispositivo físico (push real e GPS real não são testáveis em simulador/CI) — ver `../front/.status/roadmap.md` §20 para o lado do front.

**Fase 15 — dívidas técnicas e evolução de escopo** (`.status/queue.md`, T2–T6): concluída — push
token com `device_id` (logout single-device), chat em tempo real via WebSocket, upload de avatar
via storage S3-compatible genérico, observabilidade (logs JSON, request-id, métricas Prometheus)
e teste de carga (Locust), e gate de qualidade de CI consolidado num único status check. Ver
`.status/roadmap.md` §20 e `.status/progress.md` para o detalhe completo.

## Seed de dados de exemplo

```bash
python -m app.seed
```

Popula o banco local com os mesmos dados de exemplo do protótipo do front (`../squadup-app/src/mocks/*.ts`): 6 usuários + 1 usuário de sistema (`system`, autor das mensagens automáticas do chat), 13 partidas, participações, mensagens, avaliações e denúncias. Idempotente — não faz nada se `user-1` já existir no banco. Senha de todos os usuários de seed: `changeme123` (placeholder de desenvolvimento, nunca usar em produção).

### Datas da demonstração

As partidas abertas, lotadas e canceladas do seed têm datas fixas e, com o tempo, ficariam no
passado ainda "abertas". `app/demo_dates.py` desloca todas juntas, em semanas inteiras (vários
títulos citam o dia da semana), para que a mais cedo caia na data informada ou até 6 dias depois.
Partidas encerradas e o histórico não mudam. Roda em simulação por padrão; só grava com `--apply`,
e rodar de novo com a mesma data não desloca outra vez.

```bash
# DATABASE_URL apontando para o banco a ajustar (ex.: a connection string do Neon)
python -m app.demo_dates --start 2026-12-19            # simulação: mostra o que mudaria
python -m app.demo_dates --start 2026-12-19 --apply    # grava
```

No Windows, use `PYTHONIOENCODING=utf-8` (ou `$env:PYTHONIOENCODING="utf-8"` no PowerShell) para
os acentos dos títulos saírem certos no console.

## Estrutura de pastas

```
app/
├── core/       # configuração (settings), conexão com banco
├── models/     # modelos SQLModel (tabelas)
├── schemas/    # schemas Pydantic de entrada/saída da API
├── routers/    # endpoints FastAPI
├── services/   # regras de negócio
└── tests/      # testes pytest
alembic/        # migrations do banco de dados
loadtest/       # script de teste de carga (Locust)
.status/        # visão de produto, roadmap técnico e fila de tarefas
```

## Workflow de desenvolvimento

Cada fase do [`roadmap.md`](.status/roadmap.md) é desenvolvida em branch própria e só é mergeada depois de validada — ver `roadmap.md` §2 e `CLAUDE.md` para as diretrizes completas de desenvolvimento (padrões de código, commits, segurança e LGPD).
