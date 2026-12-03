import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api } from '../api';
import { Events } from '../events';
import { PublicationPrivacy, PublicationRow, PublicationStatus, YouTubeAccount } from '../models';
import { WorkState } from '../work-state';
import { PRIVACY_LABEL, PUBLICATION_STATUS_LABEL, errorMessage, formatDateTime, formatRelative, publicationLabel } from '../util';

const REFRESH_MS = 5000;

/** Everything sent to YouTube, in one list: what, where, with what visibility, and the link. */
@Component({
  selector: 'app-publications',
  imports: [RouterLink],
  template: `
    <h1>Publicações</h1>
    <p class="sub">Tudo o que enviaste para o YouTube e o TikTok: para que conta, com que visibilidade e onde ver.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }

    @if (work.pipeline(); as p) {
      @if (p.approved_to_send) {
        <div class="banner info">
          {{ p.approved_to_send === 1 ? '1 clip aprovado ainda não foi enviado.' : p.approved_to_send + ' clips aprovados ainda não foram enviados.' }}
          <a routerLink="/clips" [queryParams]="{ estado: 'APPROVED' }">Ver os clips por enviar</a>
        </div>
      }
    }

    <div class="add-form" style="padding-top:0">
      <label class="field">
        <span>Canal</span>
        <select [value]="account()" (change)="setFilter('canal', $any($event.target).value)">
          <option value="">Todos</option>
          @for (a of accounts(); track a.channel_id) {
            <option [value]="a.channel_id">{{ a.title }} (YouTube)</option>
          }
          @for (a of tiktokAccounts(); track a.channel_id) {
            <option [value]="a.channel_id">{{ a.title }} (TikTok)</option>
          }
        </select>
      </label>
      <label class="field">
        <span>Estado</span>
        <select [value]="status()" (change)="setFilter('estado', $any($event.target).value)">
          <option value="">Todos</option>
          @for (s of statuses; track s) {
            <option [value]="s">{{ statusLabel(s) }}</option>
          }
        </select>
      </label>
    </div>

    <div class="scroll">
      <table class="pubs-table">
        <thead>
          <tr>
            <th>Quando</th>
            <th>Clip</th>
            <th>Canal</th>
            <th>Visibilidade</th>
            <th>Estado</th>
            <th>Onde ver</th>
          </tr>
        </thead>
        <tbody>
          @for (p of rows(); track p.id) {
            <tr>
              <td class="m-when" [attr.title]="date(p.published_at ?? p.created_at)">{{ relative(p.published_at ?? p.created_at) }}</td>
              <td>
                <a class="name" routerLink="/clips" [queryParams]="{ clip: p.clip_id }">{{ p.title }}</a>
                <div class="muted">{{ p.username }}{{ p.category_name ? ', ' + p.category_name : '' }}</div>
              </td>
              <td><b>{{ p.account_name }}</b><div class="muted">{{ p.platform === 'tiktok' ? 'TikTok' : 'YouTube' }}</div></td>
              <td>{{ privacyLabel(p.privacy) }}</td>
              <td>
                <span class="pill" [class.on]="p.status === 'PUBLISHED'" [class.warn]="p.status === 'FAILED'"
                      [class.busy]="p.status === 'QUEUED' || p.status === 'UPLOADING'">{{ label(p) }}</span>
                @if (p.status === 'QUEUED' && p.scheduled_at) {
                  <div class="muted">para {{ date(p.scheduled_at) }}</div>
                }
                @if (p.error) {
                  <div class="muted m-error" [attr.title]="p.error">{{ p.error }}</div>
                }
              </td>
              <td style="white-space:nowrap">
                @if (p.url) {
                  <a [href]="p.url" target="_blank" rel="noopener noreferrer">Abrir no YouTube ↗</a>
                } @else if (p.platform === 'tiktok' && p.status === 'PUBLISHED') {
                  <span>Enviado ao TikTok (confirma na app)</span>
                } @else if (p.status === 'FAILED') {
                  <button class="btn small" type="button" (click)="retry(p)">Tentar de novo</button>
                } @else {
                  <span class="muted">—</span>
                }
              </td>
            </tr>
          } @empty {
            <tr>
              <td colspan="6" class="muted">
                @if (!loaded()) {
                  A carregar…
                } @else if (account() || status()) {
                  Nenhum envio com estes filtros.
                } @else {
                  Ainda não enviaste nenhum clip. Abre um clip aprovado em <a routerLink="/clips" [queryParams]="{ estado: 'APPROVED' }">Clips</a>
                  e usa «Publicar».
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
    </div>
  `,
})
export class PublicationsPage implements OnInit {
  private api = inject(Api);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  protected work = inject(WorkState);

  protected rows = signal<PublicationRow[]>([]);
  protected accounts = signal<YouTubeAccount[]>([]);
  protected tiktokAccounts = signal<YouTubeAccount[]>([]);
  protected account = signal('');
  protected status = signal<PublicationStatus | ''>('');
  protected error = signal<string | null>(null);
  protected loaded = signal(false);
  private now = signal(Date.now());
  protected statuses = Object.keys(PUBLICATION_STATUS_LABEL) as PublicationStatus[];
  private busy = computed(() => this.rows().some((p) => p.status === 'QUEUED' || p.status === 'UPLOADING'));

  constructor() {
    inject(Events).stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'clip.updated' || e.type === 'events.reconnected') void this.load();
    });
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((q) => {
      this.account.set(q.get('canal') ?? '');
      this.status.set((q.get('estado') as PublicationStatus) ?? '');
      void this.load();
    });
    const timer = setInterval(() => {
      this.now.set(Date.now());
      if (this.busy()) void this.load();
    }, REFRESH_MS);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  async ngOnInit(): Promise<void> {
    try {
      this.accounts.set((await this.api.youtube()).accounts);
      this.tiktokAccounts.set((await this.api.tiktok()).accounts);
    } catch {
      // the filter just shows "Todos"
    }
  }

  async load(): Promise<void> {
    try {
      this.rows.set(await this.api.allPublications({ status: this.status() || undefined, accountId: this.account() || undefined }));
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  protected setFilter(key: 'canal' | 'estado', value: string): void {
    void this.router.navigate([], { queryParams: { [key]: value || null }, queryParamsHandling: 'merge' });
  }

  async retry(p: PublicationRow): Promise<void> {
    try {
      await this.api.retryPublication(p.id);
      await this.load();
      void this.work.refresh();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  protected statusLabel = (s: PublicationStatus) => PUBLICATION_STATUS_LABEL[s];
  protected label = (p: PublicationRow) => publicationLabel(p, this.now());
  protected privacyLabel = (p: PublicationPrivacy) => PRIVACY_LABEL[p];
  protected date = (iso: string) => formatDateTime(iso);
  protected relative = (iso: string) => formatRelative(iso, this.now());
}
