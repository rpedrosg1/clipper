import { Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { Api } from '../api';
import { Events } from '../events';
import { CAM_CORNERS, CLIP_TEMPLATES, SUBTITLE_LOOKS, templateLabel, usesCam, usesFill, visibleWidth } from '../clip-formats';
import { LayoutPreview } from '../layout-preview';
import { PublishPanel } from '../publish-panel';
import { CamCorner, Clip, ClipCue, PublicationPrivacy, PublicationStatus, SubtitleStyle, ClipStatus, ClipTemplate, FacecamBox, FacecamView, Streamer, WordColor, WordStyle } from '../models';
import { CLIP_STATUS_LABEL, PLATFORM_LABEL, PRIVACY_LABEL, PUBLICATION_STATUS_LABEL, errorMessage, formatBytes, formatDateTime, formatRelative,
  shortChannel } from '../util';
import { WorkState } from '../work-state';

const NEW_CUE_SECONDS = 2;
const WORD_COLORS: { id: WordColor; label: string; hex: string }[] = [
  { id: 'yellow', label: 'Amarelo', hex: '#FFE000' },
  { id: 'green', label: 'Verde', hex: '#39E75F' },
  { id: 'red', label: 'Vermelho', hex: '#FF4D4D' },
  { id: 'blue', label: 'Azul', hex: '#4DC3FF' },
  { id: 'pink', label: 'Rosa', hex: '#FF6FD8' },
];
const QUICK_EMOJI = ['😂', '🤣', '😱', '🔥', '💀', '👀', '😭', '🤯', '👏', '🚨'];
const DEFAULT_BLUR = 12;
const DEFAULT_DIM = 8;

/** A subtitle being edited; `key` keeps each row in place while the times change. */
type DraftCue = ClipCue & { key: number };
type CueEdge = 'start' | 'end';

const SAFETY_REFRESH_MS = 15_000; // in case a real-time event was missed

@Component({
  selector: 'app-clips',
  imports: [RouterLink, LayoutPreview, PublishPanel],
  template: `
    <h1>Clips</h1>
    <p class="sub">Vídeos verticais dos momentos 👍. Revê, aprova e envia para o YouTube a partir do clip.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    <div class="add-form" style="padding-top:0">
      <label class="field">
        <span>Streamer</span>
        <select (change)="streamerId.set($any($event.target).value); load()">
          <option value="">Todos</option>
          @for (s of streamers(); track s.id) {
            <option [value]="s.id">{{ s.display_name || s.username }} ({{ platform(s.platform) }})</option>
          }
        </select>
      </label>
      <label class="field">
        <span>Plataforma</span>
        <select (change)="platformFilter.set($any($event.target).value); load()">
          <option value="">Todas</option>
          <option value="twitch">Twitch</option>
          <option value="youtube">YouTube</option>
        </select>
      </label>
      <label class="field">
        <span>Estado</span>
        <select [value]="status()" (change)="status.set($any($event.target).value); load()">
          <option value="">Todos</option>
          @for (s of statuses; track s) {
            <option [value]="s">{{ statusLabel(s) }}</option>
          }
        </select>
      </label>
      <label class="field">
        <span>Desde</span>
        <input type="date" (change)="dateFrom.set($any($event.target).value); load()" />
      </label>
      <label class="field">
        <span>Até</span>
        <input type="date" (change)="dateTo.set($any($event.target).value); load()" />
      </label>
      <label class="field">
        <span>Ordenar</span>
        <select (change)="sort.set($any($event.target).value); load()">
          <option value="recent">Mais recentes</option>
          <option value="engagement">Maior pontuação</option>
        </select>
      </label>
    </div>

    <div class="scroll">
      <table class="clips-table">
        <thead>
          <tr>
            <th>Clip</th>
            <th>Momento</th>
            <th class="num">Pontuação</th>
            <th>Estado</th>
            <th>Enviado para</th>
            <th>Vídeo</th>
            <th>Rever</th>
          </tr>
        </thead>
        <tbody>
          @for (c of rows(); track c.id) {
            <tr>
              <td class="clip-cell">
                @if (c.title || c.publications[0]?.title; as t) {
                  <span class="name">{{ t }}</span>
                } @else {
                  <span class="muted">Sem título</span>
                }
                <div class="muted">{{ c.username }}, {{ platform(c.platform) }}</div>
              </td>
              <td class="clip-when" [attr.title]="date(c.start_at)">
                <span class="nowrap">{{ relative(c.start_at) }}</span>
                @if (c.category_name) {
                  <div class="clip-game muted" [attr.title]="c.category_name">{{ c.category_name }}</div>
                }
              </td>
              <td class="num"><b>{{ pct(c.engagement) }}</b></td>
              <td>
                <span class="pill" [class.on]="c.status === 'APPROVED' || c.status === 'PUBLISHED'" [class.warn]="c.status === 'FAILED'"
                      [class.busy]="c.status === 'PROCESSING'">{{ statusLabel(c.status) }}</span>
                @if (c.error) {
                  <div class="muted">{{ c.error }}</div>
                }
                <div class="clip-format muted" [attr.title]="c.subtitle_error">{{ formatName(c.template) }}, {{ subtitleLabel(c).toLowerCase() }}</div>
              </td>
              <td>
                <div class="dests">
                  @for (p of c.publications; track p.id) {
                    @if (p.url) {
                      <a class="dest" [href]="p.url" target="_blank" rel="noopener noreferrer"
                         [attr.title]="'Abrir no YouTube: ' + p.account_name + ', ' + privacyLabel(p.privacy).toLowerCase()">
                        {{ channel(p.account_name, p.platform) }} <span class="muted">{{ privacyLabel(p.privacy) }}</span></a>
                    } @else {
                      <span class="dest" [class.failed]="p.status === 'FAILED'">
                        {{ channel(p.account_name, p.platform) }} <span class="muted">{{ pubLabel(p.status) }}</span></span>
                    }
                  } @empty {
                    @if (c.status === 'APPROVED') {
                      <button class="btn small" type="button" (click)="open(c)">Enviar…</button>
                    } @else {
                      <span class="muted">—</span>
                    }
                  }
                </div>
              </td>
              <td style="white-space:nowrap">
                @if (c.has_video) {
                  <button class="btn small" type="button" (click)="open(c)">Ver</button>
                  <div class="muted">{{ length(c) }} · {{ size(c) }}</div>
                } @else if (c.status === 'FAILED') {
                  <button class="btn small" type="button" (click)="retry(c)">Tentar de novo</button>
                } @else {
                  <span class="muted">—</span>
                }
              </td>
              <td class="row-actions">
                @if (sent(c)) {
                  <span class="muted">Já enviado</span>
                } @else {
                <button class="btn small" type="button" [class.ok]="c.status === 'APPROVED'"
                        [attr.aria-pressed]="c.status === 'APPROVED'" [disabled]="!reviewable(c)"
                        (click)="review(c, 'APPROVED')">{{ c.status === 'APPROVED' ? '✓ Aprovado' : 'Aprovar' }}</button>
                <button class="btn small" type="button" [class.danger]="c.status === 'REJECTED'"
                        [attr.aria-pressed]="c.status === 'REJECTED'" [disabled]="!reviewable(c)"
                        (click)="review(c, 'REJECTED')">Rejeitar</button>
                <button class="btn small icon" type="button" title="Gerar este clip outra vez (por exemplo, para ter legendas)"
                        aria-label="Gerar outra vez" [disabled]="!reviewable(c)" (click)="again(c)">
                  <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 2.5v3h-3"/></svg></button>
                <button class="btn small icon quiet" type="button" aria-label="Apagar clip" title="Apagar este clip"
                        [disabled]="c.status === 'PROCESSING'" (click)="remove(c)">
                  <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4M6.8 6.5v4.5M9.2 6.5v4.5"/></svg></button>
                }
              </td>
            </tr>
          } @empty {
            <tr>
              <td colspan="7" class="muted">
                @if (!loaded()) {
                  A carregar…
                } @else if (filtered()) {
                  Nenhum clip com estes filtros.
                } @else {
                  Ainda não há clips. Abre os <a routerLink="/momentos" [queryParams]="{ avaliacao: 'good' }">momentos
                  bons</a> e carrega em «Gerar clip».
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>

    <dialog #player class="player vertical" (close)="onClosed()" (cancel)="onCancel($event)" (click)="backdropClose($event)"
            (keydown)="shortcut($event)" aria-labelledby="clip-title">
      @if (current(); as c) {
        <header class="studio-head">
          <div class="studio-who">
            <h2 id="clip-title">{{ c.username }}</h2>
            <span class="muted">{{ date(c.start_at) }}{{ c.category_name ? ', ' + c.category_name : '' }}</span>
            <a class="studio-link" [href]="c.stream_url" target="_blank" rel="noopener noreferrer">Ver canal</a>
          </div>
          <span class="pill" [class.on]="c.status === 'APPROVED' || c.status === 'PUBLISHED'" [class.warn]="c.status === 'FAILED'"
                [class.busy]="c.status === 'PROCESSING'">{{ statusLabel(c.status) }}</span>
          @for (p of c.publications; track p.id) {
            @if (p.url) {
              <a class="dest" [href]="p.url" target="_blank" rel="noopener noreferrer">{{ channel(p.account_name, p.platform) }}</a>
            }
          }
          <span class="spacer"></span>
          <a class="btn small quiet" [href]="videoUrl(c)" download>Descarregar</a>
          @if (!sent(c)) {
          <button class="btn small" type="button" [class.danger]="c.status === 'REJECTED'" [disabled]="!reviewable(c)"
                  [attr.aria-pressed]="c.status === 'REJECTED'" (click)="review(c, 'REJECTED')">Rejeitar <kbd>R</kbd></button>
          <button class="btn small" type="button" [class.ok]="c.status === 'APPROVED'" [disabled]="!reviewable(c)"
                  [attr.aria-pressed]="c.status === 'APPROVED'" (click)="review(c, 'APPROVED')">{{ c.status === 'APPROVED' ? '✓ Aprovado' : 'Aprovar' }} <kbd>A</kbd></button>
          }
          <button class="btn small studio-close" type="button" (click)="close()">Fechar <kbd>Esc</kbd></button>
        </header>

        <form class="clip-texts studio" (submit)="saveTexts(c, $event)">
          <div class="studio-stage">
            <video #video [src]="videoUrl(c)" controls autoplay preload="metadata" class="clip-video"
                   (timeupdate)="followVideo(video)"></video>
          </div>

          <section class="studio-edit" aria-label="Textos do clip">
            @if (c.status === 'APPROVED' || c.status === 'PUBLISHED') {
              <details class="studio-more publish-panel" [open]="c.status === 'APPROVED'">
                <summary>Publicar no YouTube e TikTok <small>{{ sentSummary(c) }}</small></summary>
                <app-publish-panel [clip]="c" (changed)="afterPublish()" />
              </details>
            }
            <div class="format-row">
              <div class="format-tabs" role="radiogroup" aria-label="Formato do clip">
                @for (t of templates; track t.id) {
                  <button type="button" role="radio" [attr.aria-checked]="template() === t.id" [class.on]="template() === t.id"
                          [attr.title]="t.hint" (click)="setTemplate(t.id, c, video)">{{ t.label }}</button>
                }
              </div>
              <label class="format-switch">
                <input class="switch" type="checkbox" role="switch" [checked]="subtitlesOn()"
                       (change)="subtitlesOn.set($any($event.target).checked); saved.set(false)" />
                Legendas no vídeo
              </label>
            </div>

            <details class="studio-more cut-panel" open>
              <summary>Início e fim <small class="muted">{{ cutLabel(c) }}</small></summary>
              <div class="cut-tune">
                <div class="cut-bar" aria-hidden="true">
                  <span class="cut-kept" [style.left.%]="(cutShown(c)[0] / c.source_seconds) * 100"
                        [style.width.%]="((cutShown(c)[1] - cutShown(c)[0]) / c.source_seconds) * 100"></span>
                  @if (c.cut_auto) {
                    <span class="cut-sentence" [style.left.%]="(c.cut_auto[0] / c.source_seconds) * 100" title="Início em frase completa"></span>
                    <span class="cut-sentence" [style.left.%]="(c.cut_auto[1] / c.source_seconds) * 100" title="Fim em frase completa"></span>
                  }
                </div>
                <label class="format-switch" [class.off]="!!cut()">
                  <input class="switch" type="checkbox" role="switch" [checked]="autoCut()" [disabled]="!!cut()"
                         (change)="autoCut.set($any($event.target).checked); saved.set(false)" />
                  Cortar em frases completas
                  <small class="muted">{{ cut() ? 'não conta: escolheste o corte à mão'
                    : !c.cut_auto ? 'depois da primeira transcrição' : autoCut() ? clock(c.cut_auto[0]) + ' a ' + clock(c.cut_auto[1])
                    : 'desligado: momento inteiro, mesmo a meio de uma frase' }}</small>
                </label>
                <label class="field">
                  <span>Começa aos <small>{{ clock(cutShown(c)[0]) }} do momento</small></span>
                  <input type="range" min="0" [max]="c.source_seconds" step="0.1" [value]="cutShown(c)[0]"
                         aria-label="Início do clip" (input)="setCut(c, 0, +$any($event.target).value)" />
                </label>
                <label class="field">
                  <span>Acaba aos <small>{{ clock(cutShown(c)[1]) }} do momento</small></span>
                  <input type="range" min="0" [max]="c.source_seconds" step="0.1" [value]="cutShown(c)[1]"
                         aria-label="Fim do clip" (input)="setCut(c, 1, +$any($event.target).value)" />
                </label>
                <div class="cut-actions">
                  <button class="btn small" type="button" title="Usa o instante do vídeo grande" (click)="cutHere(c, 0, video)">Começar aqui</button>
                  <button class="btn small" type="button" title="Usa o instante do vídeo grande" (click)="cutHere(c, 1, video)">Acabar aqui</button>
                  @if (cut()) {
                    <button class="btn small" type="button" (click)="cut.set(null); saved.set(false)">Desfazer o corte à mão</button>
                  }
                </div>
                <p class="muted">Fica com {{ clock(cutShown(c)[1] - cutShown(c)[0]) }} de {{ clock(c.source_seconds) }}. As legendas
                  acompanham o corte; a mudança vê-se depois de gerar de novo.</p>
              </div>
            </details>

            <label class="field studio-title">
              <span>Título no topo do vídeo <small>{{ title().length }}/100</small></span>
              <input type="text" maxlength="100" placeholder="Escreve um título curto e com piada" [value]="title()"
                     (input)="title.set($any($event.target).value); saved.set(false)" />
            </label>
            <div class="emoji-picks" role="group" aria-label="Adicionar emoji ao título">
              @for (e of quickEmoji; track e) {
                <button type="button" (click)="addTitleEmoji(e)">{{ e }}</button>
              }
            </div>

            @if (subtitlesOn()) {
              <div class="cue-head">
                <h3>Legendas <small>{{ cues().length }}</small></h3>
                <div class="cue-head-actions">
                  <button class="btn small" type="button" [disabled]="!cues().length || highlighting()"
                          title="Pinta 1 ou 2 palavras fortes por legenda. Não mexe nas que já coloriste."
                          (click)="highlight()">Destacar palavras</button>
                  <button class="btn small" type="button" (click)="addCue(c, video)">Adicionar no tempo atual</button>
                </div>
              </div>
              <div class="sub-styles" role="radiogroup" aria-label="Estilo das legendas">
                @for (look of subLooks; track look.id) {
                  <button type="button" role="radio" [attr.aria-checked]="subStyle() === look.id" [class.on]="subStyle() === look.id"
                          [class]="'sub-style sub-style-' + look.id" (click)="subStyle.set(look.id); saved.set(false)"><span>{{ look.label }}</span></button>
                }
              </div>
              <div class="cue-list" role="list">
                @for (cue of cues(); track cue.key) {
                  <div class="cue" role="listitem" [id]="'cue-' + cue.key" [class.active]="isCurrent(cue)"
                       [class.selected]="selected() === cue.key" [class.invalid]="cueProblem(c, cue)">
                    <button class="cue-at" type="button" [attr.aria-label]="'Ir para ' + clock(cue.start)"
                            (click)="selectCue(cue, video)">{{ clock(cue.start) }}</button>
                    <div class="cue-text">
                      <input type="text" maxlength="120" placeholder="Escreve a legenda"
                             [attr.aria-label]="'Texto da legenda aos ' + clock(cue.start)" [value]="cue.text"
                             (focus)="selectCue(cue, video)" (keydown.enter)="focusNext($event, cue)"
                             (input)="editCue(cue.key, { text: $any($event.target).value })" />
                    </div>
                    @if (selected() === cue.key) {
                      <div class="cue-style">
                        <div class="word-chips" role="group" aria-label="Escolhe uma palavra para destacar">
                          @for (word of words(cue); track $index; let w = $index) {
                            <button class="word-chip" type="button" [class.chosen]="chosenWord() === w"
                                    [class.big]="styleOf(cue, w)?.big" [class.bold]="styleOf(cue, w)?.bold"
                                    [style.color]="hexOf(cue, w)" [attr.aria-pressed]="chosenWord() === w"
                                    (click)="chosenWord.set(w)">{{ word }}</button>
                          }
                        </div>
                        @if (chosenWord() !== null && chosenWord()! < words(cue).length) {
                          <div class="word-tools">
                            <button class="swatch" type="button" style="background:#fff" aria-label="Sem cor"
                                    [class.on]="!styleOf(cue, chosenWord()!)?.color" (click)="styleWord(cue, { color: null })"></button>
                            @for (color of wordColors; track color.id) {
                              <button class="swatch" type="button" [style.background]="color.hex" [attr.aria-label]="color.label"
                                      [class.on]="styleOf(cue, chosenWord()!)?.color === color.id"
                                      (click)="styleWord(cue, { color: color.id })"></button>
                            }
                            <button class="btn small" type="button" [class.primary]="styleOf(cue, chosenWord()!)?.bold"
                                    [attr.aria-pressed]="!!styleOf(cue, chosenWord()!)?.bold"
                                    (click)="styleWord(cue, { bold: !styleOf(cue, chosenWord()!)?.bold })">Negrito</button>
                            <button class="btn small" type="button" [class.primary]="styleOf(cue, chosenWord()!)?.big"
                                    [attr.aria-pressed]="!!styleOf(cue, chosenWord()!)?.big"
                                    (click)="styleWord(cue, { big: !styleOf(cue, chosenWord()!)?.big })">Maior</button>
                          </div>
                        } @else if (words(cue).length) {
                          <p class="muted cue-hint">Clica numa palavra para mudar a cor, o tamanho ou pôr a negrito.</p>
                        }
                        <div class="emoji-picks" role="group" aria-label="Adicionar emoji à legenda">
                          @for (e of quickEmoji; track e) {
                            <button type="button" (click)="addCueEmoji(cue, e)">{{ e }}</button>
                          }
                        </div>
                      </div>
                      <div class="cue-times">
                        @for (edge of edges; track edge.field) {
                          <div class="cue-edge">
                            <span>{{ edge.label }}</span>
                            <button class="btn small" type="button" [attr.aria-label]="edge.label + ' 0,1 s mais cedo'"
                                    (click)="nudge(cue, edge.field, -0.1, video)">−</button>
                            <input type="number" min="0" step="0.1" [attr.aria-label]="edge.label + ' em segundos'"
                                   [value]="cue[edge.field]" (change)="setEdge(cue, edge.field, seconds($any($event.target).value), video)" />
                            <button class="btn small" type="button" [attr.aria-label]="edge.label + ' 0,1 s mais tarde'"
                                    (click)="nudge(cue, edge.field, 0.1, video)">+</button>
                            <button class="link-btn" type="button" (click)="setEdge(cue, edge.field, videoNow(video), video)">Usar tempo atual</button>
                          </div>
                        }
                        <button class="link-btn cue-remove" type="button" aria-label="Remover legenda" (click)="removeCue(cue.key)">Remover legenda</button>
                      </div>
                    }
                    @if (cueProblem(c, cue); as problem) {
                      <div class="cue-problem" role="alert">{{ problem }}</div>
                    }
                  </div>
                } @empty {
                  <p class="muted cue-empty">Este clip não tem legendas. Põe o vídeo no sítio certo e adiciona a primeira.</p>
                }
              </div>
            } @else {
              <div class="subs-off">
                <span>Legendas desligadas: não aparecem no vídeo.{{ cues().length ? ' O texto de ' + cues().length + ' legendas fica guardado.' : '' }}</span>
                <button class="link-btn" type="button" (click)="subtitlesOn.set(true); saved.set(false)">Ligar legendas</button>
              </div>
            }


            <details class="studio-more" (toggle)="toggleBackground($event, c, video)">
              <summary>{{ template() === 'classic' ? 'Fundo desfocado' : template() === 'gameplay' ? 'Imagem e janela da facecam' : template() === 'split' ? 'Divisão e parte do jogo' : 'Tamanho e parte da imagem' }}</summary>
              <div class="bg-tune">
                @if (previewAt(); as at) {
                  <app-layout-preview class="bg-preview" [src]="'/api/moments/' + c.event_id + '/footage'" [template]="template()"
                                      [cropX]="cropX()" [fill]="fill()" [blur]="blur()" [dim]="dim()" [start]="at.t" [follow]="video"
                                      [cam]="usesCam(template()) ? camBox() : null" [camCorner]="camCorner()" [camSize]="camSize()" [split]="split()"
                                      [title]="title()" [subtitle]="subtitlesOn() ? previewCue().text : ''" [subtitleStyles]="previewCue().styles ?? []"
                                      [subtitleStyle]="subStyle()" [subtitleY]="subtitleY()" [titleY]="titleY()"
                                      (autoTitleY)="autoTitleY.set($event)" [offset]="renderedStart(c)" [attr.data-offset]="renderedStart(c)"
                                      (autoSubtitleY)="autoSubY.set($event)"
                                      label="Pré-visualização do clip com estas escolhas" />
                }
                <div class="bg-controls">
                  @if (title().trim()) {
                    <div class="field">
                      <span>Altura do título
                        <small>{{ titleY() === null ? 'automática' : pct(titleY()!) + ' da altura' }}</small></span>
                      <input type="range" min="0.1" max="0.9" step="0.01" [value]="titleY() ?? autoTitleY()"
                             aria-label="Altura do título no vídeo"
                             (input)="titleY.set(+$any($event.target).value); saved.set(false)" />
                      @if (titleY() !== null) {
                        <button class="link-btn" type="button" (click)="titleY.set(null); saved.set(false)">Voltar à automática</button>
                      }
                    </div>
                  }
                  @if (subtitlesOn()) {
                    <div class="field">
                      <span>Altura das legendas
                        <small>{{ subtitleY() === null ? 'automática' : pct(subtitleY()!) + ' da altura' }}</small></span>
                      <input type="range" min="0.1" max="0.9" step="0.01" [value]="subtitleY() ?? autoSubY()"
                             aria-label="Altura das legendas no vídeo"
                             (input)="subtitleY.set(+$any($event.target).value); saved.set(false)" />
                      @if (subtitleY() !== null) {
                        <button class="link-btn" type="button" (click)="subtitleY.set(null); saved.set(false)">Voltar à automática</button>
                      }
                    </div>
                  }
                  @if (usesCam(template()) && cam() && !camBox()) {
                    <p class="cam-missing" role="status">Este clip não tem facecam marcada: sai como Full Screen.
                      Abre <b>Facecam</b> em baixo para desenhar o retângulo.</p>
                  }
                  @if (template() === 'split') {
                    <label class="field">
                      <span>Altura da facecam <small>{{ pct(split()) }} em cima, {{ pct(1 - split()) }} para o jogo</small></span>
                      <input type="range" min="0.25" max="0.5" step="0.01" [value]="split()"
                             (input)="split.set(+$any($event.target).value); saved.set(false)" />
                    </label>
                    <label class="field">
                      <span>Parte do jogo <small>da esquerda para a direita</small></span>
                      <input type="range" min="0" max="1" step="0.01" [value]="cropX()"
                             (input)="cropX.set(+$any($event.target).value); saved.set(false)" />
                    </label>
                  }
                  @if (template() === 'gameplay') {
                    <div class="field">
                      <span>Canto da facecam</span>
                      <div class="corner-picks" role="radiogroup" aria-label="Canto da janela da facecam">
                        @for (k of camCorners; track k.id) {
                          <button type="button" role="radio" [attr.aria-checked]="camCorner() === k.id" [class.on]="camCorner() === k.id"
                                  [attr.aria-label]="k.label" [attr.title]="k.label" (click)="camCorner.set(k.id); saved.set(false)">{{ k.arrow }}</button>
                        }
                      </div>
                    </div>
                    <label class="field">
                      <span>Tamanho da facecam <small>{{ pct(camSize()) }} da largura</small></span>
                      <input type="range" min="0.2" max="0.5" step="0.01" [value]="camSize()"
                             (input)="camSize.set(+$any($event.target).value); saved.set(false)" />
                    </label>
                  }
                  @if (usesFill(template())) {
                    <label class="field">
                      <span>Tamanho da imagem <small>mostra {{ shown(fill()) }}% da largura</small></span>
                      <input type="range" min="0" max="1" step="0.05" [value]="fill()"
                             (input)="fill.set(+$any($event.target).value); saved.set(false)" />
                    </label>
                    <label class="field">
                      <span>Da esquerda para a direita</span>
                      <input type="range" min="0" max="1" step="0.01" [value]="cropX()"
                             (input)="cropX.set(+$any($event.target).value); saved.set(false)" />
                    </label>
                  }
                  @if (template() === 'classic' || (usesFill(template()) && fill() < 1)) {
                  <label class="field">
                    <span>Desfoque <small>{{ blur() }}</small></span>
                    <input type="range" min="4" max="40" step="1" [value]="blur()"
                           (input)="blur.set(+$any($event.target).value); saved.set(false)" />
                  </label>
                  <label class="field">
                    <span>Escurecer <small>{{ dim() }}%</small></span>
                    <input type="range" min="0" max="70" step="1" [value]="dim()"
                           (input)="dim.set(+$any($event.target).value); saved.set(false)" />
                  </label>
                  <button class="link-btn" type="button" (click)="resetBackground()">Repor valores iniciais</button>
                  }
                  <p class="muted">A pré-visualização segue o vídeo grande (pausa, avança e recua com ele). As letras do título e das legendas são aproximadas. O clip muda quando o gerares de novo.</p>
                </div>
              </div>
            </details>

            <details class="studio-more" (toggle)="toggleFacecam($event, c, video)">
              <summary>Facecam <small>{{ camSummary() }}</small></summary>
              @if (cam(); as view) {
                <div class="cam-tools">
                  <div class="cam-stage" #stage>
                    <img class="cam-frame" [src]="frameUrl()" alt="Imagem do vídeo original" draggable="false"
                         (error)="frameFailed.set(true)" />
                    @if (camBox(); as b) {
                      <div class="cam-box" [style.left.%]="b.x * 100" [style.top.%]="b.y * 100" [style.width.%]="b.w * 100"
                           [style.height.%]="b.h * 100" (pointerdown)="startDrag($event, 'move', stage)"
                           aria-label="Retângulo da facecam: arrasta para mover">
                        @for (corner of corners; track corner) {
                          <span class="cam-handle" [class]="'cam-handle ' + corner" (pointerdown)="startDrag($event, corner, stage)"></span>
                        }
                      </div>
                    }
                  </div>
                  @if (frameFailed()) {
                    <p class="cue-problem">O vídeo original deste momento já não existe.</p>
                  }
                  <p class="muted cam-note">{{ camExplain(view) }}</p>
                  @if (camBox(); as b) {
                    <div class="cam-result-row">
                      <span class="muted">Corte:</span>
                      <div class="cam-result" [style.background-image]="'url(' + frameUrl() + ')'"
                           [style.aspect-ratio]="(b.w * 16) / (b.h * 9)" [style.background-size]="cropSize(b)"
                           [style.background-position]="cropPosition(b)" role="img" aria-label="Como fica o corte"></div>
                    </div>
                  }
                  <div class="cam-actions">
                    @if (camBox()) {
                      <button class="btn small primary" type="button" [disabled]="!camChanged()" (click)="saveCam(c)">Guardar este corte</button>
                      <button class="btn small" type="button" (click)="saveCamAsDefault(c)">Usar sempre para {{ c.username }}</button>
                      <button class="btn small" type="button" (click)="noCam(c)">Não tem facecam</button>
                    } @else {
                      <button class="btn small" type="button" (click)="drawCam()">Desenhar o retângulo</button>
                    }
                    <button class="btn small" type="button" (click)="detectCam(c)">Detetar de novo</button>
                    <button class="btn small" type="button" title="Procura a facecam na imagem que está agora no vídeo" (click)="newFrame(c, video)">Usar imagem atual</button>
                  </div>
                  <p class="muted cam-note">Os formatos com facecam (Gameplay Focus e Split Screen) vão usar este corte.</p>
                </div>
              } @else {
                <p class="muted">A procurar a facecam…</p>
              }
            </details>

            <details class="studio-more">
              <summary>Descrição e hashtags</summary>
              <label class="field">
                <span>Descrição</span>
                <textarea rows="3" maxlength="2200" [value]="caption()" (input)="caption.set($any($event.target).value); saved.set(false)"></textarea>
              </label>
              <label class="field">
                <span>Hashtags</span>
                <input type="text" maxlength="500" placeholder="#gta #clips" [value]="hashtags()"
                       (input)="hashtags.set($any($event.target).value); saved.set(false)" />
              </label>
            </details>

          </section>

          @if (c.duration_seconds; as total) {
            <div class="timeline" (click)="timelineSeek($event, video, total)">
              <span class="timeline-end">0:00</span>
              <div class="timeline-track" #track>
                @for (cue of subtitlesOn() ? cues() : []; track cue.key) {
                  @if (cueProblem(c, cue) === null) {
                    <button class="timeline-cue" type="button" [class.selected]="selected() === cue.key"
                            [class.active]="isCurrent(cue)" [style.left.%]="percent(cue.start, total)"
                            [style.width.%]="percent(cue.end - cue.start, total)"
                            [attr.aria-label]="'Legenda aos ' + clock(cue.start) + ': ' + cue.text"
                            [attr.title]="cue.text" (click)="$event.stopPropagation(); selectCue(cue, video, true)"></button>
                  }
                }
                <i class="timeline-now" [style.left.%]="percent(videoTime(), total)"></i>
              </div>
              <span class="timeline-end">{{ clock(total) }}</span>
            </div>
          }

          <footer class="studio-foot">
            <span class="studio-state" role="status">{{ stateLabel(c) }}</span>
            @if (error()) {
              <span class="cue-problem" role="alert">{{ error() }}</span>
            }
            <span class="spacer"></span>
            @if (reviewable(c)) {
              <button class="link-btn" type="button" (click)="retranscribe(c)">Transcrever de novo</button>
            }
            <button class="btn" type="submit" [disabled]="!cuesOk(c) || !dirty()">Só guardar</button>
            <button class="btn primary" type="button" [disabled]="busy(c) || !cuesOk(c)" (click)="saveAndRender(c)">Guardar e gerar de novo</button>
          </footer>
        </form>
      }
    </dialog>
  `,
})
export class ClipsPage implements OnInit {
  private api = inject(Api);
  private events = inject(Events);
  private work = inject(WorkState);
  private route = inject(ActivatedRoute);
  private wanted: string | null = null; // ?clip=<id>: opened once the list has it
  private dialog = viewChild.required<ElementRef<HTMLDialogElement>>('player');
  private video = viewChild<ElementRef<HTMLVideoElement>>('video');

  protected readonly statuses = Object.keys(CLIP_STATUS_LABEL) as ClipStatus[];
  protected rows = signal<Clip[]>([]);
  protected streamers = signal<Streamer[]>([]);
  protected streamerId = signal('');
  protected platformFilter = signal('');
  protected status = signal('');
  protected dateFrom = signal('');
  protected dateTo = signal('');
  protected sort = signal<'recent' | 'engagement'>('recent');
  protected playing = signal<string | null>(null);
  protected loaded = signal(false);
  protected error = signal<string | null>(null);
  protected now = signal(Date.now());
  protected title = signal('');
  protected caption = signal('');
  protected hashtags = signal('');
  protected cues = signal<DraftCue[]>([]);
  protected videoTime = signal(0);
  protected selected = signal<number | null>(null);
  protected chosenWord = signal<number | null>(null);
  protected readonly wordColors = WORD_COLORS;
  protected readonly quickEmoji = QUICK_EMOJI;
  protected readonly templates = CLIP_TEMPLATES;
  protected readonly corners = ['nw', 'ne', 'sw', 'se'] as const;
  protected cam = signal<FacecamView | null>(null);
  protected camBox = signal<FacecamBox | null>(null);
  protected frameUrl = signal('');
  protected frameFailed = signal(false);
  protected camChanged = computed(() => {
    const view = this.cam();
    return !!view && JSON.stringify(this.camBox()) !== JSON.stringify(view.box);
  });
  protected formatName = templateLabel;
  protected template = signal<ClipTemplate>('classic');
  protected subtitlesOn = signal(true);
  protected cropX = signal(0.5);
  protected fill = signal(1);
  protected camCorner = signal<CamCorner>('top-right');
  protected camSize = signal(0.35);
  protected split = signal(0.35);
  protected subStyle = signal<SubtitleStyle>('classic');
  protected readonly subLooks = SUBTITLE_LOOKS;
  protected highlighting = signal(false);
  /** Chosen height of the subtitles (middle, share of the height); null = automatic. */
  protected subtitleY = signal<number | null>(null);
  /** Part of the moment video chosen by hand (M10); null = the automatic cut on complete sentences. */
  protected cut = signal<[number, number] | null>(null);
  protected autoSubY = signal(0.75);
  /** Chosen height of the title (middle, share of the height); null = automatic, above the picture. */
  protected titleY = signal<number | null>(null);
  protected autoTitleY = signal(0.2);
  /** Start and end on complete sentences (the cut found on the first transcription). */
  protected autoCut = signal(true);
  /** Text shown in the preview: the subtitle being said, else the next one, so its place can be judged. */
  protected previewCue = computed(() => {
    const t = this.videoTime();
    const cues = this.cues().filter((c) => c.text.trim());
    return cues.find((c) => c.start <= t && t < c.end) ?? cues.find((c) => c.start > t) ?? cues.at(-1)
      ?? { start: 0, end: 0, text: 'Legenda de exemplo', styles: [] };
  });
  protected usesCam = usesCam;
  protected readonly camCorners = CAM_CORNERS;
  protected usesFill = usesFill;
  protected shown = visibleWidth;
  protected blur = signal(DEFAULT_BLUR);
  protected dim = signal(DEFAULT_DIM);
  /** Open preview, starting at this second of the original video (an object, so reopening restarts it). */
  protected previewAt = signal<{ t: number } | null>(null);
  protected readonly edges: { field: CueEdge; label: string }[] = [
    { field: 'start', label: 'Começa' },
    { field: 'end', label: 'Acaba' },
  ];
  private followed: number | null = null;
  private cuesTouched = false;
  private nextCueKey = 0;
  protected saved = signal(false);
  protected current = computed(() => this.rows().find((c) => c.id === this.playing()) ?? null);
  /** Something typed here differs from what is saved. */
  protected dirty = computed(() => {
    const c = this.current();
    if (!c) return false;
    const plain = (cues: ClipCue[]) => JSON.stringify(cues.map(({ start, end, text, styles }) => [start, end, text, styles ?? []]));
    return (
      this.title() !== (c.title ?? '') ||
      this.caption() !== (c.caption ?? '') ||
      this.hashtags() !== (c.hashtags ?? '') ||
      this.template() !== c.template ||
      this.subtitlesOn() !== c.subtitles_enabled ||
      this.cropX() !== c.crop_x ||
      this.fill() !== c.fill ||
      this.camCorner() !== c.cam_corner ||
      this.camSize() !== c.cam_size ||
      this.split() !== c.split ||
      this.subtitleY() !== c.subtitle_y ||
      this.titleY() !== c.title_y ||
      this.autoCut() !== c.auto_cut ||
      JSON.stringify(this.cut()) !== JSON.stringify(c.cut) ||
      this.subStyle() !== c.subtitle_style ||
      this.blur() !== c.background_blur ||
      this.dim() !== c.background_dim ||
      plain(this.cues()) !== plain(c.subtitles ?? [])
    );
  });
  protected filtered = computed(
    () => !!(this.streamerId() || this.platformFilter() || this.status() || this.dateFrom() || this.dateTo()),
  );

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'clip.updated' || e.type === 'events.reconnected') void this.load();
    });
    const refresh = setInterval(() => void this.load(), SAFETY_REFRESH_MS);
    inject(DestroyRef).onDestroy(() => clearInterval(refresh));
  }

  async ngOnInit(): Promise<void> {
    const q = this.route.snapshot.queryParamMap;
    if (q.get('estado') && (this.statuses as string[]).includes(q.get('estado')!)) this.status.set(q.get('estado')!);
    this.wanted = q.get('clip');
    try {
      this.streamers.set(await this.api.streamers());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
    await this.load();
  }

  async load(): Promise<void> {
    try {
      const from = this.dateFrom();
      const to = this.dateTo();
      this.rows.set(
        await this.api.clips({
          streamerId: this.streamerId() || undefined,
          platform: this.platformFilter() || undefined,
          status: this.status() || undefined,
          dateFrom: from ? new Date(`${from}T00:00:00`).toISOString() : undefined,
          dateTo: to ? new Date(`${to}T23:59:59.999`).toISOString() : undefined,
          sort: this.sort(),
        }),
      );
      if (this.wanted) {
        const found = this.rows().find((r) => r.id === this.wanted);
        this.wanted = null;
        if (found?.has_video) this.open(found);
      }
      const open = this.current();
      if (open?.subtitles?.length && !this.cues().length && !this.cuesTouched && !this.busy(open)) this.setCues(open.subtitles); // just transcribed
      this.now.set(Date.now());
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  private replace(clip: Clip): void {
    this.rows.update((rows) => rows.map((r) => (r.id === clip.id ? clip : r)));
  }

  /** Clicking the active choice goes back to "por rever". */
  async review(c: Clip, status: 'APPROVED' | 'REJECTED'): Promise<void> {
    try {
      this.replace(await this.api.reviewClip(c.id, c.status === status ? 'READY_FOR_REVIEW' : status));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async retry(c: Clip): Promise<void> {
    try {
      this.replace(await this.api.requestClip(c.event_id));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async again(c: Clip): Promise<void> {
    if (c.status !== 'READY_FOR_REVIEW' && !confirm('Gerar outra vez? O clip volta a ficar por rever.')) return;
    try {
      this.replace(await this.api.renderClip(c.id));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  private async store(c: Clip): Promise<boolean> {
    try {
      const updated = await this.api.saveClipTexts(c.id, {
        title: this.title(),
        caption: this.caption(),
        hashtags: this.hashtags(),
        template: this.template(),
        subtitles_enabled: this.subtitlesOn(),
        crop_x: this.cropX(),
        fill: this.fill(),
        cam_corner: this.camCorner(),
        cam_size: this.camSize(),
        split: this.split(),
        subtitle_y: this.subtitleY(),
        title_y: this.titleY(),
        auto_cut: this.autoCut(),
        subtitle_style: this.subStyle(),
        cut: this.cut(),
        background_blur: this.blur(),
        background_dim: this.dim(),
        ...(c.subtitles || this.cues().length
          ? { subtitles: this.cues().map(({ start, end, text, styles }) => ({ start, end, text, styles: styles ?? [] })) }
          : {}),
      });
      this.replace(updated);
      this.setCues(updated.subtitles ?? []); // in time order, without the emptied lines
      this.saved.set(true);
      this.error.set(null);
      return true;
    } catch (e) {
      this.error.set(errorMessage(e));
      return false;
    }
  }

  async saveTexts(c: Clip, event: Event): Promise<void> {
    event.preventDefault();
    await this.store(c);
  }

  async saveAndRender(c: Clip): Promise<void> {
    if (!(await this.store(c))) return;
    if (this.camChanged()) await this.saveCam(c); // the box being adjusted is the one the clip uses
    this.saved.set(false);
    await this.again(c);
  }

  async retranscribe(c: Clip): Promise<void> {
    if (!confirm('Transcrever de novo? As correções feitas nas legendas perdem-se.')) return;
    try {
      this.replace(await this.api.renderClip(c.id, true));
      this.setCues([]);
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  private setCues(cues: ClipCue[]): void {
    this.cuesTouched = false;
    this.selected.set(null);
    this.followed = null;
    this.cues.set(cues.map((cue) => ({ ...cue, key: this.nextCueKey++ })));
  }

  private changed(cues: DraftCue[]): void {
    this.cuesTouched = true;
    this.saved.set(false);
    this.cues.set(cues);
  }

  /** Suggested highlights for the draft; the words stay editable one by one. */
  async highlight(): Promise<void> {
    this.highlighting.set(true);
    try {
      const color = this.subStyle() === 'yellow' ? 'green' : 'yellow'; // visible against the style's own colour
      const { styles } = await this.api.highlightWords(this.cues().map(({ text, styles }) => ({ text, styles: styles ?? [] })), color);
      this.changed(this.cues().map((cue, i) => ({ ...cue, styles: styles[i] ?? cue.styles })));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.highlighting.set(false);
    }
  }

  editCue(key: number, change: Partial<ClipCue>): void {
    this.changed(
      this.cues().map((cue) => {
        if (cue.key !== key) return cue;
        const styles = change.text === undefined ? cue.styles : this.keepStyles(cue, change.text);
        return { ...cue, ...change, styles };
      }),
    );
  }

  /** After the text changes, each style follows its word (or goes away with it). */
  private keepStyles(cue: DraftCue, text: string): WordStyle[] {
    const before = this.words(cue);
    const after = text.trim().split(/\s+/).filter(Boolean);
    const out: WordStyle[] = [];
    for (const style of cue.styles ?? []) {
      const word = before[style.word];
      const index = after[style.word] === word ? style.word : after.indexOf(word);
      if (index >= 0) out.push({ ...style, word: index });
    }
    return out;
  }

  protected words = (cue: ClipCue) => cue.text.trim().split(/\s+/).filter(Boolean);
  protected styleOf = (cue: ClipCue, word: number) => cue.styles?.find((s) => s.word === word);
  protected hexOf = (cue: ClipCue, word: number) =>
    WORD_COLORS.find((c) => c.id === this.styleOf(cue, word)?.color)?.hex ?? null;

  styleWord(cue: DraftCue, change: Partial<WordStyle>): void {
    const word = this.chosenWord();
    if (word === null) return;
    const style: WordStyle = { ...this.styleOf(cue, word), ...change, word };
    const others = (cue.styles ?? []).filter((s) => s.word !== word);
    const styles = style.color || style.big || style.bold ? [...others, style] : others;
    this.changed(this.cues().map((q) => (q.key === cue.key ? { ...q, styles } : q)));
  }

  addCueEmoji(cue: DraftCue, emoji: string): void {
    this.editCue(cue.key, { text: `${cue.text.trimEnd()} ${emoji}`.trim() });
  }

  addTitleEmoji(emoji: string): void {
    this.title.update((t) => `${t.trimEnd()} ${emoji}`.trim().slice(0, 100));
    this.saved.set(false);
  }

  removeCue(key: number): void {
    this.selected.set(null);
    this.changed(this.cues().filter((cue) => cue.key !== key));
  }

  addCue(c: Clip, video: HTMLVideoElement): void {
    const start = this.videoNow(video);
    const limits = [start + NEW_CUE_SECONDS, ...this.cues().map((q) => q.start).filter((s) => s > start)];
    if (c.duration_seconds) limits.push(c.duration_seconds);
    const cue: DraftCue = { key: this.nextCueKey++, start, end: Math.round(Math.min(...limits) * 100) / 100, text: '' };
    video.pause();
    this.changed([...this.cues(), cue].sort((a, b) => a.start - b.start));
    this.selected.set(cue.key);
    this.reveal(cue.key);
    setTimeout(() => document.querySelector<HTMLInputElement>(`#cue-${cue.key} .cue-text input`)?.focus());
  }

  // ------------------------------------------------------------ start and end (M10)
  private static readonly MIN_CUT = 5;
  /** Where the video in the big player begins in the moment video (the cut it was made with). */
  protected renderedStart = (c: Clip) => (c.cut ?? (c.auto_cut ? c.cut_auto : null) ?? [0])[0];
  protected cutShown = (c: Clip): [number, number] =>
    this.cut() ?? (this.autoCut() ? c.cut_auto : null) ?? [0, c.source_seconds];
  protected cutLabel(c: Clip): string {
    if (this.cut()) return 'ajustado à mão';
    return this.autoCut() && c.cut_auto ? 'em frases completas' : 'momento inteiro';
  }
  protected setCut(c: Clip, side: 0 | 1, value: number): void {
    const [start, end] = this.cutShown(c);
    const min = ClipsPage.MIN_CUT;
    const next: [number, number] = side === 0
      ? [Math.max(0, Math.min(value, end - min)), end]
      : [start, Math.min(c.source_seconds, Math.max(value, start + min))];
    this.cut.set([Math.round(next[0] * 10) / 10, Math.round(next[1] * 10) / 10]);
    this.saved.set(false);
  }
  protected cutHere(c: Clip, side: 0 | 1, video: HTMLVideoElement): void {
    this.setCut(c, side, this.renderedStart(c) + video.currentTime);
  }

  protected videoNow = (video: HTMLVideoElement) => Math.round(video.currentTime * 100) / 100;
  protected seconds = (value: string) => (value === '' ? NaN : Number(value));
  protected isCurrent = (cue: ClipCue) => this.videoTime() >= cue.start && this.videoTime() < cue.end;

  protected cueProblem(c: Clip, cue: DraftCue): string | null {
    if (!Number.isFinite(cue.start) || !Number.isFinite(cue.end) || cue.start < 0) return 'Indica tempos válidos.';
    if (cue.end <= cue.start) return 'Tem de acabar depois de começar.';
    if (c.duration_seconds && cue.start >= c.duration_seconds) return 'Começa depois do fim do clip.';
    if (this.cues().some((other) => other.key !== cue.key && other.start === cue.start)) return 'Há outra legenda a começar neste tempo.';
    return null;
  }

  protected cuesOk = (c: Clip) => this.cues().every((cue) => !cue.text.trim() || !this.cueProblem(c, cue));

  // ------------------------------------------------------------ facecam (M2)
  async toggleFacecam(event: Event, c: Clip, video: HTMLVideoElement): Promise<void> {
    if (!(event.target as HTMLDetailsElement).open) return;
    this.newFrame(c, video);
    await this.camCall(() => this.api.clipFacecam(c.id));
  }

  private async camCall(call: () => Promise<FacecamView>): Promise<void> {
    try {
      const view = await call();
      this.cam.set(view);
      this.camBox.set(view.box);
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  newFrame(c: Clip, video: HTMLVideoElement): void {
    this.frameFailed.set(false);
    this.frameUrl.set(`/api/clips/${c.id}/source-frame?at=${Math.max(0, video.currentTime).toFixed(2)}`);
  }

  saveCam = (c: Clip) => this.camCall(() => this.api.setClipFacecam(c.id, this.camBox()));
  noCam = (c: Clip) => this.camCall(() => this.api.setClipFacecam(c.id, null));
  detectCam = (c: Clip) => this.camCall(() => this.api.detectClipFacecam(c.id));

  async saveCamAsDefault(c: Clip): Promise<void> {
    const box = this.camBox();
    if (!box) return;
    try {
      await this.api.setStreamerFacecam(c.streamer_id, box);
      await this.camCall(() => this.api.setClipFacecam(c.id, box));
      this.saved.set(true);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  drawCam(): void {
    this.camBox.set({ x: 0.03, y: 0.05, w: 0.25, h: 0.3 });
  }

  /** Moves or resizes the box with the mouse or a finger; it always stays inside the picture. */
  startDrag(event: PointerEvent, mode: 'move' | 'nw' | 'ne' | 'sw' | 'se', stage: HTMLElement): void {
    const start = this.camBox();
    if (!start) return;
    event.preventDefault();
    event.stopPropagation();
    const rect = stage.getBoundingClientRect();
    const from = { x: event.clientX, y: event.clientY };
    const MIN = 0.03;
    const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
    const move = (e: PointerEvent) => {
      const dx = (e.clientX - from.x) / rect.width;
      const dy = (e.clientY - from.y) / rect.height;
      let { x, y, w, h } = start;
      if (mode === 'move') {
        x = clamp(x + dx, 0, 1 - w);
        y = clamp(y + dy, 0, 1 - h);
      } else {
        let left = x, top = y, right = x + w, bottom = y + h;
        if (mode.includes('w')) left = clamp(left + dx, 0, right - MIN);
        if (mode.includes('e')) right = clamp(right + dx, left + MIN, 1);
        if (mode.includes('n')) top = clamp(top + dy, 0, bottom - MIN);
        if (mode.includes('s')) bottom = clamp(bottom + dy, top + MIN, 1);
        x = left; y = top; w = right - left; h = bottom - top;
      }
      const r = (v: number) => Math.round(v * 10000) / 10000;
      this.camBox.set({ x: r(x), y: r(y), w: r(w), h: r(h) });
    };
    const stop = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      window.removeEventListener('pointercancel', stop);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop);
    window.addEventListener('pointercancel', stop);
  }

  protected cropSize = (b: FacecamBox) => `${100 / b.w}% ${100 / b.h}%`;
  protected cropPosition = (b: FacecamBox) =>
    `${b.w < 1 ? (b.x / (1 - b.w)) * 100 : 0}% ${b.h < 1 ? (b.y / (1 - b.h)) * 100 : 0}%`;

  protected camSummary(): string {
    const view = this.cam();
    if (!view) return '';
    return { clip: 'ajustada à mão', none: 'sem facecam', streamer: 'predefinição do streamer', auto: view.box ? 'detetada' : 'não encontrada', unavailable: 'deteção indisponível' }[view.source];
  }

  protected camExplain(view: FacecamView): string {
    if (this.camChanged()) return 'Alterações por guardar.';
    switch (view.source) {
      case 'clip': return 'Corte ajustado à mão para este clip.';
      case 'none': return 'Marcado como sem facecam.';
      case 'streamer': return 'Predefinição deste streamer. Podes ajustar só para este clip.';
      case 'unavailable': return 'A deteção automática não está disponível. Podes desenhar o retângulo.';
    }
    const d = view.detection;
    if (d?.kind === 'camera_fills') return 'A câmara ocupa a imagem toda: não há uma facecam separada.';
    if (!view.box) return 'Não encontrei uma facecam fixa. Podes desenhar o retângulo.';
    return `Encontrada em ${d?.found} de ${d?.total} imagens. Confirma se o retângulo apanha a câmara toda.`;
  }

  setTemplate(template: ClipTemplate, c: Clip, video: HTMLVideoElement): void {
    this.template.set(template);
    this.saved.set(false);
    if (usesCam(template)) void this.ensureCam(c);
  }

  /** Gameplay Focus needs the facecam box, also for the preview. */
  private async ensureCam(c: Clip): Promise<void> {
    if (!this.cam()) await this.camCall(() => this.api.clipFacecam(c.id));
  }

  toggleBackground(event: Event, c: Clip, video: HTMLVideoElement): void {
    if ((event.target as HTMLDetailsElement).open) {
      this.previewAt.set({ t: Math.min(video.currentTime, Math.max(0, (c.duration_seconds ?? 1) - 0.5)) });
      if (usesCam(this.template())) void this.ensureCam(c);
    } else this.previewAt.set(null);
  }

  resetBackground(): void {
    this.blur.set(DEFAULT_BLUR);
    this.dim.set(DEFAULT_DIM);
    this.saved.set(false);
  }

  selectCue(cue: DraftCue, video: HTMLVideoElement, reveal = false): void {
    if (this.selected() !== cue.key) {
      this.selected.set(cue.key);
      this.chosenWord.set(null);
      video.pause();
      video.currentTime = cue.start;
    }
    if (reveal) this.reveal(cue.key);
  }

  private reveal(key: number): void {
    setTimeout(() => document.getElementById(`cue-${key}`)?.scrollIntoView({ block: 'nearest' }));
  }

  /** Enter moves to the next subtitle, so a whole clip can be corrected from the keyboard. */
  focusNext(event: Event, cue: DraftCue): void {
    event.preventDefault();
    const list = this.cues();
    const next = list[list.findIndex((q) => q.key === cue.key) + 1];
    if (next) document.querySelector<HTMLInputElement>(`#cue-${next.key} .cue-text input`)?.focus();
  }

  setEdge(cue: DraftCue, field: CueEdge, value: number, video: HTMLVideoElement): void {
    this.editCue(cue.key, { [field]: value });
    if (Number.isFinite(value)) video.currentTime = Math.max(0, field === 'end' ? value - 0.05 : value);
  }

  nudge(cue: DraftCue, field: CueEdge, change: number, video: HTMLVideoElement): void {
    this.setEdge(cue, field, Math.max(0, Math.round((cue[field] + change) * 100) / 100), video);
  }

  followVideo(video: HTMLVideoElement): void {
    this.videoTime.set(video.currentTime);
    if (video.paused) return;
    const now = this.cues().find((cue) => this.isCurrent(cue));
    if (now && now.key !== this.followed) {
      this.followed = now.key;
      this.reveal(now.key);
    }
  }

  timelineSeek(event: MouseEvent, video: HTMLVideoElement, total: number): void {
    const track = (event.currentTarget as HTMLElement).querySelector('.timeline-track')!.getBoundingClientRect();
    video.currentTime = Math.min(total, Math.max(0, ((event.clientX - track.left) / track.width) * total));
  }

  async remove(c: Clip): Promise<void> {
    if (!confirm(`Apagar este clip de ${c.username}? O momento continua guardado.`)) return;
    try {
      await this.api.deleteClip(c.id);
      this.rows.update((rows) => rows.filter((r) => r.id !== c.id));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  // ------------------------------------------------------------ player
  open(c: Clip): void {
    this.title.set(c.title ?? '');
    this.caption.set(c.caption ?? '');
    this.hashtags.set(c.hashtags ?? '');
    this.template.set(c.template);
    this.subtitlesOn.set(c.subtitles_enabled);
    this.cropX.set(c.crop_x);
    this.fill.set(c.fill);
    this.camCorner.set(c.cam_corner);
    this.camSize.set(c.cam_size);
    this.split.set(c.split);
    this.subtitleY.set(c.subtitle_y);
    this.titleY.set(c.title_y);
    this.autoCut.set(c.auto_cut);
    this.cut.set(c.cut);
    this.subStyle.set(c.subtitle_style);
    this.blur.set(c.background_blur);
    this.dim.set(c.background_dim);
    this.previewAt.set(null);
    this.cam.set(null);
    this.camBox.set(null);
    this.setCues(c.subtitles ?? []);
    this.videoTime.set(0);
    this.saved.set(false);
    this.playing.set(c.id);
    const d = this.dialog().nativeElement;
    if (!d.open) d.showModal();
  }

  private mayLeave(): boolean {
    return !this.dirty() || confirm('Sair sem guardar as alterações?');
  }

  close(): void {
    if (this.mayLeave()) this.dialog().nativeElement.close();
  }

  onCancel(event: Event): void {
    if (!this.mayLeave()) event.preventDefault(); // Esc
  }

  /** Frees the video's connection right away (HTTP/1.1 allows only 6 per server). */
  onClosed(): void {
    const v = this.video()?.nativeElement;
    if (v) {
      v.pause();
      v.removeAttribute('src');
      v.load();
    }
    this.previewAt.set(null);
    this.playing.set(null);
  }

  backdropClose(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) this.close();
  }

  shortcut(event: KeyboardEvent): void {
    const c = this.current();
    if (!c || event.ctrlKey || event.metaKey || event.altKey) return;
    if ((event.target as HTMLElement).closest('input, textarea, select')) return; // typing, not a shortcut
    const key = event.key.toLowerCase();
    if (key === 'a') void this.review(c, 'APPROVED');
    else if (key === 'r') void this.review(c, 'REJECTED');
  }

  // ------------------------------------------------------------ view helpers
  protected subtitleLabel(c: Clip): string {
    if (c.status === 'DETECTED' || c.status === 'PROCESSING') return '';
    if (!c.subtitles_enabled) return 'Legendas desligadas';
    if (c.subtitle_error) return 'Sem legendas: a transcrição falhou';
    if (c.transcript) return 'Com legendas';
    return c.subtitle_language ? 'Sem legendas: não se percebeu fala' : 'Sem legendas';
  }
  protected stateLabel(c: Clip): string {
    if (this.busy(c)) return 'A gerar o vídeo novo. Aparece aqui quando estiver pronto.';
    if (this.dirty()) return 'Alterações por guardar';
    return this.saved() ? 'Guardado' : this.subtitleLabel(c);
  }
  protected percent = (value: number, total: number) => Math.min(100, Math.max(0, (value / total) * 100));
  /** Changes when the clip is generated again, so the browser shows the new video. */
  protected videoUrl = (c: Clip) => `/api/clips/${c.id}/video?v=${c.rendered_at ? Date.parse(c.rendered_at) : 0}`;
  protected busy = (c: Clip) => c.status === 'DETECTED' || c.status === 'PROCESSING';
  protected clock(seconds: number): string {
    const s = Math.floor(seconds);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  }
  protected sentSummary(c: Clip): string {
    const done = c.publications.filter((p) => p.status === 'PUBLISHED').map((p) => shortChannel(p.account_name, p.platform));
    const going = c.publications.filter((p) => p.status === 'QUEUED' || p.status === 'UPLOADING').length;
    const failed = c.publications.filter((p) => p.status === 'FAILED').length;
    return [done.length ? 'enviado para ' + done.join(', ') : '', going ? going + ' a enviar' : '',
      failed ? failed + ' falhou' : ''].filter(Boolean).join(', ');
  }
  protected sent = (c: Clip) => c.publications.some((p) => p.status !== 'FAILED');
  protected channel = (name: string | null, platform = 'youtube') => shortChannel(name, platform);
  protected privacyLabel = (p: PublicationPrivacy) => PRIVACY_LABEL[p];
  protected pubLabel = (s: PublicationStatus) => PUBLICATION_STATUS_LABEL[s];

  afterPublish(): void {
    void this.load();
    void this.work.refresh();
  }

  protected reviewable = (c: Clip) => ['READY_FOR_REVIEW', 'APPROVED', 'REJECTED'].includes(c.status);
  protected statusLabel = (s: ClipStatus) => CLIP_STATUS_LABEL[s] ?? s;
  protected platform = (p: string) => PLATFORM_LABEL[p as keyof typeof PLATFORM_LABEL] ?? p;
  protected relative = (iso: string) => formatRelative(iso, this.now());
  protected date = formatDateTime;
  protected pct = (v: number) => `${Math.round(v * 100)}%`;
  protected length = (c: Clip) => `${Math.round(c.duration_seconds ?? 0)} s`;
  protected size = (c: Clip) => formatBytes(c.size_bytes ?? 0);
}
