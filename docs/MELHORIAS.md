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
| M1 | Base de templates, escolha antes de gerar, Full Screen, legendas on/off | **Feito, à espera de validação** |
| M2 | Facecam: deteção automática e ajuste manual do corte | **Feito, à espera de validação** |
| M3 | Template Gameplay Focus | Próximo |
| M4 | Template Split Screen | Por fazer |
| M5 | Estilos de legenda e destaque automático de palavras | Por fazer |
| M6 | Medir a deteção: motivo no 👎 e comparação com as avaliações | Por fazer |
| M7 | Chat mais rico e clips criados na Twitch | Por fazer |
| M8 | Publicação no YouTube, com contas PT e Global | Por fazer, depende das contas |
| M9 | Publicação no TikTok, com contas PT e Global | Por fazer, depende das contas |
| M10 | Transcrição na pontuação e cortes em frases completas | Por fazer |
| M11 | Interruptor geral para pausar e retomar as gravações | **Feito, à espera de validação** |

Para mais tarde, só se os dados o justificarem: deteção de gritos e gargalhadas, pontuação aprendida
(a partir de cerca de 30 clips bons avaliados).

## Decisões tomadas

- Contas separadas por público: **YouTube PT, YouTube Global, TikTok PT e TikTok Global**. A Twitch é só origem.
- As contas são novas e dedicadas. Nada vai para as contas pessoais do utilizador.
- O formato escolhe-se **clip a clip, antes de gerar**.
- Templates a criar: Classic (existe), Full Screen, Gameplay Focus e Split Screen.
- **Facecam Focus não é um template à parte:** só resulta com câmaras grandes, e aí basta Full Screen centrado na cara.
- No Split Screen, as legendas vêm desligadas por defeito, com opção de as ligar.
- **No corte da facecam, a deteção é só o ponto de partida:** o utilizador pode ajustar a posição e o tamanho.
- **Pré-visualização dos formatos em vídeo** (pedido do utilizador, 2026-11-19): desenhada no browser sobre o vídeo
  original (`frontend/src/app/layout-preview.ts`), muda logo ao mexer nos controlos, sem título nem legendas.
  No editor segue o vídeo grande (play, pausa e o mesmo frame); na escolha do formato tem botão próprio.
  A geometria está em `clipLayout` (`clip-formats.ts`) e tem de seguir `app/clips/templates.py`: **cada template novo
  (M3, M4) acrescenta-se nos dois sítios**. Comparada com o ffmpeg: mesma posição e tamanho, fundo com pequenas diferenças.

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

### M4. Split Screen

Jogo em cima e facecam em baixo, usando o corte de M2. O corte do jogo também é ajustável, para escolher que parte
fica visível e evitar repetir a facecam original. Avisar quando a câmara for ampliada demasiado.
Avaliar se uma divisão diferente de 50/50 melhora a qualidade.

### M5. Estilos de legenda

Alguns estilos prontos e destaque automático de palavras, sempre editável. Usa `textlayer.py`, que já permite
cor, negrito, tamanho e emoji por palavra.

### M6. Medir a deteção

Motivo opcional no 👎 e uma ferramenta que compara cada alteração de pesos ou sinais com as avaliações existentes.
Vem antes de M7 e M10, para provar se estas melhoram de facto os resultados.

### M7. Sinais melhores

Chat: pessoas diferentes a reagir, mensagens repetidas, tipo de reação e pedidos de "clip", sem guardar texto nem autores.
Twitch: avaliar se os clips criados pelos espectadores servem de sinal (confirmar a API na documentação).

### M8. YouTube

Registo das contas com idioma, autorização OAuth de cada uma, e título, descrição e hashtags por publicação.
Primeiro envio em **privado**. A visibilidade é sempre escolhida pelo utilizador.
Cada idioma precisa do seu vídeo, porque título e legendas ficam gravados na imagem.
Testar a tradução para inglês do Whisper antes de a oferecer.

**Condição para publicar em público:** autorização real do streamer, ou programa de clipping, registada na app.

### M9. TikTok

Começar pelo envio para a caixa de entrada, com a publicação concluída na app do TikTok.
Confirmar se este caminho aceita o envio a partir da nossa máquina e que endereço de retorno é exigido.

### M10. Contexto e cortes

Usar a transcrição nos melhores candidatos (expressões fortes, se o clip se percebe sozinho) e ajustar início e fim
a frases completas, em vez de usar sempre 40 s antes e 15 s depois.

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

- 3 de 109 momentos têm o vídeo quase vazio (menos de 100 KB; um com 261 bytes): `jasontheween` 18/11 18:57 e 23:25,
  `ohnepixel` 18/11 19:37 (UTC). Provavelmente a cópia da janela do buffer falhou sem dar erro. Não afeta os outros.
