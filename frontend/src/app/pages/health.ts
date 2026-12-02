import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Api } from '../api';
import { Events } from '../events';
import { Health } from '../models';
import { PLATFORM_LABEL, errorMessage, formatBytes, formatRelative } from '../util';

const STATUS_LABEL: Record<string, string> = {
  ok: 'A funcionar',
  idle: 'Sem streamers',
  error: 'Com erros',
  rate_limited: 'Limite de pedidos atingido',
  unsupported: 'Ainda não suportada',
};
type SimMode = 'ok' | 'error' | 'rate_limited';
const STATUS_TONE: Record<string, string> = { ok: 'ok', idle: '', error: 'bad', rate_limited: 'warn', unsupported: 'warn' };

@Component({
  selector: 'app-health',
  template: `
    <h1>Saúde do sistema</h1>
    <p class="sub">Se o monitor parar, deixas de saber quando alguém entra em direto. Esta página mostra-o.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    @if (h(); as h) {
      @if (!h.monitor.running) {
        <div class="banner" role="alert">
          O monitor não está a correr{{ h.monitor.last_tick_at ? ' (último ciclo ' + relative(h.monitor.last_tick_at) + ')' : '' }}.
          Arranca o worker com <code>python -m app.worker</code> ou <code>docker compose up worker</code>.
        </div>
      }

      <dl class="kv">
        <dt>API</dt>
        <dd>
          <span class="who"><span class="tally" [class.ok]="h.api.ok" [class.bad]="!h.api.ok"></span>
            {{ h.api.ok ? 'Sem erros internos' : h.api.errors + ' erro(s) interno(s)' }}
            <span class="muted">· últimos {{ h.api.window_minutes }} min</span>
          </span>
          @if (h.api.last; as e) {
            <div class="muted">Último: {{ e.method }} {{ e.path }} ({{ e.error }}), {{ relative(e.at) }}</div>
          }
        </dd>

        <dt>Base de dados</dt>
        <dd><span class="who"><span class="tally" [class.ok]="h.database.ok" [class.bad]="!h.database.ok"></span>{{ h.database.ok ? 'Ligada' : 'Sem ligação' }}</span></dd>

        <dt>Redis</dt>
        <dd>
          @if (h.redis.configured) {
            <span class="who"><span class="tally" [class.ok]="h.redis.ok" [class.bad]="!h.redis.ok"></span>{{ h.redis.ok ? 'Ligado' : 'Sem ligação' }}</span>
          } @else {
            <span class="muted">Não configurado (eventos em tempo real só funcionam dentro do mesmo processo)</span>
          }
        </dd>

        <dt>Monitor</dt>
        <dd>
          <span class="who"><span class="tally" [class.ok]="h.monitor.running" [class.bad]="!h.monitor.running"></span>
            {{ h.monitor.running ? 'A correr' : 'Parado' }}
            <span class="muted">· ciclo de {{ h.monitor.interval_seconds }}s · último {{ relative(h.monitor.last_tick_at) }}</span>
          </span>
        </dd>

        <dt>Gravação</dt>
        <dd>
          <span class="who"><span class="tally" [class.ok]="h.recorder.running" [class.bad]="!h.recorder.running"></span>
            {{ h.recorder.running ? 'A correr' : 'Parado' }}
            <span class="muted">· {{ h.recorder.active }} gravações ativas · último {{ relative(h.recorder.last_tick_at) }}</span>
          </span>
          @if (!h.recorder.running) {
            <div class="muted">Arranca o gravador com <code>python -m app.recorder</code> ou <code>docker compose up recorder</code>.</div>
          }
        </dd>

        <dt>Chat da Twitch</dt>
        <dd>
          @if (!h.chat.running) {
            <span class="who"><span class="tally bad"></span>Leitor parado</span>
            <div class="muted">Arranca com <code>python -m app.chat</code> ou <code>docker compose up chat</code>.</div>
          } @else if (!h.chat.account) {
            <span class="who"><span class="tally warn"></span>Por ligar</span>
            <div class="muted">Liga uma conta em Canais e contas › Chat da Twitch.</div>
          } @else {
            <span class="who"><span class="tally" [class.ok]="h.chat.connected"></span>
              {{ h.chat.connected ? 'A ler' : 'Em espera' }}
              <span class="muted">· conta {{ h.chat.account }} · {{ h.chat.channels }} canais</span>
            </span>
            <div class="muted">Só lê o chat de canais da Twitch que estão a ser gravados.</div>
          }
          @if (h.chat.last_error) {
            <div class="muted">{{ h.chat.last_error }}</div>
          }
        </dd>

        <dt>Chat do YouTube</dt>
        <dd>
          @if (!h.chat_youtube.available) {
            <span class="muted">Precisa de YOUTUBE_API_KEY no .env.</span>
          } @else if (!h.chat_youtube.running) {
            <span class="who"><span class="tally bad"></span>Leitor parado</span>
          } @else {
            <span class="who"><span class="tally" [class.ok]="h.chat_youtube.channels > 0 && !h.chat_youtube.paused"
                                     [class.warn]="h.chat_youtube.paused"></span>
              {{ h.chat_youtube.paused ? 'Em pausa' : h.chat_youtube.channels ? 'A ler' : 'Em espera' }}
              <span class="muted">· {{ h.chat_youtube.channels }} canais</span>
            </span>
            <div class="muted">
              Quota de hoje: {{ h.chat_youtube.units_used }} de {{ h.chat_youtube.daily_units }} unidades.
              @if (h.chat_youtube.channels) { Lê a cada {{ h.chat_youtube.poll_seconds }} s; os momentos destes diretos chegam até 2–3 min depois. }
            </div>
          }
          @if (h.chat_youtube.last_error) {
            <div class="muted">{{ h.chat_youtube.last_error }}</div>
          }
        </dd>

        <dt>Gerador de clips</dt>
        <dd>
          <span class="who"><span class="tally" [class.ok]="h.clips.running" [class.bad]="!h.clips.running"></span>
            {{ h.clips.running ? (h.clips.queued ? 'A trabalhar' : 'Em espera') : 'Parado' }}
            <span class="muted">· {{ h.clips.queued }} na fila · {{ h.clips.ready }} por rever</span>
          </span>
          <div class="muted">{{ bytes(h.clips.bytes) }} de {{ bytes(h.clips.limit_bytes) }}</div>
        </dd>

        @if (h.publisher; as p) {
          <dt>Publicação</dt>
          <dd>
            <span class="who"><span class="tally" [class.ok]="p.running" [class.bad]="!p.running"></span>
              {{ p.running ? (p.queued ? 'A enviar' : 'Em espera') : 'Parado' }}
              <span class="muted">· {{ p.queued }} na fila · {{ p.failed }} falharam</span>
            </span>
          </dd>
        }

        <dt>Buffer</dt>
        <dd>
          <div class="meter" [class.hot]="bufferPercent(h) > 85" role="img" [attr.aria-label]="bufferPercent(h) + '% do limite'">
            <i [style.width.%]="bufferPercent(h)"></i>
          </div>
          <div class="muted">
            {{ bytes(h.recorder.buffer_bytes) }} de {{ bytes(h.recorder.buffer_limit_bytes) }} ·
            últimos {{ h.recorder.buffer_seconds / 60 }} min por streamer
          </div>
        </dd>

        <dt>Armazenamento</dt>
        <dd>
          <div class="meter" [class.hot]="h.disk.used_percent > 85" role="img" [attr.aria-label]="h.disk.used_percent + '% usado'">
            <i [style.width.%]="h.disk.used_percent"></i>
          </div>
          <div class="muted">{{ bytes(h.disk.free_bytes) }} livres de {{ bytes(h.disk.total_bytes) }} ({{ h.disk.used_percent }}% usado)</div>
        </dd>
      </dl>

      <h2>Plataformas</h2>
      <div class="scroll">
        <table>
          <thead><tr><th>Plataforma</th><th>Estado</th><th>Streamers</th><th>Último sucesso</th><th>Detalhe</th></tr></thead>
          <tbody>
            @for (p of platforms(h); track p.name) {
              <tr>
                <td class="name">{{ label(p.name) }}</td>
                <td><span class="who"><span class="tally" [class]="tone(p.status)"></span>{{ statusLabel(p.status) }}</span></td>
                <td>{{ p.streamers }}</td>
                <td class="muted">{{ p.last_ok_at ? relative(p.last_ok_at) : '—' }}</td>
                <td class="muted">{{ p.last_error || '—' }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>

      @if (h.simulation_enabled) {
        <h2>Simulação</h2>
        <p class="muted">Útil para ver como o monitor reage a falhas da plataforma simulada.</p>
        <p>
          Modo ativo: <strong>{{ modeLabel[h.simulation_mode ?? 'ok'] }}</strong>
          @if (h.simulation_mode && h.simulation_mode !== 'ok') {
            <span class="muted"> · fica ativo até carregares em “Normal”; entretanto os streamers simulados não mudam de estado.</span>
          }
        </p>
        <div class="actions" style="justify-content:flex-start">
          @for (m of modes; track m) {
            <button class="btn small" type="button" [class.primary]="(h.simulation_mode ?? 'ok') === m"
                    [attr.aria-pressed]="(h.simulation_mode ?? 'ok') === m" (click)="mode(m)">{{ modeButton[m] }}</button>
          }
        </div>
        @if (notice()) {
          <p class="muted" role="status">{{ notice() }}</p>
        }
      }
    }
  `,
})
export class HealthPage implements OnInit {
  private api = inject(Api);
  private events = inject(Events);
  private destroyRef = inject(DestroyRef);
  protected h = signal<Health | null>(null);
  protected error = signal<string | null>(null);
  protected notice = signal<string | null>(null);
  protected modes: SimMode[] = ['ok', 'error', 'rate_limited'];
  protected modeButton: Record<SimMode, string> = { ok: 'Normal', error: 'Simular falha', rate_limited: 'Simular limite de pedidos' };
  protected modeLabel: Record<SimMode, string> = { ok: 'Normal', error: 'Falha simulada', rate_limited: 'Limite de pedidos simulado' };

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'monitor.tick') void this.load();
    });
    const timer = setInterval(() => void this.load(), 15000);
    this.destroyRef.onDestroy(() => clearInterval(timer));
  }

  ngOnInit(): void {
    void this.load();
  }

  async load(): Promise<void> {
    try {
      this.h.set(await this.api.health());
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async mode(m: SimMode): Promise<void> {
    try {
      await this.api.simulatePlatformMode(m);
      const secs = this.h()?.monitor.interval_seconds ?? 60;
      this.notice.set(`Modo “${this.modeLabel[m]}” registado. O monitor aplica-o na próxima verificação (até ${secs} s).`);
      await this.load();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  protected platforms(h: Health) {
    return Object.entries(h.monitor.platforms).map(([name, p]) => ({ name, ...p }));
  }
  protected label = (p: string) => PLATFORM_LABEL[p as keyof typeof PLATFORM_LABEL] ?? p;
  protected statusLabel = (s: string) => STATUS_LABEL[s] ?? s;
  protected tone = (s: string) => `tally ${STATUS_TONE[s] ?? ''}`;
  protected relative = (iso: string | null) => formatRelative(iso);
  protected bytes = formatBytes;
  protected bufferPercent = (h: Health) =>
    h.recorder.buffer_limit_bytes ? Math.min(100, Math.round((100 * h.recorder.buffer_bytes) / h.recorder.buffer_limit_bytes)) : 0;
}
