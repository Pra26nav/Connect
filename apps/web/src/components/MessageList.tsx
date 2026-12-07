import { useRef } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { MessageDTO, WorkspaceMemberDTO } from "@connect/shared-types";

interface MessageListProps {
  messages: MessageDTO[];
  membersByUserId: Map<string, WorkspaceMemberDTO>;
}

export function MessageList({ messages, membersByUserId }: MessageListProps) {
  const parentRef = useRef<HTMLDivElement>(null);

  const virtualizer = useVirtualizer({
    count: messages.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 72,
    overscan: 8,
  });

  if (messages.length === 0) {
    return (
      <div className="empty-state">
        No messages in this channel yet. Start the conversation below.
      </div>
    );
  }

  return (
    <div ref={parentRef} className="message-scroll-container">
      <div
        style={{
          height: `${virtualizer.getTotalSize()}px`,
          width: "100%",
          position: "relative",
        }}
      >
        {virtualizer.getVirtualItems().map((virtualRow) => {
          const message = messages[virtualRow.index];
          const member = membersByUserId.get(message.author_id);
          const authorName =
            member?.user?.display_name ?? member?.user?.username ?? message.author_id;
          const initials = authorName.slice(0, 2).toUpperCase();

          return (
            <div
              key={message.id}
              data-index={virtualRow.index}
              ref={virtualizer.measureElement}
              className="message-row"
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${virtualRow.start}px)`,
              }}
            >
              <div className="message-avatar">{initials}</div>
              <div className="message-content">
                <div className="message-meta">
                  <span className="message-author">{authorName}</span>
                  {member?.role && (
                    <span className="role-badge">{member.role}</span>
                  )}
                  <span className="message-time">
                    {new Date(message.created_at).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                </div>
                <div className="message-body">{message.text}</div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
