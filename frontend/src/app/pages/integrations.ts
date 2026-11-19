import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { Api } from '../api';
import { Integrations, TwitchChatStart, TwitchChatStatus } from '../models';
import { PLATFORM_LABEL, errorMessage } from '../util';

@Component({
  selector: 'app-integrations',
  template: `
    <h1>Integrações</h1>
    <p class="sub">O que cada plataforma já consegue fazer. Funcionalidades por implementar aparecem como indisponíveis em vez de fingirem funcionar.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    <h2 style="margin-top:0">Plataformas</h2>
    <div class="scroll">
      <table>
        <thead>
          <tr><th>Plataforma</th><th>Monitorização</th><th>Gravação</th><th>Chat</th><th>Nota</th></tr>
        </thead>
        <tbody>
          @for (p of data()?.platforms ?? []; track p.platform) {
            <tr>
              <td class="name">{{ label(p.platform) }}</td>
              <td>{{ p.monitoring ? 'Disponível' : 'Indisponível' }}</td>
              <td>{{ p.recording ? 'Disponível' : 'Indisponível' }}</td>
              <td>
                @if (!p.chat) {
                  Indisponível
                } @else if (p.chat_connected === false) {
                  <span class="who"><span class="tally warn"></span>Por ligar</span>
                } @else {
                  <span class="who"><span class="tally ok"></span>Ligado</span>
                }
              </td>
              <td class="muted">{{ p.note || '—' }}</td>
            </tr>
          }
        </tbody>
      </table>
    </div>

    <h2>Chat da Twitch</h2>
    <p class="muted">
      Para detetar momentos pelo chat, a Twitch exige autorização de uma conta tua (só leitura do chat, permissão
      <code>user:read:chat</code>). O token fica cifrado na base de dados.
    </p>
    @if (chat(); as c) {
      @if (!c.available) {
        <div class="banner info">Configura primeiro <code>TWITCH_CLIENT_ID</code> e <code>TWITCH_CLIENT_SECRET</code> no <code>.env</code>.</div>
      } @else if (c.connected) {
        <p><span class="who"><span class="tally ok"></span>Ligado como <b>{{ c.login }}</b></span></p>
        <button class="btn small danger" type="button" (click)="disconnectChat()">Desligar</button>
      } @else if (device(); as dv) {
        <div class="banner info" role="status">
          Abre <a [href]="dv.verification_uri" target="_blank" rel="noopener noreferrer">twitch.tv/activate</a>
          e confirma o código <b style="font-size:1.2em;letter-spacing:0.1em">{{ dv.user_code }}</b>. Esta página atualiza sozinha.
        </div>
        <button class="btn small" type="button" (click)="cancelChat()">Cancelar</button>
      } @else {
        @if (c.needs_reconnect) {
          <div class="banner" role="alert">A autorização expirou ou foi revogada. Volta a ligar.</div>
        }
        <button class="btn primary" type="button" (click)="connectChat()">Ligar chat da Twitch</button>
      }
    }

    <h2>Discord</h2>
    @if (data(); as d) {
      @if (d.discord.configured) {
        <p>As notificações vão para estes canais do teu servidor:</p>
        <ul class="channels">
          <li><b>Geral</b>: início e fim de diretos, gravações iniciadas. <span class="pill on">Ligado</span></li>
          <li><b>Momentos</b>: cada momento detetado, com ligação para o ver.
            @if (d.discord.channels?.moments) { <span class="pill on">Ligado</span> }
            @else { <span class="pill">Não configurado (DISCORD_WEBHOOK_MOMENTS): não são enviados</span> }</li>
          <li><b>Clips</b>: cada clip pronto a rever.
            @if (d.discord.channels?.clips) { <span class="pill on">Ligado</span> }
            @else { <span class="pill">Não configurado (DISCORD_WEBHOOK_CLIPS): não são enviados</span> }</li>
          <li><b>Alertas</b>: gravações que falharam.
            @if (d.discord.channels?.alerts) { <span class="pill on">Ligado</span> }
            @else { <span class="pill">Usa o canal geral (DISCORD_WEBHOOK_ALERTS vazio)</span> }</li>
        </ul>
        @if (result()) {
          <div class="banner" [class.ok]="result() === 'ok'" role="status">
            {{ result() === 'ok' ? 'Mensagem de teste enviada para ' + sentTo() + '. Confirma no Discord.' : resultError() }}
          </div>
        }
        <button class="btn" type="button" [disabled]="testing()" (click)="test()">
          {{ testing() ? 'A enviar…' : 'Enviar mensagem de teste' }}
        </button>
      } @else {
        <div class="banner info">
          O Discord não está configurado. Define <code>DISCORD_WEBHOOK_URL</code> no ficheiro <code>.env</code> (Definições do canal › Integrações › Webhooks) e reinicia a API e o worker.
        </div>
      }
    }
  `,
})
export class IntegrationsPage implements OnInit {
  private api = inject(Api);
  protected data = signal<Integrations | null>(null);
  protected error = signal<string | null>(null);
  protected testing = signal(false);
  protected result = signal<'ok' | 'error' | null>(null);
  protected resultError = signal('');
  protected sentTo = signal('');
  protected chat = signal<TwitchChatStatus | null>(null);
  protected device = signal<TwitchChatStart | null>(null);
  private pollTimer?: ReturnType<typeof setTimeout>;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.pollTimer));
  }

  protected label = (p: keyof typeof PLATFORM_LABEL) => PLATFORM_LABEL[p];

  async ngOnInit(): Promise<void> {
    try {
      this.data.set(await this.api.integrations());
      this.chat.set(await this.api.twitchChat());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async test(): Promise<void> {
    this.testing.set(true);
    this.result.set(null);
    try {
      const r = await this.api.discordTest();
      const names: Record<string, string> = { general: 'geral', moments: 'momentos', clips: 'clips', alerts: 'alertas' };
      const list = Object.keys(r.channels ?? { general: true }).map((k) => names[k] ?? k);
      this.sentTo.set(list.length > 1 ? `${list.length} canais (${list.join(', ')})` : 'o canal geral');
      this.result.set('ok');
    } catch (e) {
      this.resultError.set(errorMessage(e));
      this.result.set('error');
    } finally {
      this.testing.set(false);
    }
  }

  async connectChat(): Promise<void> {
    try {
      const start = await this.api.twitchChatConnect();
      this.device.set(start);
      window.open(start.verification_uri, '_blank', 'noopener');
      this.schedulePoll(start.interval);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  private schedulePoll(seconds: number): void {
    clearTimeout(this.pollTimer);
    this.pollTimer = setTimeout(() => void this.pollChat(seconds), seconds * 1000);
  }

  private async pollChat(interval: number): Promise<void> {
    try {
      const r = await this.api.twitchChatPoll();
      if (r.status === 'pending') return this.schedulePoll(interval);
      if (r.status === 'slow_down') return this.schedulePoll(interval + 5);
      this.device.set(null);
      if (r.status === 'failed') this.error.set(`A Twitch recusou a autorização: ${r.error}`);
      if (r.status === 'expired') this.error.set('O código expirou. Tenta outra vez.');
      this.chat.set(await this.api.twitchChat());
    } catch (e) {
      this.device.set(null);
      this.error.set(errorMessage(e));
    }
  }

  cancelChat(): void {
    clearTimeout(this.pollTimer);
    this.device.set(null);
  }

  async disconnectChat(): Promise<void> {
    try {
      await this.api.twitchChatDisconnect();
      this.chat.set(await this.api.twitchChat());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }
}
