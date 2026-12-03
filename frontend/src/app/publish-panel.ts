import { Component, DestroyRef, computed, effect, inject, input, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from './api';
import { Clip, Publication, PublicationPrivacy, PublicationStatus, YouTubeAccount } from './models';
import { PRIVACY_LABEL, PUBLICATION_STATUS_LABEL, errorMessage, formatDateTime, publicationLabel, toLocalInput } from './util';

const TITLE_MAX = 100;
const TAGS_MAX = 500;
const DESCRIPTION_MAX_BYTES = 5000;
const REFRESH_MS = 4000;

const STATUS_LABEL = PUBLICATION_STATUS_LABEL;

/** A YouTube channel or a TikTok account the clip can go to. */
type Destination = YouTubeAccount & { platform: 'youtube' | 'tiktok'; key: string };

/** Same count as YouTube: commas between tags count, a tag with a space counts with its quotes. */
export function tagLength(tags: string[]): number {
  return tags.reduce((n, t) => n + t.length + (t.includes(' ') ? 2 : 0), 0) + Math.max(tags.length - 1, 0);
}

export function splitTags(text: string): string[] {
  return text.split(/[,\n]|\s(?=#)/).map((t) => t.trim().replace(/^#+/, '').trim()).filter(Boolean);
}

/** Suggested text for a channel: the clip's own texts plus a credit line in the channel's language. */
export function suggestDescription(c: Clip, language: string): string {
  const credit = language === 'pt' ? `Clip de ${c.username}` : `Clip from ${c.username}`;
  return [c.caption?.trim(), c.hashtags?.trim(), `${credit}: ${c.stream_url}`].filter(Boolean).join('\n\n');
}

export function suggestTags(c: Clip): string[] {
  const tags = [...splitTags(c.hashtags ?? ''), c.username, c.category_name ?? ''].filter(Boolean);
  return [...new Set(tags.map((t) => t.toLowerCase()))].map((low) => tags.find((t) => t.toLowerCase() === low)!);
}

/**
 * Sends an approved clip to a connected YouTube channel, only when asked. Public is not offered: it needs real
 * authorization from the streamer, which the app does not record yet.
 */
@Component({
  selector: 'app-publish-panel',
  imports: [RouterLink],
  host: { '(keydown.enter)': 'keepEnter($event)' },
  template: `
    @if (list().length) {
      <ul class="publish-list" aria-label="Envios deste clip">
        @for (p of list(); track p.id) {
          <li>
            <span class="pill" [class.on]="p.status === 'PUBLISHED'" [class.warn]="p.status === 'FAILED'"
                  [class.busy]="p.status === 'QUEUED' || p.status === 'UPLOADING'">{{ label(p) }}</span>
            <b>{{ p.account_name }}</b> <span class="muted">{{ p.platform === 'tiktok' ? 'TikTok' : 'YouTube' }}</span>
            <span class="muted">«{{ p.title }}»</span>
            <span class="muted">{{ privacyLabel(p.privacy) }}, {{ p.status === 'QUEUED' && p.scheduled_at ? 'para ' + date(p.scheduled_at) : date(p.published_at ?? p.created_at) }}</span>
            <span class="spacer"></span>
            @if (p.url) {
              <a [href]="p.url" target="_blank" rel="noopener noreferrer">Abrir no YouTube ↗</a>
            } @else if (p.platform === 'tiktok' && p.status === 'PUBLISHED') {
              <span class="muted">Enviado ao TikTok (confirma na app)</span>
            }
            @if (p.status === 'FAILED') {
              <button class="btn small" type="button" (click)="retry(p)">Tentar de novo</button>
            }
            @if (p.status === 'QUEUED' || p.status === 'FAILED') {
              <button class="link-btn" type="button" (click)="remove(p)">{{ p.status === 'QUEUED' ? 'Cancelar' : 'Remover' }}</button>
            }
            @if (p.error) {
              <div class="muted publish-error">{{ p.error }}</div>
            }
          </li>
        }
      </ul>
    }
    @if (!publishable()) {
      <p class="muted">Aprova o clip para o poderes enviar.</p>
    } @else if (accounts() === null) {
      <p class="muted">A carregar as contas…</p>
    } @else if (!accounts()!.length) {
      <p class="muted">Nenhuma conta do YouTube ou do TikTok ligada. <a routerLink="/integracoes">Ligar em Canais e contas</a></p>
    } @else {
      <div class="publish-form">
        <label class="field">
          <span>Para onde</span>
          <select [value]="accountKey()" (change)="chooseAccount($any($event.target).value)">
            @for (group of groups(); track group.label) {
              <optgroup [label]="group.label">
                @for (a of group.accounts; track a.key) {
                  <option [value]="a.key" [disabled]="a.needs_reconnect">
                    {{ a.title }} ({{ a.language === 'pt' ? 'PT' : 'EN' }}){{ a.needs_reconnect ? ', voltar a ligar' : '' }}
                  </option>
                }
              </optgroup>
            }
          </select>
        </label>
        @if (isTikTok()) {
          <label class="field">
            <span>Nome do envio <small class="muted">só para a tua lista em Publicações</small></span>
            <input type="text" maxlength="${TITLE_MAX}" [value]="title()" (input)="title.set($any($event.target).value)" />
          </label>
          <p class="muted small">Vai como rascunho para a caixa de entrada da app do TikTok. O texto, as hashtags e a
            visibilidade escolhes lá, ao publicar. No máximo 5 rascunhos por concluir em 24 h.</p>
        } @else {
        <label class="field">
          <span>Título no YouTube <small class="muted">{{ title().length }}/${TITLE_MAX}</small></span>
          <input type="text" maxlength="${TITLE_MAX}" [value]="title()" (input)="title.set($any($event.target).value)" />
        </label>
        <label class="field">
          <span>Descrição <small class="muted" [class.over]="descriptionBytes() > ${DESCRIPTION_MAX_BYTES}">{{ descriptionBytes() }}/${DESCRIPTION_MAX_BYTES} bytes</small></span>
          <textarea rows="4" [value]="description()" (input)="description.set($any($event.target).value); descriptionTouched = true"></textarea>
        </label>
        <label class="field">
          <span>Etiquetas, separadas por vírgulas <small class="muted" [class.over]="tagsLength() > ${TAGS_MAX}">{{ tagsLength() }}/${TAGS_MAX}</small></span>
          <input type="text" [value]="tagsText()" (input)="tagsText.set($any($event.target).value)" />
        </label>
        <label class="field">
          <span>Visibilidade</span>
          <select [value]="privacy()" (change)="privacy.set($any($event.target).value)">
            <option value="private">Privado (só tu vês)</option>
            <option value="unlisted">Não listado (quem tiver o link)</option>
            <option disabled>Público: só com autorização real do streamer</option>
          </select>
        </label>
        <p class="muted small">Vai como Short (vertical, até 3 minutos) e marcado como "não é para crianças".</p>
        }
        <div class="when-row">
          <label class="field">
            <span>Quando</span>
            <select [value]="when()" (change)="setWhen($any($event.target).value)">
              <option value="now">Agora</option>
              <option value="later">Agendar…</option>
            </select>
          </label>
          @if (when() === 'later') {
            <label class="field">
              <span>Dia e hora</span>
              <input type="datetime-local" [value]="at()" (input)="at.set($any($event.target).value)" />
            </label>
          }
        </div>
        <div class="publish-actions">
          @if (problem(); as p) {
            <span class="cue-problem" role="alert">{{ p }}</span>
          }
          <span class="spacer"></span>
          <button class="btn primary" type="button" [disabled]="!!problem() || sending()" (click)="send()">
            {{ sending() ? 'A pôr na fila…' : when() === 'later' ? 'Agendar envio' : isTikTok() ? 'Enviar rascunho para o TikTok' : 'Enviar para o YouTube' }}
          </button>
        </div>
      </div>
    }

    @if (error(); as e) {
      <p class="cue-problem" role="alert">{{ e }}</p>
    }
  `,
})
export class PublishPanel {
  private api = inject(Api);
  readonly clip = input.required<Clip>();
  /** A publication was queued, retried or removed: the clips list shows where each clip went. */
  readonly changed = output<void>();

  protected accounts = signal<Destination[] | null>(null);
  protected list = signal<Publication[]>([]);
  protected accountKey = signal('');
  protected title = signal('');
  protected description = signal('');
  protected tagsText = signal('');
  protected privacy = signal<PublicationPrivacy>('private');
  protected sending = signal(false);
  protected when = signal<'now' | 'later'>('now');
  protected at = signal('');
  protected error = signal<string | null>(null);
  protected descriptionTouched = false;
  private loadedFor = '';

  protected publishable = computed(() => ['APPROVED', 'PUBLISHED'].includes(this.clip().status));
  protected tags = computed(() => splitTags(this.tagsText()));
  protected tagsLength = computed(() => tagLength(this.tags()));
  protected descriptionBytes = computed(() => new TextEncoder().encode(this.description()).length);
  protected account = computed(() => this.accounts()?.find((a) => a.key === this.accountKey()) ?? null);
  protected isTikTok = computed(() => this.account()?.platform === 'tiktok');
  protected groups = computed(() => {
    const all = this.accounts() ?? [];
    return [
      { label: 'YouTube', accounts: all.filter((a) => a.platform === 'youtube') },
      { label: 'TikTok (rascunho)', accounts: all.filter((a) => a.platform === 'tiktok') },
    ].filter((g) => g.accounts.length);
  });
  protected problem = computed(() => {
    const t = this.title().trim();
    const a = this.account();
    if (!a) return 'Escolhe para onde';
    if (a.needs_reconnect) return 'Esta conta precisa de voltar a ser ligada em Canais e contas';
    if (!t) return a.platform === 'tiktok' ? 'Falta o nome do envio' : 'Falta o título';
    if (a.platform === 'youtube') {
      if (/[<>]/.test(t + this.description() + this.tagsText())) return 'O YouTube não aceita < nem >';
      if (this.descriptionBytes() > DESCRIPTION_MAX_BYTES) return 'A descrição é demasiado longa';
      if (this.tagsLength() > TAGS_MAX) return 'Etiquetas a mais';
    }
    if (this.when() === 'later' && !(this.at() && new Date(this.at()).getTime() > Date.now())) return 'Escolhe um dia e uma hora no futuro';
    const taken = this.list().some((p) => p.platform === a.platform && p.account_id === a.channel_id && p.status !== 'FAILED');
    return taken ? 'Já foi enviado (ou está na fila) para esta conta' : null;
  });

  constructor() {
    effect(() => {
      const c = this.clip();
      if (c.id !== this.loadedFor) {
        this.loadedFor = c.id;
        void this.load(c);
      }
    });
    const timer = setInterval(() => {
      if (this.list().some((p) => p.status === 'QUEUED' || p.status === 'UPLOADING')) void this.refresh();
    }, REFRESH_MS);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  private async load(c: Clip): Promise<void> {
    this.error.set(null);
    this.descriptionTouched = false;
    this.title.set((c.title ?? '').slice(0, TITLE_MAX));
    this.tagsText.set(suggestTags(c).join(', '));
    this.privacy.set('private');
    try {
      const [yt, tt, list] = await Promise.all([this.api.youtube(), this.api.tiktok(), this.api.publications(c.id)]);
      const all: Destination[] = [
        ...yt.accounts.map((a) => ({ ...a, platform: 'youtube' as const, key: 'youtube:' + a.channel_id })),
        ...tt.accounts.map((a) => ({ ...a, platform: 'tiktok' as const, key: 'tiktok:' + a.channel_id })),
      ];
      this.accounts.set(all);
      this.list.set(list);
      if (!this.title() && list.length) this.title.set(list[list.length - 1].title); // same clip, next account
      const sent = new Set(list.filter((p) => p.status !== 'FAILED').map((p) => p.platform + ':' + p.account_id));
      const first = all.find((a) => !a.needs_reconnect && !sent.has(a.key)) ?? all[0];
      this.chooseAccount(first?.key ?? '');
    } catch (e) {
      this.accounts.set([]);
      this.error.set(errorMessage(e));
    }
  }

  protected chooseAccount(key: string): void {
    this.accountKey.set(key);
    if (!this.descriptionTouched) this.description.set(suggestDescription(this.clip(), this.account()?.language ?? 'en'));
  }

  private async refresh(): Promise<void> {
    try {
      const before = this.list().map((p) => p.status).join();
      this.list.set(await this.api.publications(this.clip().id));
      if (this.list().map((p) => p.status).join() !== before) this.changed.emit();
    } catch {
      /* the next refresh tries again */
    }
  }

  async send(): Promise<void> {
    const a = this.account();
    if (!a || this.problem()) return;
    const scheduledAt = this.when() === 'later' ? new Date(this.at()).toISOString() : null;
    const whenText = scheduledAt ? ` a ${formatDateTime(scheduledAt)}` : '';
    const question = a.platform === 'tiktok'
      ? `Enviar este clip como rascunho para a caixa de entrada do TikTok "${a.title}"${whenText}?`
      : `Enviar este clip para "${a.title}" como ${PRIVACY_LABEL[this.privacy()].toLowerCase()}${whenText}?`;
    if (!confirm(question)) return;
    this.sending.set(true);
    try {
      const p = await this.api.publish(this.clip().id, a.platform === 'tiktok'
        ? { platform: 'tiktok', account_id: a.channel_id, title: this.title().trim(), description: '', tags: [],
            scheduled_at: scheduledAt }
        : { platform: 'youtube', account_id: a.channel_id, title: this.title().trim(), description: this.description(),
            tags: this.tags(), privacy: this.privacy(), scheduled_at: scheduledAt });
      this.when.set('now');
      this.list.update((l) => [...l, p]);
      this.error.set(null);
      this.changed.emit();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.sending.set(false);
    }
  }

  async retry(p: Publication): Promise<void> {
    try {
      const again = await this.api.retryPublication(p.id);
      this.list.update((l) => l.map((x) => (x.id === p.id ? again : x)));
      this.error.set(null);
      this.changed.emit();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async remove(p: Publication): Promise<void> {
    if (!confirm(p.status === 'QUEUED' ? 'Cancelar este envio?' : 'Remover este envio falhado da lista?')) return;
    try {
      await this.api.removePublication(p.id);
      this.list.update((l) => l.filter((x) => x.id !== p.id));
      this.error.set(null);
      this.changed.emit();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  protected setWhen(value: 'now' | 'later'): void {
    this.when.set(value);
    if (value === 'later' && !this.at()) {
      const next = new Date(Date.now() + 60 * 60 * 1000);
      next.setMinutes(0, 0, 0);
      this.at.set(toLocalInput(next));
    }
  }

  protected label = (p: Publication) => publicationLabel(p);

  /** Enter in a field must not submit the editor's form (which saves the clip texts). */
  protected keepEnter(event: Event): void {
    if ((event.target as HTMLElement).tagName === 'INPUT') event.preventDefault();
  }

  protected statusLabel = (s: PublicationStatus) => STATUS_LABEL[s];
  protected privacyLabel = (p: PublicationPrivacy) => PRIVACY_LABEL[p];
  protected date = (iso: string) => formatDateTime(iso);
}
