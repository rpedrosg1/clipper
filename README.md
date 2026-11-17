# Clipper

Plataforma pessoal para monitorizar streamers, detetar momentos e gerar clips verticais.
**Estado atual: Fase 3 (monitorização real + gravação).** Monitoriza a Twitch e grava um *rolling buffer*; ainda não deteta momentos nem publica.

## O que já funciona

- Dashboard Angular com login, visão geral ("em direto" com cronómetros), streamers, histórico de diretos, integrações e saúde do sistema.
- API FastAPI + PostgreSQL (SQLite só para desenvolvimento rápido e testes), migrações Alembic.
- Worker de monitorização separado da API: deteta início e fim de direto, aplica *grace period* contra falhas curtas, evita notificações duplicadas, respeita *rate limits* com *backoff* e nunca trata uma falha da plataforma como "offline".
- Notificações no Discord (webhook) de início e fim de direto, gravação iniciada e gravação falhada.
- Gravador separado (`python -m app.recorder`): grava os diretos de streamers com permissão `GRANTED` e gravação ligada, guarda os últimos 5 minutos por streamer em segmentos de 10 s (limite total de 20 GB), religa-se sozinho e extrai janelas de vídeo do buffer (base dos clips da Fase 5).
- Eventos em tempo real (SSE) entre worker e dashboard via Redis.
- Permissões por streamer: só é possível ligar a gravação se a permissão estiver `GRANTED`; negar a permissão desliga a gravação. Tudo fica no registo de auditoria.

## O que ainda NÃO funciona (e como a app o mostra)

| Funcionalidade | Estado | Quando |
|---|---|---|
| Monitorização real da **Twitch** | **Funciona** (API oficial Helix), com `TWITCH_CLIENT_ID`/`TWITCH_CLIENT_SECRET` no `.env`. Sem credenciais, a Twitch aparece como "Sem suporte ainda". Verificado com streamers reais. | Fase 3 ✔ |
| Monitorização real do **YouTube** | **Funciona** (YouTube Data API v3, chave em `YOUTUBE_API_KEY`). Por causa da quota diária (10 000 unidades), cada canal é verificado a cada 5 min (`YOUTUBE_POLL_SECONDS`), e o fim de um direto pode demorar ~10 min a ser detetado. Verificado com canais reais. Gravação via Streamlink: acesso confirmado, gravação de um direto real por testar. | Fase 3 ✔ |
| Monitorização real do Kick | **Não implementada.** Aparece como "Sem suporte ainda". | Fase 3 |
| Gravação, *rolling buffer* | **Implementado.** Verificado ponta a ponta com a plataforma simulada (Docker). Na Twitch: o Streamlink acede aos streams a partir do Docker, mas **a gravação de um direto real ainda não foi testada** (falta um streamer que o autorize). | Fase 3 |
| Deteção de momentos, clips, publicação (YouTube/TikTok) | Não implementado | Fases 4 a 6 |

Para ver o fluxo completo hoje existe a plataforma **Simulada** (`SIMULATION_ENABLED=true`, só para desenvolvimento): cria um streamer simulado e usa o botão "Pôr em direto".

## Roteiro e planeamento

- Fase 4 (deteção de momentos), em curso: [docs/FASE4_DETECAO.md](docs/FASE4_DETECAO.md)
- Funcionalidade paralela, experimental: vídeos *faceless* para YouTube ([docs/FACELESS.md](docs/FACELESS.md)), com o serviço opcional `docker compose --profile faceless up -d faceless`.

## Arrancar com Docker

```bash
cp .env.example .env
# preenche SECRET_KEY, POSTGRES_PASSWORD e ADMIN_PASSWORD (instruções dentro do ficheiro)
docker compose up --build
```

Abre http://localhost:8080. O serviço `api` aplica as migrações ao arrancar; o `worker` espera por ele.

> Verificado: `docker compose up --build` arranca os 5 serviços (db, redis, api, worker, web) e o fluxo completo funciona através do nginx.

## Desenvolvimento local (sem Docker)

```bash
# Backend
cd backend
python3.12 -m venv .venv && source .venv/bin/activate   # ambiente isolado do projeto
pip install -r requirements-dev.txt
export SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
export ADMIN_PASSWORD=escolhe-uma-palavra-passe SIMULATION_ENABLED=true
alembic upgrade head
uvicorn --factory app.main:create_app --port 8000      # API
python -m app.worker                                    # monitor (outro terminal)
python -m app.recorder                                  # gravador (outro terminal; precisa de ffmpeg e streamlink)

# Frontend (outro terminal)
cd frontend && npm ci && npx ng serve                   # http://localhost:4200, com proxy para :8000
```

Sem `REDIS_URL`, o dashboard só recebe eventos em tempo real de ações feitas pelo próprio processo da API. Com o worker separado, é preciso Redis (`redis-server`, `REDIS_URL=redis://localhost:6379/0`). A página carrega sempre os dados corretos ao abrir.

Testes: `cd backend && .venv/bin/python -m pytest`. Verificação da interface no browser (com a stack a correr e o Chrome instalado): `backend/.venv/bin/python tools/ui_check.py .env /tmp/ui-screens`.

## Arquitetura (Fase 3)

```
Angular ──REST + SSE──► nginx ──► FastAPI ──► PostgreSQL
                                     ▲  ▲
                              Redis ─┘  ├── worker de monitorização ──► adapters (simulado | Twitch | YouTube | Kick: não suportado) ──► Discord
                                        └── gravador ──► streamlink | ffmpeg (segmentos) ──► media/buffer/<streamer>/  (rolling buffer)
```

- `backend/app/platforms/` — um adapter por plataforma, cada um declara o que suporta (`Capabilities`).
- `backend/app/recording/` — `manager.py` (o que gravar, religações, falhas), `process.py` (fonte | ffmpeg segmentador), `buffer.py` (segmentos com a hora UTC no nome, limpeza por idade e por espaço, extração de janelas).
- Uma gravação por direto (restrição única): uma religação reutiliza a mesma linha, por isso um direto nunca é gravado duas vezes. Sem imagens novas durante 60 s, o processo é reiniciado; durante 5 min, a gravação passa a `FAILED` e é notificada uma vez.
- `backend/app/services/monitor.py` — lógica de transições; o estado fica na base de dados antes de qualquer notificação, e as notificações falhadas são repetidas até serem confirmadas (flags `start_notified`/`end_notified`).
- Um índice único parcial garante no máximo um direto aberto por streamer.

## Segurança

Palavra-passe com argon2; sessão em cookie `HttpOnly` + `SameSite=Lax` (`Secure` com `COOKIE_SECURE=true`); verificação de `Origin` em escritas; limite de 5 tentativas falhadas de login por minuto e por IP; CORS restrito; webhook do Discord validado (só `discord.com`), nunca registado nos logs e com `allowed_mentions` vazio (um título de stream não consegue fazer `@everyone`).
Ainda por fazer (Fase 7): cifragem de credenciais de integrações (não há nenhuma guardada ainda; o webhook vem do ambiente), *backups*, HTTPS/proxy de produção.

## Como foi verificado

- 44 testes automáticos (monitor, API, autenticação, Discord, SSE, migrações). Um teste confirma que a migração Alembic coincide com os modelos e outro que o comando `alembic` funciona fora do `python -m`.
- A suite completa passa em SQLite e em PostgreSQL 17 (`TEST_DATABASE_URL=postgresql+psycopg://... pytest`), incluindo migração para cima, para baixo e outra vez para cima.
- GitHub Actions: os três jobs (backend, postgres, frontend) passam.
- Docker Compose: construído e arrancado; teste de ponta a ponta via nginx (login, streamer simulado, deteção de direto pelo worker, Redis/SSE, saúde).
- Discord: envio real por webhook verificado (mensagem de teste e notificações de início/fim de direto).
- Teste via browser real a percorrer a UI.

## Notas de integrações reais (a validar na Fase 3)

Pesquisa feita na Fase 1; cada ponto será reconfirmado na documentação oficial antes de implementar. Twitch EventSub (`stream.online`/`stream.offline`) está documentado oficialmente. Para o Kick, as informações vieram de documentação de terceiros e o chat não tem API oficial. YouTube: `search.list` tem quota própria de 100 chamadas/dia. TikTok: clientes sem auditoria só publicam em privado, e o fluxo viável é o envio para a caixa de entrada.
