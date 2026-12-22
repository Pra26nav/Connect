import type {
  AdminAnalyticsResponse,
  ApiKeyDTO,
  AuthTokenResponse,
  CanvasDTO,
  CanvasLockRequest,
  ChannelDTO,
  ChannelMemberDTO,
  CreateApiKeyRequest,
  CreateChannelRequest,
  CreateInviteRequest,
  CreateMessageRequest,
  CreateScheduledMessageRequest,
  CreateWebhookRequest,
  CursorPageResponse,
  DraftDTO,
  DraftUpsertRequest,
  HuddleConfigResponse,
  InviteDTO,
  LoginRequest,
  MeResponse,
  MessageDTO,
  NotificationDTO,
  PollResponse,
  PresenceResponse,
  PresignUploadRequest,
  PresignUploadResponse,
  RagCitationDTO,
  ReactionToggleResponse,
  RegisterRequest,
  ScheduledMessageDTO,
  SearchResponse,
  SlashCommandRequest,
  SlashCommandResponse,
  UpdateCanvasRequest,
  WebhookDTO,
  WorkspaceDTO,
  WorkspaceMemberDTO,
  WorkspaceRole,
  WorkspaceThemeDTO,
} from "@connect/shared-types";

const API_BASE = import.meta.env.VITE_API_URL || "";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public code?: string,
    public data?: unknown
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
    let code: string | undefined;
    let data: unknown;
    try {
      const parsed = (await res.json()) as { detail?: string; code?: string };
      data = parsed;
      if (parsed.detail) detail = parsed.detail;
      if (parsed.code) code = parsed.code;
    } catch {
      const text = await res.text().catch(() => "");
      if (text) detail = text;
    }
    throw new ApiError(res.status, detail, code, data);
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

  demoLogin: (
    workspaceSlug: string,
    payload?: { workspace_slug?: string; email?: string; role?: WorkspaceRole }
  ) =>
    request<AuthTokenResponse>("/api/auth/demo-login", {
      workspaceSlug,
      init: {
        method: "POST",
        body: JSON.stringify({
          workspace_slug: payload?.workspace_slug ?? workspaceSlug,
          ...(payload?.email ? { email: payload.email } : {}),
          ...(payload?.role ? { role: payload.role } : {}),
        }),
      },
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

  presignUpload: (
    workspaceSlug: string,
    accessToken: string,
    payload: PresignUploadRequest
  ) =>
    request<PresignUploadResponse>("/api/v1/uploads/presign", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  uploadFileToPresignedUrl: (
    uploadUrl: string,
    file: File,
    onProgress: (percent: number) => void
  ): Promise<void> =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", uploadUrl, true);
      xhr.setRequestHeader("Content-Type", file.type || "application/octet-stream");
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress(Math.round((event.loaded / event.total) * 100));
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          onProgress(100);
          resolve();
        } else {
          reject(new Error(`Upload failed (${xhr.status})`));
        }
      };
      xhr.onerror = () => reject(new Error("Network error uploading file"));
      xhr.send(file);
    }),

  muteChannel: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    muted: boolean
  ) =>
    request<ChannelMemberDTO>(`/api/v1/channels/${channelId}/mute`, {
      workspaceSlug,
      accessToken,
      init: { method: "PATCH", body: JSON.stringify({ muted }) },
    }),

  listNotifications: (workspaceSlug: string, accessToken: string, unreadOnly = false) =>
    request<NotificationDTO[]>(
      `/api/v1/notifications${unreadOnly ? "?unread_only=true" : ""}`,
      { workspaceSlug, accessToken }
    ),

  markNotificationsRead: (workspaceSlug: string, accessToken: string) =>
    request<void>("/api/v1/notifications/read", {
      workspaceSlug,
      accessToken,
      init: { method: "POST" },
    }),

  searchMessages: (
    workspaceSlug: string,
    accessToken: string,
    query: string,
    limit = 20
  ) => {
    const params = new URLSearchParams({ q: query, limit: String(limit) });
    return request<SearchResponse>(`/api/search?${params.toString()}`, {
      workspaceSlug,
      accessToken,
    });
  },

  streamSSE: async (
    path: string,
    options: {
      workspaceSlug: string;
      accessToken: string;
      body?: unknown;
      signal?: AbortSignal;
      onEvent: (eventName: string, data: Record<string, unknown>) => void;
    }
  ): Promise<void> => {
    const res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      credentials: "include",
      signal: options.signal,
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        "X-Workspace-Slug": options.workspaceSlug,
        Authorization: `Bearer ${options.accessToken}`,
      },
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });

    if (!res.ok) {
      let detail = `Stream failed (${res.status})`;
      try {
        const parsed = (await res.json()) as { detail?: string };
        if (parsed.detail) detail = parsed.detail;
      } catch {
        // ignore
      }
      throw new ApiError(res.status, detail);
    }

    const reader = res.body?.getReader();
    if (!reader) return;
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() ?? "";

      for (const rawBlock of chunks) {
        let eventName = "message";
        const dataLines: string[] = [];
        for (const line of rawBlock.split("\n")) {
          if (line.startsWith("event:")) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trim());
          }
        }
        if (dataLines.length > 0) {
          try {
            const parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
            options.onEvent(eventName, parsed);
          } catch {
            // ignore malformed SSE chunk
          }
        }
      }
    }
  },

  streamCatchMeUp: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    handlers: {
      onMeta?: (meta: { cached?: boolean; unread_count?: number }) => void;
      onToken: (delta: string) => void;
      onDone?: () => void;
    },
    signal?: AbortSignal
  ) =>
    apiClient.streamSSE(`/api/channels/${channelId}/catch-me-up`, {
      workspaceSlug,
      accessToken,
      signal,
      onEvent: (eventName, data) => {
        if (eventName === "meta") {
          handlers.onMeta?.(data as { cached?: boolean; unread_count?: number });
        } else if (eventName === "token" && typeof data.delta === "string") {
          handlers.onToken(data.delta);
        } else if (eventName === "done") {
          handlers.onDone?.();
        }
      },
    }),

  streamAskWorkspace: (
    workspaceSlug: string,
    accessToken: string,
    query: string,
    handlers: {
      onCitations: (citations: RagCitationDTO[]) => void;
      onToken: (delta: string) => void;
      onDone?: () => void;
    },
    signal?: AbortSignal
  ) =>
    apiClient.streamSSE("/api/workspace/ask", {
      workspaceSlug,
      accessToken,
      body: { query, top_k: 5 },
      signal,
      onEvent: (eventName, data) => {
        if (eventName === "citations" && Array.isArray(data.citations)) {
          handlers.onCitations(data.citations as RagCitationDTO[]);
        } else if (eventName === "token" && typeof data.delta === "string") {
          handlers.onToken(data.delta);
        } else if (eventName === "done") {
          handlers.onDone?.();
        }
      },
    }),

  getWorkspaceTheme: (workspaceSlug: string, accessToken: string) =>
    request<WorkspaceThemeDTO>("/api/workspace/theme", { workspaceSlug, accessToken }),

  updateWorkspaceTheme: (
    workspaceSlug: string,
    accessToken: string,
    payload: WorkspaceThemeDTO
  ) =>
    request<WorkspaceThemeDTO>("/api/workspace/theme", {
      workspaceSlug,
      accessToken,
      init: { method: "PATCH", body: JSON.stringify(payload) },
    }),

  getAdminAnalytics: (workspaceSlug: string, accessToken: string, days = 14) =>
    request<AdminAnalyticsResponse>(`/api/admin/analytics?days=${days}`, {
      workspaceSlug,
      accessToken,
    }),

  createInvite: (workspaceSlug: string, accessToken: string, payload: CreateInviteRequest) =>
    request<InviteDTO>("/api/v1/invites", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  executeSlashCommand: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    payload: SlashCommandRequest
  ) =>
    request<SlashCommandResponse>(`/api/v1/channels/${channelId}/commands`, {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  votePoll: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    pollId: string,
    optionIndex: number
  ) =>
    request<PollResponse>(`/api/v1/channels/${channelId}/polls/${pollId}/vote`, {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify({ option_index: optionIndex }) },
    }),

  listScheduledMessages: (
    workspaceSlug: string,
    accessToken: string,
    includeCompleted = false
  ) =>
    request<ScheduledMessageDTO[]>(
      `/api/v1/scheduled-messages${includeCompleted ? "?include_completed=true" : ""}`,
      { workspaceSlug, accessToken }
    ),

  createScheduledMessage: (
    workspaceSlug: string,
    accessToken: string,
    payload: CreateScheduledMessageRequest
  ) =>
    request<ScheduledMessageDTO>("/api/v1/scheduled-messages", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  cancelScheduledMessage: (
    workspaceSlug: string,
    accessToken: string,
    scheduledId: string
  ) =>
    request<void>(`/api/v1/scheduled-messages/${scheduledId}`, {
      workspaceSlug,
      accessToken,
      init: { method: "DELETE" },
    }),

  listDrafts: (workspaceSlug: string, accessToken: string) =>
    request<DraftDTO[]>("/api/v1/drafts", { workspaceSlug, accessToken }),

  upsertDraft: (
    workspaceSlug: string,
    accessToken: string,
    payload: DraftUpsertRequest
  ) =>
    request<DraftDTO | null>("/api/v1/drafts", {
      workspaceSlug,
      accessToken,
      init: { method: "PUT", body: JSON.stringify(payload) },
    }),

  listWebhooks: (workspaceSlug: string, accessToken: string) =>
    request<WebhookDTO[]>("/api/v1/webhooks", { workspaceSlug, accessToken }),

  createWebhook: (
    workspaceSlug: string,
    accessToken: string,
    payload: CreateWebhookRequest
  ) =>
    request<WebhookDTO>("/api/v1/webhooks", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  deleteWebhook: (workspaceSlug: string, accessToken: string, webhookId: string) =>
    request<void>(`/api/v1/webhooks/${webhookId}`, {
      workspaceSlug,
      accessToken,
      init: { method: "DELETE" },
    }),

  listApiKeys: (workspaceSlug: string, accessToken: string) =>
    request<ApiKeyDTO[]>("/api/v1/api-keys", { workspaceSlug, accessToken }),

  createApiKey: (
    workspaceSlug: string,
    accessToken: string,
    payload: CreateApiKeyRequest
  ) =>
    request<ApiKeyDTO>("/api/v1/api-keys", {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  revokeApiKey: (workspaceSlug: string, accessToken: string, keyId: string) =>
    request<void>(`/api/v1/api-keys/${keyId}`, {
      workspaceSlug,
      accessToken,
      init: { method: "DELETE" },
    }),

  getHuddleConfig: (workspaceSlug: string, accessToken: string) =>
    request<HuddleConfigResponse>("/api/v1/huddle/config", {
      workspaceSlug,
      accessToken,
    }),

  getCanvas: (workspaceSlug: string, accessToken: string, channelId: string) =>
    request<CanvasDTO>(`/api/v1/channels/${channelId}/canvas`, {
      workspaceSlug,
      accessToken,
    }),

  updateCanvas: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    payload: UpdateCanvasRequest
  ) =>
    request<CanvasDTO>(`/api/v1/channels/${channelId}/canvas`, {
      workspaceSlug,
      accessToken,
      init: { method: "PUT", body: JSON.stringify(payload) },
    }),

  acquireCanvasLock: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    payload: CanvasLockRequest = {}
  ) =>
    request<CanvasDTO>(`/api/v1/channels/${channelId}/canvas/lock`, {
      workspaceSlug,
      accessToken,
      init: { method: "POST", body: JSON.stringify(payload) },
    }),

  releaseCanvasLock: (
    workspaceSlug: string,
    accessToken: string,
    channelId: string,
    blockId?: string | null
  ) =>
    request<CanvasDTO>(
      `/api/v1/channels/${channelId}/canvas/lock${
        blockId ? `?block_id=${encodeURIComponent(blockId)}` : ""
      }`,
      {
        workspaceSlug,
        accessToken,
        init: { method: "DELETE" },
      }
    ),
};
