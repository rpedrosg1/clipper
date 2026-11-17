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
}

export interface Overview {
  tracked_streamers: number;
  monitored_streamers: number;
  live_streamers: number;
  active_recordings: number;
  live_now: LiveNow[];
  server_time: string;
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
  discord: { configured: boolean };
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
  signals: Record<string, { value: number; z: number; score: number }>;
  confidence: number;
  engagement: number;
  status: string;
  error: string | null;
  has_footage: boolean;
  rating: 'good' | 'bad' | null;
  rating_note: string | null;
}

export interface MomentsSummary {
  total: number;
  good: number;
  bad: number;
  unrated: number;
  avg_engagement_good: number | null;
  avg_engagement_bad: number | null;
}

export interface TwitchChatStatus {
  available: boolean;
  connected: boolean;
  login?: string;
  needs_reconnect?: boolean;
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
