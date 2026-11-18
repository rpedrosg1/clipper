import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { Topic, TopicCategory, TopicEntry } from '../models';
import { errorMessage, formatRelative } from '../util';

const LANGUAGES: { code: string | null; label: string }[] = [
  { code: null, label: 'Todas as línguas' },
  { code: 'pt', label: 'Português' },
  { code: 'en', label: 'Inglês' },
  { code: 'es', label: 'Espanhol' },
  { code: 'fr', label: 'Francês' },
  { code: 'de', label: 'Alemão' },
];

const MIN_QUERY = 2;
const DEBOUNCE_MS = 250; // wait for a pause in typing: Twitch rate-limits requests

@Component({
  selector: 'app-topics',
  imports: [RouterLink],
  template: `
    <h1>Temas e jogos</h1>
    <p class="sub">
      Segue um jogo ou categoria da Twitch (ex.: GTA) e vê quem tem mais espectadores nesse momento.
      Atualiza sozinho a cada 5 minutos. Para cada streamer do top podes <b>monitorizar</b> (avisa quando entra em direto)
      ou <b>monitorizar e gravar</b> (pede-te para confirmares que tens permissão).
    </p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }
    @if (notice()) {
      <div class="banner ok" role="status">{{ notice() }}</div>
    }

    <div class="add-form topic-search">
      <div class="combo">
        <label class="field">
          <span>Procurar jogo ou categoria na Twitch</span>
          <input type="text" role="combobox" name="q" maxlength="100" autocomplete="off"
                 placeholder="Começa a escrever, ex.: Grand Theft Auto"
                 aria-autocomplete="list" aria-controls="cat-options" [attr.aria-expanded]="open()"
                 [attr.aria-activedescendant]="active() >= 0 ? 'cat-' + active() : null"
                 [value]="query()" (input)="onType($any($event.target).value)" (keydown)="onKey($event)"
                 (focus)="onFocus()" (blur)="open.set(false)" />
        </label>
        @if (open()) {
          <ul id="cat-options" class="combo-list" role="listbox" aria-label="Sugestões">
            @for (c of suggestions(); track c.id; let i = $index) {
              <li [id]="'cat-' + i" role="option" [class.active]="i === active()" [class.off]="isFollowed(c.id)"
                  [attr.aria-selected]="i === active()" [attr.aria-disabled]="isFollowed(c.id)"
                  (mousedown)="$event.preventDefault()" (mouseenter)="active.set(i)" (click)="follow(c)">
                @if (c.box_art_url) { <img [src]="c.box_art_url" alt="" width="27" height="36" loading="lazy" /> }
                <span class="cat-name">{{ c.name }}</span>
                @if (isFollowed(c.id)) { <span class="pill on">Já segues</span> }
                @else { <span class="muted subline">Seguir</span> }
              </li>
            } @empty {
              <li class="muted combo-note" role="presentation">
                {{ searchError() || (searching() ? 'A procurar…' : 'Nenhum resultado para "' + query().trim() + '".') }}
              </li>
            }
          </ul>
        }
      </div>
      <label class="field">
        <span>Quantos do top</span>
        <select #n (change)="topN.set(+n.value)">
          @for (k of [1, 3, 5, 10]; track k) { <option [value]="k" [selected]="k === topN()">{{ k }}</option> }
        </select>
      </label>
      <label class="field">
        <span>Língua</span>
        <select #lang (change)="language.set(lang.value || null)">
          @for (l of languages; track l.label) { <option [value]="l.code ?? ''">{{ l.label }}</option> }
        </select>
      </label>
      <label class="topic-auto"><input type="checkbox" #auto (change)="autoAdd.set(auto.checked)" /> Monitorizar o top automaticamente</label>
    </div>

    @if (popular().length) {
      <h2 class="popular-title">Populares agora na Twitch</h2>
      <p class="muted subline" style="margin-top:0">Ordenados por espectadores. Clica para seguir, com as opções acima.</p>
      <ul class="popular">
        @for (c of popular(); track c.id) {
          <li>
            <button type="button" [disabled]="busy() || isFollowed(c.id)" (click)="follow(c)"
                    [attr.aria-label]="(isFollowed(c.id) ? 'Já segues ' : 'Seguir ') + c.name">
              @if (c.box_art_url) { <img [src]="c.box_art_url" alt="" width="72" height="96" loading="lazy" /> }
              <span class="popular-name">{{ c.name }}</span>
              <span class="muted subline">{{ isFollowed(c.id) ? 'Já segues' : '+ Seguir' }}</span>
            </button>
          </li>
        }
      </ul>
    } @else if (popularError()) {
      <p class="muted">Não foi possível obter os temas populares: {{ popularError() }}</p>
    }

    @for (t of topics(); track t.id) {
      <section class="topic">
        <header class="topic-head">
          @if (t.box_art_url) { <img [src]="t.box_art_url" alt="" width="48" height="64" /> }
          <div style="flex:1">
            <h2 style="margin:0">{{ t.name }}</h2>
            <div class="muted subline">
              Top {{ t.top_n }} · {{ langLabel(t.language) }} ·
              {{ t.checked_at ? 'atualizado ' + relative(t.checked_at) : 'ainda não verificado' }}
              @if (t.auto_add) { · <b>monitoriza o top automaticamente</b> }
            </div>
            @if (t.error) { <div class="rec-state warn">Falhou a última verificação: {{ t.error }}</div> }
          </div>
          <div class="actions">
            <label class="subline"><input type="checkbox" [checked]="t.auto_add" (change)="update(t, { auto_add: $any($event.target).checked })" /> Automático</label>
            <select [value]="t.top_n" aria-label="Quantos streamers" (change)="update(t, { top_n: +$any($event.target).value })">
              @for (k of [1, 3, 5, 10]; track k) { <option [value]="k" [selected]="k === t.top_n">Top {{ k }}</option> }
            </select>
            <select aria-label="Língua" (change)="update(t, { language: $any($event.target).value || null })">
              @for (l of languages; track l.label) { <option [value]="l.code ?? ''" [selected]="l.code === t.language">{{ l.label }}</option> }
            </select>
            <button class="btn small" type="button" (click)="refresh(t)">Atualizar</button>
            <button class="btn small danger" type="button" (click)="remove(t)">Deixar de seguir</button>
          </div>
        </header>
        <div class="scroll">
          <table>
            <thead>
              <tr><th class="num">#</th><th>Streamer</th><th>Agora</th><th>Título</th><th>No Clipper</th></tr>
            </thead>
            <tbody>
              @for (e of t.top; track e.login; let i = $index) {
                <tr>
                  <td class="num muted">{{ i + 1 }}</td>
                  <td>
                    <a class="name" [href]="'https://twitch.tv/' + e.login" target="_blank" rel="noopener noreferrer">{{ e.name }}</a>
                    @if (e.language) { <div class="muted subline">{{ e.language.toUpperCase() }}</div> }
                  </td>
                  <td style="white-space:nowrap"><span aria-hidden="true">👁</span>&nbsp;<b>{{ viewers(e.viewers) }}</b> a ver</td>
                  <td class="muted" style="max-width:28rem">{{ e.title }}</td>
                  <td style="white-space:nowrap">
                    @if (e.streamer; as st) {
                      <a routerLink="/streamers" class="pill on">{{ st.recording_enabled ? '● A gravar' : 'Monitorizado' }}</a>
                      @if (!st.recording_enabled) {
                        <button class="btn small" type="button" (click)="followEntry(t, e, true)">Gravar também</button>
                      }
                    } @else {
                      <button class="btn small" type="button" [disabled]="busy()" (click)="followEntry(t, e, false)">Monitorizar</button>
                      <button class="btn small primary" type="button" [disabled]="busy()" (click)="followEntry(t, e, true)">Monitorizar e gravar</button>
                    }
                  </td>
                </tr>
              } @empty {
                <tr><td colspan="5" class="muted">Ninguém em direto neste tema{{ t.language ? ' nesta língua' : '' }} agora.</td></tr>
              }
            </tbody>
          </table>
        </div>
      </section>
    } @empty {
      @if (loaded()) {
        <p class="muted">Ainda não segues nenhum tema. Procura um jogo acima para começar.</p>
      } @else {
        <p class="muted">A carregar…</p>
      }
    }
  `,
})
export class TopicsPage implements OnInit {
  private api = inject(Api);
  protected topics = signal<Topic[]>([]);
  protected popular = signal<TopicCategory[]>([]);
  protected popularError = signal<string | null>(null);
  protected query = signal('');
  protected suggestions = signal<TopicCategory[]>([]);
  protected searchError = signal<string | null>(null);
  protected open = signal(false);
  protected active = signal(-1);
  private searchCache = new Map<string, TopicCategory[]>(); // retyping or deleting costs no Twitch request
  private searchSeq = 0; // only the answer to the latest text is shown
  private debounce?: ReturnType<typeof setTimeout>;
  protected error = signal<string | null>(null);
  protected notice = signal<string | null>(null);
  protected loaded = signal(false);
  protected busy = signal(false);
  protected searching = signal(false);
  protected topN = signal(3);
  protected language = signal<string | null>(null);
  protected autoAdd = signal(false);
  protected languages = LANGUAGES;

  constructor() {
    const timer = setInterval(() => void this.load(), 60_000); // the worker refreshes every 5 min
    inject(DestroyRef).onDestroy(() => {
      clearInterval(timer);
      clearTimeout(this.debounce);
    });
  }

  async ngOnInit(): Promise<void> {
    void this.loadPopular();
    await this.load();
  }

  private async loadPopular(): Promise<void> {
    try {
      this.popular.set(await this.api.popularTopics());
    } catch (e) {
      this.popularError.set(errorMessage(e));
    }
  }

  private async load(): Promise<void> {
    try {
      this.topics.set(await this.api.topics());
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.loaded.set(true);
    }
  }

  protected isFollowed = (id: string) => this.topics().some((t) => t.category_id === id);
  protected relative = (iso: string | null) => formatRelative(iso);
  protected viewers = (n: number) => n.toLocaleString('pt-PT');
  protected langLabel = (code: string | null) =>
    LANGUAGES.find((l) => l.code === code)?.label ?? (code ?? '').toUpperCase();

  // ------------------------------------------------- suggestions while typing
  onType(value: string): void {
    this.query.set(value);
    this.active.set(-1);
    this.searchError.set(null);
    clearTimeout(this.debounce);
    const seq = ++this.searchSeq;
    const q = value.trim().toLowerCase();
    if (q.length < MIN_QUERY) {
      this.searching.set(false);
      this.suggestions.set([]);
      this.open.set(false);
      return;
    }
    this.open.set(true);
    const cached = this.searchCache.get(q);
    if (cached) {
      this.searching.set(false);
      this.suggestions.set(cached);
      return;
    }
    this.searching.set(true);
    this.debounce = setTimeout(() => void this.fetchSuggestions(q, seq), DEBOUNCE_MS);
  }

  private async fetchSuggestions(q: string, seq: number): Promise<void> {
    try {
      const found = await this.api.searchTopics(q);
      this.searchCache.set(q, found);
      if (seq === this.searchSeq) this.suggestions.set(found);
    } catch (e) {
      if (seq === this.searchSeq) {
        this.suggestions.set([]);
        this.searchError.set(errorMessage(e));
      }
    } finally {
      if (seq === this.searchSeq) this.searching.set(false);
    }
  }

  onFocus(): void {
    if (this.query().trim().length >= MIN_QUERY) this.open.set(true);
  }

  onKey(event: KeyboardEvent): void {
    const count = this.suggestions().length;
    if (event.key === 'Escape') {
      if (this.open()) event.preventDefault();
      this.open.set(false);
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (!this.open()) this.onFocus();
      if (!count) return;
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const from = this.active() < 0 && step < 0 ? 0 : this.active();
      this.active.set((from + step + count) % count);
      document.getElementById(`cat-${this.active()}`)?.scrollIntoView({ block: 'nearest' });
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const c = this.open() ? this.suggestions()[this.active()] : undefined;
      if (c) void this.follow(c);
    }
  }

  async follow(c: TopicCategory): Promise<void> {
    if (this.busy() || this.isFollowed(c.id)) return;
    await this.run(async () => {
      const t = await this.api.createTopic({
        category_id: c.id, name: c.name, box_art_url: c.box_art_url,
        top_n: this.topN(), language: this.language(), auto_add: this.autoAdd(),
      });
      this.topics.update((ts) => [...ts, t]);
      clearTimeout(this.debounce);
      this.searchSeq++;
      this.query.set('');
      this.suggestions.set([]);
      this.open.set(false);
      this.active.set(-1);
      this.searching.set(false);
      this.notice.set(`A seguir ${t.name}.`);
    });
  }

  async update(t: Topic, body: Partial<Pick<Topic, 'top_n' | 'language' | 'auto_add' | 'enabled'>>): Promise<void> {
    await this.run(async () => this.replace(await this.api.updateTopic(t.id, body)));
  }

  async refresh(t: Topic): Promise<void> {
    await this.run(async () => this.replace(await this.api.refreshTopic(t.id)));
  }

  async remove(t: Topic): Promise<void> {
    if (!confirm(`Deixar de seguir ${t.name}? Os streamers já adicionados continuam na página Streamers.`)) return;
    await this.run(async () => {
      await this.api.deleteTopic(t.id);
      this.topics.update((ts) => ts.filter((x) => x.id !== t.id));
    });
  }

  async followEntry(t: Topic, e: TopicEntry, record: boolean): Promise<void> {
    if (record && !confirm(
      `Gravar ${e.name}?\n\nAo confirmar, registas que tens permissão deste streamer para fazer clips ` +
      `(fica "Permissão: Concedida"). Podes mudar isso a qualquer momento na página Streamers.`)) return;
    await this.run(async () => {
      await this.api.followFromTopic(t.id, e.login, record);
      this.notice.set(record ? `${e.name} adicionado e a gravar quando estiver em direto.` : `${e.name} adicionado à monitorização.`);
      await this.load();
    });
  }

  private replace(t: Topic): void {
    this.topics.update((ts) => ts.map((x) => (x.id === t.id ? t : x)));
  }

  private async run(fn: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    this.notice.set(null);
    try {
      await fn();
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}
