import { Component, ElementRef, OnDestroy, effect, input, output, signal, viewChild } from '@angular/core';
import { CAM_BORDER, DEFAULT_CAM_SIZE, DEFAULT_CORNER, DEFAULT_SPLIT, Rect, camWindow, clipLayout, coverRect, drawClipText, splitHeights,
  textPlaces } from './clip-formats';
import { CamCorner, ClipTemplate, FacecamBox, SubtitleStyle, WordStyle } from './models';

const WIDTH = 360; // a third of 1080: sharp enough, cheap to draw every frame
const HEIGHT = 640;

/**
 * The clip format drawn live over the original video, so size, position and blur can be judged in motion.
 * Approximates the ffmpeg render (same geometry, similar blur); text is not drawn.
 */
@Component({
  selector: 'app-layout-preview',
  template: `
    <div class="live-preview">
      <canvas #canvas [width]="width" [height]="height" role="img" [attr.aria-label]="label()"></canvas>
      <video #source [src]="src()" [muted]="true" playsinline [loop]="!follow()" preload="auto" hidden
             (loadedmetadata)="ready($any($event.target))" (seeked)="draw()" (play)="playing.set(true); loop()"
             (pause)="playing.set(false)" (error)="failed.set(true)"></video>
      @if (notes().length && !failed()) {
        <ul class="live-preview-notes" role="status">
          @for (n of notes(); track n) { <li>{{ n }}</li> }
        </ul>
      }
      @if (failed()) {
        <p class="live-preview-empty">Sem pré-visualização: o vídeo original já não existe.</p>
      } @else if (!follow()) {
        <button class="live-preview-play" type="button" (click)="toggle()"
                [attr.aria-label]="playing() ? 'Pausar a pré-visualização' : 'Ver a pré-visualização a mexer'">
          {{ playing() ? '❚❚' : '▶' }}
        </button>
      }
    </div>
  `,
})
export class LayoutPreview implements OnDestroy {
  src = input.required<string>();
  template = input.required<ClipTemplate>();
  cropX = input(0.5);
  fill = input(1);
  blur = input(12);
  dim = input(8);
  /** Gameplay Focus: the facecam box in the original picture, its corner and width. */
  cam = input<FacecamBox | null>(null);
  camCorner = input<CamCorner>(DEFAULT_CORNER);
  camSize = input(DEFAULT_CAM_SIZE);
  /** Split Screen: share of the height for the facecam. */
  split = input(DEFAULT_SPLIT);
  /** Text drawn over the picture, to judge its place (approximate letters). */
  title = input('');
  subtitle = input('');
  subtitleStyles = input<WordStyle[]>([]);
  subtitleStyle = input<SubtitleStyle>('classic');
  /** Height chosen for the subtitles (middle of the line, share of the height); null = automatic. */
  subtitleY = input<number | null>(null);
  /** Where the automatic subtitles are centred, as a share of the height (for a slider to start from). */
  autoSubtitleY = output<number>();
  private lastAuto = -1;
  /** Height chosen for the title (middle, share of the height); null = automatic, above the picture. */
  titleY = input<number | null>(null);
  /** Roughly where the automatic title is, as a share of the height. */
  autoTitleY = output<number>();
  private lastAutoTitle = -1;
  /** Second of the original video to start at. */
  start = input(0);
  /** Second of the original video where the big player's clip begins (the clip may be cut). */
  offset = input(0);
  /** A player showing the same footage: the preview then plays, pauses and seeks with it, frame by frame. */
  follow = input<HTMLVideoElement | null>(null);
  label = input('Pré-visualização do clip');

  protected readonly width = WIDTH;
  protected readonly height = HEIGHT;
  protected playing = signal(false);
  protected failed = signal(false);
  /** Warnings about the result: camera enlarged too much, facecam repeated inside the game. */
  protected notes = signal<string[]>([]);
  private canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('canvas');
  private video = viewChild.required<ElementRef<HTMLVideoElement>>('source');
  private back = document.createElement('canvas');
  private frame = 0;

  constructor() {
    effect(() => {
      // redraw when any choice changes, also while paused
      this.template(); this.cropX(); this.fill(); this.blur(); this.dim(); this.cam(); this.camCorner(); this.camSize(); this.split(); this.title(); this.subtitle(); this.subtitleY(); this.titleY(); this.subtitleStyles(); this.subtitleStyle();
      this.draw();
    });
    effect(() => {
      const at = this.start();
      const v = this.video().nativeElement;
      if (!this.follow() && v.readyState >= 1 && Math.abs(v.currentTime - at) > 0.5) v.currentTime = at;
    });
    effect((onCleanup) => {
      const master = this.follow();
      if (!master) return;
      const sync = () => this.syncTo(master);
      const events = ['play', 'pause', 'seeking', 'seeked', 'ratechange', 'ended'];
      events.forEach((e) => master.addEventListener(e, sync));
      onCleanup(() => events.forEach((e) => master.removeEventListener(e, sync)));
    });
  }

  /** Same moment as the big player: exact when paused, within a quarter of a second while playing. */
  private syncTo(master: HTMLVideoElement): void {
    const v = this.video()?.nativeElement;
    if (!v || v.readyState < 1) return;
    v.playbackRate = master.playbackRate;
    const at = master.currentTime + this.offset();
    if (Math.abs(v.currentTime - at) > (master.paused ? 0.02 : 0.25)) v.currentTime = at;
    if (master.paused && !v.paused) v.pause();
    else if (!master.paused && v.paused) void v.play().catch(() => undefined);
  }

  ready(v: HTMLVideoElement): void {
    this.failed.set(false);
    v.muted = true; // Angular does not apply the static attribute; without it the browser refuses to start it alone
    const master = this.follow();
    if (master) {
      this.syncTo(master);
      v.currentTime = master.currentTime + this.offset();
      return;
    }
    v.currentTime = Math.min(this.start(), Math.max(0, v.duration - 0.5));
    void v.play().catch(() => undefined); // muted, so the browser allows it
  }

  toggle(): void {
    const v = this.video().nativeElement;
    v.muted = true;
    if (v.paused) void v.play().catch(() => undefined);
    else v.pause();
  }

  loop(): void {
    cancelAnimationFrame(this.frame);
    const step = () => {
      this.draw();
      const master = this.follow();
      if (master) this.syncTo(master);
      if (!this.video().nativeElement.paused) this.frame = requestAnimationFrame(step);
    };
    this.frame = requestAnimationFrame(step);
  }

  draw(): void {
    const v = this.video()?.nativeElement;
    const ctx = this.canvas()?.nativeElement.getContext('2d');
    if (!v || !ctx || v.readyState < 2 || !v.videoWidth) return;
    const sw = v.videoWidth;
    const sh = v.videoHeight;
    const k = WIDTH / 1080;
    const cam = this.cam();
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, WIDTH, HEIGHT);
    if (this.template() === 'split' && cam) this.drawSplit(ctx, v, sw, sh, cam, k);
    else this.drawPicture(ctx, v, sw, sh, cam, k);
    const places = textPlaces(this.template(), sw, sh, this.fill(), this.split(), !!cam, this.subtitleY());
    const auto = textPlaces(this.template(), sw, sh, this.fill(), this.split(), !!cam, null);
    const autoY = Math.round(((auto.subtitleMiddle ?? auto.subtitleTop + 43) / 1920) * 100) / 100;
    if (autoY !== this.lastAuto) {
      this.lastAuto = autoY;
      this.autoSubtitleY.emit(autoY);
    }
    const autoTitle = Math.round(((auto.titleBottom - 50) / 1920) * 100) / 100; // a one-line title, 88 px
    if (autoTitle !== this.lastAutoTitle) {
      this.lastAutoTitle = autoTitle;
      this.autoTitleY.emit(autoTitle);
    }
    const titleY = this.titleY();
    places.titleMiddle = titleY === null ? null : Math.round(titleY * 1920);
    drawClipText(ctx, places, { title: this.title(), subtitle: this.subtitle(), styles: this.subtitleStyles(), style: this.subtitleStyle() }, k);
  }

  private drawPicture(ctx: CanvasRenderingContext2D, v: HTMLVideoElement, sw: number, sh: number,
                      cam: FacecamBox | null, k: number): void {
    const layout = clipLayout(this.template(), sw, sh, this.cropX(), this.fill());
    if (layout.background) this.drawBackground(ctx, v, sw, sh);
    const { source: s, target: t } = layout;
    ctx.drawImage(v, s.x, s.y, s.w, s.h, t.x * k, t.y * k, t.w * k, t.h * k);
    if (this.template() !== 'gameplay' || !cam) {
      this.setNotes([]);
      return;
    }
    const win = camWindow(this.camCorner(), this.camSize(), cam, sw, sh, this.fill());
    ctx.fillStyle = '#fff';
    ctx.fillRect(win.x * k, win.y * k, (win.w + 2 * CAM_BORDER) * k, (win.h + 2 * CAM_BORDER) * k);
    ctx.drawImage(v, cam.x * sw, cam.y * sh, cam.w * sw, cam.h * sh,
                  (win.x + CAM_BORDER) * k, (win.y + CAM_BORDER) * k, win.w * k, win.h * k);
    this.setNotes(this.warnings(win.w / (cam.w * sw), s, cam, sw, sh));
  }

  /** Same steps as `split_filter`: the facecam box covers the top, the game covers the rest. */
  private drawSplit(ctx: CanvasRenderingContext2D, v: HTMLVideoElement, sw: number, sh: number,
                    cam: FacecamBox, k: number): void {
    const [top, bottom] = splitHeights(this.split());
    const box = { x: cam.x * sw, y: cam.y * sh, w: cam.w * sw, h: cam.h * sh };
    const c = coverRect(box, 1080, top);
    ctx.drawImage(v, c.x, c.y, c.w, c.h, 0, 0, WIDTH, top * k);
    const g = coverRect({ x: 0, y: 0, w: sw, h: sh }, 1080, bottom, this.cropX());
    ctx.drawImage(v, g.x, g.y, g.w, g.h, 0, top * k, WIDTH, bottom * k);
    this.setNotes(this.warnings(1080 / c.w, g, cam, sw, sh));
  }

  private warnings(zoom: number, shown: Rect, cam: FacecamBox, sw: number, sh: number): string[] {
    const out: string[] = [];
    if (zoom > 3.5) out.push(`Câmara ampliada ${zoom.toFixed(1).replace('.', ',')}×: pode ficar desfocada.`);
    const box = { x: cam.x * sw, y: cam.y * sh, w: cam.w * sw, h: cam.h * sh };
    const ow = Math.max(0, Math.min(box.x + box.w, shown.x + shown.w) - Math.max(box.x, shown.x));
    const oh = Math.max(0, Math.min(box.y + box.h, shown.y + shown.h) - Math.max(box.y, shown.y));
    if (ow * oh > 0.5 * box.w * box.h) out.push('A facecam original também aparece no jogo: muda a parte da imagem.');
    return out;
  }

  private setNotes(notes: string[]): void {
    if (notes.join('|') !== this.notes().join('|')) this.notes.set(notes);
  }

  /** Like ffmpeg: fill a quarter-size frame, blur it there, scale it up and darken it. */
  private drawBackground(ctx: CanvasRenderingContext2D, v: HTMLVideoElement, sw: number, sh: number): void {
    const bw = WIDTH / 4;
    const bh = HEIGHT / 4;
    this.back.width = bw;
    this.back.height = bh;
    const b = this.back.getContext('2d', { willReadFrequently: true })!;
    const sigma = (this.blur() * bw) / 270; // ffmpeg blurs a 270 px wide frame with sigma = blur
    const margin = sigma * 3; // drawn past the edges, so the blur does not fade into black there
    const scale = Math.max((bw + 2 * margin) / sw, (bh + 2 * margin) / sh);
    const w = sw * scale;
    const h = sh * scale;
    b.filter = `blur(${sigma}px)`;
    b.drawImage(v, (bw - w) / 2, (bh - h) / 2, w, h);
    b.filter = 'none';
    this.darken(b, bw, bh);
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(this.back, 0, 0, WIDTH, HEIGHT);
  }

  /** ffmpeg's eq=brightness subtracts from the luma (TV range), so it is a subtraction, not a dark veil. */
  private darken(b: CanvasRenderingContext2D, bw: number, bh: number): void {
    const drop = (this.dim() / 100) * 255 * (255 / 219);
    if (drop <= 0) return;
    const image = b.getImageData(0, 0, bw, bh);
    const d = image.data;
    for (let i = 0; i < d.length; i += 4) {
      d[i] -= drop; // Uint8ClampedArray: stops at 0 by itself
      d[i + 1] -= drop;
      d[i + 2] -= drop;
    }
    b.putImageData(image, 0, 0);
  }

  ngOnDestroy(): void {
    cancelAnimationFrame(this.frame);
    const v = this.video()?.nativeElement;
    if (v) {
      v.pause();
      v.removeAttribute('src'); // frees the connection (HTTP/1.1 allows only 6 per server)
      v.load();
    }
  }
}
