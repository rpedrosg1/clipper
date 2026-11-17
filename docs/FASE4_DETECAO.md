# Fase 4: deteção de momentos (desenho)

Iniciada a 2026-11-17. Princípio da especificação: começar por sinais baratos, só depois IA.

## Sinais (por ordem de implementação)

1. **Áudio** (sem credenciais, a partir do rolling buffer): volume por segundo de cada segmento
   (ffmpeg), comparado com a linha de base do próprio streamer (média/desvio móveis).
   Picos súbitos = gritos, risos altos, explosões.
2. **Chat da Twitch** (precisa de autorização do utilizador, ver abaixo): mensagens por segundo
   face à linha de base do canal, proporção de emotes, palavras de riso ("KEKW", "LUL", "kkk", "lol"…),
   mensagens repetidas.
3. **Vídeo** (mais tarde): mudanças bruscas de cena (ffmpeg `scdet`).
4. **IA contextual** (depois de haver uma base a funcionar): só nos melhores candidatos, para
   descartar falsos positivos e escrever legendas.

## Pontuação
- Cada sinal dá um z-score face à linha de base do streamer → normalizado para 0..1.
- `engagement = Σ peso_i × sinal_i`, pesos configuráveis (por defeito: chat 0.5, áudio 0.3, emotes 0.2).
- `confidence` sobe quando há sinais concordantes (não basta um pico de áudio isolado).
- Agrupamento: candidatos a menos de 30 s uns dos outros são o mesmo evento (fica o mais forte);
  período de espera por streamer para não gerar vários clips do mesmo momento.
- Calibração: o vídeo chega com alguns segundos de atraso face ao direto e o chat reage depois de
  ver; o desfasamento é configurável.

## Dados
`DetectedEvent`: streamer, plataforma, direto, `event_at`, tipo, sinais (JSON), confidence,
engagement, estado (`DETECTED` → `PROCESSING` → … na Fase 5). Os segmentos à volta de um evento
ficam protegidos da limpeza do buffer até o clip ser gerado.

## Chat da Twitch: o que a documentação oficial diz (2026-11-17)
- Recomendado: EventSub `channel.chat.message` por WebSocket (`wss://eventsub.wss.twitch.tv/ws`).
- WebSocket só aceita **token de utilizador** com `user:read:chat`; o token de app atual não serve.
  Com token de app seria preciso o `channel:bot` de cada streamer (inviável sem autorização deles).
- Obter o token sem redirect: **Device Code Flow** (`POST https://id.twitch.tv/oauth2/device`, o
  utilizador confirma em twitch.tv/activate); access token 4 h, refresh token de uso único e expira
  após 30 dias sem uso.
- Limites: 100 canais em simultâneo por conta; 20 joins por 10 s; 3 ligações WebSocket e 300
  subscrições por ligação; `max_total_cost` 10 (custo da subscrição de chat por confirmar).
- Sem replay: mensagens perdidas durante uma religação perdem-se.
- **Por confirmar empiricamente:** se um token de utilizador lê o chat de qualquer canal público
  sem autorização do streamer; o custo da subscrição; carimbo temporal por mensagem (usar a hora
  de receção / `metadata.message_timestamp`).
- YouTube: `liveChatMessages` gasta quota; avaliar depois.

## Ordem de trabalho
1. Motor de pontuação e agrupamento (lógica pura, com testes) + modelo `DetectedEvent` + migração.
2. Sinal de áudio a partir do buffer + worker de deteção.
3. Autorização Twitch (Device Code Flow) + leitor de chat EventSub + sinal de chat.
4. Dashboard: lista de momentos detetados, sinais e pontuação; proteção do buffer.
5. Calibração com diretos reais (autorizados) e comparação com uma ferramenta pronta (Vizard/Opus).

## Estado (2026-11-17)
- [x] Passo 1: motor de pontuação e agrupamento (`app/detection/scoring.py`): linha de base EWMA por
  streamer e por sinal (sem viés no aquecimento, picos não contaminam a base), pesos configuráveis
  (`DETECTION_WEIGHT_*`), pesos renormalizados pelos sinais disponíveis, agrupamento por 30 s.
  Modelo `DetectedEvent` + migração 0003.
- [x] Passo 2: sinal de áudio (`app/detection/audio.py`, ffmpeg astats, 1 valor/s) e worker
  `python -m app.detector` (serviço `detector`): mede cada segmento acabado uma vez, cria o evento e
  copia logo a janela (40 s antes / 15 s depois) para `media/events/<id>.mp4`.
- [x] API `/api/moments` (filtro, ordenação por pontuação) e `/api/moments/{id}/footage` (só serve
  ficheiros dentro da pasta media); página "Momentos" no dashboard com vídeo.
- [x] Fonte simulada com rajada de som de 3 s a cada 3 min, para demonstrar a deteção.
- [x] Passo 3 (código): chat da Twitch.
  - Ligação em Integrações › Chat da Twitch (Device Code Flow, `user:read:chat`); token cifrado
    (Fernet, chave derivada do SECRET_KEY) na tabela `integration_credentials` (migração 0004),
    renovado sozinho; renovação recusada → "volta a ligar".
  - Testado na prática (2026-11-17): o pedido de token sem client_secret responde
    "authorization_pending"; a Twitch responde "slow_down" se se perguntar depressa demais.
  - Leitor `python -m app.chat` (serviço `chat`): EventSub WebSocket, `channel.chat.message` v1 só para
    canais Twitch a ser gravados; conta mensagens, emotes e risos por segundo em `media/chat/`.
  - Detetor: `chat_rate` e `reaction_rate` (média de 3 s); sem dados de chat → sinal omitido.
    `DETECTION_CHAT_OFFSET_SECONDS` desloca o chat face ao vídeo (calibrar).
  - Verificado com a Twitch real (2026-11-17): autorização completa (conta ligada, só `user:read:chat`),
    leitura do chat de um canal de terceiros (omendigotv, 446 espectadores, ~7,5 mensagens/min) com
    custo de subscrição 0; gravação real da Twitch a funcionar (1080p60).
  - Primeira leitura de calibração: num stream de casino o áudio varia muito (desvio ~9,6 dB), por isso
    só picos fortes contam; o chat calmo (0,2 msg/s) faz de uma rajada de ~3 msg/s um sinal forte.
- [x] Retenção dos vídeos de `media/events`: 7 dias (`MOMENTS_KEEP_DAYS`) e 10 GB no total
  (`MOMENTS_MAX_TOTAL_GB`), mais antigos primeiro; o evento fica, só o vídeo sai.
- [ ] Calibração com diretos reais (em curso desde 2026-11-17):
  - Primeiras leituras (3 canais Twitch): melhores candidatos com pontuação 0,21–0,26 contra o limiar
    0,45 por defeito, que se revelou conservador para chats pequenos.
  - Limiar baixado para 0,3 no `.env` (`DETECTION_ENGAGEMENT_THRESHOLD`) para recolher candidatos.
  - Avaliação 👍/👎 na página Momentos (`rating`, migração 0005), filtro por avaliação e
    `/api/moments/summary` (pontuação média dos bons vs maus) para afinar limiar, pesos e desfasamento.

## Melhorias de interface (2026-11-17)
- Definições editáveis (limiar, pesos, desfasamento do chat), com sugestão de limiar a partir das avaliações.
- Atalhos no vídeo (B/M/P/→/Esc), visíveis na página e nos botões.
- Streamers: espectadores atuais (`livestreams.current_viewers`, migração 0006), estado da gravação e
  momentos por streamer (bons/maus). Diretos: ligação para os momentos de cada direto.
- Avisos no topo de todas as páginas (`/api/system/alerts`): monitor/gravador/chat parados, gravação
  falhada, chat a precisar de nova ligação, buffer ou disco quase cheios.
- Discord por canais: `DISCORD_WEBHOOK_MOMENTS` (momentos; nada é enviado se vazio) e
  `DISCORD_WEBHOOK_ALERTS` (falhas; senão vai para o geral).
- Corrigido: a UI encravava (pedidos em fila) depois de abrir vídeos ou de vários refreshes, por causa do
  limite de 6 ligações HTTP/1.1 do browser.
