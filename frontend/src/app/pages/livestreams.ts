import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { Events } from '../events';
import { Livestream, Streamer } from '../models';
import { PLATFORM_LABEL, RECORDING_LABEL, errorMessage, formatDateTime, formatDuration } from '../util';

const REASON: Record<string, string> = {
  offline: 'Terminou',
  monitoring_disabled: 'Monitorização desligada',
};

@Component({
  selector: 'app-livestreams',
  imports: [RouterLink],
  template: `
    <h1>Diretos</h1>
    <p class="sub">Histórico dos diretos detetados. Os que ainda decorrem aparecem primeiro com o tempo a correr.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    <div class="add-form" style="padding-top:0">
      <label class="field">
        <span>Streamer</span>
        <select (change)="filter.set($any($event.target).value); load()">
          <option value="">Todos</option>
          @for (s of streamers(); track s.id) {
            <option [value]="s.id">{{ s.display_name || s.username }} ({{ platform(s.platform) }})</option>
          }
        </select>
      </label>
    </div>

    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>Streamer</th>
            <th>Título</th>
            <th>Início</th>
            <th class="num">Duração</th>
            <th>Estado</th>
            <th>Gravação</th>
            <th>Momentos</th>
          </tr>
        </thead>
        <tbody>
          @for (l of rows(); track l.id) {
            <tr>
              <td>
                <div class="who">
                  <span class="tally" [class.on]="!l.ended_at" aria-hidden="true"></span>
                  <div>
                    <span class="name">{{ l.username }}</span>
                    <div class="muted">{{ platform(l.platform) }}</div>
                  </div>
                </div>
              </td>
              <td>{{ l.title || '—' }}</td>
              <td>{{ date(l.started_at) }}</td>
              <td class="num">{{ duration(l) }}</td>
              <td>
                @if (!l.ended_at) {
                  <span class="pill live">Em direto</span>
                } @else {
                  <span class="pill">{{ reason(l.ended_reason) }}</span>
                }
              </td>
              <td>
                @if (l.recording_status) {
                  <span class="pill" [class.live]="l.recording_status === 'RECORDING'" [attr.title]="l.recording_error">{{ recLabel[l.recording_status] }}</span>
                  @if (l.recording_error && l.recording_status !== 'STOPPED') {
                    <div class="muted">{{ l.recording_error }}</div>
                  }
                } @else {
                  <span class="muted">—</span>
                }
              </td>
              <td>
                @if (l.moments) {
                  <a [routerLink]="['/momentos']" [queryParams]="{ livestream: l.id }">{{ l.moments }} momento{{ l.moments === 1 ? '' : 's' }} ›</a>
                } @else {
                  <span class="muted">—</span>
                }
              </td>
            </tr>
          } @empty {
            <tr><td colspan="7" class="muted">{{ loaded() ? 'Ainda não foram detetados diretos.' : 'A carregar…' }}</td></tr>
          }
        </tbody>
      </table>
    </div>
  `,
})
export class Livestreams implements OnInit {
  protected recLabel = RECORDING_LABEL;
  private api = inject(Api);
  private events = inject(Events);
  private destroyRef = inject(DestroyRef);

  protected rows = signal<Livestream[]>([]);
  protected streamers = signal<Streamer[]>([]);
  protected filter = signal('');
  protected error = signal<string | null>(null);
  protected loaded = signal(false);
  private now = signal(Date.now());

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type !== 'monitor.tick') void this.load();
    });
    const timer = setInterval(() => this.now.set(Date.now()), 1000);
    this.destroyRef.onDestroy(() => clearInterval(timer));
  }

  ngOnInit(): void {
    void this.load();
    this.api.streamers().then((s) => this.streamers.set(s)).catch(() => {});
  }

  protected platform = (p: keyof typeof PLATFORM_LABEL) => PLATFORM_LABEL[p];
  protected date = formatDateTime;
  protected reason = (r: string | null) => (r && REASON[r]) || 'Terminou';

  protected duration(l: Livestream): string {
    if (l.ended_at) return formatDuration(l.duration_seconds);
    return formatDuration((this.now() - new Date(l.started_at).getTime()) / 1000);
  }

  async load(): Promise<void> {
    try {
      this.rows.set(await this.api.livestreams({ streamerId: this.filter() || undefined }));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }
}
