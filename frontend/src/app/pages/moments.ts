import { Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api } from '../api';
import { Events } from '../events';
import { FacecamView, Moment, RatingReason, MomentCategory, MomentsSummary, Streamer } from '../models';
import { MomentsState } from '../moments-state';
import { CAM_CORNERS, CLIP_TEMPLATES, ClipFormat, lastClipFormat, rememberClipFormat, usesCam, usesFill, visibleWidth } from '../clip-formats';
import { LayoutPreview } from '../layout-preview';
import { CLIP_STATUS_LABEL, PLATFORM_LABEL, errorMessage, formatDateTime, formatRelative } from '../util';

const TYPE_LABEL: Record<string, string> = {
  combined: 'Vários sinais',
  audio_spike: 'Pico de áudio',
  chat_spike: 'Pico de chat',
  reaction: 'Reações no chat',
};
const SIGNAL_LABEL: Record<string, string> = {
  audio_loudness: 'Áudio',
  chat_rate: 'Chat',
  reaction_rate: 'Reações',
};
const STATUS_LABEL: Record<string, string> = {
  DETECTED: 'Detetado',
  PROCESSING: 'A processar',
  READY_FOR_REVIEW: 'Pronto para rever',
  DISCARDED: 'Descartado',
  FAILED: 'Falhou',
};
const ACTIVE_SIGNAL_SCORE = 0.25; // same rule as the detector (active_score)
const SAFETY_REFRESH_MS = 30_000; // in case a real-time event was missed

type MomentSort = 'recent' | 'engagement';
const SORT_KEY = 'clipper.moments.sort';

function savedSort(): MomentSort {
  try {
    return localStorage.getItem(SORT_KEY) === 'engagement' ? 'engagement' : 'recent';
  } catch {
    return 'recent';
  }
}

@Component({
  selector: 'app-moments',
  imports: [RouterLink, LayoutPreview],
  template: `
    <h1>Momentos</h1>
    <p class="sub">Picos de áudio e de chat nos diretos gravados, com 40 s antes e 15 s depois de cada um. Avalia-os para afinar a deteção.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    @if (summary(); as s) {
      <section class="queue" aria-label="Avaliação">
        <div class="queue-actions">
          @if (s.unrated > 0) {
            <button class="btn primary queue-go" type="button" (click)="openNextUnrated()" [disabled]="!nextUnrated(null)">
              Avaliar os que faltam <span class="queue-count">{{ s.unrated }}</span>
            </button>
          } @else {
            <span class="queue-done">Está tudo avaliado.</span>
          }
          @if (s.good_to_clip && !toClip()) {
            <button class="btn" type="button" (click)="showToClip()">Gerar clips dos bons ({{ s.good_to_clip }})</button>
          }
        </div>
        <ul class="facts queue-facts">
          <li><b>{{ s.total }}</b> momentos</li>
          <li><b>{{ s.unrated }}</b> por avaliar</li>
          @if (s.unrated_no_video) {
            <li class="muted" title="Ficaram sem avaliação e o vídeo já foi apagado: não contam como por avaliar."><b>{{ s.unrated_no_video }}</b> sem vídeo</li>
          }
          <li><b>{{ s.good }}</b> bons{{ s.avg_engagement_good !== null ? ', média ' + pct(s.avg_engagement_good) : '' }}</li>
          <li><b>{{ s.bad }}</b> maus{{ s.avg_engagement_bad !== null ? ', média ' + pct(s.avg_engagement_bad) : '' }}</li>
        </ul>
        <p class="muted queue-why">As tuas avaliações afinam o limiar e os pesos da deteção.</p>
      </section>
    }

    <div class="add-form" style="padding-top:0">
      <label class="field">
        <span>Streamer</span>
        <select (change)="streamerId.set($any($event.target).value); load()">
          <option value="">Todos</option>
          @for (s of streamers(); track s.id) {
            <option [value]="s.id" [selected]="s.id === streamerId()">{{ s.display_name || s.username }} ({{ platform(s.platform) }})</option>
          }
        </select>
      </label>
      <label class="field">
        <span>Avaliação</span>
        <select (change)="setRating($any($event.target).value)">
          <option value="unrated" [selected]="rating() === 'unrated'">Por avaliar</option>
          <option value="" [selected]="rating() === ''">Todas</option>
          <option value="good" [selected]="rating() === 'good'">Bons</option>
          <option value="bad" [selected]="rating() === 'bad'">Maus</option>
        </select>
      </label>
      <label class="field">
        <span>Tema / jogo</span>
        <select (change)="category.set($any($event.target).value); load()">
          <option value="" [selected]="category() === ''">Todos</option>
          @for (c of categories(); track c.id) {
            <option [value]="c.id" [selected]="c.id === category()">{{ c.name }} ({{ c.count }}){{ c.followed ? ' · tema seguido' : '' }}</option>
          }
        </select>
      </label>
      <label class="field">
        <span>Ordenar</span>
        <select (change)="setSort($any($event.target).value)">
          <option value="recent" [selected]="sort() === 'recent'">Mais recentes</option>
          <option value="engagement" [selected]="sort() === 'engagement'">Maior pontuação</option>
        </select>
      </label>
    </div>

    @if (livestreamId()) {
      <p>
        <span class="pill live">Só os momentos de um direto</span>
        <button class="link-btn" type="button" (click)="clearLivestream()">ver todos</button>
      </p>
    }

    <details class="shortcuts-hint muted">
      <summary>Atalhos de teclado no vídeo</summary>
      <dl class="kv">
        <dt><kbd>B</kbd> / <kbd>M</kbd></dt><dd>bom / mau</dd>
        <dt><kbd>P</kbd></dt><dd>ir para o pico</dd>
        <dt><kbd>←</kbd> / <kbd>→</kbd></dt><dd>anterior / seguinte por avaliar</dd>
        <dt><kbd>Esc</kbd></dt><dd>fechar</dd>
      </dl>
    </details>

    <div class="scroll">
      <table class="moments-table">
        <thead>
          <tr>
            <th>Streamer</th>
            <th [attr.aria-sort]="sort() === 'recent' ? 'descending' : null">
              <button class="th-sort" type="button" title="Ver primeiro os mais recentes" (click)="setSort('recent')">
                Quando{{ sort() === 'recent' ? ' ↓' : '' }}
              </button>
            </th>
            <th>Tipo</th>
            <th class="num" [attr.aria-sort]="sort() === 'engagement' ? 'descending' : null">
              <button class="th-sort" type="button" title="Ver primeiro os de maior pontuação" (click)="setSort('engagement')">
                Pontuação{{ sort() === 'engagement' ? ' ↓' : '' }}
              </button>
            </th>
            <th>Sinais</th>
            <th>Vídeo</th>
            <th>Avaliação</th>
          </tr>
        </thead>
        <tbody>
          @if (toClip()) {
            <tr class="filter-note">
              <td colspan="7">
                A mostrar só os bons que ainda dá para transformar em clip (com vídeo e sem clip).
                <button class="link-btn" type="button" (click)="setRating('good')">Ver todos os bons</button>
              </td>
            </tr>
          }
          @for (m of listed(); track m.id) {
            <tr [class.fresh]="isNew(m)">
              <td>
                <span class="name">{{ m.username }}</span>
                <div class="muted">{{ platform(m.platform) }}
                  @if (isNew(m)) { <span class="pill new">Novo</span> }
                </div>
              </td>
              <td class="m-when" [attr.title]="date(m.event_at)">{{ relative(m.event_at) }}</td>
              <td>
                {{ typeLabel(m.event_type) }}
                @if (m.category_name) {
                  <div class="m-topic muted">{{ m.category_name }}@if (m.topic_followed) {<span title="Jogo de um tema que segues">, tema seguido</span>}</div>
                } @else if (m.discovered_via) {
                  <div class="m-topic muted">Streamer via tema {{ m.discovered_via }}</div>
                }
                @if (m.status !== 'DETECTED') {
                  <div><span class="pill">{{ statusLabel(m.status) }}</span></div>
                }
                @if (m.error && !m.error.startsWith('Vídeo apagado')) {
                  <div class="muted m-error" [attr.title]="m.error">{{ m.error }}</div>
                }
              </td>
              <td class="num m-score">
                <b>{{ pct(m.engagement) }}</b>
                <div class="muted" title="Quantos sinais subiram ao mesmo tempo neste momento">{{ agreeing(m) }}</div>
              </td>
              <td class="m-signals">
                @for (s of signalList(m); track s.name) {
                  <div class="sig" [attr.title]="signalTitle(s)">
                    <span class="sig-name">{{ s.label }}</span>
                    <span class="meter sig-meter"><i [style.width.%]="s.score * 100"></i></span>
                  </div>
                }
                @if (extras(m); as x) {
                  <div class="sig-extra" title="Registado para comparar com as avaliações; ainda não conta na pontuação">{{ x }}</div>
                }
              </td>
              <td class="m-video">
                @if (m.has_footage) {
                  <button class="btn small" type="button" (click)="open(m)">Ver</button>
                } @else {
                  <span class="muted nowrap" [attr.title]="m.error">Sem vídeo</span>
                }
              </td>
              <td class="m-rate" style="white-space:nowrap">
                <button class="btn small" type="button" [class.primary]="m.rating === 'good'" [attr.aria-pressed]="m.rating === 'good'"
                        title="Bom momento" (click)="rate(m, 'good')">👍</button>
                <button class="btn small" type="button" [class.primary]="m.rating === 'bad'" [attr.aria-pressed]="m.rating === 'bad'"
                        title="Mau momento" (click)="rate(m, 'bad')">👎</button>
                @if (m.rating === 'bad' && reasons().length) {
                  <select class="reason-select" aria-label="Porque foi mau (opcional)" [value]="m.rating_reason ?? ''"
                          (change)="setReason(m, $any($event.target).value || null)">
                    <option value="">Porquê?</option>
                    @for (r of reasons(); track r.id) { <option [value]="r.id" [selected]="m.rating_reason === r.id">{{ r.label }}</option> }
                  </select>
                }
                @if (m.rating === 'good' && m.has_footage || m.clip_id) {
                  <div class="m-clip">
                    @if (m.clip_id && m.clip_status !== 'FAILED') {
                      <a class="btn small" routerLink="/clips" [queryParams]="{ clip: m.clip_id }">{{ clipLabel(m) }}</a>
                    } @else {
                      <button class="btn small" type="button" [disabled]="requesting().has(m.id)" (click)="generateClip(m)">
                        {{ m.clip_id ? 'Tentar de novo' : 'Gerar clip' }}
                      </button>
                    }
                  </div>
                }
              </td>
            </tr>
          } @empty {
            <tr>
              <td colspan="7" class="muted">
                @if (!loaded()) {
                  A carregar…
                } @else if (rating() === 'unrated' && summary()?.total) {
                  Não há momentos por avaliar{{ category() || streamerId() ? ' com estes filtros' : '' }}.
                  @if (summary()?.unrated_no_video) {
                    {{ summary()!.unrated_no_video }} ficaram sem avaliação e o vídeo já foi apagado: aparecem em «Todas».
                  }
                  <button class="link-btn" type="button" (click)="setRating('')">Ver todos os {{ summary()!.total }}</button>
                } @else if (summary()?.total) {
                  Nenhum momento com estes filtros.
                } @else {
                  Ainda não há momentos. Só são analisados diretos que estão a ser gravados.
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>

    <dialog #player class="player" (close)="onClosed()" (click)="backdropClose($event)" (keydown)="shortcut($event)"
            aria-labelledby="player-title">
      @if (current(); as m) {
        <header class="player-head">
          <div>
            <h2 id="player-title" style="margin:0">{{ m.username }} · {{ typeLabel(m.event_type) }}</h2>
            <div class="muted">{{ date(m.event_at) }} · pontuação {{ pct(m.engagement) }}{{ m.category_name ? ' · ' + m.category_name : '' }}</div>
          </div>
          <button class="btn small" type="button" (click)="close()" aria-label="Fechar">✕ Fechar</button>
        </header>
        <video #video [src]="'/api/moments/' + m.id + '/footage'" controls autoplay preload="metadata" class="player-video"></video>
        @if (askReason(); as ask) {
          <div class="reason-ask" role="group" aria-label="Porque foi mau o momento anterior (opcional)">
            <span>👎 {{ ask.username }}: porquê? <small class="muted">(opcional)</small></span>
            @for (r of reasons(); track r.id; let i = $index) {
              <button class="btn small" type="button" (click)="answerReason(r.id)"><kbd>{{ i + 1 }}</kbd> {{ r.label }}</button>
            }
            <button class="link-btn" type="button" (click)="askReason.set(null)">Ignorar</button>
          </div>
        }
        <div class="player-actions">
          <button class="btn" type="button" [class.primary]="m.rating === 'good'" [attr.aria-pressed]="m.rating === 'good'"
                  (click)="rate(m, 'good', true)">👍 Bom <kbd>B</kbd></button>
          <button class="btn" type="button" [class.primary]="m.rating === 'bad'" [attr.aria-pressed]="m.rating === 'bad'"
                  (click)="rate(m, 'bad', true)">👎 Mau <kbd>M</kbd></button>
          <button class="btn small" type="button" (click)="seekPeak(video, m)" title="O pico está a {{ peakOffset(m) }} s do início">
            Ir para o pico <kbd>P</kbd>
          </button>
          @if (m.rating === 'good' && !m.clip_id) {
            <button class="btn small" type="button" [disabled]="requesting().has(m.id)" (click)="generateClip(m)">Gerar clip</button>
          } @else if (m.clip_id) {
            <a class="btn small" routerLink="/clips" [queryParams]="{ clip: m.clip_id }">{{ clipLabel(m) }}</a>
          }
          <span class="spacer"></span>
          <a class="btn small" [href]="'/api/moments/' + m.id + '/footage'" download>Descarregar</a>
          <button class="btn small" type="button" (click)="openPrevious()" [disabled]="!history().length"
                  title="Volta ao momento que viste antes deste">
            <kbd>←</kbd> Anterior
          </button>
          <button class="btn small" type="button" (click)="openNextUnrated()" [disabled]="!nextUnrated(m.id)">
            Seguinte por avaliar <kbd>→</kbd>
          </button>
        </div>
        <p class="muted" style="margin:0">
          Avaliar passa ao seguinte por avaliar. <kbd>Esc</kbd> ou um clique fora da janela fecha.
        </p>
      }
    </dialog>

    <dialog #picker class="format-picker" (close)="onPickerClosed()" aria-labelledby="picker-title">
      @if (picking(); as m) {
        <header class="player-head">
          <div>
            <h2 id="picker-title" style="margin:0">Escolhe o formato</h2>
            <div class="muted">{{ m.username }}{{ m.category_name ? ', ' + m.category_name : '' }}</div>
          </div>
          <button class="btn small" type="button" (click)="closePicker()">Fechar</button>
        </header>
        <div class="format-body">
          <app-layout-preview class="format-preview" [src]="'/api/moments/' + m.id + '/footage'" [template]="format().template"
                              [cropX]="format().crop_x" [fill]="format().fill" [start]="peakStart(m)"
                              [cam]="usesCam(format().template) ? (pickCam()?.box ?? null) : null"
                              [camCorner]="format().cam_corner" [camSize]="format().cam_size" [split]="format().split"
                              label="Pré-visualização do formato" />
          <div class="format-options">
            <div class="format-choices" role="radiogroup" aria-label="Formato do clip">
              @for (t of templates; track t.id) {
                <button class="format-choice" type="button" role="radio" [attr.aria-checked]="format().template === t.id"
                        [class.on]="format().template === t.id" (click)="changeFormat({ template: t.id })">
                  <b>{{ t.label }}</b><span class="muted">{{ t.hint }}</span>
                </button>
              }
            </div>
            @if (usesCam(format().template)) {
              @if (pickCam(); as view) {
                @if (!view.box) {
                  <p class="cam-missing" role="status">Não encontrei a facecam neste momento: o clip sai como Full Screen
                    até a marcares no editor do clip.</p>
                }
              } @else {
                <p class="muted" role="status">A procurar a facecam…</p>
              }
            }
            @if (format().template === 'split') {
              <label class="field">
                <span>Altura da facecam <small class="muted">{{ pct(format().split) }} em cima, {{ pct(1 - format().split) }} para o jogo</small></span>
                <input type="range" min="0.25" max="0.5" step="0.01" [value]="format().split"
                       (input)="changeFormat({ split: +$any($event.target).value })" />
              </label>
              <label class="field">
                <span>Parte do jogo</span>
                <input type="range" min="0" max="1" step="0.01" [value]="format().crop_x"
                       (input)="changeFormat({ crop_x: +$any($event.target).value })" />
              </label>
            }
            @if (format().template === 'gameplay') {
              <div class="field">
                <span>Canto da facecam</span>
                <div class="corner-picks" role="radiogroup" aria-label="Canto da janela da facecam">
                  @for (k of corners; track k.id) {
                    <button type="button" role="radio" [attr.aria-checked]="format().cam_corner === k.id"
                            [class.on]="format().cam_corner === k.id" [attr.aria-label]="k.label" [attr.title]="k.label"
                            (click)="changeFormat({ cam_corner: k.id })">{{ k.arrow }}</button>
                  }
                </div>
              </div>
              <label class="field">
                <span>Tamanho da facecam <small class="muted">{{ pct(format().cam_size) }} da largura</small></span>
                <input type="range" min="0.2" max="0.5" step="0.01" [value]="format().cam_size"
                       (input)="changeFormat({ cam_size: +$any($event.target).value })" />
              </label>
            }
            @if (usesFill(format().template)) {
              <label class="field">
                <span>Tamanho da imagem <small class="muted">mostra {{ shown(format().fill) }}% da largura</small></span>
                <input type="range" min="0" max="1" step="0.05" [value]="format().fill"
                       (input)="changeFormat({ fill: +$any($event.target).value })" />
              </label>
              <label class="field">
                <span>Parte da imagem</span>
                <input type="range" min="0" max="1" step="0.01" [value]="format().crop_x"
                       (input)="changeFormat({ crop_x: +$any($event.target).value })" />
              </label>
            }
            <label class="format-switch">
              <input class="switch" type="checkbox" role="switch" [checked]="format().subtitles_enabled"
                     (change)="changeFormat({ subtitles_enabled: $any($event.target).checked })" />
              Legendas no vídeo
            </label>
            <label class="format-switch" title="Desligado: o clip fica com o momento inteiro, mesmo a meio de uma frase. Podes mudar no editor.">
              <input class="switch" type="checkbox" role="switch" [checked]="format().auto_cut"
                     (change)="changeFormat({ auto_cut: $any($event.target).checked })" />
              Cortar em frases completas
            </label>
            <button class="btn primary" type="button" [disabled]="requesting().has(m.id)" (click)="confirmFormat(m)">Gerar clip</button>
          </div>
        </div>
      }
    </dialog>
  `,
})
export class Moments implements OnInit {
  private api = inject(Api);
  private events = inject(Events);
  private momentsState = inject(MomentsState);
  private dialog = viewChild.required<ElementRef<HTMLDialogElement>>('player');
  private video = viewChild<ElementRef<HTMLVideoElement>>('video');
  private picker = viewChild.required<ElementRef<HTMLDialogElement>>('picker');
  private route = inject(ActivatedRoute);
  private router = inject(Router);

  protected rows = signal<Moment[]>([]);
  /** "Gerar clips dos bons": only the 👍 that still have video and no clip. */
  protected toClip = signal(false);
  protected listed = computed(() => this.toClip()
    ? this.rows().filter((m) => m.has_footage && (!m.clip_id || m.clip_status === 'FAILED'))
    : this.rows());
  protected streamers = signal<Streamer[]>([]);
  protected streamerId = signal('');
  protected livestreamId = signal('');
  protected sort = signal<MomentSort>(savedSort());
  protected rating = signal('unrated'); // the to-do list by default; links to one streamer/stream show all
  protected category = signal('');
  protected categories = signal<MomentCategory[]>([]);
  protected summary = signal<MomentsSummary | null>(null);
  protected playing = signal<string | null>(null);
  /** Moments watched before the current one, in this player session (for "← Anterior"). */
  protected history = signal<string[]>([]);
  protected loaded = signal(false);
  protected error = signal<string | null>(null);
  protected now = signal(Date.now());
  protected requesting = signal<Set<string>>(new Set());
  protected readonly templates = CLIP_TEMPLATES;
  protected picking = signal<Moment | null>(null);
  protected format = signal<ClipFormat>(lastClipFormat());
  /** The preview starts a little before the peak, the part most likely to end up in the clip. */
  protected peakStart = (m: Moment) => Math.max(0, (Date.parse(m.event_at) - Date.parse(m.window_start)) / 1000 - 3);
  protected current = computed(() => this.rows().find((m) => m.id === this.playing()) ?? null);

  private known: Set<string> | null = null; // ids seen on the first load
  private fresh = signal<Set<string>>(new Set()); // arrived while the page was open, not looked at yet

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'event.detected' || e.type === 'clip.updated' || e.type === 'events.reconnected') void this.load();
    });
    const refresh = setInterval(() => void this.load(), SAFETY_REFRESH_MS);
    const clock = setInterval(() => this.now.set(Date.now()), 30_000);
    inject(DestroyRef).onDestroy(() => {
      clearInterval(refresh);
      clearInterval(clock);
    });
  }

  async ngOnInit(): Promise<void> {
    const q = this.route.snapshot.queryParamMap;
    this.streamerId.set(q.get('streamer') ?? '');
    this.livestreamId.set(q.get('livestream') ?? '');
    if (this.streamerId() || this.livestreamId()) this.rating.set(''); // "7 momentos ›" must show all 7
    if (q.get('avaliacao') === 'good') this.rating.set('good');
    this.api.ratingReasons().then((r) => this.reasons.set(r), () => undefined); // optional: rating works without
    try {
      this.streamers.set(await this.api.streamers());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
    if (this.rating() === 'unrated') { // nothing left to rate: open on all moments instead of an empty list
      const summary = await this.api.momentsSummary().catch(() => null);
      if (summary && summary.total && !summary.unrated) this.rating.set('');
    }
    await this.load();
  }

  showToClip(): void {
    this.rating.set('good');
    this.toClip.set(true);
    void this.load();
  }

  setRating(value: string): void {
    this.toClip.set(false);
    this.rating.set(value);
    void this.load();
  }

  setSort(value: MomentSort): void {
    if (value === this.sort()) return;
    this.sort.set(value);
    try {
      localStorage.setItem(SORT_KEY, value);
    } catch {
      // storage unavailable: the choice just lasts until the page is closed
    }
    void this.load();
  }

  async load(): Promise<void> {
    try {
      const [rows, summary, categories] = await Promise.all([
        this.api.moments({
          streamerId: this.streamerId() || undefined,
          livestreamId: this.livestreamId() || undefined,
          sort: this.sort(),
          rating: this.rating() || undefined,
          category: this.category() || undefined,
        }),
        this.api.momentsSummary(),
        this.api.momentCategories(),
      ]);
      if (this.known === null) {
        this.known = new Set(rows.map((r) => r.id));
      } else {
        const arrived = rows.filter((r) => !this.known!.has(r.id)).map((r) => r.id);
        if (arrived.length) {
          arrived.forEach((id) => this.known!.add(id));
          this.fresh.update((s) => new Set([...s, ...arrived]));
        }
      }
      // With the player open the list stays put: rated moments must not vanish under it (reloaded on close).
      if (!this.playing()) this.rows.set(rows);
      this.categories.set(categories);
      this.summary.set(summary);
      this.momentsState.unrated.set(summary.unrated);
      this.now.set(Date.now());
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  // ------------------------------------------------------------ player
  open(m: Moment, back = false): void {
    this.seen(m.id);
    const prev = this.playing();
    if (prev && prev !== m.id) {
      this.releaseVideo();
      if (!back) this.history.update((h) => [...h, prev]);
    }
    this.playing.set(m.id);
    const d = this.dialog().nativeElement;
    if (!d.open) d.showModal();
  }

  close(): void {
    this.dialog().nativeElement.close(); // fires (close) -> onClosed()
  }

  onClosed(): void {
    this.askReason.set(null);
    this.releaseVideo();
    this.playing.set(null);
    this.history.set([]);
    void this.load(); // what was rated meanwhile leaves the "Por avaliar" list
  }

  /** Back to the moment watched before this one (e.g. to change a rating given by mistake). */
  openPrevious(): void {
    const h = [...this.history()];
    while (h.length) {
      const id = h.pop()!;
      const m = this.rows().find((r) => r.id === id);
      if (m) {
        this.history.set(h);
        this.open(m, true);
        return;
      }
    }
    this.history.set([]);
  }

  /**
   * Chrome keeps a removed <video>'s download open, and HTTP/1.1 allows only 6 connections per server:
   * a few opened videos used to stall every other request (the page stopped updating until a refresh).
   * Emptying src + load() aborts the download right away.
   */
  private releaseVideo(): void {
    const v = this.video()?.nativeElement;
    if (!v) return;
    v.pause();
    v.removeAttribute('src');
    v.load();
  }

  backdropClose(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) this.close(); // a click on the backdrop, not the content
  }

  nextUnrated(afterId: string | null): Moment | null {
    const list = this.rows();
    const start = afterId ? list.findIndex((m) => m.id === afterId) + 1 : 0;
    const ordered = [...list.slice(start), ...list.slice(0, Math.max(0, start - 1))];
    return ordered.find((m) => m.rating === null && m.has_footage && m.id !== afterId) ?? null;
  }

  openNextUnrated(): void {
    const next = this.nextUnrated(this.playing());
    if (next) this.open(next);
    else this.close();
  }

  protected peakOffset(m: Moment): number {
    return Math.round((new Date(m.event_at).getTime() - new Date(m.window_start).getTime()) / 1000);
  }

  seekPeak(video: HTMLVideoElement, m: Moment): void {
    video.currentTime = Math.max(0, this.peakOffset(m) - 5); // a few seconds of build-up before the peak
    void video.play();
  }

  clearLivestream(): void {
    this.livestreamId.set('');
    void this.router.navigate([], { queryParams: { livestream: null }, queryParamsHandling: 'merge' });
    void this.load();
  }

  shortcut(event: KeyboardEvent): void {
    const m = this.current();
    if (!m || event.ctrlKey || event.metaKey || event.altKey) return;
    const key = event.key.toLowerCase();
    const ask = this.askReason();
    if (ask && /^[1-9]$/.test(key) && this.reasons()[+key - 1]) {
      void this.answerReason(this.reasons()[+key - 1].id);
      event.preventDefault();
      return;
    }
    if (key === 'b') void this.rate(m, 'good', true);
    else if (key === 'm') void this.rate(m, 'bad', true);
    else if (key === 'p') {
      const v = this.video()?.nativeElement;
      if (v) this.seekPeak(v, m);
    } else if (key === 'arrowright' || key === 'n') this.openNextUnrated();
    else if (key === 'arrowleft' || key === 'a') this.openPrevious();
    else return;
    event.preventDefault(); // keep the video element from also reacting (e.g. → seeks 5 s)
  }

  // ------------------------------------------------------------ rating
  protected reasons = signal<RatingReason[]>([]);
  /** The moment just rated 👎 in the player: its reason can still be given while watching the next one. */
  protected askReason = signal<{ id: string; username: string } | null>(null);

  async answerReason(reason: string): Promise<void> {
    const ask = this.askReason();
    this.askReason.set(null);
    const m = ask && this.rows().find((r) => r.id === ask.id);
    if (m) await this.setReason(m, reason);
  }

  async setReason(m: Moment, reason: string | null): Promise<void> {
    try {
      const updated = await this.api.rateMoment(m.id, 'bad', reason);
      this.rows.update((rows) => rows.map((r) => (r.id === m.id ? updated : r)));
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async rate(m: Moment, value: 'good' | 'bad', advance = false): Promise<void> {
    const next = m.rating === value ? null : value; // clicking the active button clears it
    this.seen(m.id);
    try {
      const updated = await this.api.rateMoment(m.id, next);
      this.rows.update((rows) => rows.map((r) => (r.id === m.id ? updated : r)));
      if (!this.playing()) void this.load();
      const summary = await this.api.momentsSummary();
      this.summary.set(summary);
      this.momentsState.unrated.set(summary.unrated);
      this.askReason.set(next === 'bad' && advance ? { id: m.id, username: m.username } : null);
      if (advance && next !== null) this.openNextUnrated();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  // ------------------------------------------------------------ clips
  /** A new clip starts by choosing its format; a failed one is simply tried again as it was. */
  generateClip(m: Moment): void {
    if (m.clip_id) {
      void this.requestClip(m);
      return;
    }
    this.format.set(lastClipFormat());
    this.pickCam.set(null);
    this.picking.set(m);
    this.picker().nativeElement.showModal();
    if (usesCam(this.format().template)) void this.loadPickCam(m);
  }

  protected shown = visibleWidth;
  protected usesFill = usesFill;
  protected usesCam = usesCam;
  protected readonly corners = CAM_CORNERS;
  /** The facecam box a clip of the moment being chosen would use (streamer default or detection). */
  protected pickCam = signal<FacecamView | null>(null);

  private async loadPickCam(m: Moment): Promise<void> {
    try {
      const view = await this.api.momentFacecam(m.id);
      if (this.picking()?.id === m.id) this.pickCam.set(view);
    } catch {
      if (this.picking()?.id === m.id) this.pickCam.set({ box: null, source: 'unavailable', streamer_default: null, detection: null });
    }
  }

  changeFormat(change: Partial<ClipFormat>): void {
    this.format.update((f) => ({ ...f, ...change }));
    const m = this.picking();
    if (change.template && usesCam(change.template) && m && !this.pickCam()) void this.loadPickCam(m);
  }

  closePicker(): void {
    this.picker().nativeElement.close();
  }

  onPickerClosed(): void {
    this.picking.set(null);
  }

  async confirmFormat(m: Moment): Promise<void> {
    rememberClipFormat(this.format());
    if (await this.requestClip(m, this.format())) this.closePicker();
  }

  private async requestClip(m: Moment, format?: ClipFormat): Promise<boolean> {
    this.requesting.update((s) => new Set(s).add(m.id));
    try {
      const clip = await this.api.requestClip(m.id, format);
      this.rows.update((rows) => rows.map((r) => (r.id === m.id ? { ...r, clip_id: clip.id, clip_status: clip.status } : r)));
      this.error.set(null);
      return true;
    } catch (e) {
      this.error.set(errorMessage(e));
      this.closePicker(); // the error is shown on the page, behind this window
      return false;
    } finally {
      this.requesting.update((s) => new Set([...s].filter((id) => id !== m.id)));
    }
  }

  // ------------------------------------------------------------ view helpers
  protected clipLabel = (m: Moment) => (m.clip_status ? CLIP_STATUS_LABEL[m.clip_status] : 'Clip');
  private seen(id: string): void {
    if (this.fresh().has(id)) this.fresh.update((s) => new Set([...s].filter((x) => x !== id)));
  }
  protected isNew = (m: Moment) => this.fresh().has(m.id);
  protected signalList(m: Moment) {
    return Object.entries(m.signals)
      .filter(([name]) => name in SIGNAL_LABEL) // the rest is only recorded (viewer clips, chat details)
      .map(([name, s]) => ({ name, label: SIGNAL_LABEL[name], ...(s as { value: number; z?: number; above_db?: number; score: number }) }));
  }
  protected extras(m: Moment): string {
    const out: string[] = [];
    const clips = m.signals.viewer_clips;
    if (clips?.count) out.push(`🎬 ${clips.count} ${clips.count === 1 ? 'clip' : 'clips'} de espectadores`);
    const chat = m.signals.chat_extra;
    if (chat?.clip_requests) out.push(`${chat.clip_requests} a pedir clip`);
    if (chat?.people) out.push(`${chat.people} pessoas a escrever`);
    return out.join(' · ');
  }
  protected signalTitle(s: { label: string; z?: number; above_db?: number }): string {
    return s.above_db !== undefined ? `${s.label}: ${s.above_db} dB acima do normal` : `${s.label}: z = ${s.z}`;
  }
  protected agreeing(m: Moment): string {
    const all = this.signalList(m);
    return `${all.filter((s) => s.score > ACTIVE_SIGNAL_SCORE).length} de ${all.length} sinais`;
  }
  protected relative = (iso: string) => formatRelative(iso, this.now());
  protected platform = (p: string) => PLATFORM_LABEL[p as keyof typeof PLATFORM_LABEL] ?? p;
  protected typeLabel = (t: string) => TYPE_LABEL[t] ?? t;
  protected statusLabel = (s: string) => STATUS_LABEL[s] ?? s;
  protected pct = (v: number) => `${Math.round(v * 100)}%`;
  protected date = formatDateTime;
}
