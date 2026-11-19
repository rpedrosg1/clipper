import { ClipTemplate } from './models';

export interface ClipFormat {
  template: ClipTemplate;
  subtitles_enabled: boolean;
  crop_x: number;
  fill: number; // Full Screen: 0 = whole picture, 1 = screen filled
}

export const CLIP_TEMPLATES: { id: ClipTemplate; label: string; hint: string }[] = [
  { id: 'classic', label: 'Classic', hint: 'Imagem inteira ao centro, com fundo desfocado.' },
  { id: 'fullscreen', label: 'Full Screen', hint: 'Enche o ecrã com uma parte da imagem.' },
];

/** How much of the width of a 16:9 stream stays visible, for a Full Screen size. */
export function visibleWidth(fill: number): number {
  const height = 608 + (1920 - 608) * fill;
  return Math.round(Math.min(1, 1080 / ((height * 16) / 9)) * 100);
}

export const templateLabel = (id: ClipTemplate) => CLIP_TEMPLATES.find((t) => t.id === id)?.label ?? id;

const KEY = 'clipper.clip.format';
const DEFAULT_FORMAT: ClipFormat = { template: 'classic', subtitles_enabled: true, crop_x: 0.5, fill: 1 };

export function lastClipFormat(): ClipFormat {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? '{}');
    return {
      template: CLIP_TEMPLATES.some((t) => t.id === saved.template) ? saved.template : DEFAULT_FORMAT.template,
      subtitles_enabled: saved.subtitles_enabled !== false,
      crop_x: typeof saved.crop_x === 'number' ? saved.crop_x : DEFAULT_FORMAT.crop_x,
      fill: typeof saved.fill === 'number' ? saved.fill : DEFAULT_FORMAT.fill,
    };
  } catch {
    return { ...DEFAULT_FORMAT };
  }
}

export function rememberClipFormat(format: ClipFormat): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(format));
  } catch {
    // storage unavailable: the default is used next time
  }
}

export interface Rect { x: number; y: number; w: number; h: number }

/** Where the picture goes in a 9:16 frame: the same arithmetic as the ffmpeg filters in `app/clips/templates.py`. */
export interface Layout {
  background: boolean; // blurred copy of the picture behind it
  source: Rect; // part of the original video that is shown
  target: Rect; // where it is drawn in the frame
}

export function clipLayout(template: ClipTemplate, sw: number, sh: number, cropX: number, fill: number,
                           W = 1080, H = 1920): Layout {
  if (template === 'fullscreen' && fill >= 1) {
    const cw = Math.min(sw, (sh * W) / H);
    const ch = Math.min(sh, sw / (W / H));
    return { background: false, source: { x: (sw - cw) * cropX, y: (sh - ch) / 2, w: cw, h: ch }, target: { x: 0, y: 0, w: W, h: H } };
  }
  if (template === 'fullscreen') {
    const fit = (W * sh) / sw;
    const tall = Math.floor(Math.min(H, fit + (H - fit) * fill) / 2) * 2;
    const wide = (sw * tall) / sh;
    const cw = Math.min(wide, W);
    const offset = (wide - cw) * cropX;
    return {
      background: true,
      source: { x: (offset / wide) * sw, y: 0, w: (cw / wide) * sw, h: sh },
      target: { x: (W - cw) / 2, y: (H - tall) / 2, w: cw, h: tall },
    };
  }
  const scale = Math.min(W / sw, H / sh);
  const w = sw * scale;
  const h = sh * scale;
  return { background: true, source: { x: 0, y: 0, w: sw, h: sh }, target: { x: (W - w) / 2, y: (H - h) / 2, w, h } };
}
