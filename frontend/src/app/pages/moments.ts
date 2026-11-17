import { Component, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Api } from '../api';
import { Events } from '../events';
import { Moment, MomentsSummary, Streamer } from '../models';
import { PLATFORM_LABEL, errorMessage, formatDateTime } from '../util';

const TYPE_LABEL: Record<string, string> = {
  combined: 'Vários sinais',
  audio_spike: 'Pico de áudio',
  chat_spike: 'Pico de chat',
  reaction: 'Reações no chat',
};
const SIGNAL_LABEL: Record<string, string> = {
  audio_loudness: 'Áudio',
  chat_rate: 'Chat',
  reaction_rate: 'Reações (emotes e risos)',
};
const STATUS_LABEL: Record<string, string> = {
  DETECTED: 'Detetado',
  PROCESSING: 'A processar',
  READY_FOR_REVIEW: 'Pronto para rever',
  DISCARDED: 'Descartado',
  FAILED: 'Falhou',
};

@Component({
  selector: 'app-moments',
  template: `
    <h1>Momentos</h1>
    <p class="sub">
      Momentos detetados automaticamente nos diretos gravados. Usa o áudio e, nos canais da Twitch com o chat ligado (Integrações), o ritmo do chat e as reações. Cada momento guarda ~{{ 55 }} s de vídeo (40 s antes, 15 s depois do pico).
    </p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    @if (summary(); as s) {
      <ul class="facts">
        <li><b>{{ s.total }}</b> momentos</li>
        <li><b>{{ s.good }}</b> bons{{ s.avg_engagement_good !== null ? ' (pontuação média ' + pct(s.avg_engagement_good) + ')' : '' }}</li>
        <li><b>{{ s.bad }}</b> maus{{ s.avg_engagement_bad !== null ? ' (pontuação média ' + pct(s.avg_engagement_bad) + ')' : '' }}</li>
        <li><b>{{ s.unrated }}</b> por avaliar</li>
      </ul>
      <p class="muted">Avalia os momentos com 👍 / 👎: é com isto que se afinam o limiar e os pesos da deteção.</p>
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
      <table>
        <thead>
          <tr>
            <th>Streamer</th>
            <th>Quando</th>
            <th>Tipo</th>
            <th class="num">Pontuação</th>
            <th class="num">Confiança</th>
            <th>Sinais</th>
            <th>Estado</th>
            <th>Vídeo</th>
            <th>Avaliação</th>
          </tr>
        </thead>
        <tbody>
          @for (m of rows(); track m.id) {
            <tr>
              <td>
                <span class="name">{{ m.username }}</span>
                <div class="muted">{{ platform(m.platform) }}</div>
              </td>
              <td>{{ date(m.event_at) }}</td>
              <td>{{ typeLabel(m.event_type) }}</td>
              <td class="num"><b>{{ pct(m.engagement) }}</b></td>
              <td class="num">{{ pct(m.confidence) }}</td>
              <td class="muted">
                @for (s of signalList(m); track s.name) {
                  <div>{{ s.label }}: {{ pct(s.score) }} <span class="muted">(z {{ s.z }})</span></div>
                }
              </td>
              <td>
                <span class="pill" [class.live]="m.status === 'DETECTED'">{{ statusLabel(m.status) }}</span>
                @if (m.error) {
                  <div class="muted">{{ m.error }}</div>
                }
              </td>
              <td>
                @if (m.has_footage) {
                  @if (playing() === m.id) {
                    <video [src]="'/api/moments/' + m.id + '/footage'" controls autoplay preload="metadata"
                           style="width:min(360px,70vw);border-radius:8px;display:block"></video>
                    <a [href]="'/api/moments/' + m.id + '/footage'" download>Descarregar</a>
                  } @else {
                    <button class="btn small" type="button" (click)="playing.set(m.id)">Ver</button>
                  }
                } @else {
                  <span class="muted">—</span>
                }
              </td>
              <td style="white-space:nowrap">
                <button class="btn small" type="button" [class.primary]="m.rating === 'good'" [attr.aria-pressed]="m.rating === 'good'"
                        title="Bom momento" (click)="rate(m, 'good')">👍 Bom</button>
                <button class="btn small" type="button" [class.danger]="m.rating === 'bad'" [attr.aria-pressed]="m.rating === 'bad'"
                        title="Mau momento" (click)="rate(m, 'bad')">👎 Mau</button>
              </td>
            </tr>
          } @empty {
            <tr>
              <td colspan="9" class="muted">
                {{ loaded() ? 'Ainda não foram detetados momentos. Só são analisados diretos que estão a ser gravados.' : 'A carregar…' }}
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>
  `,
})
export class Moments implements OnInit {
  private api = inject(Api);
  private events = inject(Events);

  protected rows = signal<Moment[]>([]);
  protected streamers = signal<Streamer[]>([]);
  protected streamerId = signal('');
  protected sort = signal<'recent' | 'engagement'>('recent');
  protected playing = signal<string | null>(null);
  protected rating = signal('');
  protected summary = signal<MomentsSummary | null>(null);
  protected loaded = signal(false);
  protected error = signal<string | null>(null);

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'event.detected') void this.load();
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
      this.rows.set(rows);
      this.summary.set(summary);
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  async rate(m: Moment, value: 'good' | 'bad'): Promise<void> {
    const next = m.rating === value ? null : value; // clicking the active button clears it
    try {
      const updated = await this.api.rateMoment(m.id, next);
      this.rows.update((rows) => rows.map((r) => (r.id === m.id ? updated : r)));
      this.summary.set(await this.api.momentsSummary());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  protected signalList(m: Moment) {
    return Object.entries(m.signals).map(([name, s]) => ({ name, label: SIGNAL_LABEL[name] ?? name, ...s }));
  }
  protected platform = (p: string) => PLATFORM_LABEL[p as keyof typeof PLATFORM_LABEL] ?? p;
  protected typeLabel = (t: string) => TYPE_LABEL[t] ?? t;
  protected statusLabel = (s: string) => STATUS_LABEL[s] ?? s;
  protected pct = (v: number) => `${Math.round(v * 100)}%`;
  protected date = formatDateTime;
}
