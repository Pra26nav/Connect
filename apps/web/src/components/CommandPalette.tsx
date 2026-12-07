import { useEffect, useMemo, useState, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import type { ChannelDTO, SearchHitDTO, WorkspaceMemberDTO } from "@connect/shared-types";
import { apiClient } from "../lib/api";
import { fuzzyScore } from "../lib/trie";
import { Modal } from "./Modal";

interface CommandPaletteProps {
  open: boolean;
  workspaceSlug: string;
  accessToken: string;
  channels: ChannelDTO[];
  members: WorkspaceMemberDTO[];
  onClose: () => void;
  onSelectChannel: (channelId: string) => void;
  onSelectMessage: (hit: SearchHitDTO) => void;
}

type PaletteItem =
  | { id: string; group: "Channels"; channel: ChannelDTO }
  | { id: string; group: "Members"; member: WorkspaceMemberDTO }
  | { id: string; group: "Messages"; hit: SearchHitDTO };

export function CommandPalette({
  open,
  workspaceSlug,
  accessToken,
  channels,
  members,
  onClose,
  onSelectChannel,
  onSelectMessage,
}: CommandPaletteProps) {
  const [rawQuery, setRawQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    if (!open) {
      setRawQuery("");
      setDebouncedQuery("");
      setActiveIndex(0);
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedQuery(rawQuery.trim());
      setActiveIndex(0);
    }, 200);
    return () => window.clearTimeout(timer);
  }, [rawQuery, open]);

  const searchQuery = useQuery({
    queryKey: ["search", workspaceSlug, debouncedQuery],
    queryFn: () => apiClient.searchMessages(workspaceSlug, accessToken, debouncedQuery, 12),
    enabled: open && Boolean(debouncedQuery),
  });

  const matchedChannels = useMemo(() => {
    const q = debouncedQuery;
    if (!q) return channels.slice(0, 5);
    return channels
      .map((ch) => ({ ch, score: Math.max(fuzzyScore(q, ch.name), fuzzyScore(q, ch.slug)) }))
      .filter((entry) => entry.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 5)
      .map((entry) => entry.ch);
  }, [channels, debouncedQuery]);

  const matchedMembers = useMemo(() => {
    const q = debouncedQuery;
    if (!q) return members.slice(0, 4);
    return members
      .map((m) => {
        const uname = m.user?.username ?? "";
        const dname = m.user?.display_name ?? "";
        return {
          m,
          score: Math.max(fuzzyScore(q, uname), fuzzyScore(q, dname)),
        };
      })
      .filter((entry) => entry.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 4)
      .map((entry) => entry.m);
  }, [members, debouncedQuery]);

  const flatItems: PaletteItem[] = useMemo(() => {
    const list: PaletteItem[] = [];
    for (const ch of matchedChannels) {
      list.push({ id: `ch:${ch.id}`, group: "Channels", channel: ch });
    }
    for (const m of matchedMembers) {
      list.push({ id: `mem:${m.id}`, group: "Members", member: m });
    }
    for (const hit of searchQuery.data?.hits ?? []) {
      list.push({ id: `msg:${hit.id}`, group: "Messages", hit });
    }
    return list;
  }, [matchedChannels, matchedMembers, searchQuery.data?.hits]);

  const executeItem = (item: PaletteItem) => {
    if (item.group === "Channels") {
      onSelectChannel(item.channel.id);
      onClose();
    } else if (item.group === "Members") {
      const uname = item.member.user?.username;
      if (uname) {
        setRawQuery(`from:@${uname} `);
        setDebouncedQuery(`from:@${uname}`);
      }
    } else {
      onSelectMessage(item.hit);
      onClose();
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (flatItems.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % flatItems.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) => (prev - 1 + flatItems.length) % flatItems.length);
    } else if (e.key === "Home") {
      e.preventDefault();
      setActiveIndex(0);
    } else if (e.key === "End") {
      e.preventDefault();
      setActiveIndex(flatItems.length - 1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = flatItems[activeIndex];
      if (target) executeItem(target);
    }
  };

  const activeItemId = flatItems[activeIndex]?.id;

  return (
    <Modal open={open} title="Search & Quick Switcher" onClose={onClose}>
      <div className="palette-container" onKeyDown={handleKeyDown}>
        <input
          type="search"
          className="field-input palette-input"
          placeholder="Jump to channel, member, or search messages..."
          value={rawQuery}
          onChange={(e) => setRawQuery(e.target.value)}
          aria-label="Search channels, members, and messages"
          aria-activedescendant={activeItemId}
          aria-controls="palette-results-listbox"
        />

        <div className="palette-hint">
          Filters: <code>from:@alice</code> · <code>in:#general</code> ·{" "}
          <code>before:2026-12-31</code>
        </div>

        <div
          id="palette-results-listbox"
          role="listbox"
          className="palette-results"
          aria-label="Search results"
        >
          {flatItems.map((item, idx) => {
            const isSelected = idx === activeIndex;
            const prevGroup = idx > 0 ? flatItems[idx - 1].group : null;
            const showGroupHeading = item.group !== prevGroup;

            return (
              <div key={item.id}>
                {showGroupHeading && (
                  <div className="palette-group-label">{item.group}</div>
                )}
                <button
                  id={item.id}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  className={`palette-item ${isSelected ? "active" : ""}`}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => executeItem(item)}
                >
                  {item.group === "Channels" && (
                    <>
                      <span className="palette-item-title">
                        {item.channel.is_private ? "🔒" : "#"} {item.channel.name}
                      </span>
                      <span className="palette-item-sub">
                        {item.channel.topic ?? item.channel.channel_type}
                      </span>
                    </>
                  )}
                  {item.group === "Members" && (
                    <>
                      <span className="palette-item-title">
                        @{item.member.user?.username ?? item.member.user_id}
                      </span>
                      <span className="palette-item-sub">
                        {item.member.user?.display_name ?? ""} · {item.member.role} (filter
                        messages)
                      </span>
                    </>
                  )}
                  {item.group === "Messages" && (
                    <>
                      <span className="palette-item-title">
                        #{item.hit.channel_slug ?? "channel"} ·{" "}
                        {item.hit.author_username ? `@${item.hit.author_username}` : "message"}
                      </span>
                      <span className="palette-item-sub">{item.hit.text}</span>
                    </>
                  )}
                </button>
              </div>
            );
          })}

          {debouncedQuery && searchQuery.isLoading && (
            <div className="skeleton-stack" aria-label="Searching messages">
              <div className="skeleton-line skeleton-text" />
              <div className="skeleton-line skeleton-text short" />
            </div>
          )}

          {debouncedQuery && searchQuery.error && (
            <div className="pane-error" role="alert">
              <span>Search failed</span>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void searchQuery.refetch()}
              >
                Retry
              </button>
            </div>
          )}

          {debouncedQuery &&
            !searchQuery.isLoading &&
            !searchQuery.error &&
            flatItems.length === 0 && (
              <div className="palette-empty">
                No channels, members, or messages matched “{debouncedQuery}”.
              </div>
            )}
        </div>
      </div>
    </Modal>
  );
}
