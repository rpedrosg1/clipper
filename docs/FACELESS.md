# Vídeos "faceless" para YouTube (experiência paralela)

Funcionalidade **paralela aos clips**, decidida a 2026-11-17. Não faz parte do pipeline de clips.
Estado: **em pausa (2026-11-17)**. O Pexels suspendeu a emissão de novas chaves de API
("New API key issuance is currently paused") e o short-video-maker só usa o Pexels para os vídeos de fundo.
Retomar quando o Pexels voltar a emitir chaves. Alternativa avaliada: Pixabay (tem vídeos e chave
gratuita) exigiria alterar o short-video-maker (fork, TypeScript); Unsplash (só fotografias) e
Openverse (imagens/áudio, sem vídeo) não servem, porque a ferramenta só aceita vídeo de fundo.
Só gratuito na opção A; a opção B (automática) exigiria API de LLM paga e não será feita.

## Objetivo
Gerar vídeos curtos para um canal próprio de YouTube a partir de um tema:
planeamento e escrita com as skills de YouTube, vídeo gerado pelo MCP `short-video-maker`,
aprovação manual e publicação (no futuro, pelo módulo de publicação da Fase 6).

## Peças

| Peça | O quê | Onde |
|---|---|---|
| Skills `yt-*` (Jake Schincariol, MIT, commit `a2feb21`) | Planeamento e texto: `/yt-plan`, `/yt-viral`, `/yt-script`, `/yt-package`, `/yt-seo`. Só escrevem; não geram vídeo nem publicam. | Instaladas globalmente em `~/.claude/skills/yt-*`; estilo em `~/.claude/youtube/voice.md` |
| `short-video-maker` (gyoridavid, MIT) | Cenas (texto + palavras de pesquisa) → voz Kokoro, legendas Whisper, fundo Pexels, música, render Remotion. REST + MCP (`/mcp/sse`, ferramentas `create-short-video`, `get-video-status`). | Docker, perfil opcional `faceless` no `docker-compose.yml` (porta 127.0.0.1:3123) |
| Claude Code | Liga as duas coisas: escreve com as skills, converte o guião em cenas, chama o MCP. | Sessão interativa (usa a subscrição, sem API paga) |

Revisão de segurança feita (2026-11-17): os scripts Python das skills só usam a biblioteca padrão,
sem rede, sem execução de comandos e sem escrita de ficheiros.

## Limitações confirmadas (README do short-video-maker, 2026-11-17)
- **Só inglês** (voz Kokoro); português não é possível.
- **Só imagens de arquivo do Pexels**; não aceita imagens/vídeos próprios.
- Requer chave gratuita Pexels, ≥ 3–4 GB RAM livres para o Docker, ≥ 2 vCPU; sem GPU.
- Sem releases com versão; imagem `latest-tiny` (tiny.en whisper, kokoro q4) construída a 2025-05-22, fixada por digest no compose. Dados em `/app/data` (volume `faceless`).

## Risco: monetização
Desde julho de 2025 o YouTube Partner Program não monetiza conteúdo "inautêntico"
(produzido em massa/repetitivo); a cobertura cita "slideshows com imagens de stock e voz de IA".
Conteúdo com IA continua monetizável se for original e com valor humano. Implicações:
poucos vídeos, trabalhados, com ideia própria; nunca produção em massa automática.
(Fonte: imprensa; confirmar na página oficial do YPP antes de monetizar.)

## Como usar (opção A)
1. `PEXELS_API_KEY=...` no `.env` (nunca no `.env.example`).
2. `docker compose --profile faceless up -d faceless` → `http://localhost:3123/health`.
3. No terminal (fora do Claude Code):
   `claude mcp add --transport sse --scope user short-video-maker http://localhost:3123/mcp/sse`
   e reiniciar o Claude Code.
4. Pedir: "planeia e gera um vídeo sobre X" → skills escrevem → MCP gera → rever → publicar à mão.

## Critério para passar a funcionalidade do Clipper (opção B)
Só depois da Fase 6 e se a experiência justificar (qualidade e números). Exigiria: API de LLM paga
para escrever sem intervenção, fila de jobs no backend a chamar a REST API do short-video-maker,
aprovação no dashboard (mesmo fluxo dos clips) e publicação pelo módulo da Fase 6.
Nunca publicar automaticamente por defeito.
