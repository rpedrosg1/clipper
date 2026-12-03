import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { Events } from '../events';
import { Clip, PublicationPrivacy, PublicationRow, YouTubeAccount } from '../models';
import { WorkState } from '../work-state';
import { PRIVACY_LABEL, errorMessage, publicationLabel, shortChannel, spacedTimes, toLocalInput } from '../util';

const INTERVALS = [15, 30, 45, 60, 90, 120, 180, 240, 360, 720, 1440];
const WEEK_MS = 7 * 24 * 60 * 60 * 1000;
const KEY = 'clipper.agenda.v1'; // last choices: destination, interval, allowed hours

type Destination = YouTubeAccount & { platform: 'youtube' | 'tiktok'; key: string };
type Day = { key: string; label: string; items: PublicationRow[] };

/** When each clip goes out: one by one or several spaced out within the allowed hours of the day. */
@Component({
  selector: 'app-agenda',
  imports: [RouterLink],
  template: `
    <h1>Agenda</h1>
    <p class="sub">Quando cada clip vai ser enviado. Marca vários de uma vez, espaçados, só nas horas que escolheres.</p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }
    @if (notice()) {
      <div class="banner ok" role="status">{{ notice() }}</div>
    }

    <section class="agenda-plan" aria-labelledby="plan-title">
      <h2 id="plan-title">Agendar vários</h2>
      @if (!loaded()) {
        <p class="muted">A carregar…</p>
      } @else if (!clips().length) {
        <p class="muted">Não há clips aprovados. Aprova clips em <a routerLink="/clips">Clips</a> e volta aqui.</p>
      } @else if (!destinations().length) {
        <p class="muted">Liga primeiro um canal em <a routerLink="/integracoes">Canais e contas</a>.</p>
      } @else {
        <div class="plan-grid">
          <div class="plan-clips">
            <label class="plan-all">
              <input type="checkbox" [checked]="allChosen()" (change)="chooseAll($any($event.target).checked)" />
              <span>{{ chosen().size }} de {{ candidates().length }} clips ainda não enviados para {{ dest()?.title }}</span>
            </label>
            <ul class="plan-list">
              @for (c of candidates(); track c.id) {
                <li>
                  <label>
                    <input type="checkbox" [checked]="chosen().has(c.id)" (change)="toggle(c.id)" />
                    <span class="name">{{ titleOf(c) }}</span>
                    <span class="muted">{{ c.username }}{{ c.category_name ? ', ' + c.category_name : '' }}</span>
                  </label>
                </li>
              } @empty {
                <li class="muted">Todos os clips aprovados já foram (ou vão) para {{ dest()?.title }}.</li>
              }
            </ul>
          </div>

          <div class="plan-form">
            <label class="field">
              <span>Para onde</span>
              <select [value]="destKey()" (change)="setDest($any($event.target).value)">
                @for (d of destinations(); track d.key) {
                  <option [value]="d.key" [disabled]="d.needs_reconnect" [selected]="d.key === destKey()">{{ d.platform === 'tiktok' ? 'TikTok, ' : 'YouTube, ' }}{{ d.title }}</option>
                }
              </select>
            </label>
            @if (dest()?.platform === 'youtube') {
              <label class="field">
                <span>Visibilidade</span>
                <select [value]="privacy()" (change)="privacy.set($any($event.target).value)">
                  <option value="private">Privado</option>
                  <option value="unlisted">Não listado</option>
                </select>
              </label>
            }
            <div class="when-row">
              <label class="field">
                <span>Começar</span>
                <input type="datetime-local" [value]="start()" (input)="start.set($any($event.target).value)" />
              </label>
              <label class="field">
                <span>Um a cada</span>
                <select [value]="interval()" (change)="interval.set(+$any($event.target).value); remember()">
                  @for (m of intervals; track m) {
                    <option [value]="m" [selected]="m === interval()">{{ minutesLabel(m) }}</option>
                  }
                </select>
              </label>
            </div>
            <label class="format-switch">
              <input class="switch" type="checkbox" role="switch" [checked]="useWindow()"
                     (change)="useWindow.set($any($event.target).checked); remember()" />
              Só entre
              <input type="time" [value]="windowStart()" [disabled]="!useWindow()" aria-label="Início das horas permitidas"
                     (input)="windowStart.set($any($event.target).value); remember()" />
              e
              <input type="time" [value]="windowEnd()" [disabled]="!useWindow()" aria-label="Fim das horas permitidas"
                     (input)="windowEnd.set($any($event.target).value); remember()" />
            </label>

            @if (preview().length) {
              <ol class="plan-preview" aria-label="Horas que ficam marcadas">
                @for (row of preview(); track row.id) {
                  <li><time>{{ dayTime(row.at) }}</time> <span>{{ row.title }}</span></li>
                }
              </ol>
            }
            <div class="publish-actions">
              @if (problem(); as p) {
                <span class="cue-problem" role="alert">{{ p }}</span>
              }
              <span class="spacer"></span>
              <button class="btn primary" type="button" [disabled]="!!problem() || busy()" (click)="schedule()">
                {{ busy() ? 'A agendar…' : 'Agendar ' + chosen().size + (chosen().size === 1 ? ' clip' : ' clips') }}
              </button>
            </div>
          </div>
        </div>
      }
    </section>

    <h2>Marcados</h2>
    @for (day of upcoming(); track day.key) {
      <h3 class="agenda-day">{{ day.label }}</h3>
      <ul class="agenda-list">
        @for (p of day.items; track p.id) {
          <li>
            <time class="agenda-time">{{ p.scheduled_at ? hour(p.scheduled_at) : 'já' }}</time>
            <div class="agenda-what">
              <a class="name" routerLink="/clips" [queryParams]="{ clip: p.clip_id }">{{ p.title }}</a>
              <span class="muted">{{ p.username }}, para {{ channel(p) }}{{ p.platform === 'youtube' ? ', ' + privacyLabel(p.privacy).toLowerCase() : '' }}</span>
            </div>
            <span class="pill" [class.busy]="p.status !== 'QUEUED' || !p.scheduled_at">{{ label(p) }}</span>
            @if (editing() === p.id) {
              <input type="datetime-local" [value]="editAt()" aria-label="Nova hora" (input)="editAt.set($any($event.target).value)" />
              <button class="btn small primary" type="button" (click)="move(p)">Guardar</button>
              <button class="link-btn" type="button" (click)="editing.set(null)">Cancelar</button>
            } @else if (p.status === 'QUEUED') {
              <button class="btn small" type="button" (click)="edit(p)">Mudar hora</button>
              @if (p.scheduled_at) {
                <button class="btn small" type="button" (click)="sendNow(p)">Enviar já</button>
              }
              <button class="link-btn" type="button" (click)="cancel(p)">Cancelar envio</button>
            }
          </li>
        }
      </ul>
    } @empty {
      <p class="muted">Nada marcado.{{ candidates().length ? ' Usa «Agendar vários» acima.' : '' }}</p>
    }

    @if (sent().length) {
      <h2>Enviados nos últimos 7 dias</h2>
      @for (day of sent(); track day.key) {
        <h3 class="agenda-day">{{ day.label }}</h3>
        <ul class="agenda-list done">
          @for (p of day.items; track p.id) {
            <li>
              <time class="agenda-time">{{ hour(p.published_at!) }}</time>
              <div class="agenda-what">
                <a class="name" routerLink="/clips" [queryParams]="{ clip: p.clip_id }">{{ p.title }}</a>
                <span class="muted">{{ p.username }}, para {{ channel(p) }}</span>
              </div>
              @if (p.url) {
                <a [href]="p.url" target="_blank" rel="noopener noreferrer">Abrir no YouTube ↗</a>
              }
            </li>
          }
        </ul>
      }
    }
  `,
})
export class AgendaPage implements OnInit {
  private api = inject(Api);
  private work = inject(WorkState);

  protected loaded = signal(false);
  protected error = signal<string | null>(null);
  protected notice = signal<string | null>(null);
  protected rows = signal<PublicationRow[]>([]);
  protected clips = signal<Clip[]>([]);
  protected destinations = signal<Destination[]>([]);
  protected chosen = signal(new Set<string>());
  protected destKey = signal('');
  protected privacy = signal<PublicationPrivacy>('private');
  protected start = signal(toLocalInput(nextHour()));
  protected interval = signal(30);
  protected useWindow = signal(true);
  protected windowStart = signal('12:00');
  protected windowEnd = signal('23:00');
  protected busy = signal(false);
  protected editing = signal<string | null>(null);
  protected editAt = signal('');
  private now = signal(Date.now());
  protected intervals = INTERVALS;

  protected dest = computed(() => this.destinations().find((d) => d.key === this.destKey()) ?? null);
  /** Approved clips not yet sent (or on the way) to the chosen channel. */
  protected candidates = computed(() => {
    const d = this.dest();
    return this.clips().filter((c) => !c.publications.some((p) => p.status !== 'FAILED'
      && (!d || (p.platform === d.platform && p.account_id === d.channel_id))));
  });
  protected allChosen = computed(() => this.candidates().length > 0 && this.chosen().size === this.candidates().length);
  private window = computed<[string, string] | null>(() => (this.useWindow() ? [this.windowStart(), this.windowEnd()] : null));
  protected preview = computed(() => {
    const picked = this.candidates().filter((c) => this.chosen().has(c.id));
    if (!picked.length || !this.start()) return [];
    const times = spacedTimes(new Date(this.start()), picked.length, this.interval(), this.window());
    return picked.map((c, i) => ({ id: c.id, title: this.titleOf(c), at: times[i] }));
  });
  protected problem = computed(() => {
    if (!this.chosen().size) return 'Escolhe pelo menos um clip';
    if (!this.dest()) return 'Escolhe para onde';
    if (this.dest()!.needs_reconnect) return 'Esta conta precisa de voltar a ser ligada';
    if (!this.start() || new Date(this.start()).getTime() < Date.now()) return 'O início tem de ser no futuro';
    if (this.useWindow() && !(this.windowStart() < this.windowEnd())) return 'As horas permitidas têm de começar antes de acabar';
    const untitled = this.candidates().filter((c) => this.chosen().has(c.id) && !c.title && !c.publications[0]?.title);
    if (untitled.length) return `${untitled.length === 1 ? '1 clip não tem' : untitled.length + ' clips não têm'} título: escreve-o no editor`;
    return null;
  });
  protected upcoming = computed(() => this.byDay(
    this.rows().filter((p) => p.status === 'QUEUED' || p.status === 'UPLOADING'),
    (p) => p.scheduled_at ?? new Date(this.now()).toISOString()));
  protected sent = computed(() => this.byDay(
    this.rows().filter((p) => p.status === 'PUBLISHED' && p.published_at
      && new Date(p.published_at).getTime() > this.now() - WEEK_MS), (p) => p.published_at!, true));

  constructor() {
    inject(Events).stream.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e.type === 'clip.updated' || e.type === 'events.reconnected') void this.load();
    });
    const timer = setInterval(() => {
      this.now.set(Date.now());
      void this.load();
    }, 30_000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  async ngOnInit(): Promise<void> {
    this.restore();
    await this.load();
  }

  async load(): Promise<void> {
    try {
      const [rows, approved, sent, yt, tt] = await Promise.all([
        this.api.allPublications(), this.api.clips({ status: 'APPROVED' }), this.api.clips({ status: 'PUBLISHED' }),
        this.api.youtube(), this.api.tiktok(),
      ]);
      this.rows.set(rows);
      this.clips.set([...approved, ...sent]);
      const dests: Destination[] = [
        ...yt.accounts.map((a) => ({ ...a, platform: 'youtube' as const, key: 'youtube:' + a.channel_id })),
        ...tt.accounts.map((a) => ({ ...a, platform: 'tiktok' as const, key: 'tiktok:' + a.channel_id })),
      ];
      this.destinations.set(dests);
      if (!dests.some((d) => d.key === this.destKey())) this.destKey.set(dests.find((d) => !d.needs_reconnect)?.key ?? '');
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  protected setDest(key: string): void {
    this.destKey.set(key);
    const ids = new Set(this.candidates().map((c) => c.id));
    this.chosen.update((set) => new Set([...set].filter((id) => ids.has(id))));
    this.remember();
  }

  protected toggle(id: string): void {
    this.chosen.update((set) => {
      const next = new Set(set);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  protected chooseAll(on: boolean): void {
    this.chosen.set(on ? new Set(this.candidates().map((c) => c.id)) : new Set());
  }

  async schedule(): Promise<void> {
    const d = this.dest();
    if (!d || this.problem()) return;
    const n = this.chosen().size;
    const first = this.preview()[0]?.at;
    const last = this.preview()[n - 1]?.at;
    if (!confirm(`Agendar ${n} ${n === 1 ? 'clip' : 'clips'} para ${d.title}, de ${this.dayTime(first)} a ${this.dayTime(last)}?`)) return;
    this.busy.set(true);
    try {
      const w = this.window();
      await this.api.schedule({
        clip_ids: this.preview().map((r) => r.id), platform: d.platform, account_id: d.channel_id,
        privacy: d.platform === 'youtube' ? this.privacy() : undefined, start_at: new Date(this.start()).toISOString(),
        interval_minutes: this.interval(), window_start: w?.[0] ?? null, window_end: w?.[1] ?? null,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      });
      this.notice.set(`${n} ${n === 1 ? 'clip agendado' : 'clips agendados'} para ${d.title}.`);
      this.chosen.set(new Set());
      await this.load();
      void this.work.refresh();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }

  protected edit(p: PublicationRow): void {
    this.editing.set(p.id);
    this.editAt.set(toLocalInput(p.scheduled_at ? new Date(p.scheduled_at) : nextHour()));
  }

  async move(p: PublicationRow): Promise<void> {
    if (!this.editAt() || new Date(this.editAt()).getTime() < Date.now()) {
      this.error.set('Escolhe uma hora no futuro');
      return;
    }
    await this.change(p, new Date(this.editAt()).toISOString());
    this.editing.set(null);
  }

  async sendNow(p: PublicationRow): Promise<void> {
    if (confirm(`Enviar «${p.title}» para ${p.account_name} agora?`)) await this.change(p, null);
  }

  private async change(p: PublicationRow, at: string | null): Promise<void> {
    try {
      await this.api.reschedule(p.id, at);
      await this.load();
      this.error.set(null);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  async cancel(p: PublicationRow): Promise<void> {
    if (!confirm(`Cancelar o envio de «${p.title}» para ${p.account_name}? O clip volta a ficar por enviar.`)) return;
    try {
      await this.api.removePublication(p.id);
      await this.load();
      void this.work.refresh();
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  /** Groups by local day: "Hoje", "Amanhã", then the weekday and date. */
  private byDay(items: PublicationRow[], when: (p: PublicationRow) => string, newestFirst = false): Day[] {
    const sorted = [...items].sort((a, b) => when(a).localeCompare(when(b)) * (newestFirst ? -1 : 1));
    const days = new Map<string, Day>();
    for (const p of sorted) {
      const d = new Date(when(p));
      const key = d.toDateString();
      if (!days.has(key)) days.set(key, { key, label: this.dayLabel(d), items: [] });
      days.get(key)!.items.push(p);
    }
    return [...days.values()];
  }

  private dayLabel(d: Date): string {
    const today = new Date(this.now());
    const diff = Math.round((new Date(d.toDateString()).getTime() - new Date(today.toDateString()).getTime()) / 86_400_000);
    const date = d.toLocaleDateString('pt-PT', { weekday: 'long', day: 'numeric', month: 'long' });
    if (diff === 0) return `Hoje, ${date}`;
    if (diff === 1) return `Amanhã, ${date}`;
    if (diff === -1) return `Ontem, ${date}`;
    return date.charAt(0).toUpperCase() + date.slice(1);
  }

  protected remember(): void {
    try {
      localStorage.setItem(KEY, JSON.stringify({ dest: this.destKey(), interval: this.interval(), useWindow: this.useWindow(),
        windowStart: this.windowStart(), windowEnd: this.windowEnd() }));
    } catch {
      // storage unavailable: the choices last until the page is closed
    }
  }

  private restore(): void {
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) ?? 'null');
      if (!saved) return;
      this.destKey.set(saved.dest ?? '');
      if (INTERVALS.includes(saved.interval)) this.interval.set(saved.interval);
      this.useWindow.set(saved.useWindow ?? true);
      if (saved.windowStart) this.windowStart.set(saved.windowStart);
      if (saved.windowEnd) this.windowEnd.set(saved.windowEnd);
    } catch {
      // nothing saved, or storage unavailable
    }
  }

  protected minutesLabel = (m: number) => (m < 60 ? `${m} min` : m % 1440 === 0 ? `${m / 1440} dia` : `${m / 60} h`)
    .replace(/^1\.5 h$/, '1 h 30');
  /** The clip's title, or the one it was sent with. */
  protected titleOf = (c: Clip) => c.title || c.publications.find((p) => p.title)?.title || 'Sem título';
  protected hour = (iso: string) => new Date(iso).toLocaleTimeString('pt-PT', { hour: '2-digit', minute: '2-digit' });
  protected dayTime = (d: Date | undefined) => (d ? d.toLocaleString('pt-PT', { weekday: 'short', day: 'numeric', month: 'numeric',
    hour: '2-digit', minute: '2-digit' }) : '');
  protected channel = (p: PublicationRow) => shortChannel(p.account_name, p.platform);
  protected privacyLabel = (p: PublicationPrivacy) => PRIVACY_LABEL[p];
  protected label = (p: PublicationRow) => publicationLabel(p, this.now());
}

function nextHour(): Date {
  const d = new Date(Date.now() + 60 * 60 * 1000);
  d.setMinutes(0, 0, 0);
  return d;
}
