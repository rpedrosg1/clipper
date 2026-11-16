import { Component, OnInit, inject, signal } from '@angular/core';
import { Api } from '../api';
import { Integrations } from '../models';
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
              <td>{{ p.chat ? 'Disponível' : 'Indisponível' }}</td>
              <td class="muted">{{ p.note || '—' }}</td>
            </tr>
          }
        </tbody>
      </table>
    </div>

    <h2>Discord</h2>
    @if (data(); as d) {
      @if (d.discord.configured) {
        <p>As notificações de início e fim de direto são enviadas para o canal do webhook configurado.</p>
        @if (result()) {
          <div class="banner" [class.ok]="result() === 'ok'" role="status">
            {{ result() === 'ok' ? 'Mensagem de teste enviada. Confirma no canal do Discord.' : resultError() }}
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

  protected label = (p: keyof typeof PLATFORM_LABEL) => PLATFORM_LABEL[p];

  async ngOnInit(): Promise<void> {
    try {
      this.data.set(await this.api.integrations());
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async test(): Promise<void> {
    this.testing.set(true);
    this.result.set(null);
    try {
      await this.api.discordTest();
      this.result.set('ok');
    } catch (e) {
      this.resultError.set(errorMessage(e));
      this.result.set('error');
    } finally {
      this.testing.set(false);
    }
  }
}
