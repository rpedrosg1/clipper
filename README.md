# Clipper

Plataforma pessoal para monitorizar streamers, detetar momentos e gerar clips verticais.
**Estado atual: Fase 2 (MVP de monitorização).** Ainda não grava, não deteta momentos nem publica.

## O que já funciona

- Dashboard Angular com login, visão geral ("em direto" com cronómetros), streamers, histórico de diretos, integrações e saúde do sistema.
- API FastAPI + PostgreSQL (SQLite só para desenvolvimento rápido e testes), migrações Alembic.
- Worker de monitorização separado da API: deteta início e fim de direto, aplica *grace period* contra falhas curtas, evita notificações duplicadas, respeita *rate limits* com *backoff* e nunca trata uma falha da plataforma como "offline".
- Notificações no Discord (webhook) de início e fim de direto.
- Eventos em tempo real (SSE) entre worker e dashboard via Redis.
- Permissões por streamer: só é possível ligar a gravação se a permissão estiver `GRANTED`; negar a permissão desliga a gravação. Tudo fica no registo de auditoria.

## O que ainda NÃO funciona (e como a app o mostra)

| Funcionalidade | Estado | Quando |
|---|---|---|
| Monitorização real de Twitch, Kick e YouTube | **Não implementada.** Streamers dessas plataformas podem ser adicionados, mas aparecem como "Sem suporte ainda" e a página de Saúde mostra a plataforma como não suportada. | Fase 3 |
| Gravação, *rolling buffer* | Não implementado | Fase 3 |
| Deteção de momentos, clips, publicação (YouTube/TikTok) | Não implementado | Fases 4 a 6 |

Para ver o fluxo completo hoje existe a plataforma **Simulada** (`SIMULATION_ENABLED=true`, só para desenvolvimento): cria um streamer simulado e usa o botão "Pôr em direto".

## Arrancar com Docker

```bash
cp .env.example .env
# preenche SECRET_KEY, POSTGRES_PASSWORD e ADMIN_PASSWORD (instruções dentro do ficheiro)
docker compose up --build
```

Abre http://localhost:8080. O serviço `api` aplica as migrações ao arrancar; o `worker` espera por ele.

> O `docker compose` e os Dockerfiles ainda **não foram executados** (não havia Docker no ambiente de desenvolvimento). Os componentes foram testados por fora dele: ver "Como foi verificado". O primeiro `docker compose up` pode revelar ajustes.

## Desenvolvimento local (sem Docker)

```bash
# Backend
cd backend
pip install -r requirements-dev.txt
export SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
export ADMIN_PASSWORD=escolhe-uma-palavra-passe SIMULATION_ENABLED=true
alembic upgrade head
uvicorn --factory app.main:create_app --port 8000      # API
python -m app.worker                                    # worker (outro terminal)

# Frontend (outro terminal)
cd frontend && npm ci && npx ng serve                   # http://localhost:4200, com proxy para :8000
```

Sem `REDIS_URL`, o dashboard só recebe eventos em tempo real de ações feitas pelo próprio processo da API. Com o worker separado, é preciso Redis (`redis-server`, `REDIS_URL=redis://localhost:6379/0`). A página carrega sempre os dados corretos ao abrir.

Testes: `cd backend && pytest`.

## Arquitetura (Fase 2)

```
Angular ──REST + SSE──► nginx ──► FastAPI ──► PostgreSQL
                                     ▲  ▲
                              Redis ─┘  └── worker de monitorização ──► adapters (simulado | Twitch/Kick/YouTube: não suportado) ──► Discord
```

- `backend/app/platforms/` — um adapter por plataforma, cada um declara o que suporta (`Capabilities`). Os reais entram na Fase 3.
- `backend/app/services/monitor.py` — lógica de transições; o estado fica na base de dados antes de qualquer notificação, e as notificações falhadas são repetidas até serem confirmadas (flags `start_notified`/`end_notified`).
- Um índice único parcial garante no máximo um direto aberto por streamer.

## Segurança

Palavra-passe com argon2; sessão em cookie `HttpOnly` + `SameSite=Lax` (`Secure` com `COOKIE_SECURE=true`); verificação de `Origin` em escritas; limite de 5 tentativas falhadas de login por minuto e por IP; CORS restrito; webhook do Discord validado (só `discord.com`), nunca registado nos logs e com `allowed_mentions` vazio (um título de stream não consegue fazer `@everyone`).
Ainda por fazer (Fase 7): cifragem de credenciais de integrações (não há nenhuma guardada ainda; o webhook vem do ambiente), *backups*, HTTPS/proxy de produção.

## Como foi verificado

- 41 testes automáticos (monitor, API, autenticação, Discord, SSE, migrações). Um teste confirma que a migração Alembic coincide com os modelos.
- Teste de fumo com API e worker como processos separados, e teste via browser real (Chrome) a percorrer a UI: login, adicionar streamers, permissões, edição, pôr em direto, cronómetros, tempo real via Redis, saúde, integrações, ecrã estreito.
- PostgreSQL 16 real: migração para cima, para baixo e outra vez para cima, e a suite completa (41 testes) passa em SQLite e em PostgreSQL (`TEST_DATABASE_URL=postgresql+psycopg://... pytest`).
- **Não verificado:** Docker (existe o cliente mas não havia daemon; os Dockerfiles, o `docker-compose.yml` e o `nginx.conf` nunca foram construídos nem arrancados), o workflow de GitHub Actions (nunca correu), e o envio real para o Discord (testado com transporte simulado).

## Notas de integrações reais (a validar na Fase 3)

Pesquisa feita na Fase 1; cada ponto será reconfirmado na documentação oficial antes de implementar. Twitch EventSub (`stream.online`/`stream.offline`) está documentado oficialmente. Para o Kick, as informações vieram de documentação de terceiros e o chat não tem API oficial. YouTube: `search.list` tem quota própria de 100 chamadas/dia. TikTok: clientes sem auditoria só publicam em privado, e o fluxo viável é o envio para a caixa de entrada.
