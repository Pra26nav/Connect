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

export type MessageKind = "default" | "poll" | "giphy" | "webhook" | "reminder";

export interface PollOptionSummaryDTO {
  index: number;
  text: string;
  votes: string[];
  count: number;
}

export interface PollDataDTO {
  poll_id: string;
  question: string;
  options: PollOptionSummaryDTO[];
  total_votes: number;
  closed: boolean;
}

export type MessageStatus = "sending" | "sent" | "failed" | "queued";

export interface MessageDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  seq: number;
  author_id: string;
  text: string;
  status?: MessageStatus;
  client_msg_id?: string | null;
  thread_root_id?: string | null;
  reply_count: number;
  attachments: MessageAttachmentDTO[];
  unfurls?: LinkUnfurlDTO[];
  bot_name?: string | null;
  message_kind?: MessageKind;
  poll_id?: string | null;
  poll_data?: PollDataDTO | null;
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

export type ScheduledMessageKind = "scheduled" | "reminder";
export type ScheduledMessageStatus = "pending" | "processing" | "sent" | "cancelled" | "failed";

export interface ScheduledMessageDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  user_id: string;
  text: string;
  kind: ScheduledMessageKind;
  thread_root_id?: string | null;
  run_at: string;
  status: ScheduledMessageStatus;
  sent_message_id?: string | null;
  error?: string | null;
  created_at: string;
}

export interface CreateScheduledMessageRequest {
  channel_id: string;
  text: string;
  run_at: string;
  kind?: ScheduledMessageKind;
  thread_root_id?: string | null;
  client_msg_id?: string | null;
}

export interface SlashCommandRequest {
  command_text: string;
  client_msg_id?: string | null;
  thread_root_id?: string | null;
}

export interface SlashCommandResponse {
  command: "poll" | "remind" | "giphy";
  status: "posted" | "scheduled";
  detail: string;
  message?: MessageDTO | null;
  scheduled_message?: ScheduledMessageDTO | null;
}

export interface PollVoteRequest {
  option_index: number;
}

export interface PollResponse {
  id: string;
  workspace_id: string;
  channel_id: string;
  message_id?: string | null;
  question: string;
  options: PollOptionSummaryDTO[];
  total_votes: number;
  closed: boolean;
}

export interface DraftDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  user_id: string;
  thread_root_id?: string | null;
  text: string;
  updated_at: string;
}

export interface DraftUpsertRequest {
  channel_id: string;
  thread_root_id?: string | null;
  text: string;
}

export interface WebhookDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  name: string;
  description?: string | null;
  secret_preview: string;
  signing_secret?: string | null;
  ingest_path: string;
  is_active: boolean;
  last_triggered_at?: string | null;
  created_at: string;
}

export interface CreateWebhookRequest {
  channel_id: string;
  name: string;
  description?: string | null;
}

export interface ApiKeyDTO {
  id: string;
  workspace_id: string;
  name: string;
  key_prefix: string;
  raw_key?: string | null;
  scopes: string[];
  rate_limit_capacity: number;
  rate_limit_refill_per_second: number;
  revoked: boolean;
  last_used_at?: string | null;
  created_at: string;
}

export interface CreateApiKeyRequest {
  name: string;
  scopes?: string[];
  rate_limit_capacity?: number;
  rate_limit_refill_per_second?: number;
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

/* --- Audio Huddles & WebRTC Signaling --- */

export interface HuddleParticipantDTO {
  user_id: string;
  muted: boolean;
  speaking: boolean;
  joined_at: string;
}

export interface HuddleIceServerDTO {
  urls: string | string[];
  username?: string;
  credential?: string;
}

export interface HuddleConfigResponse {
  ice_servers: HuddleIceServerDTO[];
  max_participants: number;
}

export interface HuddleSDPInitDTO {
  type: "offer" | "answer" | "pranswer" | "rollback";
  sdp?: string;
}

export interface HuddleIceCandidateDTO {
  candidate: string;
  sdpMid?: string | null;
  sdpMLineIndex?: number | null;
  usernameFragment?: string | null;
}

/* --- Collaborative Channel Canvas --- */

export type CanvasBlockType = "markdown" | "checklist";

export interface CanvasChecklistItemDTO {
  id: string;
  text: string;
  checked: boolean;
}

export interface CanvasBlockDTO {
  id: string;
  type: CanvasBlockType;
  content: string;
  items?: CanvasChecklistItemDTO[];
  lock_owner?: string | null;
  lock_expires_at?: string | null;
  updated_by?: string | null;
  updated_at: string;
}

export interface CanvasDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  blocks: CanvasBlockDTO[];
  lock_owner?: string | null;
  lock_expires_at?: string | null;
  version: number;
  updated_at: string;
}

export interface CanvasBlockInputDTO {
  id: string;
  type: CanvasBlockType;
  content: string;
  items?: CanvasChecklistItemDTO[];
}

export interface UpdateCanvasRequest {
  expected_version: number;
  blocks: CanvasBlockInputDTO[];
}

export interface CanvasLockRequest {
  block_id?: string | null;
  ttl_seconds?: number;
}

/* --- WebSocket Frames --- */

export type ClientWSFrame =
  | { type: "ws.ping"; timestamp: string }
  | { type: "channel.subscribe"; channel_id: string; last_seq?: number }
  | { type: "channel.unsubscribe"; channel_id: string }
  | { type: "channel.catchup"; channel_id: string; last_seq: number }
  | { type: "resume"; channel_id: string; last_seq: number }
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
  | { type: "presence.update"; status: PresenceStatus }
  | { type: "huddle.join"; channel_id: string; muted?: boolean }
  | { type: "huddle.leave"; channel_id: string }
  | {
      type: "huddle.offer";
      channel_id: string;
      target_user_id: string;
      sdp: HuddleSDPInitDTO;
    }
  | {
      type: "huddle.answer";
      channel_id: string;
      target_user_id: string;
      sdp: HuddleSDPInitDTO;
    }
  | {
      type: "huddle.ice";
      channel_id: string;
      target_user_id: string;
      candidate: HuddleIceCandidateDTO;
    }
  | {
      type: "huddle.state";
      channel_id: string;
      muted?: boolean;
      speaking?: boolean;
    };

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
  | {
      type: "channel.unread";
      workspace_id: string;
      channel_id: string;
      last_seq: number;
      unread_count?: number;
    }
  | { type: "typing.start"; workspace_id: string; channel_id: string; user_id: string }
  | { type: "typing.stop"; workspace_id: string; channel_id: string; user_id: string }
  | { type: "presence.update"; workspace_id: string; user_id: string; status: PresenceStatus }
  | { type: "workspace.theme_updated"; workspace_id: string; theme: WorkspaceThemeDTO }
  | {
      type: "huddle.join";
      workspace_id: string;
      channel_id: string;
      user_id: string;
      muted: boolean;
      joined_at: string;
    }
  | {
      type: "huddle.leave";
      workspace_id: string;
      channel_id: string;
      user_id: string;
    }
  | {
      type: "huddle.offer";
      workspace_id: string;
      channel_id: string;
      from_user_id: string;
      target_user_id: string;
      sdp: HuddleSDPInitDTO;
    }
  | {
      type: "huddle.answer";
      workspace_id: string;
      channel_id: string;
      from_user_id: string;
      target_user_id: string;
      sdp: HuddleSDPInitDTO;
    }
  | {
      type: "huddle.ice";
      workspace_id: string;
      channel_id: string;
      from_user_id: string;
      target_user_id: string;
      candidate: HuddleIceCandidateDTO;
    }
  | {
      type: "huddle.state";
      workspace_id: string;
      channel_id: string;
      participants: HuddleParticipantDTO[];
      max_participants: number;
      ice_servers?: HuddleIceServerDTO[];
    }
  | {
      type: "canvas.updated";
      workspace_id: string;
      channel_id: string;
      canvas: CanvasDTO;
      updated_by: string;
    }
  | {
      type: "canvas.lock.acquired";
      workspace_id: string;
      channel_id: string;
      block_id?: string | null;
      lock_owner: string;
      lock_expires_at: string;
      version: number;
    }
  | {
      type: "canvas.lock.released";
      workspace_id: string;
      channel_id: string;
      block_id?: string | null;
      released_by: string;
      version: number;
    }
  | { type: "ws.error"; message: string; code?: string; channel_id?: string };

/* --- Canonical Domain Type Aliases --- */
export type Workspace = WorkspaceDTO;
export type Member = WorkspaceMemberDTO;
export type Channel = ChannelDTO;
export type Attachment = MessageAttachmentDTO;
export type Message = MessageDTO;
export type HuddleParticipant = HuddleParticipantDTO;
export type HuddleIceServer = HuddleIceServerDTO;
export type Canvas = CanvasDTO;
export type CanvasBlock = CanvasBlockDTO;
export type ClientWSEvent = ClientWSFrame;
export type ServerWSEvent = ServerWSFrame;
export type WebSocketEvent = ClientWSEvent | ServerWSEvent;
