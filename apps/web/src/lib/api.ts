import type {
  AuthTokenResponse,
  ChannelDTO,
  ChannelMemberDTO,
  CreateChannelRequest,
  CreateInviteRequest,
  CreateMessageRequest,
  CursorPageResponse,
  InviteDTO,
  LoginRequest,
  MeResponse,
  MessageDTO,
  PresenceResponse,
  ReactionToggleResponse,
  RegisterRequest,
  WorkspaceDTO,
  WorkspaceMemberDTO,
} from "@connect/shared-types";

const API_BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(
  path: string,
  options: {
    workspaceSlug?: string;
    accessToken?: string | null;
    init?: RequestInit;
  } = {}
): Promise<T> {
  const { workspaceSlug, accessToken, init } = options;
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(workspaceSlug ? { "X-Workspace-Slug": workspaceSlug } : {}),
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const parsed = (await res.json()) as { detail?: string };
      if (parsed.detail) detail = parsed.detail;
    } catch {
      const text = await res.text().catch(() => "");
      if (text) detail = text;
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

export const apiClient = {
  listWorkspaces: () => request<WorkspaceDTO[]>("/api/v1/workspaces"),

  register: (payload: RegisterRequest, workspaceSlug?: string) =>
    request<AuthTokenResponse["user"]>("/api/v1/auth/register", {
      workspaceSlug,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  login: (workspaceSlug: string, payload: LoginRequest) =>
    request<AuthTokenResponse>("/api/v1/auth/login", {
      workspaceSlug,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  refresh: (workspaceSlug: string) =>
    request<AuthTokenResponse>("/api/v1/auth/refresh", {
      workspaceSlug,
      init: { method: "POST" },
    }),

  logout: (workspaceSlug?: string) =>
    request<void>("/api/v1/auth/logout", {
      workspaceSlug,
      init: { method: "POST" },
    }),

  getMe: (workspaceSlug: string, accessToken: string) =>
    request<MeResponse>("/api/v1/auth/me", { workspaceSlug, accessToken }),

  listMembers: (workspaceSlug: string, accessToken: string) =>
    request<WorkspaceMemberDTO[]>("/api/v1/members", { workspaceSlug, accessToken }),

  listChannels: (workspaceSlug: string, accessToken: string) =>
    request<ChannelDTO[]>("/api/v1/channels", { workspaceSlug, accessToken }),

  createChannel: (workspaceSlug: string, accessToken: string, payload: CreateChannelRequest) =>
    request<ChannelDTO>("/api/v1/channels", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  joinChannel: (workspaceSlug: string, accessToken: string, channelId: string) =>
    request<ChannelMemberDTO>(`/api/v1/channels/${channelId}/join`, {
      workspaceSlug,
      accessToken,
      init: { method: "POST" },
    }),

  markChannelRead: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    lastReadSeq?: number
  ) =>
    request<ChannelMemberDTO>(`/api/v1/channels/${channelId}/read`, {
      workspaceSlug,
      accessToken,
      init: {
        method: "POST",
        body: JSON.stringify(lastReadSeq !== undefined ? { last_read_seq: lastReadSeq } : {}),
      },
    }),

  listMessages: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    params?: { beforeId?: string; limit?: number; threadRootId?: string }
  ) => {
    const search = new URLSearchParams();
    if (params?.beforeId) search.set("before_id", params.beforeId);
    if (params?.limit) search.set("limit", String(params.limit));
    if (params?.threadRootId) search.set("thread_root_id", params.threadRootId);
    const qs = search.toString();
    return request<CursorPageResponse<MessageDTO>>(
      `/api/v1/channels/${channelId}/messages${qs ? `?${qs}` : ""}`,
      { workspaceSlug, accessToken }
    );
  },

  sendMessage: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    payload: CreateMessageRequest
  ) =>
    request<MessageDTO>(`/api/v1/channels/${channelId}/messages`, {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  updateMessage: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    messageId: string,
    text: string
  ) =>
    request<MessageDTO>(`/api/v1/channels/${channelId}/messages/${messageId}`, {
      workspaceSlug,
      accessToken,
      init: { method: "PATCH", body: JSON.stringify({ text }) },
    }),

  deleteMessage: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    messageId: string
  ) =>
    request<void>(`/api/v1/channels/${channelId}/messages/${messageId}`, {
      workspaceSlug,
      accessToken,
      init: { method: "DELETE" },
    }),

  toggleReaction: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    messageId: string,
    emoji: string
  ) =>
    request<ReactionToggleResponse>(
      `/api/v1/channels/${channelId}/messages/${messageId}/reactions`,
      {
        workspaceSlug,
        accessToken,
        init: { method: "POST", body: JSON.stringify({ emoji }) },
      }
    ),

  getPresence: (workspaceSlug: string, accessToken: string) =>
    request<PresenceResponse>("/api/v1/presence", { workspaceSlug, accessToken }),

  createInvite: (workspaceSlug: string, accessToken: string, payload: CreateInviteRequest) =>
    request<InviteDTO>("/api/v1/invites", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),
};
