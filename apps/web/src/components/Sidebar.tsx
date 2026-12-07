import { useRef, useState, type KeyboardEvent } from "react";
import type { ChannelDTO, PresenceStatus, WorkspaceMemberDTO } from "@connect/shared-types";

interface SidebarProps {
  workspaceName: string;
  workspaceRole?: string;
  channels: ChannelDTO[];
  members: WorkspaceMemberDTO[];
  presenceByUser: Record<string, PresenceStatus>;
  activeChannelId: string | null;
  isLoading: boolean;
  error: string | null;
  onRetry: () => void;
  onSelectChannel: (channelId: string) => void;
  onOpenCreateChannel: () => void;
  onOpenInvite: () => void;
  onLogout: () => void;
}

export function Sidebar({
  workspaceName,
  workspaceRole,
  channels,
  members,
  presenceByUser,
  activeChannelId,
  isLoading,
  error,
  onRetry,
  onSelectChannel,
  onOpenCreateChannel,
  onOpenInvite,
  onLogout,
}: SidebarProps) {
  const regularChannels = channels.filter(
    (c) => c.channel_type === "public" || c.channel_type === "private"
  );
  const dmChannels = channels.filter(
    (c) => c.channel_type === "dm" || c.channel_type === "group_dm"
  );
  const orderedNavChannels = [...regularChannels, ...dmChannels];

  const [focusedIndex, setFocusedIndex] = useState<number>(0);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const activeIdx = orderedNavChannels.findIndex((c) => c.id === activeChannelId);
  const currentTabIndexTarget = activeIdx >= 0 ? activeIdx : focusedIndex;

  const handleListKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const count = orderedNavChannels.length;
    if (count === 0) return;

    let nextIdx: number | null = null;
    if (event.key === "ArrowDown") {
      nextIdx = (currentTabIndexTarget + 1) % count;
    } else if (event.key === "ArrowUp") {
      nextIdx = (currentTabIndexTarget - 1 + count) % count;
    } else if (event.key === "Home") {
      nextIdx = 0;
    } else if (event.key === "End") {
      nextIdx = count - 1;
    }

    if (nextIdx !== null) {
      event.preventDefault();
      setFocusedIndex(nextIdx);
      itemRefs.current[nextIdx]?.focus();
    }
  };

  const renderChannelButton = (ch: ChannelDTO, navIdx: number) => {
    const isActive = ch.id === activeChannelId;
    const isTabStop = navIdx === currentTabIndexTarget;
    const prefix =
      ch.channel_type === "dm" || ch.channel_type === "group_dm"
        ? "@"
        : ch.is_private
          ? "🔒"
          : "#";

    return (
      <button
        key={ch.id}
        ref={(el) => {
          itemRefs.current[navIdx] = el;
        }}
        type="button"
        role="option"
        aria-selected={isActive}
        tabIndex={isTabStop ? 0 : -1}
        className={`channel-item ${isActive ? "active" : ""}`}
        onClick={() => {
          setFocusedIndex(navIdx);
          onSelectChannel(ch.id);
        }}
      >
        <span className="channel-prefix" aria-hidden="true">
          {prefix}
        </span>
        <span className="channel-name">{ch.name}</span>
        {ch.unread_count > 0 && (
          <span className="unread-badge" aria-label={`${ch.unread_count} unread`}>
            {ch.unread_count}
          </span>
        )}
      </button>
    );
  };

  return (
    <aside className="sidebar" aria-label="Workspace channels and direct messages">
      <div className="sidebar-header">
        <div className="sidebar-title-group">
          <span className="sidebar-workspace-name">{workspaceName}</span>
          {workspaceRole && <span className="sidebar-role-pill">{workspaceRole}</span>}
        </div>
        <div className="sidebar-header-actions">
          <button
            type="button"
            className="sidebar-icon-btn"
            onClick={onOpenInvite}
            title="Invite teammates"
            aria-label="Invite teammates"
          >
            +👤
          </button>
          <button
            type="button"
            className="sidebar-icon-btn"
            onClick={onLogout}
            title="Sign out"
            aria-label="Sign out"
          >
            ⎋
          </button>
        </div>
      </div>

      <div className="sidebar-section" onKeyDown={handleListKeyDown}>
        <div className="sidebar-section-header">
          <span className="sidebar-label" id="channels-heading">
            Channels
          </span>
          <button
            type="button"
            className="sidebar-add-btn"
            onClick={onOpenCreateChannel}
            aria-label="Create channel"
            title="Create channel"
          >
            +
          </button>
        </div>

        {isLoading ? (
          <div className="skeleton-stack" aria-label="Loading channels">
            <div className="skeleton-line skeleton-channel" />
            <div className="skeleton-line skeleton-channel" />
            <div className="skeleton-line skeleton-channel short" />
            <div className="skeleton-line skeleton-channel" />
          </div>
        ) : error ? (
          <div className="sidebar-error" role="alert">
            <p>{error}</p>
            <button type="button" className="btn-secondary" onClick={onRetry}>
              Retry
            </button>
          </div>
        ) : channels.length === 0 ? (
          <div className="sidebar-empty">
            <p>No channels yet.</p>
            <button type="button" className="btn-secondary" onClick={onOpenCreateChannel}>
              Create channel
            </button>
          </div>
        ) : (
          <div role="listbox" aria-labelledby="channels-heading">
            {regularChannels.map((ch, idx) => renderChannelButton(ch, idx))}

            <div className="sidebar-section-header dm-header">
              <span className="sidebar-label" id="dms-heading">
                Direct Messages
              </span>
            </div>
            {dmChannels.length > 0 ? (
              dmChannels.map((ch, idx) =>
                renderChannelButton(ch, regularChannels.length + idx)
              )
            ) : (
              <div className="sidebar-dm-members">
                {members.slice(0, 6).map((m) => {
                  const status = presenceByUser[m.user_id] ?? "offline";
                  return (
                    <div key={m.id} className="dm-member-row">
                      <span
                        className={`presence-dot status-${status}`}
                        title={`Status: ${status}`}
                        aria-label={`Status: ${status}`}
                      />
                      <span className="dm-member-name">
                        {m.user?.display_name ?? m.user?.username ?? m.user_id}
                      </span>
                      <span className="dm-member-role">{m.role}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
