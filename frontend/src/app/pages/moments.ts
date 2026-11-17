import { Component, DestroyRef, ElementRef, OnInit, computed, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Api } from '../api';
import { Events } from '../events';
import { Moment, MomentsSummary, Streamer } from '../models';
import { MomentsState } from '../moments-state';
import { PLATFORM_LABEL, errorMessage, formatDateTime, formatRelative } from '../util';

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
const SAFETY_REFRESH_MS = 30_000; // in case a real-time event was missed

@Component({
  selector: 'app-moments',
  template: `
    <h1>Momentos</h1>
    <p class="sub">
      Momentos detetados nos diretos gravados, a partir do áudio e (na Twitch, com o chat ligado) do ritmo do chat e das
      reações. Cada um guarda ~55 s de vídeo: 40 s antes e 15 s depois do pico. A lista atualiza-se sozinha.
    </p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    @if (summary(); as s) {
      <ul class="facts">
        <li><b>{{ s.total }}</b> momentos</li>
        <li><b>{{ s.unrated }}</b> por avaliar</li>
        <li><b>{{ s.good }}</b> bons{{ s.avg_engagement_good !== null ? ' · média ' + pct(s.avg_engagement_good) : '' }}</li>
        <li><b>{{ s.bad }}</b> maus{{ s.avg_engagement_bad !== null ? ' · média ' + pct(s.avg_engagement_bad) : '' }}</li>
      </ul>
      @if (s.unrated > 0) {
        <p>
          <button class="btn primary" type="button" (click)="openNextUnrated()" [disabled]="!nextUnrated(null)">
            ▶ Avaliar os que faltam
          </button>
          <span class="muted"> · 👍 / 👎 afinam o limiar e os pesos da deteção.</span>
        </p>
      }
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
        <span>Avaliação</span>
        <select (change)="rating.set($any($event.target).value); load()">
          <option value="">Todas</option>
          <option value="unrated">Por avaliar</option>
          <option value="good">Bons</option>
          <option value="bad">Maus</option>
        </select>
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
      <table class="moments-table">
        <thead>
          <tr>
            <th>Streamer</th>
            <th>Quando</th>
            <th>Tipo</th>
            <th class="num">Pontuação</th>
            <th>Sinais</th>
            <th>Vídeo</th>
            <th>Avaliação</th>
          </tr>
        </thead>
        <tbody>
          @for (m of rows(); track m.id) {
            <tr [class.fresh]="isNew(m)">
              <td>
                <span class="name">{{ m.username }}</span>
                @if (isNew(m)) {
                  <span class="pill live">Novo</span>
                }
                <div class="muted">{{ platform(m.platform) }}</div>
              </td>
              <td class="m-when" [attr.title]="date(m.event_at)">{{ relative(m.event_at) }}</td>
              <td>
                {{ typeLabel(m.event_type) }}
                @if (m.status !== 'DETECTED') {
                  <div><span class="pill">{{ statusLabel(m.status) }}</span></div>
                }
                @if (m.error) {
                  <div class="muted">{{ m.error }}</div>
                }
              </td>
              <td class="num m-score">
                <b>{{ pct(m.engagement) }}</b>
                <div class="muted" title="Confiança: quantos sinais concordam">conf. {{ pct(m.confidence) }}</div>
              </td>
              <td class="m-signals">
                @for (s of signalList(m); track s.name) {
                  <div class="sig" [attr.title]="s.label + ': z = ' + s.z">
                    <span class="sig-name">{{ s.label }}</span>
                    <span class="meter sig-meter"><i [style.width.%]="s.score * 100"></i></span>
                  </div>
                }
              </td>
              <td class="m-video">
                @if (m.has_footage) {
                  <button class="btn small" type="button" (click)="open(m)">▶ Ver</button>
                } @else {
                  <span class="muted">—</span>
                }
              </td>
              <td class="m-rate" style="white-space:nowrap">
                <button class="btn small" type="button" [class.primary]="m.rating === 'good'" [attr.aria-pressed]="m.rating === 'good'"
                        title="Bom momento" (click)="rate(m, 'good')">👍</button>
                <button class="btn small" type="button" [class.danger]="m.rating === 'bad'" [attr.aria-pressed]="m.rating === 'bad'"
                        title="Mau momento" (click)="rate(m, 'bad')">👎</button>
              </td>
            </tr>
          } @empty {
            <tr>
              <td colspan="7" class="muted">
                {{ loaded() ? 'Ainda não há momentos. Só são analisados diretos que estão a ser gravados.' : 'A carregar…' }}
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>

    <dialog #player class="player" (close)="playing.set(null)" (click)="backdropClose($event)" aria-labelledby="player-title">
      @if (current(); as m) {
        <header class="player-head">
          <div>
            <h2 id="player-title" style="margin:0">{{ m.username }} · {{ typeLabel(m.event_type) }}</h2>
            <div class="muted">{{ date(m.event_at) }} · pontuação {{ pct(m.engagement) }}</div>
          </div>
          <button class="btn small" type="button" (click)="close()" aria-label="Fechar">✕ Fechar</button>
        </header>
        <video #video [src]="'/api/moments/' + m.id + '/footage'" controls autoplay preload="metadata" class="player-video"></video>
        <div class="player-actions">
          <button class="btn" type="button" [class.primary]="m.rating === 'good'" [attr.aria-pressed]="m.rating === 'good'"
                  (click)="rate(m, 'good', true)">👍 Bom</button>
          <button class="btn" type="button" [class.danger]="m.rating === 'bad'" [attr.aria-pressed]="m.rating === 'bad'"
                  (click)="rate(m, 'bad', true)">👎 Mau</button>
          <button class="btn small" type="button" (click)="seekPeak(video, m)" title="O pico está a {{ peakOffset(m) }} s do início">
            ⏩ Ir para o pico
          </button>
          <span class="spacer"></span>
          <a class="btn small" [href]="'/api/moments/' + m.id + '/footage'" download>Descarregar</a>
          <button class="btn small" type="button" (click)="openNextUnrated()" [disabled]="!nextUnrated(m.id)">
            Seguinte por avaliar ›
          </button>
        </div>
        <p class="muted" style="margin:0">Esc ou clique fora da janela para fechar. Avaliar passa ao seguinte automaticamente.</p>
      }
    </dialog>
  `,
})
export class Moments implements OnInit {
  private api = inject(Api);
  private events = inject(Events);
  private momentsState = inject(MomentsState);
  private dialog = viewChild.required<ElementRef<HTMLDialogElement>>('player');

  protected rows = signal<Moment[]>([]);
  protected streamers = signal<Streamer[]>([]);
  protected streamerId = signal('');
  protected sort = signal<'recent' | 'engagement'>('recent');
  protected rating = signal('');
  protected summary = signal<MomentsSummary | null>(null);
  protected playing = signal<string | null>(null);
  protected loaded = signal(false);
  protected error = signal<string | null>(null);
  protected now = signal(Date.now());
  protected current = computed(() => this.rows().find((m) => m.id === this.playing()) ?? null);

  private known: Set<string> | null = null; // ids seen on the first load
  private fresh = signal<Set<string>>(new Set()); // arrived while the page was open, not looked at yet

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'event.detected' || e.type === 'events.reconnected') void this.load();
    });
    const refresh = setInterval(() => void this.load(), SAFETY_REFRESH_MS);
    const clock = setInterval(() => this.now.set(Date.now()), 30_000);
    inject(DestroyRef).onDestroy(() => {
      clearInterval(refresh);
      clearInterval(clock);
    });
  }

  async ngOnInit(): Promise<void> {
    try {
      this.streamers.set(await this.api.streamers());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
    await this.load();
  }

  async load(): Promise<void> {
    try {
      const [rows, summary] = await Promise.all([
        this.api.moments({ streamerId: this.streamerId() || undefined, sort: this.sort(), rating: this.rating() || undefined }),
        this.api.momentsSummary(),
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
      this.rows.set(rows);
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
  open(m: Moment): void {
    this.seen(m.id);
    this.playing.set(m.id);
    const d = this.dialog().nativeElement;
    if (!d.open) d.showModal();
  }

  close(): void {
    this.dialog().nativeElement.close(); // (close) clears `playing`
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

  // ------------------------------------------------------------ rating
  async rate(m: Moment, value: 'good' | 'bad', advance = false): Promise<void> {
    const next = m.rating === value ? null : value; // clicking the active button clears it
    this.seen(m.id);
    try {
      const updated = await this.api.rateMoment(m.id, next);
      this.rows.update((rows) => rows.map((r) => (r.id === m.id ? updated : r)));
      const summary = await this.api.momentsSummary();
      this.summary.set(summary);
      this.momentsState.unrated.set(summary.unrated);
      if (advance && next !== null) this.openNextUnrated();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  // ------------------------------------------------------------ view helpers
  private seen(id: string): void {
    if (this.fresh().has(id)) this.fresh.update((s) => new Set([...s].filter((x) => x !== id)));
  }
  protected isNew = (m: Moment) => this.fresh().has(m.id);
  protected signalList(m: Moment) {
    return Object.entries(m.signals).map(([name, s]) => ({ name, label: SIGNAL_LABEL[name] ?? name, ...s }));
  }
  protected relative = (iso: string) => formatRelative(iso, this.now());
  protected platform = (p: string) => PLATFORM_LABEL[p as keyof typeof PLATFORM_LABEL] ?? p;
  protected typeLabel = (t: string) => TYPE_LABEL[t] ?? t;
  protected statusLabel = (s: string) => STATUS_LABEL[s] ?? s;
  protected pct = (v: number) => `${Math.round(v * 100)}%`;
  protected date = formatDateTime;
}
