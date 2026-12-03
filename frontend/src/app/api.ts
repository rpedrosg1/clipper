import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { ClipFormat } from './clip-formats';
import {
  AuditEntry,
  Clip,
  Publication,
  PublicationRow,
  ScheduleRequest,
  PublicationRequest,
  ClipCue,
  DetectionEval,
  DetectionSettings,
  FacecamBox,
  FacecamView,
  Health,
  Integrations,
  Livestream,
  Moment,
  MomentCategory,
  MomentsSummary,
  Overview,
  Permission,
  Platform,
  RatingReason,
  Streamer,
  SubtitleStyle,
  SystemAlert,
  Topic,
  TopicCategory,
  TwitchChatPoll,
  TwitchChatStart,
  TwitchChatStatus,
  WordColor,
  WordStyle,
  YouTubeAccount,
  YouTubeStatus,
} from './models';

export interface StreamerPatch {
  display_name?: string | null;
  platform_user_id?: string | null;
  monitoring_enabled?: boolean;
  recording_enabled?: boolean;
  permission_status?: Permission;
}

@Injectable({ providedIn: 'root' })
export class Api {
  private http = inject(HttpClient);

  me = () => firstValueFrom(this.http.get<{ username: string }>('/api/auth/me'));
  login = (username: string, password: string) =>
    firstValueFrom(this.http.post<{ username: string }>('/api/auth/login', { username, password }));
  logout = () => firstValueFrom(this.http.post<void>('/api/auth/logout', {}));

  overview = () => firstValueFrom(this.http.get<Overview>('/api/overview'));
  audit = (limit = 12) => firstValueFrom(this.http.get<AuditEntry[]>(`/api/audit?limit=${limit}`));

  streamers = () => firstValueFrom(this.http.get<Streamer[]>('/api/streamers'));
  createStreamer = (platform: Platform, username: string) =>
    firstValueFrom(this.http.post<Streamer>('/api/streamers', { platform, username }));
  updateStreamer = (id: string, patch: StreamerPatch) =>
    firstValueFrom(this.http.patch<Streamer>(`/api/streamers/${id}`, patch));
  deleteStreamer = (id: string) => firstValueFrom(this.http.delete<void>(`/api/streamers/${id}`));

  livestreams = (opts: { active?: boolean; streamerId?: string } = {}) => {
    const q = new URLSearchParams({ limit: '100' });
    if (opts.active !== undefined) q.set('active', String(opts.active));
    if (opts.streamerId) q.set('streamer_id', opts.streamerId);
    return firstValueFrom(this.http.get<Livestream[]>(`/api/livestreams?${q}`));
  };

  moments = (opts: { streamerId?: string; livestreamId?: string; sort?: 'recent' | 'engagement'; rating?: string; category?: string } = {}) => {
    const q = new URLSearchParams({ limit: '100', sort: opts.sort ?? 'recent' });
    if (opts.streamerId) q.set('streamer_id', opts.streamerId);
    if (opts.rating) q.set('rating', opts.rating);
    if (opts.category) q.set('category', opts.category);
    if (opts.livestreamId) q.set('livestream_id', opts.livestreamId);
    return firstValueFrom(this.http.get<Moment[]>(`/api/moments?${q}`));
  };

  rateMoment = (id: string, rating: 'good' | 'bad' | null, reason: string | null = null) =>
    firstValueFrom(this.http.patch<Moment>(`/api/moments/${id}`, { rating, reason }));
  ratingReasons = () => firstValueFrom(this.http.get<RatingReason[]>('/api/moments/rating-reasons'));
  evaluateDetection = (body: DetectionSettings) =>
    firstValueFrom(this.http.post<DetectionEval>('/api/settings/detection/evaluate', body));
  momentCategories = () => firstValueFrom(this.http.get<MomentCategory[]>('/api/moments/categories'));
  momentsSummary = () => firstValueFrom(this.http.get<MomentsSummary>('/api/moments/summary'));

  requestClip = (momentId: string, format?: ClipFormat) =>
    firstValueFrom(this.http.post<Clip>(`/api/moments/${momentId}/clip`, format ?? null));
  clips = (opts: { streamerId?: string; platform?: string; status?: string; dateFrom?: string; dateTo?: string; sort?: 'recent' | 'engagement' } = {}) => {
    const q = new URLSearchParams({ limit: '200', sort: opts.sort ?? 'recent' });
    if (opts.streamerId) q.set('streamer_id', opts.streamerId);
    if (opts.platform) q.set('platform', opts.platform);
    if (opts.status) q.set('status', opts.status);
    if (opts.dateFrom) q.set('date_from', opts.dateFrom);
    if (opts.dateTo) q.set('date_to', opts.dateTo);
    return firstValueFrom(this.http.get<Clip[]>(`/api/clips?${q}`));
  };
  reviewClip = (id: string, status: 'READY_FOR_REVIEW' | 'APPROVED' | 'REJECTED') =>
    firstValueFrom(this.http.patch<Clip>(`/api/clips/${id}`, { status }));
  saveClipTexts = (id: string, texts: { title: string; caption: string; hashtags: string; background_blur: number; background_dim: number; subtitles?: ClipCue[]; subtitle_y: number | null; title_y: number | null; subtitle_style: SubtitleStyle; cut: [number, number] | null } & ClipFormat) =>
    firstValueFrom(this.http.patch<Clip>(`/api/clips/${id}`, texts));
  highlightWords = (cues: { text: string; styles?: WordStyle[] }[], color: WordColor) =>
    firstValueFrom(this.http.post<{ styles: WordStyle[][] }>('/api/clips/highlight-words', { cues, color }));
  momentFacecam = (id: string) => firstValueFrom(this.http.get<FacecamView>(`/api/moments/${id}/facecam`));
  clipFacecam = (id: string) => firstValueFrom(this.http.get<FacecamView>(`/api/clips/${id}/facecam`));
  detectClipFacecam = (id: string) => firstValueFrom(this.http.post<FacecamView>(`/api/clips/${id}/facecam/detect`, {}));
  setClipFacecam = (id: string, box: FacecamBox | null) =>
    firstValueFrom(this.http.put<FacecamView>(`/api/clips/${id}/facecam`, { box }));
  resetClipFacecam = (id: string) => firstValueFrom(this.http.delete<FacecamView>(`/api/clips/${id}/facecam`));
  setStreamerFacecam = (id: string, box: FacecamBox | null) =>
    firstValueFrom(this.http.put<{ facecam_box: FacecamBox | null }>(`/api/streamers/${id}/facecam`, { box }));
  renderClip = (id: string, retranscribe = false) =>
    firstValueFrom(this.http.post<Clip>(`/api/clips/${id}/render`, { retranscribe }));
  deleteClip = (id: string) => firstValueFrom(this.http.delete<void>(`/api/clips/${id}`));

  detectionSettings = () => firstValueFrom(this.http.get<DetectionSettings>('/api/settings/detection'));
  saveDetectionSettings = (body: DetectionSettings) =>
    firstValueFrom(this.http.put<DetectionSettings>('/api/settings/detection', body));
  topics = () => firstValueFrom(this.http.get<Topic[]>('/api/topics'));
  searchTopics = (q: string) =>
    firstValueFrom(this.http.get<TopicCategory[]>(`/api/topics/search?q=${encodeURIComponent(q)}`));
  popularTopics = () => firstValueFrom(this.http.get<TopicCategory[]>('/api/topics/popular'));
  createTopic = (body: { category_id: string; name: string; box_art_url: string | null; top_n: number;
                         language: string | null; auto_add: boolean }) =>
    firstValueFrom(this.http.post<Topic>('/api/topics', body));
  updateTopic = (id: string, body: Partial<Pick<Topic, 'top_n' | 'language' | 'auto_add' | 'enabled'>>) =>
    firstValueFrom(this.http.patch<Topic>(`/api/topics/${id}`, body));
  refreshTopic = (id: string) => firstValueFrom(this.http.post<Topic>(`/api/topics/${id}/refresh`, {}));
  deleteTopic = (id: string) => firstValueFrom(this.http.delete<void>(`/api/topics/${id}`));
  followFromTopic = (id: string, login: string, record: boolean) =>
    firstValueFrom(this.http.post<Streamer>(`/api/topics/${id}/follow`, { login, record }));
  alerts = () => firstValueFrom(this.http.get<SystemAlert[]>('/api/system/alerts'));

  twitchChat = () => firstValueFrom(this.http.get<TwitchChatStatus>('/api/integrations/twitch-chat'));
  twitchChatConnect = () =>
    firstValueFrom(this.http.post<TwitchChatStart>('/api/integrations/twitch-chat/connect', {}));
  twitchChatPoll = () =>
    firstValueFrom(this.http.post<TwitchChatPoll>('/api/integrations/twitch-chat/poll', {}));
  twitchChatDisconnect = () => firstValueFrom(this.http.delete<void>('/api/integrations/twitch-chat'));
  youtube = () => firstValueFrom(this.http.get<YouTubeStatus>('/api/integrations/youtube'));
  youtubeConnect = () => firstValueFrom(this.http.post<{ url: string }>('/api/integrations/youtube/connect', {}));
  youtubeLanguage = (channelId: string, language: 'pt' | 'en') =>
    firstValueFrom(this.http.patch<YouTubeAccount>(`/api/integrations/youtube/${channelId}`, { language }));
  youtubeDisconnect = (channelId: string) => firstValueFrom(this.http.delete<void>(`/api/integrations/youtube/${channelId}`));
  allPublications = (opts: { status?: string; accountId?: string } = {}) => {
    const q = new URLSearchParams();
    if (opts.status) q.set('status', opts.status);
    if (opts.accountId) q.set('account_id', opts.accountId);
    return firstValueFrom(this.http.get<PublicationRow[]>(`/api/publications?${q}`));
  };
  tiktok = () => firstValueFrom(this.http.get<YouTubeStatus>('/api/integrations/tiktok'));
  tiktokConnect = () => firstValueFrom(this.http.post<{ url: string }>('/api/integrations/tiktok/connect', {}));
  tiktokLanguage = (openId: string, language: 'pt' | 'en') =>
    firstValueFrom(this.http.patch<YouTubeAccount>(`/api/integrations/tiktok/${encodeURIComponent(openId)}`, { language }));
  tiktokDisconnect = (openId: string) =>
    firstValueFrom(this.http.delete<void>(`/api/integrations/tiktok/${encodeURIComponent(openId)}`));
  publications = (clipId: string) => firstValueFrom(this.http.get<Publication[]>(`/api/clips/${clipId}/publications`));
  publish = (clipId: string, body: PublicationRequest) =>
    firstValueFrom(this.http.post<Publication>(`/api/clips/${clipId}/publications`, body));
  schedule = (body: ScheduleRequest) => firstValueFrom(this.http.post<Publication[]>('/api/publications/schedule', body));
  reschedule = (id: string, scheduledAt: string | null) =>
    firstValueFrom(this.http.patch<Publication>(`/api/publications/${id}`, { scheduled_at: scheduledAt }));
  retryPublication = (id: string) => firstValueFrom(this.http.post<Publication>(`/api/publications/${id}/retry`, {}));
  removePublication = (id: string) => firstValueFrom(this.http.delete<void>(`/api/publications/${id}`));

  integrations = () => firstValueFrom(this.http.get<Integrations>('/api/system/integrations'));
  discordTest = () => firstValueFrom(this.http.post<{ ok: boolean; channels: Record<string, boolean> }>('/api/system/discord/test', {}));
  recordingPause = () => firstValueFrom(this.http.get<{ paused: boolean; since: string | null }>('/api/recording/pause'));
  setRecordingPause = (paused: boolean) =>
    firstValueFrom(this.http.put<{ paused: boolean; since: string | null }>('/api/recording/pause', { paused }));
  health = () => firstValueFrom(this.http.get<Health>('/api/system/health'));

  simulateLive = (id: string, live: boolean, title?: string) =>
    firstValueFrom(this.http.post(`/api/simulation/${id}/live`, { live, title }));
  simulatePlatformMode = (mode: 'ok' | 'error' | 'rate_limited') =>
    firstValueFrom(this.http.post('/api/simulation/platform-mode', { mode }));
}
