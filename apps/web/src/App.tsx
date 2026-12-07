import { FormEvent, useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ServerWSFrame, WorkspaceMemberDTO } from "@connect/shared-types";
import { apiClient } from "./lib/api";
import { useWorkspaceSocket } from "./lib/ws";
import { ThemeMode, useAppStore } from "./stores/appStore";
import { MessageList } from "./components/MessageList";

export function App() {
  const queryClient = useQueryClient();
  const {
    activeWorkspaceId,
    activeChannelId,
    activeUserId,
    theme,
    setActiveWorkspaceId,
    setActiveChannelId,
    setActiveUserId,
    setTheme,
  } = useAppStore();
  const [draft, setDraft] = useState("");

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") {
      root.removeAttribute("data-theme");
    } else {
      root.setAttribute("data-theme", theme);
    }
  }, [theme]);

  const workspacesQuery = useQuery({
    queryKey: ["workspaces"],
    queryFn: apiClient.listWorkspaces,
  });

  useEffect(() => {
    if (!activeWorkspaceId && workspacesQuery.data?.length) {
      setActiveWorkspaceId(workspacesQuery.data[0].id);
    }
  }, [activeWorkspaceId, workspacesQuery.data, setActiveWorkspaceId]);

  const activeWorkspace = workspacesQuery.data?.find((w) => w.id === activeWorkspaceId);
  const activeWorkspaceSlug = activeWorkspace?.slug;

  const channelsQuery = useQuery({
    queryKey: ["channels", activeWorkspaceSlug],
    queryFn: () => apiClient.listChannels(activeWorkspaceSlug!),
    enabled: Boolean(activeWorkspaceSlug),
  });

  const membersQuery = useQuery({
    queryKey: ["members", activeWorkspaceSlug],
    queryFn: () => apiClient.listMembers(activeWorkspaceSlug!),
    enabled: Boolean(activeWorkspaceSlug),
  });

  useEffect(() => {
    if (!activeChannelId && channelsQuery.data?.length) {
      setActiveChannelId(channelsQuery.data[0].id);
    }
  }, [activeChannelId, channelsQuery.data, setActiveChannelId]);

  useEffect(() => {
    if (!activeUserId && membersQuery.data?.length) {
      setActiveUserId(membersQuery.data[0].user_id);
    }
  }, [activeUserId, membersQuery.data, setActiveUserId]);

  const messagesQuery = useQuery({
    queryKey: ["messages", activeWorkspaceSlug, activeChannelId],
    queryFn: () => apiClient.listMessages(activeWorkspaceSlug!, activeChannelId!),
    enabled: Boolean(activeWorkspaceSlug && activeChannelId),
  });

  useWorkspaceSocket(activeWorkspaceId, (frame: ServerWSFrame) => {
    if (frame.type === "message.created") {
      queryClient.invalidateQueries({
        queryKey: ["messages", activeWorkspaceSlug, frame.message.channel_id],
      });
    }
  });

  const sendMessageMutation = useMutation({
    mutationFn: (text: string) =>
      apiClient.sendMessage(activeWorkspaceSlug!, activeChannelId!, {
        text,
      }),
    onSuccess: () => {
      setDraft("");
      queryClient.invalidateQueries({
        queryKey: ["messages", activeWorkspaceSlug, activeChannelId],
      });
    },
  });

  const membersByUserId = useMemo(() => {
    const map = new Map<string, WorkspaceMemberDTO>();
    for (const member of membersQuery.data ?? []) {
      map.set(member.user_id, member);
    }
    return map;
  }, [membersQuery.data]);

  const activeChannel = channelsQuery.data?.find((c) => c.id === activeChannelId);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed || !activeWorkspaceSlug || !activeChannelId) return;
    sendMessageMutation.mutate(trimmed);
  };

  return (
    <div className="app-shell">
      <aside className="workspace-rail" aria-label="Workspaces">
        {(workspacesQuery.data ?? []).map((ws) => (
          <button
            key={ws.id}
            type="button"
            className={`workspace-pill ${ws.id === activeWorkspaceId ? "active" : ""}`}
            onClick={() => setActiveWorkspaceId(ws.id)}
            title={ws.name}
          >
            {ws.name.slice(0, 2).toUpperCase()}
          </button>
        ))}
      </aside>

      <aside className="sidebar">
        <div className="sidebar-header">
          <span>{activeWorkspace?.name ?? "Connect"}</span>
        </div>
        <div className="sidebar-section">
          <div className="sidebar-label">Channels</div>
          {(channelsQuery.data ?? []).map((ch) => (
            <button
              key={ch.id}
              type="button"
              className={`channel-item ${ch.id === activeChannelId ? "active" : ""}`}
              onClick={() => setActiveChannelId(ch.id)}
            >
              <span>{ch.is_private ? "🔒" : "#"}</span>
              <span>{ch.name}</span>
            </button>
          ))}
        </div>
      </aside>

      <main className="main-pane">
        <header className="main-header">
          <div>
            <span className="header-title">
              {activeChannel ? `${activeChannel.is_private ? "🔒" : "#"} ${activeChannel.name}` : "Select a channel"}
            </span>
            {activeChannel?.topic && (
              <span className="header-topic">{activeChannel.topic}</span>
            )}
          </div>
          <select
            className="theme-select"
            value={theme}
            onChange={(e) => setTheme(e.target.value as ThemeMode)}
            aria-label="Theme"
          >
            <option value="system">Theme: System</option>
            <option value="light">Theme: Light</option>
            <option value="dark">Theme: Dark</option>
          </select>
        </header>

        <MessageList
          messages={messagesQuery.data?.items ?? []}
          membersByUserId={membersByUserId}
        />

        <div className="composer">
          <form className="composer-form" onSubmit={handleSubmit}>
            <input
              className="composer-input"
              placeholder={
                activeChannel ? `Message #${activeChannel.name}` : "Select a channel..."
              }
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              disabled={!activeChannelId || sendMessageMutation.isPending}
            />
            <button
              className="composer-button"
              type="submit"
              disabled={!draft.trim() || !activeChannelId || sendMessageMutation.isPending}
            >
              Send
            </button>
          </form>
        </div>
      </main>
    </div>
  );
}
