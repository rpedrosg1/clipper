import { CamCorner, ClipTemplate, FacecamBox, SubtitleStyle, WordStyle } from './models';

export interface ClipFormat {
  template: ClipTemplate;
  subtitles_enabled: boolean;
  crop_x: number;
  fill: number; // Full Screen: 0 = whole picture, 1 = screen filled
  cam_corner: CamCorner; // Gameplay Focus: where the facecam window goes
  cam_size: number; // and its width, as a share of the clip width
  split: number; // Split Screen: share of the height for the facecam, on top
  auto_cut: boolean; // start and end on complete sentences (off: the whole moment)
}

export const CLIP_TEMPLATES: { id: ClipTemplate; label: string; hint: string }[] = [
  { id: 'split', label: 'Split Screen', hint: 'A facecam em cima e o jogo em baixo.' },
  { id: 'classic', label: 'Classic', hint: 'Imagem inteira ao centro, com fundo desfocado.' },
  { id: 'fullscreen', label: 'Full Screen', hint: 'Enche o ecrã com uma parte da imagem.' },
  { id: 'gameplay', label: 'Gameplay Focus', hint: 'O jogo em grande e a facecam numa janela pequena.' },
];

export const CAM_CORNERS: { id: CamCorner; label: string; arrow: string }[] = [
  { id: 'top-left', label: 'Em cima, à esquerda', arrow: '↖' },
  { id: 'top-right', label: 'Em cima, à direita', arrow: '↗' },
  { id: 'bottom-left', label: 'Em baixo, à esquerda', arrow: '↙' },
  { id: 'bottom-right', label: 'Em baixo, à direita', arrow: '↘' },
];
export const DEFAULT_CORNER: CamCorner = 'top-right';
export const DEFAULT_CAM_SIZE = 0.35;
/** Split Screen: about a third for the camera (see DEFAULT_SPLIT in templates.py). */
export const DEFAULT_SPLIT = 0.35;
/** Formats with a facecam: they need its box. */
export const usesCam = (t: ClipTemplate) => t === 'gameplay' || t === 'split';
/** The picture is cut like Full Screen in these formats. */
export const usesFill = (t: ClipTemplate) => t === 'fullscreen' || t === 'gameplay';

/** How much of the width of a 16:9 stream stays visible, for a Full Screen size. */
export function visibleWidth(fill: number): number {
  const height = 608 + (1920 - 608) * fill;
  return Math.round(Math.min(1, 1080 / ((height * 16) / 9)) * 100);
}

export const templateLabel = (id: ClipTemplate) => CLIP_TEMPLATES.find((t) => t.id === id)?.label ?? id;

const KEY = 'clipper.clip.format.v2'; // v2: Split Screen became the default (the old remembered choice is dropped once)
const DEFAULT_FORMAT: ClipFormat = {
  template: 'split', subtitles_enabled: true, crop_x: 0.5, fill: 1, cam_corner: DEFAULT_CORNER, cam_size: DEFAULT_CAM_SIZE, split: DEFAULT_SPLIT,
  auto_cut: true,
};

export function lastClipFormat(): ClipFormat {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? '{}');
    return {
      template: CLIP_TEMPLATES.some((t) => t.id === saved.template) ? saved.template : DEFAULT_FORMAT.template,
      subtitles_enabled: saved.subtitles_enabled !== false,
      crop_x: typeof saved.crop_x === 'number' ? saved.crop_x : DEFAULT_FORMAT.crop_x,
      fill: typeof saved.fill === 'number' ? saved.fill : DEFAULT_FORMAT.fill,
      cam_corner: CAM_CORNERS.some((c) => c.id === saved.cam_corner) ? saved.cam_corner : DEFAULT_CORNER,
      cam_size: typeof saved.cam_size === 'number' ? saved.cam_size : DEFAULT_CAM_SIZE,
      split: typeof saved.split === 'number' ? saved.split : DEFAULT_SPLIT,
      auto_cut: saved.auto_cut !== false,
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
  if (usesFill(template) && fill >= 1) {
    const cw = Math.min(sw, (sh * W) / H);
    const ch = Math.min(sh, sw / (W / H));
    return { background: false, source: { x: (sw - cw) * cropX, y: (sh - ch) / 2, w: cw, h: ch }, target: { x: 0, y: 0, w: W, h: H } };
  }
  if (usesFill(template)) {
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

// Gameplay Focus window: the same arithmetic as `cam_window` in `app/clips/templates.py`.
const INSET = 36;
const TEXT_GAP = 30;
export const CAM_BORDER = 6;
const MAX_CAM_HEIGHT = 0.4;
const BELOW_PICTURE = 70;
const BOTTOM_SAFE_AREA = 480;
const ABOVE_PICTURE = 70;
const TITLE_LOWEST_START = 420;

const even = (v: number) => Math.max(2, Math.trunc(v / 2) * 2);

/** (top of the subtitles, bottom of the title) in Full Screen and Gameplay Focus. */
function textPositions(sw: number, sh: number, fill: number, W: number, H: number): [number, number] {
  const fit = Math.min(H, (W * sh) / sw);
  const picture = Math.min(H, pyRound(fit + (H - fit) * fill));
  return [Math.min(Math.trunc((H + picture) / 2) + BELOW_PICTURE, H - BOTTOM_SAFE_AREA),
          Math.max(Math.trunc((H - picture) / 2) - ABOVE_PICTURE, TITLE_LOWEST_START)];
}

/** Python's round(): halves go to the even number. */
function pyRound(v: number): number {
  const r = Math.round(v);
  return Math.abs(v % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

/** The window with its frame at (x, y); w and h are the picture inside the frame. */
export function camWindow(corner: CamCorner, size: number, box: FacecamBox, sw: number, sh: number, fill: number,
                          W = 1080, H = 1920): Rect {
  let w = even(size * W);
  let h = even((w * (box.h * sh)) / (box.w * sw));
  if (h > H * MAX_CAM_HEIGHT) {
    h = even(H * MAX_CAM_HEIGHT);
    w = even((h * (box.w * sw)) / (box.h * sh));
  }
  const outerW = w + 2 * CAM_BORDER;
  const outerH = h + 2 * CAM_BORDER;
  const fit = (W * sh) / sw;
  const picture = Math.trunc(Math.min(H, fit + (H - fit) * fill) / 2) * 2;
  const top = Math.trunc((H - picture) / 2);
  const [subtitles, title] = textPositions(sw, sh, fill, W, H);
  const x = corner.endsWith('left') ? INSET : W - INSET - outerW;
  const y = corner.startsWith('top')
    ? Math.max(top + INSET, title + TEXT_GAP)
    : Math.min(top + picture - INSET, subtitles - TEXT_GAP) - outerH;
  return { x, y: Math.max(0, Math.min(y, H - outerH)), w, h };
}

/** (facecam, game) heights of Split Screen, as `split_heights` in templates.py. */
export function splitHeights(share: number, H = 1920): [number, number] {
  const cam = even(H * share);
  return [cam, H - cam];
}

/** Part of `src` that fills a tw × th area without bars (ffmpeg: scale to cover, then crop). */
export function coverRect(src: Rect, tw: number, th: number, alignX = 0.5): Rect {
  if (src.w / src.h > tw / th) {
    const w = (src.h * tw) / th;
    return { x: src.x + (src.w - w) * alignX, y: src.y, w, h: src.h };
  }
  const h = (src.w * th) / tw;
  return { x: src.x, y: src.y + (src.h - h) / 2, w: src.w, h };
}

const TEXT_WIDTH = 940;

export interface TextPlaces {
  subtitleTop: number; // automatic place: the subtitles start here
  subtitleMiddle: number | null; // or are centred on this line (chosen by hand, or the Split Screen seam)
  titleBottom: number; // the title ends here
  titleMiddle?: number | null; // or is centred on this line (chosen by hand)
}

/** Where title and subtitles go, as `text_positions` and `subtitle_middle` in templates.py. */
export function textPlaces(template: ClipTemplate, sw: number, sh: number, fill: number, split: number, hasCam: boolean,
                           chosen: number | null, W = 1080, H = 1920): TextPlaces {
  const middle = chosen !== null ? pyRound(chosen * H) : template === 'split' && hasCam ? splitHeights(split, H)[0] : null;
  if (template === 'split' && hasCam) return { subtitleTop: H - BOTTOM_SAFE_AREA, subtitleMiddle: middle, titleBottom: TITLE_LOWEST_START };
  const look = template === 'split' ? 'fullscreen' : template;
  let picture = Math.min(H, pyRound((W * sh) / sw));
  if (look !== 'classic') {
    const fit = Math.min(H, (W * sh) / sw);
    picture = Math.min(H, pyRound(fit + (H - fit) * (template === 'split' ? 1 : fill)));
  }
  return {
    subtitleTop: Math.min(Math.trunc((H + picture) / 2) + BELOW_PICTURE, H - BOTTOM_SAFE_AREA),
    subtitleMiddle: middle,
    titleBottom: Math.max(Math.trunc((H - picture) / 2) - ABOVE_PICTURE, TITLE_LOWEST_START),
  };
}

const WORD_HEX: Record<string, string> = { yellow: '#FFE000', green: '#39E75F', red: '#FF4D4D', blue: '#4DC3FF', pink: '#FF6FD8' };

/** Looks of SUBTITLE_STYLES in `textlayer.py`. */
export const SUBTITLE_LOOKS: { id: SubtitleStyle; label: string; color: string; bold: boolean; upper: boolean; stroke: number; box: boolean }[] = [
  { id: 'classic', label: 'Clássico', color: '#FFFFFF', bold: false, upper: false, stroke: 1, box: false },
  { id: 'bold', label: 'Negrito', color: '#FFFFFF', bold: true, upper: true, stroke: 1.6, box: false },
  { id: 'yellow', label: 'Amarelo', color: '#FFE000', bold: true, upper: false, stroke: 1.3, box: false },
  { id: 'box', label: 'Caixa', color: '#FFFFFF', bold: false, upper: false, stroke: 0, box: true },
];

export interface PreviewText {
  title: string;
  subtitle: string;
  styles: WordStyle[];
  style: SubtitleStyle;
}

/** Approximation of `textlayer.py` with the browser's fonts: same places, sizes, colours and styles. */
export function drawClipText(ctx: CanvasRenderingContext2D, places: TextPlaces, text: PreviewText, k: number): void {
  const family = '"DejaVu Sans", Verdana, sans-serif';
  type Word = { text: string; color: string; bold: boolean; big: boolean };
  const font = (w: Word, size: number) => `${w.bold ? 'bold ' : ''}${(w.big ? size * 1.3 : size) * k}px ${family}`;
  const width = (w: Word, size: number) => {
    ctx.font = font(w, size);
    return ctx.measureText(w.text).width;
  };
  const wrap = (words: Word[], size: number) => {
    const space = width({ text: ' ', color: '', bold: false, big: false }, size);
    const rows: Word[][] = [];
    let row: Word[] = [];
    let used = 0;
    for (const w of words) {
      const ww = width(w, size);
      if (row.length && used + space + ww > TEXT_WIDTH * k) {
        rows.push(row);
        row = [];
        used = 0;
      }
      used += (row.length ? space : 0) + ww;
      row.push(w);
    }
    if (row.length) rows.push(row);
    return { rows, space };
  };
  const paint = (words: Word[], size: number, top: number | null, middle: number | null, bottom: number | null,
                 stroke: number, box: boolean) => {
    const { rows, space } = wrap(words, size);
    const lineH = size * 1.2;
    const height = rows.length * lineH;
    let y = bottom !== null ? Math.max(0, bottom - height)
      : middle !== null ? Math.max(0, Math.min(1920 - height, middle - height / 2)) : (top ?? 0);
    ctx.textBaseline = 'alphabetic';
    ctx.textAlign = 'left';
    ctx.lineJoin = 'round';
    for (const row of rows) {
      const total = row.reduce((sum, w) => sum + width(w, size), 0) + space * (row.length - 1);
      let x = (540 * k) - total / 2;
      const baseline = (y + size) * k;
      if (box) {
        ctx.fillStyle = 'rgba(0, 0, 0, 0.75)';
        ctx.beginPath();
        ctx.roundRect(x - 22 * k, (y + size * 0.12 - 10) * k, total + 44 * k, (size + 20) * k, 14 * k);
        ctx.fill();
      }
      for (const w of row) {
        ctx.font = font(w, size);
        if (stroke > 0) {
          ctx.lineWidth = Math.max(3, Math.round(size / 12)) * stroke * 2 * k;
          ctx.strokeStyle = '#000';
          ctx.strokeText(w.text, x, baseline);
        }
        ctx.fillStyle = w.color;
        ctx.fillText(w.text, x, baseline);
        x += width(w, size) + space;
      }
      y += lineH;
    }
  };
  if (text.title.trim()) {
    const size = text.title.length <= 24 ? 88 : text.title.length <= 48 ? 76 : 62;
    const words = text.title.split(/\s+/).filter(Boolean).map((t) => ({ text: t, color: '#FFFFFF', bold: true, big: false }));
    const middle = places.titleMiddle ?? null;
    paint(words, size, null, middle, middle === null ? places.titleBottom : null, 1, false);
  }
  if (text.subtitle.trim()) {
    const look = SUBTITLE_LOOKS.find((l) => l.id === text.style) ?? SUBTITLE_LOOKS[0];
    const byWord = new Map(text.styles.map((s) => [s.word, s]));
    const raw = look.upper ? text.subtitle.toUpperCase() : text.subtitle;
    const words = raw.split(/\s+/).filter(Boolean).map((t, i) => {
      const s = byWord.get(i);
      return { text: t, color: (s?.color && WORD_HEX[s.color]) || look.color, bold: look.bold || !!s?.bold, big: !!s?.big };
    });
    let size = 72;
    while (size > 44 && wrap(words, size).rows.length > 1) size -= 2;
    paint(words, size, places.subtitleMiddle === null ? places.subtitleTop : null, places.subtitleMiddle, null,
          look.stroke, look.box);
  }
}
