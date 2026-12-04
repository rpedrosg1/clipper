# Melhorias: plano e contexto

Criado a 2026-11-19. Este é o documento de referência para evoluir os clips, a deteção e a publicação.
Ler antes de começar qualquer item e atualizar no fim de cada um.

## Como trabalhamos

- **Um item de cada vez.** Só se passa ao seguinte depois de o utilizador validar o resultado.
- Cada item tem de deixar a app a funcionar, com testes primeiro (TDD) e verificação num caso real.
- Reutilizar o que existe. Nada de templates, serviços ou dependências sem necessidade.
- Custo zero sempre que possível: ferramentas abertas, a correr na nossa máquina.
- Nunca publicar sem aprovação manual. Aprovar um clip não o publica.
- Nunca inventar capacidades de APIs: confirmar na documentação oficial antes de implementar.
- Commit só quando o utilizador pedir.

## Estado

| Item | O quê | Estado |
|---|---|---|
| M1 | Base de templates, escolha antes de gerar, Full Screen, legendas on/off | Feito e validado |
| M2 | Facecam: deteção automática e ajuste manual do corte | Feito e validado |
| M3 | Template Gameplay Focus | Feito e validado |
| M4 | Template Split Screen | Feito e validado |
| M5 | Estilos de legenda e destaque automático de palavras | Feito e validado |
| M6 | Medir a deteção: motivo no 👎 e comparação com as avaliações | Feito e validado |
| M7 | Chat mais rico e clips criados na Twitch | Feito e validado (só registo) |
| M8 | Publicação no YouTube, com contas PT e Global | Feito e validado com envio real (2026-12-02) |
| M9 | Publicação no TikTok, com contas PT e Global | **Manual por agora** (decisão do utilizador, 2026-12-02): a sandbox não mostra os rascunhos e a revisão exclui apps pessoais; ligação feita e guardada |
| M10 | Transcrição na pontuação e cortes em frases completas | **Cortes feitos (2026-11-20), à espera de validação**; pontuação por fazer |
| M11 | Interruptor geral para pausar e retomar as gravações | Feito e validado |
| M12 | Agenda: envios a uma hora marcada, vários espaçados dentro de horas permitidas | Feito (2026-12-03), por validar pelo utilizador |

Para mais tarde, só se os dados o justificarem: deteção de gritos e gargalhadas, pontuação aprendida
(a partir de cerca de 30 clips bons avaliados).

### Funcionalidades sugeridas (2026-12-03, por fazer, por ordem de prioridade)

A 1 (Agenda) já é o M12. As restantes ficam para quando o utilizador as pedir:
1. ~~Agenda de publicações~~: feito (M12).
2. **Registo de autorizações dos streamers**: quem autorizou, quando, prova (link, captura, programa de clipping) e
   validade. Desbloqueia publicar em público e o `publishAt` do YouTube (hora pública marcada).
3. **Estatísticas de desempenho**: visualizações, gostos e comentários de cada Short (YouTube `videos.list` com
   `statistics`, 1 unidade), por streamer, jogo e canal, para saber que momentos resultam e afinar a deteção.
4. **Versões PT/EN do mesmo clip**: título, descrição e legendas por idioma, para o canal PT e o Global.
5. **Ações em lote**: aprovar, gerar e descartar vários clips e momentos de uma vez.
6. **Servidor 24/7** (Fase 7): deploy, HTTPS, backups e credenciais cifradas, para gravar sem o portátil ligado.
- Pequeno extra: lembrete no Discord à hora marcada para os envios manuais do TikTok.

## Decisões tomadas

- Contas separadas por público: **YouTube PT, YouTube Global, TikTok PT e TikTok Global**. A Twitch é só origem.
- As contas são novas e dedicadas. Nada vai para as contas pessoais do utilizador.
- O formato escolhe-se **clip a clip, antes de gerar**.
- Templates a criar: Classic (existe), Full Screen, Gameplay Focus e Split Screen.
- **Facecam Focus não é um template à parte:** só resulta com câmaras grandes, e aí basta Full Screen centrado na cara.
- No Split Screen, as legendas ficam na divisão e vêm ligadas (decisão revista pelo utilizador a 2026-11-19).
- **No corte da facecam, a deteção é só o ponto de partida:** o utilizador pode ajustar a posição e o tamanho.
- **Pré-visualização dos formatos em vídeo** (pedido do utilizador, 2026-11-19): desenhada no browser sobre o vídeo
  original (`frontend/src/app/layout-preview.ts`), muda logo ao mexer nos controlos, sem título nem legendas.
  No editor segue o vídeo grande (play, pausa e o mesmo frame); na escolha do formato tem botão próprio.
  A geometria está em `clipLayout` (`clip-formats.ts`) e tem de seguir `app/clips/templates.py`: **cada template novo
  (M3, M4) acrescenta-se nos dois sítios**. Comparada com o ffmpeg: mesma posição e tamanho, fundo com pequenas diferenças.

## Design da interface (2026-11-19)

Ideia: uma régie de transmissão. Barra lateral escura (consola), conteúdo em papel claro, **vermelho só para o que está
no ar** (em direto, a gravar, contagem por avaliar), azul só para links, seleção e foco, ações principais a tinta escura.
Menu agrupado pelo trabalho: dia (Visão geral, Momentos, Clips), Fontes, Sistema. Nomes a negrito sem sublinhado,
ações destrutivas discretas até ao hover, células curtas sem quebra de linha. Tokens em `frontend/src/styles.css`.
Por fazer, se fizer falta: miniaturas nos clips e nos diretos (precisam de imagens geradas no servidor).
Análise página a página (2026-11-19): corrigidos botões colados (Temas), datas e "N momentos" partidos (Diretos),
"Deixar de seguir" e "Desligar" discretos, pré-visualização do editor maior, texto de atalhos do leitor mais curto,
telemóvel (barra do menu escondida, relógio mais pequeno no quadro em direto).
2026-11-20: textos de topo numa frase, Diretos só com o selo "Em direto" (sem o ponto), ações da facecam todas como
botões, plataforma "Simulada" escondida em Integrações/Saúde/avisos quando `SIMULATION_ENABLED=false`.

## Revisão da interface e dos fluxos (2026-12-02)

Pedido do utilizador: páginas mais organizadas e fáceis de usar, fluxos revistos. Exemplo dado: com as legendas
desligadas, o editor continua a mostrar a lista de legendas, que ocupa grande parte do espaço.

| # | Onde | Problema | Mudança |
|---|---|---|---|
| U1 | Todas | Espaços à volta de `.` `,` `:` em todo o texto (`tabular-nums` no `body`: a fonte alarga a pontuação) | Números de largura fixa só em números (tabelas, horas, contagens) |
| U2 | Editor de clips | Legendas desligadas mas lista, estilos e marcadores continuam visíveis | Com legendas desligadas: uma linha "Legendas desligadas" e botão para as ligar; nada mais |
| U3 | Editor de clips | Publicação aberta e longa mesmo depois de enviado | Aberta só em "Aprovado"; depois de enviado fica fechada, com o resumo dos destinos |
| U4 | Global / Visão geral | Diretos a decorrer e nada a gravar, sem explicação (gravação desligada nos streamers desde 19/11) | Aviso no topo quando há diretos e nenhum streamer com "Gravar"; no quadro "Em direto", motivo por linha |
| U5 | Visão geral | "Momentos recentes" mostra momentos já avaliados e antigos | "Por avaliar": os mais recentes sem avaliação, com ligação |
| U6 | Momentos | Texto longo "Vídeo apagado pela política de retenção…" em cada linha | Selo curto "Sem vídeo" com a explicação no título |
| U7 | Streamers | Interruptor geral ligado mas nenhum streamer a gravar, sem aviso | Contagem "N com gravação ligada" e aviso quando são 0 |
| U8 | Momentos / menu | Os 53 "por avaliar" já não têm vídeo (apagados aos 14 dias) e nunca se podem avaliar | Momentos sem vídeo (apagado ou falhado) saem de "por avaliar", do menu e da Visão geral; contam à parte como "sem vídeo" |

Teste: testes do backend para o aviso (U4); `tools/ui_check.py` com verificações novas (U1, U2, U3, U5, U6, U7); capturas
revistas página a página.

**Feito (2026-12-02):** U1–U8. Backend 520 testes; `ui_check` 58/65 (as 7 que falham precisam do vídeo original
dos momentos, apagado pela retenção). Por validar pelo utilizador.

Correções a seguir (2026-12-02, "os momentos desapareceram? não vejo os vídeos dos bons"): a retenção apagava ao fim
de 7 dias também o vídeo dos momentos 👍 (6 bons sem clip perderam-no; não há forma de o recuperar). Agora os 👍 não
têm limite de idade e, se faltar espaço, são os últimos a sair. A página Momentos abre em «Todas» quando não há nada
por avaliar e explica que os restantes ficaram sem vídeo.
Limpeza (decidida com o utilizador, 2026-12-02): o detetor apaga os momentos **por avaliar** cujo vídeo a retenção
apagou (nada para ver, avaliar ou aprender). Os avaliados ficam (servem a calibração em Deteção), tal como os que têm
clip. Fica uma entrada na atividade com a contagem.
"Gerar clips dos bons (N)" conta só os 👍 com vídeo e sem clip (`good_to_clip`; um clip falhado pode repetir-se) e
desaparece quando são 0; ao carregar, a lista mostra só esses.

## M12. Agenda (2026-12-03)

Pedido do utilizador: não publicar tudo de uma vez; horas ou dias específicos, ou espaçados (ex.: 30 min).
- `publications.scheduled_at` (migração 0018): o `publisher` só envia a partir dessa hora (os já em hora vão primeiro).
- Um clip: no editor, "Quando: Agora / Agendar…" com dia e hora.
- Vários: página **Agenda** (`/agenda`), "Agendar vários": clips aprovados ainda não enviados para o destino escolhido,
  destino, visibilidade, início, "um a cada" (15 min a 1 dia) e "só entre HH:MM e HH:MM" (o que calha fora passa para
  o início da janela seguinte). Pré-visualização das horas antes de confirmar; tudo ou nada (`POST /api/publications/schedule`,
  `app/publishing/schedule.py`, hora local do fuso do browser, certa na mudança de hora). Título, descrição e etiquetas
  como as sugestões do editor (crédito ao streamer na língua do canal); clip sem título é recusado.
- "Marcados" por dia com mudar hora, enviar já e cancelar (`PATCH /api/publications/{id}`); "Enviados nos últimos 7 dias".
- Menu "Agenda" com a contagem; Visão geral e Publicações mostram "Agendado".
- Enquanto tudo for privado ou não listado, a hora decide quando o vídeo sobe; publicar em público a uma hora
  (`publishAt` do YouTube) fica para depois do registo de autorizações dos streamers.
Verificado: testes (cálculo, janela, mudança de hora, worker não envia antes, lote tudo-ou-nada); teste real com dois
clips agendados para daqui a 30 dias para o ClipRush Global (22:40 e, fora da janela, 12:00 do dia seguinte), nada
enviado, e cancelados. Por fazer, se fizer falta: lembrete no Discord para o TikTok manual.

## Redesenho visual (2026-12-03, por validar)

Pedido do utilizador: estilo e design fracos. Direção: mesa de realização para Shorts. Cinzento de estúdio, folhas brancas,
consola índigo, vermelho só para "em direto", **amarelo de legenda** (#ffd60a) como único destaque (menu ativo, separadores,
timeline). Uma só letra, Archivo variável: títulos largos, números e tempos estreitos. Tokens no topo de `styles.css`
(com modo escuro próprio). Revisto por dois agentes (claro; escuro e telemóvel). Clips viram cartões no telemóvel, e sem
emoji como ícones. Um clip já enviado deixa de mostrar Aprovar/Rejeitar.

## Contas e variáveis de ambiente

O utilizador cria as quatro contas. Bastam **uma app Google e uma app TikTok**: cada conta é autorizada depois,
dentro do Clipper. Os tokens de cada conta não vão para o `.env`: ficam cifrados na base de dados
(`IntegrationCredential`, `app/crypto.py`).

```env
YOUTUBE_OAUTH_CLIENT_ID=
YOUTUBE_OAUTH_CLIENT_SECRET=
TIKTOK_CLIENT_KEY=
TIKTOK_CLIENT_SECRET=
```

`YOUTUBE_API_KEY` continua a servir só para ler dados públicos e não permite publicar.

**Google (documentação lida a 2026-11-20).** Cliente OAuth do tipo "Web application"; `http://localhost:8080` é
aceite como endereço de retorno ("For testing, you can specify URIs that refer to the local machine"). O segredo só
se vê ao criar o cliente. Estado "Testing": até 100 utilizadores de teste e a autorização expira ao fim de 7 dias.
"In production" sem verificação: ecrã de aviso e limite de 100 utilizadores no total, suficiente aqui. O tipo
"Personal" só aceita a conta que criou o projeto. `videos.insert` custa 1 unidade do balde de envios (100 por dia) e
os projetos não verificados já não ficam limitados a privado. Por confirmar nos docs: se `youtube.upload` é um
âmbito "sensitive" e como se escolhe o canal de marca no consentimento.

**TikTok (documentação lida a 2026-11-20).** O endereço de retorno tem de começar por `https` (nada dito sobre
localhost). O site, os Termos e a Política de Privacidade têm de ser URLs verificados para usar a Content Posting API,
também na sandbox. FILE_UPLOAD (enviar o ficheiro da nossa máquina) não exige servidor público; o `upload_url` vale
1 hora; partes de 5 a 64 MB, ficheiros com menos de 5 MB vão inteiros. A caixa de entrada aceita até 5 envios
pendentes por 24 h. Sandbox: até 10 contas alvo. Por confirmar: se `video.upload` funciona na sandbox sem revisão.
Os endereços de retorno de cada app são definidos em M8 e M9, depois de confirmados na documentação.

## Itens

### M1. Base de templates

**Objetivo:** escolher o formato antes de gerar, sem mudar o aspeto dos clips atuais.

**Já existe:** `app/clips/render.py` (filtro do Classic), `app/clips/textlayer.py` (título e legendas),
pré-visualização em `GET /api/clips/{id}/background-preview`, editor na página Clips.

**A fazer:**
- Guardar no clip o `template` e as opções (Classic por defeito, incluindo nos clips existentes).
- Separar o Classic numa estrutura de templates, com posições próprias para título e legendas.
- Adicionar **Full Screen**: corte 9:16 com posição horizontal ajustável.
- Janela de escolha ao carregar em "Gerar clip", com o último formato usado já selecionado.
- Mudar de formato no editor e voltar a gerar. Interruptor de legendas ligadas ou desligadas.
- Pré-visualização do formato escolhido.

**Pronto quando:** um clip Classic fica igual ao atual; um Full Screen é gerado a 1080×1920; desligar as legendas
retira-as do vídeo sem apagar o texto guardado.

**Feito (2026-11-19):** o Full Screen tem também o tamanho da imagem (de "imagem inteira" a "ecrã cheio", com o
fundo desfocado a preencher o resto). Pedido do utilizador: o ecrã cheio mostra só 32% da largura de um jogo 16:9.

### M2. Facecam: deteção e ajuste manual

**Objetivo:** saber onde está a câmara, com correção fácil quando a deteção falha ou fica imprecisa.

**A fazer:**
- Detetar a cara que se mantém no mesmo sítio ao longo do clip (OpenCV + YuNet), ignorando caras do jogo.
- Propor um retângulo de corte da facecam. Guardar em coordenadas relativas ao vídeo original (`x`, `y`, `largura`, `altura`).
- No editor, mostrar uma imagem do vídeo original com o retângulo por cima, para **mover e redimensionar**.
- Manter a proporção exigida pela zona de destino, com pré-visualização do resultado.
- Botão para usar este corte como predefinição do streamer.
- Se não houver facecam detetada, o utilizador pode desenhar o retângulo ou escolher outro formato.

**Ordem de prioridade do corte:** ajuste neste clip, predefinição do streamer, deteção automática.

**Feito (2026-11-19):** `app/clips/facecam.py` (cara fixa em metade das 12 imagens + contornos que se mantêm nítidos
na média; sem contorno claro, estimativa à volta da cara). Secção Facecam no editor do clip. Deteção real: 11 das 14
primeiras escolhas certas ou úteis, cerca de 1 s por clip; sem cara real (avatar) ou facecam não encontrada: desenhar à mão.

**Pronto quando:** o corte proposto é correto na maioria dos streamers testados e qualquer falha se resolve à mão,
sem editar ficheiros. Licenças confirmadas (2026-11-19): YuNet MIT, OpenCV Apache 2.0 (FFmpeg incluído em LGPL 2.1). O vídeo de `ohnepixel`
não era lido porque o ficheiro do momento tinha 261 bytes: ver "Por investigar".

### M3. Gameplay Focus

Jogo em destaque e facecam numa janela pequena. É o novo formato principal, porque a câmara quase não é ampliada.
Opções: canto da janela e tamanho. Título e legendas não podem ficar por cima da janela.

**Feito (2026-11-19):** o jogo usa os controlos do Full Screen (tamanho e parte da imagem). A janela mostra o corte de
M2, com moldura branca de 6 px, num dos 4 cantos (em cima à direita por defeito) e com 20% a 50% da largura (35% por
defeito). O título e as legendas não mudam de sítio: é a janela que se afasta deles, mantendo 30 px de distância.
Sem facecam marcada, o clip sai como Full Screen e a app avisa. O worker deteta a facecam uma vez quando nada a indica
e guarda o resultado no clip. Na escolha do formato, `GET /api/moments/{id}/facecam` (predefinição ou deteção, sem
guardar). Verificado com um render real de `tfue`: a janela fica igual à da pré-visualização.

### M4. Split Screen

Jogo em cima e facecam em baixo, usando o corte de M2. O corte do jogo também é ajustável, para escolher que parte
fica visível e evitar repetir a facecam original. Avisar quando a câmara for ampliada demasiado.
Avaliar se uma divisão diferente de 50/50 melhora a qualidade.

**Feito (2026-11-19):** facecam em cima, jogo em baixo, cada um a encher a sua parte (corte ao centro na câmara;
no jogo, "Parte do jogo" escolhe o lado). **Altura da facecam ajustável de 25% a 50%, 35% por defeito**: a parte de
cima fica com a proporção de uma facecam 16:9 (quase nada cortado; com 50/50 perdia-se ~38% da largura) e o jogo
fica com 65% (cerca de metade da largura de um jogo 16:9). Coincide com a referência do utilizador (~36/64).
**Legendas centradas na divisão** entre facecam e jogo (pedido do utilizador, como nos clips de referência) e ligadas
por defeito; o título passa para o topo (termina a 420 px). Em qualquer formato, o editor tem "Altura das legendas"
(10% a 90%, `subtitle_y` no clip; "Voltar à automática" repõe o sítio de cada formato). A pré-visualização desenha o
título e a legenda atual com letras aproximadas.
A pré-visualização avisa quando a câmara é ampliada mais de 3,5× e quando a facecam original aparece dentro do jogo
(também no Gameplay Focus). Sem facecam: sai como Full Screen. Verificado com `tfue`: render igual à pré-visualização.

### M5. Estilos de legenda

Alguns estilos prontos e destaque automático de palavras, sempre editável. Usa `textlayer.py`, que já permite
cor, negrito, tamanho e emoji por palavra.

**Feito (2026-11-19):** 4 estilos por clip (`subtitle_style`: Clássico, Negrito em maiúsculas, Amarelo, Caixa escura),
desenhados pelo Pillow e aproximados na pré-visualização. "Destacar palavras" (`POST /api/clips/highlight-words`,
`highlight_words` em `suggestions.py`, sem IA): 1 palavra por legenda (2 a partir de 7 palavras), por esta ordem:
números, palavras em maiúsculas ou com "!", a mais longa que não seja comum; a amarelo e negrito (verde no estilo
Amarelo). Só sugere no rascunho e não mexe em legendas já coloridas à mão.

### M6. Medir a deteção

Motivo opcional no 👎 e uma ferramenta que compara cada alteração de pesos ou sinais com as avaliações existentes.
Vem antes de M7 e M10, para provar se estas melhoram de facto os resultados.

**Feito (2026-11-19):** motivo opcional do 👎 (`rating_reason`, migração 0014: não aconteceu nada, só conversa,
barulho sem piada, bom mas mal cortado, repetido, outro): no leitor aparece para o momento anterior (teclas 1–6),
na lista é um menu. Nas Definições, cada alteração mostra quantos bons e maus ficariam
(`POST /api/settings/detection/evaluate`, `app/detection/evaluate.py`), recalculado a partir do que foi medido no pico.
Limite: só julga momentos já encontrados.
Primeiro resultado (43 avaliados): as definições atuais ficam com 8 de 8 bons e 16 de 35 maus; nenhuma combinação de
pesos testada tirou mais maus sem perder bons: os sinais atuais não separam esses 16.

### M7. Sinais melhores

Chat: pessoas diferentes a reagir, mensagens repetidas, tipo de reação e pedidos de "clip", sem guardar texto nem autores.
Twitch: avaliar se os clips criados pelos espectadores servem de sinal (confirmar a API na documentação).

**Feito (2026-11-19), só registo, ainda sem peso:** o chat conta por segundo pedidos de clip (`c`), choque/hype (`s`),
pessoas diferentes nos últimos 10 s (`u`) e linhas repetidas por outras pessoas (`r`). Autor e texto ficam só em
memória durante 10 s (Twitch: `chatter_user_id`; YouTube: `authorChannelId`). Cada momento guarda `chat_extra` à volta
do pico (±15 s). Clips de espectadores: `GET /helix/clips` (docs lidas 2026-11-19: app token, broadcaster_id,
started_at/ended_at, ordem por visualizações, máx. 100), uma vez por momento da Twitch com 10 min a 14 dias, contando
os criados entre o início da janela e 3 min depois do pico (`signals.viewer_clips`). Teste real: **a API devolve
clips fora da janela pedida** (51 de 61 dentro), por isso a app filtra pelo `created_at`. A monitorização guarda o
`platform_user_id` quando falta. As Definições mostram quantos bons e maus tinham cada sinal novo: dar-lhes peso só
quando os dados o justificarem.

### M8. YouTube

Registo das contas com idioma, autorização OAuth de cada uma, e título, descrição e hashtags por publicação.
Primeiro envio em **privado**. A visibilidade é sempre escolhida pelo utilizador.
Cada idioma precisa do seu vídeo, porque título e legendas ficam gravados na imagem.
Testar a tradução para inglês do Whisper antes de a oferecer.

**Condição para publicar em público:** autorização real do streamer, ou programa de clipping, registada na app.

Contas criadas pelo utilizador (2026-11-24): canais de marca "ClipRush Global" (@cliprush-globall) e
"ClipRush Portugal" (@cliprushpt) na mesma conta Google; cliente OAuth no `.env`.

Parte 1 feita (2026-11-24), por validar com a conta real: ligar canais em Integrações (`app/platforms/youtube_oauth.py`).
Âmbitos `youtube.upload` e `youtube.readonly` (a página de `channels.list` não diz que âmbitos aceita com
`mine=true`), `access_type=offline`, `prompt=select_account consent`, `state` de uso único (10 min). Uma linha por
canal em `integration_credentials` (`youtube:<id do canal>`), tokens cifrados, língua por canal (adivinhada pelo nome).
Verificado: a Google aceita o cliente e o endereço de retorno. Por confirmar: se o ecrã da Google deixa escolher o
canal de marca. Parte 2 por fazer: envio (resumable upload, `videos.insert`, 1 unidade do balde de 100/dia).
Validado (2026-12-02): os dois canais ligados com a conta real (foi preciso pôr a conta como utilizador de teste: app
em modo "Testing", autorizações expiram ao fim de 7 dias; em produção sem verificação há o ecrã "app não verificada"
e limite de 100 utilizadores).

Parte 2 feita (2026-12-02), por validar com um envio real: secção "Publicar no YouTube" no editor de clips aprovados
(canal, título, descrição, etiquetas, visibilidade **privado ou não listado**; público recusado na API até haver
autorização real registada). Tabela `publications`, serviço `publisher` (`python -m app.publishing`) que envia um de
cada vez com o protocolo resumable (pedaços de 8 MB, retoma onde a Google parou, 5xx/rede = tenta de novo com espera
crescente até 6 vezes, 404 = sessão expirada e recomeça). `privacyStatus` vai sempre explícito (sem ele o YouTube
publica em público), `selfDeclaredMadeForKids=false`, `defaultLanguage` = língua do canal, `categoryId` pedido a
`videoCategories.list` (regionCode PT: "Gaming" = 20, verificado com a conta real). Clip passa a "Publicado".
Saúde mostra o serviço; alerta se houver envios à espera e o serviço parado. Shorts: os docs da API não têm regra.
Primeiro envio real (2026-12-02): ClipRush Portugal, privado, ~1,5 min, sem erros. Shorts (ajuda do YouTube, answer
12779649): vertical ou quadrado e até 3 minutos, também enviado do computador; não há campo na API. A API recusa
enviar clips que não cumpram isso. Um clip com envios não se apaga na app (perdia-se o registo).

Interface reorganizada (2026-12-02, pedido "não sei o que foi publicado nem onde", avaliação por dois agentes):
página **Publicações** (`/publicacoes`, tudo o que foi enviado, com canal, visibilidade, estado e link; filtros por
canal e estado); coluna "Enviado para" nos Clips (um selo por canal, com link) e título do clip na linha; estado do
clip "Enviado" (não "Publicado": privado/não listado); publicação no topo do editor de clips aprovados; Visão geral
com o caminho momento → clip → aprovação → YouTube (contagens com ligação) e "Últimos envios"; menu com contagens
(clips por rever, aprovados por enviar, envios falhados) e nomes novos: Histórico de diretos, Canais e contas
(publicar primeiro), Deteção. Ligações diretas `/clips?clip=<id>` e `/clips?estado=APPROVED`.

### M9. TikTok

Começar pelo envio para a caixa de entrada, com a publicação concluída na app do TikTok.
Confirmar se este caminho aceita o envio a partir da nossa máquina e que endereço de retorno é exigido.

Documentação oficial lida (2026-12-02, developers.tiktok.com):
- OAuth: `https://www.tiktok.com/v2/auth/authorize/`, token e renovação em `https://open.tiktokapis.com/v2/oauth/token/`
  (access 2 h, refresh 180 dias, **cada renovação troca o refresh token**), revogar em `/v2/oauth/revoke/`.
- Endereço de retorno: na plataforma **Web tem de ser `https`** (máx. 10, sem parâmetros); `localhost` só na plataforma
  **Desktop** (`http://localhost:<porta>`, com PKCE S256 em hexadecimal). Não confirmado: se uma app Desktop tem acesso
  à Content Posting API.
- Content Posting API: caixa de entrada (`video.upload`, `/v2/post/publish/inbox/video/init/`, acaba na app do TikTok,
  máx. 5 pendentes em 24 h) ou Direct Post (`video.publish`, regras de interface obrigatórias: privacidade escolhida
  sem valor por defeito, aviso de "Music Usage Confirmation", etc.). `FILE_UPLOAD` (pedaços de 5–64 MB; abaixo de 5 MB
  num só); `PULL_FROM_URL` exige domínio verificado. Init: 6 pedidos/min por token.
- Sem auditoria: tudo privado (`SELF_ONLY`), contas têm de estar privadas, máx. 5 utilizadores a publicar por 24 h.
  Sandbox: até 10 contas alvo, sem revisão; não dá vídeos públicos.
- Registo da app: ícone 1024×1024, site oficial, Termos e Privacidade com **URLs verificados** (domínio ou prefixo de
  URL com ficheiro de assinatura), obrigatório para a Content Posting API.
Decidido (2026-12-02): **caixa de entrada** (`video.upload`), app **Web** com credenciais de sandbox no `.env`
(`TIKTOK_CLIENT_KEY/SECRET`). Retorno `https://rpedrosg1.github.io/clipper/tiktok/callback.html` (`TIKTOK_REDIRECT_URI`):
página estática (pasta `site/`, publicada na branch `gh-pages` do repositório `rpedrosg1/clipper`, agora público) que passa `code`/`state` ao Clipper em
`localhost:8080`. Código: `app/platforms/tiktok_oauth.py` (contas como os canais do YouTube, `tiktok:<open_id>`),
`app/publishing/tiktok.py` (init, PUT, estado até `SEND_TO_USER_INBOX`), no mesmo serviço `publisher`. Verificado:
o TikTok aceita a chave e o pedido (vai para o login). Contas reais ligadas (ClipRush, ClipRush PT, 2026-12-02).
Primeiro envio: o TikTok respondeu `SEND_TO_USER_INBOX`, mas o rascunho **não apareceu** na app (sandbox). Outros
programadores relatam o mesmo em sandbox (fontes não oficiais). O estado só diz que a notificação foi enviada.
Sair da sandbox (docs 2026-12-02): revisão da app com vídeo de demonstração, mas as regras dizem "Apps must not be for
private or personal use" e dão como exemplo inaceitável "A utility tool to help upload contents to the account(s) you
or your team manages": o Clipper seria quase de certeza recusado. Publicação pública exige ainda uma auditoria
separada da Content Posting API. Alternativa: descarregar o clip e publicar à mão na app.
Antes: plataforma Web (precisa de site https grátis, p. ex.
GitHub Pages, e de o retorno lá chegar) ou Desktop (localhost).

### M10. Contexto e cortes

Usar a transcrição nos melhores candidatos (expressões fortes, se o clip se percebe sozinho) e ajustar início e fim
a frases completas, em vez de usar sempre 40 s antes e 15 s depois.

Feito (2026-11-20), primeira parte: na primeira transcrição o clip começa na frase seguinte se o vídeo começar a meio
de uma (minúscula, ou palavra a menos de 0,6 s do início; no máximo 12 s) e acaba na última frase completa depois do
pico (pelo menos 3 s depois) se acabar a meio de uma. Mantém sempre 5 s antes do pico. Só corta: fora da janela de
55 s já não há vídeo. Painel "Início e fim" no editor; as legendas mudam com o corte. Clips antigos ficam inteiros.
Por fazer: transcrição na pontuação (pesa no CPU; só nos melhores candidatos).

Ajustes pedidos (2026-11-21): o corte em frases é opcional ("Cortar em frases completas" ao gerar e no editor;
desligado = momento inteiro; o corte sugerido fica guardado para o ligar sem transcrever). O painel "Início e fim"
está aberto e logo abaixo do formato, com uma barra do que fica. Altura do título escolhida à mão (`title_y`, como
`subtitle_y`). Split Screen é o primeiro formato e o de defeito (a escolha lembrada no browser foi reposta uma vez).

### M11. Pausar as gravações

**Objetivo:** parar temporariamente de acumular gravações, momentos e clips durante o desenvolvimento.

Um interruptor geral na página Streamers. Ao pausar, todas as gravações param. Ao retomar, volta a gravar **exatamente
os streamers que estavam a gravar antes**: as escolhas individuais e as permissões não são alteradas.
A monitorização dos diretos continua. O estado fica visível na app e sobrevive a reinícios.

**Pronto quando:** pausar termina as gravações em curso sem as marcar como falha, nenhuma gravação nova começa, e
retomar repõe o que estava, incluindo os diretos que ainda estejam a decorrer.

## Dados que justificam o plano (2026-11-18 e 19)

### Facecam, 14 streamers, OpenCV + YuNet, cerca de 1 s por clip

- Facecam pequena encontrada em 10: `ishowspeed`, `lacy`, `quin69`, `typicalgamer`, `ricfazeres`, `tfue`, `xqc`,
  `darkviperau`, `kaicenat`, `glorious_e`.
- Câmara em grande plano: `jasontheween`.
- Facecam presente mas não detetada: `omendigotv`. Avatar, sem cara real: `theburntpeanut`.
- Vídeo não lido pelo OpenCV: `ohnepixel`.
- Em vídeo 1080p, a zona da câmara tem cerca de 150 a 370 px de largura. Esticá-la para 1080 px amplia 3 a 7 vezes.
- No Split Screen, a metade do jogo mostra cerca de 63% da largura original.

### Deteção, depois da correção do áudio

- 77 momentos em 9,4 horas. Dos 16 avaliados, 2 bons e 14 maus, todos de GTA VI.
- Medianas (bons / maus): áudio acima do normal 8,2 / 12,9 dB; pico do chat 7,2 / 4,8; pico de reações 15,8 / 6,3.
- Com só 2 bons, é uma pista e não uma conclusão: som alto não parece indicar um bom clip.
- Definições guardadas pelo utilizador: limiar 70%, chat 0,4, áudio 0,2, reações 0,3.

### Regras das plataformas (documentação lida a 2026-11-18)

**YouTube**
- Enviar exige OAuth (`youtube.upload`); a chave de API não chega.
- `videos.insert`: 100 chamadas por dia por defeito.
- Projetos não verificados já não ficam limitados a vídeos privados (alteração de 2026-11-02).
- Vídeo vertical ou quadrado até 3 minutos conta como Short. Não há campo próprio na API.
- Com a app OAuth em modo "Testing", a autorização expira ao fim de 7 dias.
- O utilizador tem de poder escolher entre público, privado e não listado.
- Conteúdo reutilizado com poucas alterações pode não ser monetizado, mesmo com autorização.

**TikTok**
- Publicação direta sem auditoria: só privada, até 5 utilizadores por 24 horas.
- Envio para a caixa de entrada (`video.upload`): até 5 envios pendentes por 24 horas; o utilizador conclui na app.
- As regras pedem conteúdo original e recusam apps que copiam conteúdo de outras plataformas.
- `PULL_FROM_URL` exige domínio verificado com HTTPS.

**Por confirmar:** política da Rockstar sobre vídeos de GTA (a página não abriu).

## Por investigar

- Vídeo de momento vazio ou curto (3 vazios, 3 com 2–10 s, 6 sem vídeo, 18/11): apagados a 2026-11-20. Desde então o
  detetor confirma a duração com ffprobe e descarta o momento abaixo de `DETECTION_MIN_FOOTAGE_SECONDS` (40 s),
  com aviso no topo da app (últimas 24 h). A causa (cópia do buffer que falha sem erro) continua por apurar:
  ver se os avisos se repetem.
