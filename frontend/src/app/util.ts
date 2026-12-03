import { HttpErrorResponse } from '@angular/common/http';
import { ClipStatus, Platform, PublicationPrivacy, PublicationStatus } from './models';

export const PLATFORM_LABEL: Record<Platform, string> = {
  twitch: 'Twitch',
  youtube: 'YouTube',
  kick: 'Kick',
  simulated: 'Simulada',
};

export const CLIP_STATUS_LABEL: Record<ClipStatus, string> = {
  DETECTED: 'Na fila',
  PROCESSING: 'A gerar…',
  READY_FOR_REVIEW: 'Por rever',
  APPROVED: 'Aprovado',
  REJECTED: 'Rejeitado',
  PUBLISHED: 'Enviado',
  FAILED: 'Falhou',
};

/** "Enviado", not "Publicado": while public is blocked, everything sent is private or unlisted. */
export const PUBLICATION_STATUS_LABEL: Record<PublicationStatus, string> = {
  QUEUED: 'Na fila',
  UPLOADING: 'A enviar…',
  PUBLISHED: 'Enviado',
  FAILED: 'Falhou',
};

export const PRIVACY_LABEL: Record<PublicationPrivacy, string> = { private: 'Privado', unlisted: 'Não listado', draft: 'Rascunho' };

/** "Agendado" while a queued publication waits for its time; otherwise the plain status. */
export function publicationLabel(p: { status: PublicationStatus; scheduled_at?: string | null }, now = Date.now()): string {
  if (p.status === 'QUEUED' && p.scheduled_at && new Date(p.scheduled_at).getTime() > now) return 'Agendado';
  return PUBLICATION_STATUS_LABEL[p.status];
}

/** A datetime-local input value ("2026-12-05T20:30") for a moment, in the browser's time zone. */
export function toLocalInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Spaced times inside the allowed hours: the same rule the server applies (app/publishing/schedule.py). */
export function spacedTimes(start: Date, count: number, intervalMinutes: number, window: [string, string] | null): Date[] {
  const minutes = (d: Date) => d.getHours() * 60 + d.getMinutes();
  const at = (d: Date, hhmm: string, dayShift = 0) => {
    const [h, m] = hhmm.split(':').map(Number);
    const out = new Date(d);
    out.setDate(out.getDate() + dayShift);
    out.setHours(h, m, 0, 0);
    return out;
  };
  const fit = (d: Date) => {
    if (!window) return d;
    const [ws, we] = window;
    const [sh, sm] = ws.split(':').map(Number);
    const [eh, em] = we.split(':').map(Number);
    if (minutes(d) < sh * 60 + sm) return at(d, ws);
    if (minutes(d) >= eh * 60 + em) return at(d, ws, 1);
    return d;
  };
  const out: Date[] = [];
  let t = fit(new Date(start));
  for (let i = 0; i < count; i++) {
    out.push(t);
    const next = new Date(t);
    next.setMinutes(next.getMinutes() + intervalMinutes);
    t = fit(next);
  }
  return out;
}

/** Short channel name for chips: "ClipRush Portugal" -> "ClipRush PT". */
export function shortChannel(name: string | null, platform: string = 'youtube'): string {
  const short = (name ?? 'Conta').replace(/\bPortugal\b/, 'PT');
  return platform === 'tiktok' ? `TikTok ${short}` : short;
}

export function formatDuration(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

const dateTime = new Intl.DateTimeFormat('pt-PT', { dateStyle: 'short', timeStyle: 'short' });
export function formatDateTime(iso: string | null): string {
  return iso ? dateTime.format(new Date(iso)) : '—';
}

const relative = new Intl.RelativeTimeFormat('pt-PT', { numeric: 'auto' });
export function formatRelative(iso: string | null, now = Date.now()): string {
  if (!iso) return 'nunca';
  const diff = (new Date(iso).getTime() - now) / 1000;
  const abs = Math.abs(diff);
  if (abs < 60) return 'agora mesmo';
  if (abs < 3600) return relative.format(Math.round(diff / 60), 'minute');
  if (abs < 86400) return relative.format(Math.round(diff / 3600), 'hour');
  return relative.format(Math.round(diff / 86400), 'day');
}

export function formatBytes(bytes: number): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i++;
  }
  return `${value.toFixed(value >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

/** Turns a FastAPI error body into a sentence the user can act on. */
export function errorMessage(err: unknown): string {
  if (err instanceof HttpErrorResponse) {
    const detail = err.error?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail.map((d: any) => d.msg?.replace(/^Value error, /, '') ?? 'Valor inválido').join('; ');
    }
    if (err.status === 0) return 'Sem ligação ao servidor.';
    return `Erro ${err.status}.`;
  }
  return 'Ocorreu um erro inesperado.';
}

export const RECORDING_LABEL: Record<string, string> = {
  RECORDING: 'A gravar',
  RECONNECTING: 'A religar',
  FAILED: 'Gravação falhou',
  STOPPED: 'Gravado',
};
