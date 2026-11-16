# Clipper: contexto para o Claude

Especificação original completa: `docs/ESPECIFICACAO.md` (ler antes de decisões de arquitetura).

Plataforma pessoal (1 utilizador) para monitorizar ~20 streamers (Twitch, YouTube, Kick), gravar com rolling buffer, detetar momentos, gerar clips 9:16 e publicar (YouTube Shorts, TikTok) **só após aprovação manual**.
O utilizador escreve em português (PT-PT): responder em português.

## Estado
- Fase 1 (pesquisa) e Fase 2 (MVP de monitorização) concluídas. **Próxima: Fase 3** (monitorização real + gravação).
- Fases seguintes: 4 deteção/scoring, 5 clips FFmpeg + dashboard de clips, 6 publicação, 7 hardening (cifrar credenciais, backups, HTTPS, deploy).
- Antes da Fase 3: perguntar se o utilizador consegue criar apps de developer na Twitch e Google, ou se se começa só pela Twitch.

## Regras duras (da especificação)
- Nunca inventar capacidades de APIs; validar na documentação oficial antes de implementar.
- Nunca pôr credenciais no código nem segredos no Git.
- Nunca publicar automaticamente por defeito.
- Não dizer que uma integração está feita sem a testar.
- Logs estruturados; tudo configurável; monólito modular com workers independentes; sem Kubernetes; infra a €0 se possível.
- Trabalhar por fases, app a correr no fim de cada uma. TDD (teste vermelho primeiro).

## Decisões já tomadas
- Plataforma sem suporte real → `UnsupportedAdapter` ("Sem suporte ainda"), nunca fingir. Falha da plataforma ≠ offline (estado desconhecido); `RateLimited` → backoff por plataforma.
- Gravação exige permissão `GRANTED` por streamer; `DENIED` desliga a gravação.
- Plataforma "simulated" só com `SIMULATION_ENABLED=true` (dev); 422 em produção.
- Notificações at-least-once com flags `start_notified`/`end_notified`; um único direto aberto por streamer (índice único parcial).
- Pesquisa Fase 1: Twitch EventSub é o caminho (Create Clip não serve); Kick API oficial só confirmada via terceiros (reverificar) e chat não oficial; YouTube `videos.insert`/`search.list` ~100 chamadas/dia por defeito; TikTok sem auditoria = só privado, planear upload para a caixa de entrada; Oracle Always Free A1 = 2 OCPU/12 GB, com recuperação de instâncias ociosas.

## Stack e comandos
Backend FastAPI + SQLAlchemy 2 + Alembic (`backend/`), worker separado (`python -m app.worker`), Redis pub/sub + SSE, frontend Angular 22 (`frontend/`), Docker Compose.
Ver `README.md` para arrancar. Resumo:
- Testes: `cd backend && pytest` (SQLite) ou `TEST_DATABASE_URL=postgresql+psycopg://... pytest`.
- Migrações: `alembic upgrade head`.
- API: `uvicorn --factory app.main:create_app --port 8000`; frontend: `cd frontend && npx ng serve`.

## Não verificado ainda
Docker/compose/nginx nunca construídos; workflow GitHub Actions nunca correu; Discord real só testado com transporte simulado. Verificar no primeiro arranque.
