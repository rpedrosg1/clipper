# Clipper: contexto para o Claude

Especificação original completa: `docs/ESPECIFICACAO.md` (ler antes de decisões de arquitetura).
**Plano atual: `docs/MELHORIAS.md` (ler primeiro; um item de cada vez).** Outros: `docs/FASE4_DETECAO.md` (Fase 4) e `docs/FACELESS.md` (funcionalidade paralela de vídeos faceless).

Plataforma pessoal (1 utilizador) para monitorizar ~20 streamers (Twitch, YouTube, Kick), gravar com rolling buffer, detetar momentos, gerar clips 9:16 e publicar (YouTube Shorts, TikTok) **só após aprovação manual**.
O utilizador escreve em português (PT-PT): responder em português.

## Estado
- Fase 1 (pesquisa) e Fase 2 (MVP de monitorização) concluídas e verificadas (Docker, CI, Discord real). **Atual: Fase 3** (monitorização real + gravação).
- **Fase 4 (deteção) em curso desde 2026-11-17**, desenho em `docs/FASE4_DETECAO.md`. Kick adiado pelo utilizador.
- Funcionalidade paralela (2026-11-17): vídeos faceless para YouTube = skills `yt-*` (planeamento) + MCP `short-video-maker` (geração), por agora só como experiência fora do código (opção A), **em pausa** porque o Pexels suspendeu novas chaves; ver `docs/FACELESS.md`. Só se faz se for gratuito. Não deve atrasar as fases dos clips.
- Fases seguintes: 6 publicação, 7 hardening (cifrar credenciais, backups, HTTPS, deploy).
- Fase 3, ordem das plataformas (decisão do utilizador, 2026-11-16): Twitch → YouTube → Kick.
- Twitch: monitorização real feita e verificada (2026-11-16) em `app/platforms/twitch.py`; credenciais no `.env`. Gravação/rolling buffer feita (2026-11-16, `app/recording/`, worker `python -m app.recorder`), verificada com a simulada; gravação Twitch real por testar (sem streamer autorizado). YouTube feito (2026-11-17).
- YouTube (docs oficiais lidas 2026-11-16): API key chega para dados públicos. Quota por defeito 10.000 unidades/dia (reset meia-noite PT) para tudo menos search; `search.list` tem balde próprio de 100 chamadas/dia (inviável para polling). `channels.list` (forHandle=@x, contentDetails.relatedPlaylists.uploads), `playlistItems.list`, `videos.list` (part=snippet,liveStreamingDetails: liveBroadcastContent live/upcoming/none, actualStartTime/actualEndTime, concurrentViewers) custam 1 unidade. NÃO confirmado nos docs: se a playlist de uploads inclui diretos ativos, máx. de ids por videos.list, ordenação da playlist; PubSubHubbub não menciona início de direto e exige callback público. Verificado empiricamente (2026-11-17): a playlist de uploads inclui diretos ativos (ordem = data de publicação), videos.list aceita no máx. 50 ids, chave no cabeçalho X-goog-api-key funciona. Implementado em `app/platforms/youtube.py`: playlistItems (1/canal) + videos.list em lote só para vídeos ainda não terminados, intervalo próprio (300 s), orçamento diário (9000) com pausa até à meia-noite PT. Limitação: diretos criados muito antes (fora dos 10 uploads mais recentes) não são detetados se já estiverem a decorrer quando a app arranca. Kick adiado.
- Temas e jogos (2026-11-18, página `/temas`, `app/services/discovery.py`, corre no worker de monitorização a cada `DISCOVERY_INTERVAL_SECONDS`=300): só Twitch (Get Streams com `game_id` vem ordenado por espectadores, docs lidas 2026-11-17; Search Categories não tem ordem documentada, ordenamos nome exato primeiro). "Automático" só adiciona à **monitorização** (permissão UNKNOWN); gravar exige o clique "Monitorizar e gravar", que regista GRANTED após confirmação. YouTube fora (search.list = 100/dia). A página sugere categorias ao escrever (Search Categories, com espera de 250 ms e cache no browser) e mostra as populares (Get Top Games, sem contagem de espectadores na resposta).
- Calibração (2026-11-18): os primeiros 12 momentos avaliados foram todos maus ("não aconteceu nada"): pico de chat com áudio calmo. Pesos passaram a chat 0,35 / áudio 0,40 / reações 0,25 (chat sozinho fica abaixo do limiar 0,5) e o áudio conta até 20 s antes da reação do chat. Sem momentos bons ainda: validar com novas avaliações.
- Momentos guardam o tema/jogo do direto nesse instante (`category_id/name`, só Twitch; momentos antigos ficam sem). `tools/ui_check.py` nunca pode alterar avaliações reais: o utilizador pode estar a usar a app.
- Chat do YouTube (2026-11-18, `app/chat/youtube.py`, no serviço `chat`): `liveChatMessages.list` com a API key (docs + teste real), 5 unidades por leitura. Lê em lotes de 30–120 s conforme o orçamento (`YOUTUBE_CHAT_DAILY_QUOTA`=4500; monitorização baixou para `YOUTUBE_DAILY_QUOTA`=5000, soma < 10.000), usa `publishedAt` para contar ao segundo e guarda só contagens. O detetor espera até `DETECTION_CHAT_WAIT_SECONDS`=150 pelo chat de cada segmento. `streamList` (gRPC) não usado: docs não dizem se as 5 unidades são por ligação ou por mensagem.
- Discord por canais: geral (`DISCORD_WEBHOOK_URL`), momentos (`_MOMENTS`, sem ele não se envia), alertas (`_ALERTS`, senão vai para o geral); botão de teste envia para todos.
- Gravação real em uso (2026-11-18): 15 streamers com `GRANTED` marcado na app para testes privados; **isso não é autorização real**: publicar (Fase 6) exige autorização verdadeira de cada streamer ou programa de clipping.
- **Fase 5 feita em 2026-11-18, por validar com clips reais**: clips a pedido só de momentos 👍 com permissão `GRANTED` (`app/clips/`, serviço `clips`, página `/clips`). 1080×1920 H.264/AAC, imagem inteira ao centro sobre fundo desfocado, legendas queimadas logo abaixo da imagem. Transcrição local `faster-whisper` 1.2.1, modelo `small` (MIT, ~460 MB em `media/models`, descarregado uma vez do Hugging Face, `multilingual=True`; o áudio é descodificado com ffmpeg porque o PyAV atual é incompatível). Telemetria do onnxruntime e do Hugging Face desligada. ~50 s por clip de 55 s, ~20 MB. Na primeira transcrição sugere-se título (frase dita perto do pico, sem palavrões, ou "streamer em jogo") e hashtags (streamer, jogo, palavras repetidas), sem IA e sem substituir o que o utilizador escreveu. Título e legendas são desenhados com Pillow e sobrepostos ao vídeo (`app/clips/textlayer.py`), porque o libass não desenha emoji a cores: permite emoji e, por palavra, cor, negrito e tamanho. Nomes curtos de jogos nas hashtags (`GAME_ALIASES`, `CLIP_GAME_ALIASES`). Descrição manual; as legendas são editáveis e gerar de novo reutiliza-as sem transcrever (só "Transcrever de novo" as substitui). Aprovar não publica. Clips prontos vão para `DISCORD_WEBHOOK_CLIPS`.
- Áudio da deteção (2026-11-18): z-score não servia (as pausas da fala dão desvio de 5–14 dB). Agora: energia de 3 s comparada com a mediana dos últimos 5 min; conta de +6 dB a +14 dB (`DETECTION_AUDIO_LOW_DB/HIGH_DB`); sem chat só conta um som ≥ +14 dB. A UI mostra "N de 3 sinais" em vez de "conf.". Vigiar quantos momentos passam a ser criados.
- **M8 YouTube feito e validado (2026-12-02)**: canais ligados por OAuth em "Canais e contas" (`/integracoes`), envio pelo serviço `publisher` (`python -m app.publishing`), só privado/não listado, só Shorts (vertical, ≤ 3 min). Página `/publicacoes`. App Google em modo Testing: autorizações expiram em 7 dias. TikTok (M9): modo caixa de entrada escolhido; falta a app no portal do TikTok (ver `docs/MELHORIAS.md`).
- Rolling buffer aprovado: 5 min por streamer, limite total 20 GB (configurável).
- Twitch (docs oficiais lidas 2026-11-16): client credentials em `POST https://id.twitch.tv/oauth2/token` (sem refresh token; pedir novo ao expirar); `GET https://api.twitch.tv/helix/streams` com app token, até 100 `user_login` repetidos (não separados por vírgula), offline = ausente de `data`; rate limit por token bucket com headers `Ratelimit-*` (tamanho do bucket não documentado: ler dos headers).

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
- Testes: `cd backend && .venv/bin/python -m pytest` (venv do projeto; o python3 do sistema mudou com o macOS) (SQLite) ou `TEST_DATABASE_URL=postgresql+psycopg://... pytest`.
- Migrações: `alembic upgrade head`.
- API: `uvicorn --factory app.main:create_app --port 8000`; frontend: `cd frontend && npx ng serve`.

## Ambiente
- `.env` local já existe (gerado, fora do Git). Docker Compose a funcionar; `ffmpeg`, `streamlink`, `redis` instalados via brew.
- Precisão temporal: o nome do segmento é a hora UTC de criação (ffmpeg `-strftime 1`, TZ=UTC); o stream chega com latência HLS (segundos) face ao direto: calibrar na Fase 4.
- Definições de deteção editáveis no dashboard (`/definicoes`, `app/settings_store.py`, chave `settings:detection`): o valor guardado **tem prioridade sobre o `.env`** e o detetor aplica-o em segundos.
- HTTP/1.1 (nginx sem TLS) = máx. 6 ligações por servidor no browser: fechar o SSE em `pagehide` e libertar `<video>` (src vazio + load()) ao fechar; senão a UI encrava. HTTP/2 só com HTTPS (Fase 7).
- Verificação da UI: `backend/.venv/bin/python tools/ui_check.py .env <pasta>` (Chrome headless; não grava definições; repõe avaliações).
- O bash da máquina é 3.2: usar scripts simples ou Python para testes de fumo.
