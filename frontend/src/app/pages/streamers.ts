import { Component, computed, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { Api, StreamerPatch } from '../api';
import { Events } from '../events';
import { Permission, Platform, Streamer } from '../models';
import { PLATFORM_LABEL, errorMessage, formatDateTime, formatRelative } from '../util';

@Component({
  selector: 'app-streamers',
  imports: [RouterLink],
  template: `
    <h1>Streamers</h1>
    <p class="sub">
      Escolhe quem monitorizar. A gravação só pode ser ligada para streamers que te deram permissão para fazer clips.
    </p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }
    @if (notice()) {
      <p class="muted" role="status">{{ notice() }}</p>
    }

    <div class="pause-bar" [class.paused]="paused()">
      <label class="format-switch">
        <input class="switch" type="checkbox" role="switch" [checked]="!paused()" [disabled]="pausing()"
               (change)="setPaused(!$any($event.target).checked)" />
        <b>{{ paused() ? 'Gravações em pausa' : 'Gravações ativas' }}</b>
      </label>
      <span class="muted">
        @if (paused()) {
          Desde {{ since() }}. Ao retomar, voltam a gravar os mesmos streamers. A monitorização continua.
        } @else if (recording() === 0) {
          <span class="warn-text">Nenhum streamer tem «Gravar» ligado: nada é gravado e não há momentos novos.</span>
          Liga «Gravar» nos streamers com permissão concedida.
        } @else {
          {{ recording() }} {{ recording() === 1 ? 'streamer com gravação ligada' : 'streamers com gravação ligada' }}.
          Desliga para parar todas as gravações sem mudar as escolhas de cada streamer.
        }
      </span>
    </div>

    <form class="add-form" (submit)="add($event, platform.value, username.value); username.value = ''">
      <label class="field">
        <span>Plataforma</span>
        <select #platform name="platform">
          <option value="twitch">Twitch</option>
          <option value="kick">Kick</option>
          <option value="youtube">YouTube</option>
          @if (simulation()) {
            <option value="simulated">Simulada (desenvolvimento)</option>
          }
        </select>
      </label>
      <label class="field">
        <span>Nome de utilizador</span>
        <input #username type="text" name="username" required maxlength="51" placeholder="ex.: ninja" autocomplete="off" />
      </label>
      <button class="btn primary" type="submit" [disabled]="busy()">Adicionar streamer</button>
    </form>

    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>Streamer</th>
            <th>Agora</th>
            <th>Momentos detetados</th>
            <th>Última vez em direto</th>
            <th>Monitorizar</th>
            <th>Permissão de clips</th>
            <th>Gravar</th>
            <th><span class="visually-hidden">Ações</span></th>
          </tr>
        </thead>
        <tbody>
          @for (s of streamers(); track s.id) {
            <tr>
              <td>
                <div class="who">
                  <span class="tally" [class.on]="s.is_live" aria-hidden="true"></span>
                  <div>
                    <a class="name" [href]="s.stream_url" target="_blank" rel="noopener noreferrer">{{ s.display_name || s.username }}</a>
                    <div class="muted">{{ label(s.platform) }}{{ s.display_name ? ' · ' + s.username : '' }}</div>
                    @if (s.discovered_via) {
                      <div class="muted subline">via tema <a routerLink="/temas">{{ s.discovered_via }}</a></div>
                    }
                  </div>
                </div>
              </td>
              <td>
                @if (s.is_live) {
                  <span class="pill live">Em direto</span>
                  @if (s.current_viewers !== null) {
                    <div class="viewers" [title]="s.current_viewers + ' pessoas a ver neste momento'">
                      <span aria-hidden="true">👁</span>&nbsp;<b>{{ viewers(s.current_viewers) }}</b> a ver
                    </div>
                  }
                } @else if (!s.monitoring_enabled) {
                  <span class="pill">Monitorização desligada</span>
                } @else if (!s.monitoring_supported) {
                  <span class="pill warn" title="A integração real desta plataforma ainda não foi implementada">Sem suporte ainda</span>
                } @else {
                  <span class="pill">Offline</span>
                }
              </td>
              <td>
                @if (s.moments.total) {
                  <a [routerLink]="['/momentos']" [queryParams]="{ streamer: s.id }">
                    {{ s.moments.total }} {{ s.moments.total === 1 ? 'momento' : 'momentos' }} ›</a>
                  <div class="muted subline">{{ ratingSummary(s) }}</div>
                } @else {
                  <span class="muted">Nenhum ainda</span>
                }
              </td>
              <td class="muted">{{ relative(s.last_live_at) }}</td>
              <td>
                <input class="switch" type="checkbox" role="switch" [checked]="s.monitoring_enabled"
                  [attr.aria-label]="'Monitorizar ' + s.username"
                  (change)="patch(s, { monitoring_enabled: $any($event.target).checked })" />
              </td>
              <td>
                <select [value]="s.permission_status" [attr.aria-label]="'Permissão de ' + s.username"
                  (change)="patch(s, { permission_status: $any($event.target).value })">
                  <option value="UNKNOWN">Por confirmar</option>
                  <option value="GRANTED">Concedida</option>
                  <option value="DENIED">Negada</option>
                </select>
              </td>
              <td>
                <input class="switch" type="checkbox" role="switch" [checked]="s.recording_enabled"
                  [disabled]="s.permission_status !== 'GRANTED'"
                  [attr.title]="s.permission_status !== 'GRANTED' ? 'Requer permissão concedida' : null"
                  [attr.aria-label]="'Gravar ' + s.username"
                  (change)="patch(s, { recording_enabled: $any($event.target).checked })" />
                @if (s.is_live && s.recording_status) {
                  <div class="rec-state" [class.warn]="s.recording_status === 'FAILED'" [class.on]="s.recording_status === 'RECORDING'">
                    {{ recState[s.recording_status] }}
                  </div>
                }
              </td>
              <td>
                <div class="actions">
                  @if (s.platform === 'simulated' && simulation()) {
                    <button class="btn small" type="button" (click)="simulate(s, !s.is_live)">
                      {{ s.is_live ? 'Terminar direto' : 'Pôr em direto' }}
                    </button>
                  }
                  <button class="btn small" type="button" (click)="openEdit(s)">Editar</button>
                  <button class="btn small quiet" type="button" (click)="remove(s)">Remover</button>
                </div>
              </td>
            </tr>
          } @empty {
            <tr><td colspan="8" class="muted">{{ loaded() ? 'Ainda não adicionaste nenhum streamer.' : 'A carregar…' }}</td></tr>
          }
        </tbody>
      </table>
    </div>

    <dialog #dlg (close)="editing.set(null)">
      @if (editing(); as e) {
        <form method="dialog" (submit)="saveEdit($event, name.value, pid.value)">
          <h2 style="margin:0">Editar {{ e.username }}</h2>
          <label class="field">
            <span>Nome a mostrar</span>
            <input #name type="text" maxlength="100" [value]="e.display_name ?? ''" />
          </label>
          <label class="field">
            <span>ID na plataforma (opcional)</span>
            <input #pid type="text" maxlength="64" [value]="e.platform_user_id ?? ''" />
          </label>
          <menu>
            <button class="btn" type="button" (click)="dlg.close()">Cancelar</button>
            <button class="btn primary" type="submit">Guardar</button>
          </menu>
        </form>
      }
    </dialog>
  `,
  styles: `.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }`,
})
export class Streamers implements OnInit {
  protected recState: Record<string, string> = {
    RECORDING: '● A gravar', RECONNECTING: 'A religar…', FAILED: 'Falhou', STOPPED: 'Parada',
  };
  protected ratingSummary(s: Streamer): string {
    const { total, good, bad } = s.moments;
    const unrated = total - good - bad;
    const parts = [];
    if (good) parts.push(`👍 ${good}`);
    if (bad) parts.push(`👎 ${bad}`);
    if (unrated) parts.push(`${unrated} por avaliar`);
    return parts.join(' · ');
  }
  protected viewers = (n: number) => n.toLocaleString('pt-PT');
  private api = inject(Api);
  private events = inject(Events);

  protected streamers = signal<Streamer[]>([]);
  protected recording = computed(() => this.streamers().filter((st) => st.recording_enabled).length);
  protected error = signal<string | null>(null);
  protected notice = signal<string | null>(null);
  protected loaded = signal(false);
  protected busy = signal(false);
  protected simulation = signal(false);
  protected paused = signal(false);
  protected pausing = signal(false);
  private pausedSince = signal<string | null>(null);
  protected since = () => formatDateTime(this.pausedSince());
  protected editing = signal<Streamer | null>(null);

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type !== 'monitor.tick') void this.load();
    });
  }

  ngOnInit(): void {
    void this.load();
    this.api.health().then((h) => this.simulation.set(h.simulation_enabled)).catch(() => {});
  }

  protected label = (p: Platform) => PLATFORM_LABEL[p];
  protected relative = (iso: string | null) => formatRelative(iso);

  async setPaused(paused: boolean): Promise<void> {
    this.pausing.set(true);
    try {
      const pause = await this.api.setRecordingPause(paused);
      this.paused.set(pause.paused);
      this.pausedSince.set(pause.since);
      this.notice.set(paused ? 'Gravações em pausa. Param dentro de segundos.' : 'Gravações retomadas.');
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.pausing.set(false);
    }
  }

  async load(): Promise<void> {
    try {
      this.streamers.set(await this.api.streamers());
      const pause = await this.api.recordingPause();
      this.paused.set(pause.paused);
      this.pausedSince.set(pause.since);
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  async add(event: Event, platform: string, username: string): Promise<void> {
    event.preventDefault();
    this.busy.set(true);
    try {
      await this.api.createStreamer(platform as Platform, username);
      this.error.set(null);
      await this.load();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }

  async patch(s: Streamer, change: StreamerPatch): Promise<void> {
    try {
      const updated = await this.api.updateStreamer(s.id, change);
      this.streamers.update((list) => list.map((x) => (x.id === s.id ? updated : x)));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
      await this.load(); // put the controls back to the server state
    }
  }

  async remove(s: Streamer): Promise<void> {
    if (!confirm(`Remover ${s.display_name || s.username}? O histórico de diretos deste streamer também é apagado.`)) return;
    try {
      await this.api.deleteStreamer(s.id);
      this.streamers.update((list) => list.filter((x) => x.id !== s.id));
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async simulate(s: Streamer, live: boolean): Promise<void> {
    try {
      await this.api.simulateLive(s.id, live, live ? 'Direto simulado' : undefined);
      this.error.set(null);
      this.notice.set(
        `${live ? 'Início' : 'Fim'} de direto simulado registado para ${s.username}. ` +
          'O monitor deteta-o na próxima verificação (até 1 minuto, conforme MONITOR_INTERVAL_SECONDS).',
      );
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  protected openEdit(s: Streamer): void {
    this.editing.set(s);
    queueMicrotask(() => document.querySelector('dialog')?.showModal());
  }

  protected async saveEdit(event: Event, name: string, pid: string): Promise<void> {
    const s = this.editing();
    if (!s) return;
    await this.patch(s, { display_name: name.trim() || null, platform_user_id: pid.trim() || null });
  }
}
