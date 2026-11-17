import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { DetectionSettings, MomentsSummary } from '../models';
import { errorMessage } from '../util';

type Weights = DetectionSettings['weights'];
const WEIGHT_LABEL: Record<keyof Weights, { name: string; help: string }> = {
  chat_rate: { name: 'Ritmo do chat', help: 'Mensagens por segundo face ao normal do canal.' },
  audio_loudness: { name: 'Áudio', help: 'Volume face ao normal do streamer (gritos, explosões, risos altos).' },
  reaction_rate: { name: 'Reações', help: 'Emotes e risos no chat (KEKW, LUL, kkkk, ahahah…).' },
};

@Component({
  selector: 'app-settings',
  imports: [RouterLink],
  template: `
    <h1>Definições</h1>
    <p class="sub">
      Afina a deteção de momentos. As alterações aplicam-se em segundos, sem reiniciar nada, e ficam no registo de
      atividade. Usa as avaliações 👍 / 👎 da página <a routerLink="/momentos">Momentos</a> para decidir.
    </p>

    @if (error()) {
      <div class="banner" role="alert">{{ error() }}</div>
    }
    @if (saved()) {
      <div class="banner ok" role="status">Guardado. O detetor aplica as novas definições no próximo ciclo (≈5 s).</div>
    }

    @if (form(); as f) {
      <h2 style="margin-top:0">Limiar de deteção</h2>
      <div class="setting">
        <label for="threshold">Pontuação mínima para guardar um momento: <b>{{ pct(f.engagement_threshold) }}</b></label>
        <input id="threshold" type="range" min="0.05" max="0.95" step="0.01" [value]="f.engagement_threshold"
               (input)="set('engagement_threshold', +$any($event.target).value)" />
        <p class="muted">Mais baixo = mais momentos (e mais falsos positivos). Mais alto = só os picos fortes.</p>
        @if (summary(); as s) {
          @if (s.avg_engagement_good !== null && s.avg_engagement_bad !== null) {
            <p class="hint">
              Pelas tuas avaliações: os bons têm em média <b>{{ pct(s.avg_engagement_good) }}</b> e os maus
              <b>{{ pct(s.avg_engagement_bad) }}</b>. Um limiar entre os dois ({{ pct(suggested()!) }}) corta a maioria dos maus.
              <button class="btn small" type="button" (click)="set('engagement_threshold', suggested()!)">Usar {{ pct(suggested()!) }}</button>
            </p>
          } @else {
            <p class="hint muted">Avalia alguns momentos bons e maus para veres aqui uma sugestão de limiar ({{ s.good }} bons, {{ s.bad }} maus até agora).</p>
          }
        }
      </div>

      <h2>Peso de cada sinal</h2>
      <p class="muted">Quanto conta cada sinal na pontuação. Os pesos são relativos: só a proporção entre eles importa.</p>
      @for (k of weightKeys; track k) {
        <div class="setting">
          <label [for]="'w-' + k">{{ weightLabel[k].name }}: <b>{{ share(k) }}</b> do total</label>
          <input [id]="'w-' + k" type="range" min="0" max="1" step="0.05" [value]="f.weights[k]"
                 (input)="setWeight(k, +$any($event.target).value)" />
          <p class="muted">{{ weightLabel[k].help }}</p>
        </div>
      }

      <h2>Desfasamento do chat</h2>
      <div class="setting">
        <label for="offset">O chat reage <b>{{ f.chat_offset_seconds }} s</b> depois do momento no vídeo</label>
        <input id="offset" type="range" min="-10" max="15" step="1" [value]="f.chat_offset_seconds"
               (input)="set('chat_offset_seconds', +$any($event.target).value)" />
        <p class="muted">Quem vê o direto reage com uns segundos de atraso. Se os momentos aparecem ligeiramente depois da ação, aumenta este valor.</p>
      </div>

      <div class="actions" style="justify-content:flex-start">
        <button class="btn primary" type="button" [disabled]="saving() || !dirty()" (click)="save()">
          {{ saving() ? 'A guardar…' : 'Guardar' }}
        </button>
        <button class="btn" type="button" [disabled]="!dirty()" (click)="undo()">Desfazer</button>
        <button class="btn" type="button" (click)="resetDefaults()">Repor valores do .env</button>
      </div>
    } @else {
      <p class="muted">A carregar…</p>
    }
  `,
})
export class SettingsPage implements OnInit {
  private api = inject(Api);
  protected form = signal<DetectionSettings | null>(null);
  private original = signal<string>('');
  protected summary = signal<MomentsSummary | null>(null);
  protected error = signal<string | null>(null);
  protected saved = signal(false);
  protected saving = signal(false);
  protected weightKeys = Object.keys(WEIGHT_LABEL) as (keyof Weights)[];
  protected weightLabel = WEIGHT_LABEL;
  private defaults: DetectionSettings['defaults'];

  protected dirty = computed(() => JSON.stringify(this.strip(this.form())) !== this.original());
  protected suggested = computed(() => {
    const s = this.summary();
    if (!s || s.avg_engagement_good === null || s.avg_engagement_bad === null) return null;
    return Math.round(((s.avg_engagement_good + s.avg_engagement_bad) / 2) * 100) / 100;
  });

  async ngOnInit(): Promise<void> {
    try {
      const [settings, summary] = await Promise.all([this.api.detectionSettings(), this.api.momentsSummary()]);
      this.defaults = settings.defaults;
      this.form.set(this.strip(settings));
      this.original.set(JSON.stringify(this.strip(settings)));
      this.summary.set(summary);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }

  private strip(s: DetectionSettings | null): DetectionSettings | null {
    if (!s) return null;
    const { defaults, ...rest } = s;
    return { ...rest, weights: { ...rest.weights } };
  }

  set<K extends 'engagement_threshold' | 'chat_offset_seconds'>(key: K, value: number): void {
    this.saved.set(false);
    this.form.update((f) => (f ? { ...f, [key]: value } : f));
  }

  setWeight(key: keyof Weights, value: number): void {
    this.saved.set(false);
    this.form.update((f) => (f ? { ...f, weights: { ...f.weights, [key]: value } } : f));
  }

  protected share(key: keyof Weights): string {
    const w = this.form()?.weights;
    if (!w) return '—';
    const total = w.chat_rate + w.audio_loudness + w.reaction_rate;
    return total > 0 ? `${Math.round((w[key] / total) * 100)}%` : '—';
  }

  async save(): Promise<void> {
    const f = this.form();
    if (!f) return;
    this.saving.set(true);
    this.error.set(null);
    try {
      const saved = await this.api.saveDetectionSettings(f);
      this.form.set(this.strip(saved));
      this.original.set(JSON.stringify(this.strip(saved)));
      this.saved.set(true);
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.saving.set(false);
    }
  }

  undo(): void {
    this.form.set(JSON.parse(this.original()));
    this.saved.set(false);
  }

  resetDefaults(): void {
    if (this.defaults) this.form.set(this.strip({ ...this.defaults }));
    this.saved.set(false);
  }

  protected pct = (v: number) => `${Math.round(v * 100)}%`;
}
