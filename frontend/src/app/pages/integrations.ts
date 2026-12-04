import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { Api } from '../api';
import { Integrations, TwitchChatStart, TwitchChatStatus, YouTubeStatus } from '../models';
import { PLATFORM_LABEL, errorMessage } from '../util';

@Component({
  selector: 'app-integrations',
  template: `
    <h1>Canais e contas</h1>
    <p class="sub">Onde publicas os clips, para onde vão os avisos e o que cada plataforma já consegue fazer.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    <section class="sheet">
    <h2>Publicar no YouTube</h2>
    <p class="muted">
      Liga cada canal onde queres publicar. Na página da Google escolhe o canal certo (ClipRush Global ou ClipRush Portugal);
      repete para o outro. Nada é publicado sem aprovares o clip e carregares em enviar. Os tokens ficam cifrados.
    </p>
    @if (ytNotice(); as n) {
      <div class="banner" [class.ok]="n.ok" role="status">{{ n.text }}</div>
    }
    @if (yt(); as y) {
      @if (!y.available) {
        <div class="banner info">Configura primeiro <code>YOUTUBE_OAUTH_CLIENT_ID</code> e <code>YOUTUBE_OAUTH_CLIENT_SECRET</code>
          no <code>.env</code> e reinicia a API.</div>
      } @else {
        @if (y.accounts.length) {
          <ul class="yt-accounts">
            @for (a of y.accounts; track a.channel_id) {
              <li>
                <span class="who">
                  <span class="tally" [class.ok]="!a.needs_reconnect" [class.warn]="a.needs_reconnect"></span>
                  <b>{{ a.title }}</b> <span class="muted">{{ a.handle }}</span>
                </span>
                <label class="yt-lang">Língua
                  <select [value]="a.language" (change)="setLanguage(a.channel_id, $any($event.target).value)">
                    <option value="pt">Português</option>
                    <option value="en">Inglês</option>
                  </select>
                </label>
                @if (a.needs_reconnect) { <span class="pill warn">Autorização expirada: liga de novo</span> }
                <button class="btn small quiet" type="button" (click)="disconnectYouTube(a.channel_id, a.title)">Desligar</button>
              </li>
            }
          </ul>
        } @else {
          <p class="muted">Nenhum canal ligado.</p>
        }
        <button class="btn primary" type="button" [disabled]="ytBusy()" (click)="connectYouTube()">
          {{ y.accounts.length ? 'Ligar outro canal' : 'Ligar canal do YouTube' }}</button>
        <p class="muted small-note">Endereço de retorno registado na Google: <code>{{ y.redirect_uri }}</code></p>
      }
    }

    </section>
    <section class="sheet">
    <h2>Publicar no TikTok</h2>
    <p class="muted">
      Liga cada conta do TikTok (PT e Global). Os clips chegam como rascunho à caixa de entrada da app do TikTok; o texto,
      a visibilidade e a publicação fazem-se lá. No máximo 5 rascunhos por concluir em 24 h.
    </p>
    @if (ttNotice(); as n) {
      <div class="banner" [class.ok]="n.ok" role="status">{{ n.text }}</div>
    }
    @if (tt(); as t) {
      @if (!t.available) {
        <div class="banner info">Configura primeiro <code>TIKTOK_CLIENT_KEY</code> e <code>TIKTOK_CLIENT_SECRET</code>
          no <code>.env</code> e reinicia a API e o serviço de publicação.</div>
      } @else {
        @if (t.accounts.length) {
          <ul class="yt-accounts">
            @for (a of t.accounts; track a.channel_id) {
              <li>
                <span class="who">
                  <span class="tally" [class.ok]="!a.needs_reconnect" [class.warn]="a.needs_reconnect"></span>
                  <b>{{ a.title }}</b>
                </span>
                <label class="yt-lang">Língua
                  <select [value]="a.language" (change)="setTikTokLanguage(a.channel_id, $any($event.target).value)">
                    <option value="pt">Português</option>
                    <option value="en">Inglês</option>
                  </select>
                </label>
                @if (a.needs_reconnect) { <span class="pill warn">Autorização expirada: liga de novo</span> }
                <button class="btn small quiet" type="button" (click)="disconnectTikTok(a.channel_id, a.title)">Desligar</button>
              </li>
            }
          </ul>
        } @else {
          <p class="muted">Nenhuma conta ligada.</p>
        }
        <button class="btn primary" type="button" [disabled]="ttBusy()" (click)="connectTikTok()">
          {{ t.accounts.length ? 'Ligar outra conta' : 'Ligar conta do TikTok' }}</button>
        <p class="muted small-note">Endereço de retorno registado no TikTok: <code>{{ t.redirect_uri }}</code></p>
      }
    }

    </section>
    <section class="sheet">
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
    </section>
    <section class="sheet">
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
        <button class="btn small quiet" type="button" (click)="disconnectChat()">Desligar</button>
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

    </section>
    <h2>Plataformas</h2>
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
  protected yt = signal<YouTubeStatus | null>(null);
  protected ytBusy = signal(false);
  protected ytNotice = signal<{ ok: boolean; text: string } | null>(null);
  protected tt = signal<YouTubeStatus | null>(null);
  protected ttBusy = signal(false);
  protected ttNotice = signal<{ ok: boolean; text: string } | null>(null);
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
      this.yt.set(await this.api.youtube());
      this.tt.set(await this.api.tiktok());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
    const back = new URLSearchParams(location.search); // after Google's page
    if (back.get('youtube') === 'ligado') this.ytNotice.set({ ok: true, text: 'Canal ligado.' });
    if (back.get('youtube') === 'erro') this.ytNotice.set({ ok: false, text: back.get('detalhe') || 'Não foi possível ligar o canal.' });
    if (back.get('tiktok') === 'ligado') this.ttNotice.set({ ok: true, text: 'Conta do TikTok ligada.' });
    if (back.get('tiktok') === 'erro') this.ttNotice.set({ ok: false, text: back.get('detalhe') || 'Não foi possível ligar a conta.' });
    if (back.has('youtube') || back.has('tiktok')) history.replaceState(null, '', location.pathname);
  }

  async connectTikTok(): Promise<void> {
    this.ttBusy.set(true);
    try {
      location.assign((await this.api.tiktokConnect()).url); // TikTok's page, then back here through the https page
    } catch (e) {
      this.error.set(errorMessage(e));
      this.ttBusy.set(false);
    }
  }

  async setTikTokLanguage(openId: string, language: 'pt' | 'en'): Promise<void> {
    try {
      await this.api.tiktokLanguage(openId, language);
      this.tt.set(await this.api.tiktok());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async disconnectTikTok(openId: string, title: string): Promise<void> {
    if (!confirm(`Desligar ${title}? O Clipper deixa de poder enviar rascunhos para esta conta.`)) return;
    try {
      await this.api.tiktokDisconnect(openId);
      this.tt.set(await this.api.tiktok());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async connectYouTube(): Promise<void> {
    this.ytBusy.set(true);
    try {
      location.assign((await this.api.youtubeConnect()).url); // Google's page, then back here
    } catch (e) {
      this.error.set(errorMessage(e));
      this.ytBusy.set(false);
    }
  }

  async setLanguage(channelId: string, language: 'pt' | 'en'): Promise<void> {
    try {
      await this.api.youtubeLanguage(channelId, language);
      this.yt.set(await this.api.youtube());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async disconnectYouTube(channelId: string, title: string): Promise<void> {
    if (!confirm(`Desligar ${title}? O Clipper deixa de poder publicar neste canal.`)) return;
    try {
      await this.api.youtubeDisconnect(channelId);
      this.yt.set(await this.api.youtube());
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
