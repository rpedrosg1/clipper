export type Platform = 'twitch' | 'youtube' | 'kick' | 'simulated';
export type Permission = 'UNKNOWN' | 'GRANTED' | 'DENIED';

export interface Streamer {
  id: string;
  platform: Platform;
  username: string;
  display_name: string | null;
  platform_user_id: string | null;
  stream_url: string;
  monitoring_enabled: boolean;
  recording_enabled: boolean;
  permission_status: Permission;
  is_live: boolean;
  last_live_at: string | null;
  created_at: string;
  monitoring_supported: boolean;
  current_viewers: number | null;
  recording_status: RecordingStatus | null;
  moments: { total: number; good: number; bad: number };
  discovered_via: string | null;
}

export interface TopicCategory {
  id: string;
  name: string;
  box_art_url: string | null;
}

export interface TopicEntry {
  login: string;
  name: string;
  user_id: string | null;
  viewers: number;
  title: string;
  language: string | null;
  started_at: string | null;
  streamer: { id: string; monitoring_enabled: boolean; recording_enabled: boolean; permission_status: Permission } | null;
}

export interface Topic {
  id: string;
  platform: string;
  category_id: string;
  name: string;
  box_art_url: string | null;
  top_n: number;
  language: string | null;
  auto_add: boolean;
  enabled: boolean;
  top: TopicEntry[];
  checked_at: string | null;
  error: string | null;
}

export interface Livestream {
  id: string;
  streamer_id: string;
  username: string;
  platform: Platform;
  title: string | null;
  peak_viewers: number | null;
  started_at: string;
  ended_at: string | null;
  ended_reason: string | null;
  duration_seconds: number;
  recording_status: RecordingStatus | null;
  recording_error: string | null;
  moments: number;
}

export type RecordingStatus = 'RECORDING' | 'RECONNECTING' | 'FAILED' | 'STOPPED';

export interface LiveNow {
  streamer_id: string;
  username: string;
  platform: Platform;
  title: string | null;
  started_at: string;
  stream_url: string;
  viewers: number | null;
  recording_status: RecordingStatus | null;
  /** Why a live stream is not recorded: "sem permissão", "gravação desligada", "gravações em pausa". */
  not_recording?: string | null;
}

export interface Overview {
  tracked_streamers: number;
  monitored_streamers: number;
  live_streamers: number;
  active_recordings: number;
  live_now: LiveNow[];
  pipeline: Pipeline;
  recent_publications: RecentPublication[];
  server_time: string;
}

/** Where the work is: moment -> clip -> approval -> YouTube. */
export interface Pipeline {
  moments_to_rate: number;
  clips_to_review: number;
  approved_to_send: number;
  sending: number;
  scheduled: number;
  sent_7d: number;
  failed: number;
}

export interface RecentPublication {
  id: string;
  clip_id: string;
  platform?: PublishPlatform;
  title: string;
  account_name: string | null;
  privacy: PublicationPrivacy;
  status: PublicationStatus;
  url: string | null;
  username: string;
  at: string;
}

export interface AuditEntry {
  id: string;
  at: string;
  actor: string;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  details: Record<string, any> | null;
}

export interface PlatformCaps {
  platform: Platform;
  monitoring: boolean;
  recording: boolean;
  chat: boolean;
  chat_connected: boolean | null;
  note: string | null;
}

export interface Integrations {
  platforms: PlatformCaps[];
  discord: { configured: boolean; channels?: { general: boolean; moments: boolean; clips?: boolean; alerts: boolean } };
}

export interface PlatformHealth {
  status: 'ok' | 'error' | 'rate_limited' | 'unsupported' | 'idle';
  streamers: number;
  last_check_at: string;
  last_ok_at: string | null;
  last_error: string | null;
}

export interface Health {
  database: { ok: boolean; error?: string };
  redis: { configured: boolean; ok: boolean | null };
  monitor: {
    running: boolean;
    last_tick_at: string | null;
    seconds_since_tick?: number;
    interval_seconds: number;
    platforms: Record<string, PlatformHealth>;
  };
  recorder: {
    running: boolean;
    last_tick_at: string | null;
    active: number;
    buffer_bytes: number;
    buffer_limit_bytes: number;
    buffer_seconds: number;
  };
  chat: {
    running: boolean;
    connected: boolean;
    account: string | null;
    channels: number;
    last_error: string | null;
  };
  chat_youtube: {
    available: boolean;
    running: boolean;
    channels: number;
    units_used: number;
    daily_units: number;
    poll_seconds: number | null;
    paused: boolean;
    last_error: string | null;
  };
  api: {
    ok: boolean;
    errors: number;
    window_minutes: number;
    last: { at: string; method: string; path: string; error: string } | null;
  };
  clips: { running: boolean; queued: number; ready: number; bytes: number; limit_bytes: number };
  publisher?: { running: boolean; queued: number; failed: number };
  disk: { path: string; total_bytes: number; free_bytes: number; used_percent: number };
  simulation_enabled: boolean;
  simulation_mode: 'ok' | 'error' | 'rate_limited' | null;
}

export interface ServerEvent {
  type: string;
  data: any;
}

export interface Moment {
  id: string;
  streamer_id: string;
  username: string;
  platform: Platform;
  livestream_id: string | null;
  event_at: string;
  window_start: string;
  window_end: string;
  event_type: string;
  /** Scored signals, plus what is only recorded (M7): viewer_clips and chat_extra. */
  signals: Record<string, { value: number; z?: number; above_db?: number; score: number }> & {
    viewer_clips?: { count: number; views: number };
    chat_extra?: { people: number; repeated: number; clip_requests: number; hype: number };
  };
  confidence: number;
  engagement: number;
  status: string;
  error: string | null;
  has_footage: boolean;
  rating: 'good' | 'bad' | null;
  rating_note: string | null;
  rating_reason: string | null;
  category_id: string | null;
  category_name: string | null;
  topic_followed: boolean;
  discovered_via: string | null;
  clip_id: string | null;
  clip_status: ClipStatus | null;
}

export type ClipStatus = 'DETECTED' | 'PROCESSING' | 'READY_FOR_REVIEW' | 'APPROVED' | 'REJECTED' | 'PUBLISHED' | 'FAILED';

export interface FacecamBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface FacecamView {
  box: FacecamBox | null;
  source: 'clip' | 'none' | 'streamer' | 'auto' | 'unavailable';
  detection: { kind: 'overlay' | 'camera_fills' | 'none'; found: number; total: number } | null;
  streamer_default: FacecamBox | null;
}

export type ClipTemplate = 'classic' | 'fullscreen' | 'gameplay' | 'split';
export type CamCorner = 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right';

export type WordColor = 'yellow' | 'green' | 'red' | 'blue' | 'pink';
export type SubtitleStyle = 'classic' | 'bold' | 'yellow' | 'box';

export interface WordStyle {
  word: number;
  color?: WordColor | null;
  big?: boolean;
  bold?: boolean;
}

export interface ClipCue {
  start: number;
  end: number;
  text: string;
  styles?: WordStyle[];
}

export interface Clip {
  id: string;
  event_id: string;
  streamer_id: string;
  username: string;
  platform: Platform;
  stream_url: string;
  livestream_id: string | null;
  start_at: string;
  end_at: string;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  size_bytes: number | null;
  has_video: boolean;
  engagement: number;
  category_name: string | null;
  status: ClipStatus;
  error: string | null;
  subtitle_language: string | null;
  subtitle_error: string | null;
  transcript: string | null;
  subtitles: ClipCue[] | null;
  title: string | null;
  caption: string | null;
  hashtags: string | null;
  background_blur: number;
  background_dim: number;
  template: ClipTemplate;
  subtitles_enabled: boolean;
  crop_x: number;
  fill: number;
  cam_corner: CamCorner;
  cam_size: number;
  split: number;
  subtitle_y: number | null;
  title_y: number | null; // chosen height of the title (middle, share of the height); null = automatic
  subtitle_style: SubtitleStyle;
  cut: [number, number] | null; // chosen by hand, seconds of the moment video
  cut_auto: [number, number] | null; // on complete sentences, found on the first transcription
  auto_cut: boolean; // use cut_auto (off: the whole moment, unless cut by hand)
  source_seconds: number; // length of the moment video
  created_at: string;
  rendered_at: string | null;
  reviewed_at: string | null;
  publications: PublicationBrief[];
}

export interface MomentCategory {
  id: string;
  name: string;
  count: number;
  followed: boolean;
}

export interface MomentsSummary {
  total: number;
  good: number;
  /** 👍 with video and no clip yet: the ones "Gerar clips" can still use. */
  good_to_clip?: number;
  bad: number;
  unrated: number;
  /** Never rated and the video is gone: they can no longer be rated. */
  unrated_no_video?: number;
  avg_engagement_good: number | null;
  avg_engagement_bad: number | null;
}

export interface TwitchChatStatus {
  available: boolean;
  connected: boolean;
  login?: string;
  needs_reconnect?: boolean;
}

export interface YouTubeAccount {
  channel_id: string;
  title: string;
  handle: string | null;
  language: 'pt' | 'en';
  needs_reconnect: boolean;
  connected_at: string;
}

export type PublicationStatus = 'QUEUED' | 'UPLOADING' | 'PUBLISHED' | 'FAILED';
export type PublicationPrivacy = 'private' | 'unlisted' | 'draft';
export type PublishPlatform = 'youtube' | 'tiktok';

export interface Publication {
  id: string;
  clip_id: string;
  platform: PublishPlatform;
  account_id: string;
  account_name: string | null;
  title: string;
  description: string;
  tags: string[];
  language: string | null;
  privacy: PublicationPrivacy;
  status: PublicationStatus;
  attempts: number;
  next_attempt_at: string | null;
  /** Agenda: not sent before this time. */
  scheduled_at: string | null;
  url: string | null;
  error: string | null;
  created_at: string;
  published_at: string | null;
}

/** Where a clip went, as shown in the clips list. */
export interface PublicationBrief {
  id: string;
  platform: PublishPlatform;
  account_id: string;
  account_name: string | null;
  title: string;
  privacy: PublicationPrivacy;
  status: PublicationStatus;
  url: string | null;
  published_at: string | null;
}

export interface PublicationRow extends Publication {
  username: string;
  category_name: string | null;
  clip_title: string | null;
}

export interface PublicationRequest {
  platform: PublishPlatform;
  account_id: string;
  title: string;
  description: string;
  tags: string[];
  privacy?: PublicationPrivacy;
  scheduled_at?: string | null;
}

/** Several approved clips to one account, spaced out within the allowed hours. */
export interface ScheduleRequest {
  clip_ids: string[];
  platform: PublishPlatform;
  account_id: string;
  privacy?: PublicationPrivacy;
  start_at: string;
  interval_minutes: number;
  window_start?: string | null;
  window_end?: string | null;
  timezone: string;
}

export interface YouTubeStatus {
  available: boolean;
  redirect_uri: string | null;
  accounts: YouTubeAccount[];
}

export interface TwitchChatStart {
  user_code: string;
  verification_uri: string;
  interval: number;
  expires_in: number;
}

export interface TwitchChatPoll {
  status: 'pending' | 'slow_down' | 'connected' | 'failed' | 'expired' | 'not_started';
  login?: string;
  error?: string;
  interval?: number;
}

export interface DetectionSettings {
  engagement_threshold: number;
  weights: { chat_rate: number; audio_loudness: number; reaction_rate: number };
  chat_offset_seconds: number;
  defaults?: Omit<DetectionSettings, 'defaults'>;
}

export interface SystemAlert {
  kind: string;
  level: 'error' | 'warning';
  message: string;
  link: string;
}

export interface RatingReason {
  id: string;
  label: string;
}

export interface EvalCount {
  total: number;
  kept: number;
}

export interface ExtraCount {
  good: { measured: number; with: number };
  bad: { measured: number; with: number };
}

export interface DetectionEval {
  rated: number;
  proposed: { good: EvalCount; bad: EvalCount; reasons: Record<string, EvalCount>; extras: Record<string, ExtraCount> };
  current: { good: EvalCount; bad: EvalCount; reasons: Record<string, EvalCount> };
}
