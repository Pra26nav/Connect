import type {
  ChannelDTO,
  CreateMessageRequest,
  CursorPageResponse,
  MessageDTO,
  WorkspaceDTO,
  WorkspaceMemberDTO,
} from "@connect/shared-types";

const API_BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

async function request<T>(
  path: string,
  workspaceSlug?: string,
  init?: RequestInit
): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(workspaceSlug ? { "X-Workspace-Slug": workspaceSlug } : {}),
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text}`);
  }
  return res.json() as Promise<T>;
}

export const apiClient = {
  listWorkspaces: () => request<WorkspaceDTO[]>("/api/v1/workspaces"),

  listMembers: (workspaceSlug: string) =>
    request<WorkspaceMemberDTO[]>("/api/v1/members", workspaceSlug),

  listChannels: (workspaceSlug: string) =>
    request<ChannelDTO[]>("/api/v1/channels", workspaceSlug),

  listMessages: (workspaceSlug: string, channelId: string, beforeId?: string) => {
    const params = beforeId ? `?before_id=${encodeURIComponent(beforeId)}` : "";
    return request<CursorPageResponse<MessageDTO>>(
      `/api/v1/channels/${channelId}/messages${params}`,
      workspaceSlug
    );
  },

  sendMessage: (workspaceSlug: string, channelId: string, payload: CreateMessageRequest) =>
    request<MessageDTO>(`/api/v1/channels/${channelId}/messages`, workspaceSlug, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
