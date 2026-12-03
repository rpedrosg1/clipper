import { Component, DestroyRef, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Api } from './api';
import { Auth } from './auth';
import { SystemAlert } from './models';
import { Events } from './events';
import { MomentsState } from './moments-state';
import { WorkState } from './work-state';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';

@Component({
  selector: 'app-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <div class="shell">
      <aside class="rail">
        <div class="brand"><span class="brand-dot" aria-hidden="true"></span>Clipper</div>
        <nav class="nav" aria-label="Principal">
          <div class="nav-group" role="group" aria-label="Trabalho do dia">
            <a routerLink="/" routerLinkActive="active" [routerLinkActiveOptions]="{ exact: true }">Visão geral</a>
            <a routerLink="/momentos" routerLinkActive="active">
              Momentos
              @if (moments.unrated() > 0) {
                <span class="badge" [attr.aria-label]="moments.unrated() + ' por avaliar'">{{ moments.unrated() }}</span>
              }
            </a>
            <a routerLink="/clips" routerLinkActive="active">
              Clips
              @if (work.pipeline()?.clips_to_review; as n) {
                <span class="badge" [attr.aria-label]="n + ' por rever'">{{ n }}</span>
              }
            </a>
            <a routerLink="/agenda" routerLinkActive="active">
              Agenda
              @if (work.pipeline()?.scheduled; as n) {
                <span class="badge quiet" [attr.aria-label]="n + ' agendados'">{{ n }}</span>
              }
            </a>
            <a routerLink="/publicacoes" routerLinkActive="active">
              Publicações
              @if (work.pipeline()?.failed; as n) {
                <span class="badge warn" [attr.aria-label]="n + ' envios falharam'">{{ n }}</span>
              } @else if (work.pipeline()?.approved_to_send; as n) {
                <span class="badge quiet" [attr.aria-label]="n + ' aprovados por enviar'">{{ n }}</span>
              }
            </a>
          </div>
          <div class="nav-group" role="group" aria-label="Fontes">
            <span class="nav-label" aria-hidden="true">Fontes</span>
            <a routerLink="/streamers" routerLinkActive="active">Streamers</a>
            <a routerLink="/temas" routerLinkActive="active">Temas e jogos</a>
            <a routerLink="/diretos" routerLinkActive="active">Histórico de diretos</a>
          </div>
          <div class="nav-group" role="group" aria-label="Configuração">
            <span class="nav-label" aria-hidden="true">Configuração</span>
            <a routerLink="/integracoes" routerLinkActive="active">Canais e contas</a>
            <a routerLink="/definicoes" routerLinkActive="active">Deteção</a>
            <a routerLink="/saude" routerLinkActive="active">Saúde do sistema</a>
          </div>
        </nav>
        <div class="rail-foot">
          <span class="who" role="status">
            <span class="tally" [class.ok]="events.connected()" [class.warn]="!events.connected()"></span>
            {{ events.connected() ? 'Atualização em tempo real' : 'A reconectar…' }}
          </span>
          <span class="muted">{{ auth.user() }}</span>
          <button class="link-btn" type="button" (click)="logout()">Terminar sessão</button>
        </div>
      </aside>
      <main class="main">
        @if (alerts().length) {
          <div class="alerts" role="region" aria-label="Avisos">
            @for (a of alerts(); track a.kind + a.message) {
              <a class="alert" [class.error]="a.level === 'error'" [routerLink]="a.link">
                <span aria-hidden="true">{{ a.level === 'error' ? '⛔' : '⚠️' }}</span> {{ a.message }}
              </a>
            }
          </div>
        }
        <router-outlet />
      </main>
    </div>
  `,
})
export class Shell implements OnInit, OnDestroy {
  protected auth = inject(Auth);
  protected events = inject(Events);
  protected moments = inject(MomentsState);
  protected work = inject(WorkState);
  protected alerts = signal<SystemAlert[]>([]);
  private api = inject(Api);
  private router = inject(Router);

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'event.detected' || e.type === 'events.reconnected') void this.moments.refresh();
      if (e.type === 'clip.updated' || e.type === 'events.reconnected') void this.work.refresh();
      if (e.type !== 'event.detected') void this.loadAlerts();
    });
    const timer = setInterval(() => {
      void this.loadAlerts();
      void this.work.refresh();
    }, 60_000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  ngOnInit(): void {
    this.events.connect();
    void this.moments.refresh();
    void this.work.refresh();
    void this.loadAlerts();
  }

  ngOnDestroy(): void {
    this.events.disconnect();
  }

  private async loadAlerts(): Promise<void> {
    try {
      this.alerts.set(await this.api.alerts());
    } catch {
      // the pages show their own errors; a failed check must not add noise here
    }
  }

  async logout(): Promise<void> {
    await this.auth.logout();
    this.events.disconnect();
    this.router.navigateByUrl('/login');
  }
}
