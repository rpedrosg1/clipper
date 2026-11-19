import { Component, ElementRef, OnDestroy, effect, input, signal, viewChild } from '@angular/core';
import { clipLayout } from './clip-formats';
import { ClipTemplate } from './models';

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
  /** Second of the original video to start at. */
  start = input(0);
  /** A player showing the same footage: the preview then plays, pauses and seeks with it, frame by frame. */
  follow = input<HTMLVideoElement | null>(null);
  label = input('Pré-visualização do clip');

  protected readonly width = WIDTH;
  protected readonly height = HEIGHT;
  protected playing = signal(false);
  protected failed = signal(false);
  private canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('canvas');
  private video = viewChild.required<ElementRef<HTMLVideoElement>>('source');
  private back = document.createElement('canvas');
  private frame = 0;

  constructor() {
    effect(() => {
      // redraw when any choice changes, also while paused
      this.template(); this.cropX(); this.fill(); this.blur(); this.dim();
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
    if (Math.abs(v.currentTime - master.currentTime) > (master.paused ? 0.02 : 0.25)) v.currentTime = master.currentTime;
    if (master.paused && !v.paused) v.pause();
    else if (!master.paused && v.paused) void v.play().catch(() => undefined);
  }

  ready(v: HTMLVideoElement): void {
    this.failed.set(false);
    v.muted = true; // Angular does not apply the static attribute; without it the browser refuses to start it alone
    const master = this.follow();
    if (master) {
      this.syncTo(master);
      v.currentTime = master.currentTime;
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
    const layout = clipLayout(this.template(), sw, sh, this.cropX(), this.fill());
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, WIDTH, HEIGHT);
    if (layout.background) this.drawBackground(ctx, v, sw, sh);
    const { source: s, target: t } = layout;
    ctx.drawImage(v, s.x, s.y, s.w, s.h, t.x * k, t.y * k, t.w * k, t.h * k);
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
