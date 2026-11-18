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

    <form class="add-form" (submit)="search($event, q.value)">
      <label class="field" style="flex:1; min-width:16rem">
        <span>Procurar jogo ou categoria na Twitch</span>
        <input #q type="text" role="searchbox" name="q" required maxlength="100" placeholder="ex.: Grand Theft Auto, Just Chatting" autocomplete="off" />
      </label>
      <button class="btn primary" type="submit" [disabled]="searching()">{{ searching() ? 'A procurar…' : 'Procurar' }}</button>
    </form>

    @if (results(); as rs) {
      @if (rs.length) {
        <div class="topic-results">
          <div class="topic-options">
            <label>Quantos streamers do top:
              <select #n (change)="topN.set(+n.value)">
                @for (k of [1, 3, 5, 10]; track k) { <option [value]="k" [selected]="k === topN()">{{ k }}</option> }
              </select>
            </label>
            <label>Língua:
              <select #lang (change)="language.set(lang.value || null)">
                @for (l of languages; track l.label) { <option [value]="l.code ?? ''">{{ l.label }}</option> }
              </select>
            </label>
            <label><input type="checkbox" #auto (change)="autoAdd.set(auto.checked)" /> Monitorizar o top automaticamente</label>
          </div>
          <ul class="cat-list">
            @for (c of rs; track c.id) {
              <li>
                @if (c.box_art_url) { <img [src]="c.box_art_url" alt="" width="36" height="48" loading="lazy" /> }
                <span class="cat-name">{{ c.name }}</span>
                @if (isFollowed(c.id)) {
                  <span class="pill on">Já segues</span>
                } @else {
                  <button class="btn small primary" type="button" [disabled]="busy()" (click)="follow(c)">Seguir</button>
                }
              </li>
            }
          </ul>
        </div>
      } @else {
        <p class="muted">Nenhuma categoria encontrada. Experimenta outro nome.</p>
      }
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
  protected results = signal<TopicCategory[] | null>(null);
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
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  async ngOnInit(): Promise<void> {
    await this.load();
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

  async search(event: Event, q: string): Promise<void> {
    event.preventDefault();
    if (!q.trim()) return;
    this.searching.set(true);
    this.error.set(null);
    try {
      this.results.set(await this.api.searchTopics(q.trim()));
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.searching.set(false);
    }
  }

  async follow(c: TopicCategory): Promise<void> {
    await this.run(async () => {
      const t = await this.api.createTopic({
        category_id: c.id, name: c.name, box_art_url: c.box_art_url,
        top_n: this.topN(), language: this.language(), auto_add: this.autoAdd(),
      });
      this.topics.update((ts) => [...ts, t]);
      this.results.set(null);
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
