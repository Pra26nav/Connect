export type WorkspaceRole = "owner" | "admin" | "member" | "guest";

export type PresenceStatus = "online" | "away" | "dnd" | "offline";

export type ChannelType = "public" | "private" | "dm";

export interface WorkspaceDTO {
  id: string;
  slug: string;
  name: string;
  plan: "free" | "pro" | "enterprise";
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

export interface ChannelDTO {
  id: string;
  workspace_id: string;
  name: string;
  slug: string;
  topic?: string | null;
  description?: string | null;
  is_private: boolean;
  channel_type: ChannelType;
  member_ids: string[];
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

export interface MessageDTO {
  id: string;
  workspace_id: string;
  channel_id: string;
  author_id: string;
  body: string;
  thread_root_id?: string | null;
  attachments: MessageAttachmentDTO[];
  reactions: Record<string, string[]>;
  edited_at?: string | null;
  created_at: string;
}

/* --- REST Request / Response Payloads --- */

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
  is_private?: boolean;
  member_ids?: string[];
}

export interface CreateMessageRequest {
  author_id: string;
  body: string;
  thread_root_id?: string | null;
  attachments?: MessageAttachmentDTO[];
}

export interface UpdateMessageRequest {
  body: string;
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
  | { type: "channel.subscribe"; channel_id: string }
  | { type: "channel.unsubscribe"; channel_id: string }
  | { type: "typing.start"; channel_id: string; user_id: string }
  | { type: "typing.stop"; channel_id: string; user_id: string }
  | { type: "presence.update"; user_id: string; status: PresenceStatus };

export type ServerWSFrame =
  | { type: "ws.ready"; workspace_id: string; connection_id: string }
  | { type: "ws.pong"; timestamp: string }
  | { type: "message.created"; workspace_id: string; message: MessageDTO }
  | { type: "message.updated"; workspace_id: string; message: MessageDTO }
  | { type: "message.deleted"; workspace_id: string; channel_id: string; message_id: string }
  | { type: "channel.created"; workspace_id: string; channel: ChannelDTO }
  | { type: "typing.start"; workspace_id: string; channel_id: string; user_id: string }
  | { type: "typing.stop"; workspace_id: string; channel_id: string; user_id: string }
  | { type: "presence.update"; workspace_id: string; user_id: string; status: PresenceStatus }
  | { type: "ws.error"; message: string; code?: string };
