import { Component, OnDestroy, OnInit, inject } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Auth } from './auth';
import { Events } from './events';
import { MomentsState } from './moments-state';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';

@Component({
  selector: 'app-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <div class="shell">
      <aside class="rail">
        <div class="brand">Clipper</div>
        <nav class="nav" aria-label="Principal">
          <a routerLink="/" routerLinkActive="active" [routerLinkActiveOptions]="{ exact: true }">Visão geral</a>
          <a routerLink="/streamers" routerLinkActive="active">Streamers</a>
          <a routerLink="/diretos" routerLinkActive="active">Diretos</a>
          <a routerLink="/momentos" routerLinkActive="active">
            Momentos
            @if (moments.unrated() > 0) {
              <span class="badge" [attr.aria-label]="moments.unrated() + ' por avaliar'">{{ moments.unrated() }}</span>
            }
          </a>
          <a routerLink="/integracoes" routerLinkActive="active">Integrações</a>
          <a routerLink="/saude" routerLinkActive="active">Saúde do sistema</a>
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
      <main class="main"><router-outlet /></main>
    </div>
  `,
})
export class Shell implements OnInit, OnDestroy {
  protected auth = inject(Auth);
  protected events = inject(Events);
  protected moments = inject(MomentsState);
  private router = inject(Router);

  constructor() {
    this.events.stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'event.detected' || e.type === 'events.reconnected') void this.moments.refresh();
    });
  }

  ngOnInit(): void {
    this.events.connect();
    void this.moments.refresh();
  }

  ngOnDestroy(): void {
    this.events.disconnect();
  }

  async logout(): Promise<void> {
    await this.auth.logout();
    this.events.disconnect();
    this.router.navigateByUrl('/login');
  }
}
