export type WorkspaceRole = "owner" | "admin" | "member" | "guest";

export type PresenceStatus = "online" | "away" | "offline";

export type ChannelType = "public" | "private" | "dm" | "group_dm";

export interface WorkspaceThemeDTO {
  accent_color?: string | null;
  accent_hover_color?: string | null;
  sidebar_color?: string | null;
  sidebar_active_color?: string | null;
  logo_url?: string | null;
}

export interface WorkspaceDTO {
  id: string;
  slug: string;
  name: string;
  plan: "free" | "pro" | "enterprise";
  theme?: WorkspaceThemeDTO;
  created_at: string;
  updated_at: string;
}

export interface UserDTO {
  id: string;
  email: string;
  username: string;
  display_name: string;
  avatar_url?: string | null;
  is_active: boolean;
  created_at: string;
}

export interface WorkspaceMemberDTO {
  id: string;
  workspace_id: string;
  user_id: string;
  role: WorkspaceRole;
  title?: string | null;
  joined_at: string;
  user?: UserDTO | null;
}

export interface LastMessageSummaryDTO {
  message_id: string;
  seq: number;
  author_id: string;
  text: string;
  created_at: string;
}

export interface ChannelDTO {
  id: string;
  workspace_id: string;
  name: string;
  slug: string;
  topic?: string | null;
  description?: string | null;
  channel_type: ChannelType;
  is_private: boolean;
  last_seq: number;
  last_message?: LastMessageSummaryDTO | null;
  dm_participant_ids: string[];
  last_read_seq?: number;
  unread_count: number;
  is_member: boolean;
  muted: boolean;
  created_by: string;
  created_at: string;
}

export interface MessageAttachmentDTO {
  key: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  url?: string | null;
}

export interface LinkUnfurlDTO {
  url: string;
  title?: string | null;
  description?: string | null;
  image?: string | null;
  site_name?: string | null;
}

export interface MessageDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  seq: number;
  author_id: string;
  text: string;
  client_msg_id?: string | null;
  thread_root_id?: string | null;
  reply_count: number;
  attachments: MessageAttachmentDTO[];
  unfurls?: LinkUnfurlDTO[];
  reactions: Record<string, number>;
  schema_version: number;
  edited_at?: string | null;
  deleted_at?: string | null;
  is_deleted?: boolean;
  created_at: string;
}

export interface ToggleReactionRequest {
  emoji: string;
}

export interface ReactionToggleResponse {
  message_id: string;
  emoji: string;
  active: boolean;
  reactions: Record<string, number>;
}

export interface PresenceResponse {
  statuses: Record<string, PresenceStatus>;
}

/* --- REST Request / Response Payloads --- */

export interface CursorPageResponse<T> {
  items: T[];
  has_more: boolean;
  next_cursor?: string | null;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  cursor?: string | null;
}

export interface CreateChannelRequest {
  name: string;
  topic?: string;
  description?: string;
  channel_type?: ChannelType;
  dm_participant_ids?: string[];
}

export interface CreateMessageRequest {
  text: string;
  client_msg_id?: string | null;
  thread_root_id?: string | null;
  attachments?: MessageAttachmentDTO[];
}

export interface UpdateMessageRequest {
  text: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface RegisterRequest {
  email: string;
  username: string;
  display_name: string;
  password: string;
  invite_code?: string | null;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: UserDTO;
  membership: WorkspaceMemberDTO;
}

export interface MeResponse {
  user: UserDTO;
  membership: WorkspaceMemberDTO;
  permissions: string[];
}

export interface CreateInviteRequest {
  role: WorkspaceRole;
  expires_in_hours?: number;
  max_uses?: number | null;
}

export interface InviteDTO {
  id: string;
  workspace_id: string;
  code: string;
  invite_path: string;
  role: WorkspaceRole;
  expires_at: string;
  max_uses?: number | null;
  uses: number;
  revoked: boolean;
  created_at: string;
}

export interface ChannelMemberDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  user_id: string;
  last_read_seq: number;
  muted: boolean;
  joined_at: string;
}

export interface PresignUploadRequest {
  filename: string;
  content_type: string;
  size_bytes: number;
  channel_id?: string | null;
}

export interface PresignUploadResponse {
  key: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  upload_url: string;
  get_url: string;
  expires_in: number;
}

export interface NotificationDTO {
  id: string;
  workspace_id: string;
  user_id: string;
  channel_id: string;
  message_id: string;
  author_id: string;
  kind: "mention" | "thread_reply" | "channel_message";
  text_preview: string;
  read_at?: string | null;
  created_at: string;
}

export interface SearchHitDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  channel_slug?: string | null;
  seq: number;
  author_id: string;
  author_username?: string | null;
  text: string;
  highlighted_text?: string | null;
  thread_root_id?: string | null;
  created_at: string;
}

export interface SearchResponse {
  query: string;
  hits: SearchHitDTO[];
  total: number;
  filter_applied: string;
}

export interface RagCitationDTO {
  index: number;
  channel_id: string;
  channel_slug?: string | null;
  seq_start: number;
  seq_end: number;
  message_id?: string | null;
  excerpt: string;
  score: number;
}

export interface AskWorkspaceRequest {
  query: string;
  top_k?: number;
}

export interface DailyAnalyticsPointDTO {
  date: string;
  message_count: number;
  reaction_count: number;
  upload_count: number;
  dau: number;
  hourly_counts: Record<string, number>;
}

export interface ChannelActivityDTO {
  channel_id: string;
  channel_name: string;
  channel_slug: string;
  message_count: number;
}

export interface AnalyticsTotalsDTO {
  total_messages: number;
  total_reactions: number;
  total_uploads: number;
  peak_dau: number;
  avg_dau: number;
}

export interface AdminAnalyticsResponse {
  workspace_id: string;
  days_window: number;
  days: DailyAnalyticsPointDTO[];
  busiest_channels: ChannelActivityDTO[];
  totals: AnalyticsTotalsDTO;
}

export interface HealthCheckResponse {
  status: "ok" | "degraded";
  mongodb: "ok" | "error";
  redis: "ok" | "error";
}

export interface ApiErrorResponse {
  detail: string;
  code?: string;
}

/* --- WebSocket Frames --- */

export type ClientWSFrame =
  | { type: "ws.ping"; timestamp: string }
  | { type: "channel.subscribe"; channel_id: string; last_seq?: number }
  | { type: "channel.unsubscribe"; channel_id: string }
  | { type: "channel.catchup"; channel_id: string; last_seq: number }
  | {
      type: "message.send";
      channel_id: string;
      text: string;
      client_msg_id?: string;
      thread_root_id?: string | null;
    }
  | { type: "typing.start"; channel_id: string }
  | { type: "typing.stop"; channel_id: string }
  | { type: "presence.heartbeat"; status: PresenceStatus }
  | { type: "presence.update"; status: PresenceStatus };

export type ServerWSFrame =
  | { type: "ws.ready"; workspace_id: string; user_id: string; connection_id: string }
  | { type: "ws.pong"; timestamp: string }
  | { type: "channel.subscribed"; workspace_id: string; channel_id: string; last_seq: number }
  | { type: "channel.unsubscribed"; workspace_id: string; channel_id: string }
  | {
      type: "channel.catchup_complete";
      workspace_id: string;
      channel_id: string;
      last_seq: number;
      replayed_count: number;
    }
  | {
      type: "message.ack";
      client_msg_id?: string | null;
      message: MessageDTO;
      deduplicated: boolean;
    }
  | {
      type: "message.created";
      workspace_id: string;
      channel_id: string;
      message: MessageDTO;
      replayed?: boolean;
    }
  | { type: "message.updated"; workspace_id: string; channel_id: string; message: MessageDTO }
  | {
      type: "message.deleted";
      workspace_id: string;
      channel_id: string;
      message_id: string;
      deleted_at: string;
    }
  | {
      type: "reaction.updated";
      workspace_id: string;
      channel_id: string;
      message_id: string;
      emoji: string;
      user_id: string;
      active: boolean;
      reactions: Record<string, number>;
    }
  | {
      type: "message.unfurls_updated";
      workspace_id: string;
      channel_id: string;
      message_id: string;
      unfurls: LinkUnfurlDTO[];
    }
  | { type: "channel.created"; workspace_id: string; channel: ChannelDTO }
  | { type: "typing.start"; workspace_id: string; channel_id: string; user_id: string }
  | { type: "typing.stop"; workspace_id: string; channel_id: string; user_id: string }
  | { type: "presence.update"; workspace_id: string; user_id: string; status: PresenceStatus }
  | { type: "workspace.theme_updated"; workspace_id: string; theme: WorkspaceThemeDTO }
  | { type: "ws.error"; message: string; code?: string; channel_id?: string };
