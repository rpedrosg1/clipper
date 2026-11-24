import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { Events } from '../events';
import { AuditEntry, Moment, Overview as OverviewData } from '../models';
import { PLATFORM_LABEL, RECORDING_LABEL, errorMessage, formatDuration, formatRelative } from '../util';

const MOMENT_TYPE: Record<string, string> = {
  combined: 'vários sinais',
  audio_spike: 'pico de áudio',
  chat_spike: 'pico de chat',
  reaction: 'reações no chat',
};

const FIELD_LABEL: Record<string, string> = {
  monitoring_enabled: 'monitorização',
  recording_enabled: 'gravação',
  permission_status: 'permissão',
  display_name: 'nome',
  platform_user_id: 'ID da plataforma',
};

@Component({
  selector: 'app-overview',
  imports: [RouterLink],
  template: `
    <h1>Visão geral</h1>
    <p class="sub">Quem está em direto agora e o que aconteceu entretanto.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    <h2 style="margin-top:0">Em direto</h2>
    <section class="board" aria-live="polite">
      @for (s of data()?.live_now ?? []; track s.streamer_id) {
        <div class="board-row">
          <span class="tally on" aria-hidden="true"></span>
          <a class="board-name" [href]="s.stream_url" target="_blank" rel="noopener noreferrer">{{ s.username }}</a>
          <span class="board-time" [attr.aria-label]="'Em direto há ' + elapsed(s.started_at)">{{ elapsed(s.started_at) }}</span>
          <span class="board-title">
            @if (s.recording_status) {
              <span class="pill" [class.live]="s.recording_status === 'RECORDING'">{{ recLabel[s.recording_status] }}</span>
            }
            {{ platform(s.platform) }}{{ s.title ? ' · ' + s.title : '' }}
          </span>
        </div>
      } @empty {
        <div class="board-empty">
          @if (loaded()) {
            @if ((data()?.monitored_streamers ?? 0) === 0) {
              Ninguém está a ser monitorizado. <a routerLink="/streamers">Adiciona um streamer</a> para começar.
            } @else {
              Ninguém em direto. A monitorizar {{ data()?.monitored_streamers }} streamers.
            }
          } @else {
            A carregar…
          }
        </div>
      }
    </section>

    @if (data(); as d) {
      <ul class="facts">
        <li><b>{{ d.tracked_streamers }}</b> streamers</li>
        <li><b>{{ d.monitored_streamers }}</b> monitorizados</li>
        <li><b>{{ d.live_streamers }}</b> em direto</li>
        <li><b>{{ d.active_recordings }}</b> a gravar</li>
      </ul>
    }

    <h2>Momentos recentes</h2>
    <ul class="feed">
      @for (m of moments(); track m.id) {
        <li>
          <time [attr.datetime]="m.event_at">{{ relative(m.event_at) }}</time>
          <span>
            <b>{{ m.username }}</b> · {{ momentType(m.event_type) }} · {{ pct(m.engagement) }}
            @if (m.rating === 'good') { · 👍 } @else if (m.rating === 'bad') { · 👎 }
          </span>
        </li>
      } @empty {
        <li class="muted">Ainda sem momentos. Aparecem quando um direto gravado tem um pico de chat, reações ou som.</li>
      }
    </ul>
    <p><a routerLink="/momentos">Ver e avaliar todos os momentos ›</a></p>

    <h2>Atividade recente</h2>
    <ul class="feed">
      @for (a of activity(); track a.id) {
        <li>
          <time [attr.datetime]="a.at">{{ relative(a.at) }}</time>
          <span>{{ describe(a) }}</span>
        </li>
      } @empty {
        <li class="muted">Ainda sem atividade.</li>
      }
    </ul>
  `,
})
export class Overview implements OnInit {
  private api = inject(Api);
  private events = inject(Events);
  private destroyRef = inject(DestroyRef);

  protected data = signal<OverviewData | null>(null);
  protected activity = signal<AuditEntry[]>([]);
  protected moments = signal<Moment[]>([]);
  protected error = signal<string | null>(null);
  protected recLabel = RECORDING_LABEL;
  protected loaded = signal(false);

  private now = signal(Date.now());
  private skew = 0; // server clock minus browser clock, so timers are right even with a wrong local clock

  protected elapsedMap = computed(() => this.now());

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type !== 'monitor.tick') void this.load();
    });
    const timer = setInterval(() => this.now.set(Date.now()), 1000);
    this.destroyRef.onDestroy(() => clearInterval(timer));
  }

  ngOnInit(): void {
    void this.load();
  }

  async load(): Promise<void> {
    try {
      const [overview, activity, moments] = await Promise.all([
        this.api.overview(),
        this.api.audit(12),
        this.api.moments({ sort: 'recent' }),
      ]);
      this.moments.set(moments.slice(0, 5));
      this.skew = new Date(overview.server_time).getTime() - Date.now();
      this.data.set(overview);
      this.activity.set(activity);
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  protected platform = (p: keyof typeof PLATFORM_LABEL) => PLATFORM_LABEL[p];
  protected pct = (v: number) => `${Math.round(v * 100)}%`;
  protected momentType = (t: string) => MOMENT_TYPE[t] ?? t;
  protected relative = (iso: string) => formatRelative(iso, this.now());

  protected elapsed(startedAt: string): string {
    return formatDuration((this.elapsedMap() + this.skew - new Date(startedAt).getTime()) / 1000);
  }

  protected describe(a: AuditEntry): string {
    const d = a.details ?? {};
    const who = d['username'] ? `${d['username']} (${PLATFORM_LABEL[d['platform'] as keyof typeof PLATFORM_LABEL] ?? d['platform']})` : '';
    switch (a.action) {
      case 'stream.started': return `${who} entrou em direto`;
      case 'stream.ended':
        return d['reason'] === 'monitoring_disabled'
          ? `${who} deixou de ser monitorizado durante o direto`
          : `${who} terminou o direto`;
      case 'streamer.created': return `Streamer ${who} adicionado`;
      case 'streamer.deleted': return `Streamer ${who} removido`;
      case 'streamer.updated': {
        const fields = Object.keys(d).map((k) => FIELD_LABEL[k] ?? k).join(', ');
        return `Streamer atualizado: ${fields}`;
      }
      case 'auth.login': return 'Sessão iniciada';
      case 'auth.login_failed': return 'Tentativa de início de sessão falhada';
      case 'discord.test': return d['ok'] ? 'Mensagem de teste enviada ao Discord' : 'Falha ao enviar mensagem de teste ao Discord';
      case 'simulation.set': return d['live'] ? 'Simulação: streamer posto em direto' : 'Simulação: streamer terminou o direto';
      case 'simulation.platform_mode': return `Simulação: plataforma em modo "${d['mode']}"`;
      case 'topic.created': return `Tema seguido: ${d['name']}`;
      case 'topic.deleted': return `Tema removido: ${d['name']}`;
      case 'topic.updated': return `Tema alterado: ${d['name']}`;
      case 'topic.followed': return `${d['username']} adicionado a partir do tema ${d['topic']}${d['record'] ? ' (a gravar)' : ''}`;
      case 'topic.auto_added': return `${d['username']} adicionado automaticamente (top de ${d['topic']})`;
      case 'recording.started': return 'Gravação iniciada';
      case 'recording.stopped':
        return d['reason'] === 'stream_ended' ? 'Gravação terminada (fim do direto)'
          : d['reason'] === 'recording_disabled' ? 'Gravação parada (gravação desligada ou permissão retirada)'
          : d['reason'] === 'paused' ? 'Gravação parada (gravações em pausa)'
          : 'Gravação parada';
      case 'recording.paused': return 'Gravações postas em pausa';
      case 'recording.resumed': return 'Gravações retomadas';
      case 'recording.failed': return `A gravação falhou${d['error'] ? ': ' + d['error'] : ''}`;
      case 'moment.rated':
        return d['rating'] === 'good' ? 'Momento avaliado como bom' : d['rating'] === 'bad' ? 'Momento avaliado como mau' : 'Avaliação de momento removida';
      case 'moment.delete': return `Momento apagado${d['reason'] ? ' (' + d['reason'] + ')' : ''}`;
      case 'clip.requested': return `Clip ${d['again'] ? 'gerado de novo' : 'pedido'}${d['streamer'] ? ' (' + d['streamer'] + ')' : ''}`;
      case 'clip.reviewed':
        return d['status'] === 'APPROVED' ? 'Clip aprovado' : d['status'] === 'REJECTED' ? 'Clip rejeitado' : 'Clip de volta a rever';
      case 'clip.deleted': return 'Clip apagado';
      case 'integration.twitch_chat.connect_started': return 'Ligação do chat da Twitch iniciada';
      case 'integration.twitch_chat.connected': return `Chat da Twitch ligado${d['login'] ? ' (' + d['login'] + ')' : ''}`;
      case 'integration.twitch_chat.disconnected': return 'Chat da Twitch desligado';
      default: return a.action;
    }
  }
}
