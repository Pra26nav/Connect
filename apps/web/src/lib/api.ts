import type {
  ChannelDTO,
  CreateMessageRequest,
  MessageDTO,
  PaginatedResponse,
  WorkspaceDTO,
  WorkspaceMemberDTO,
} from "@connect/shared-types";

const API_BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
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

  listMembers: (workspaceId: string) =>
    request<WorkspaceMemberDTO[]>(`/api/v1/workspaces/${workspaceId}/members`),

  listChannels: (workspaceId: string) =>
    request<ChannelDTO[]>(`/api/v1/workspaces/${workspaceId}/channels`),

  listMessages: (workspaceId: string, channelId: string) =>
    request<PaginatedResponse<MessageDTO>>(
      `/api/v1/workspaces/${workspaceId}/channels/${channelId}/messages`
    ),

  sendMessage: (workspaceId: string, channelId: string, payload: CreateMessageRequest) =>
    request<MessageDTO>(`/api/v1/workspaces/${workspaceId}/channels/${channelId}/messages`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
