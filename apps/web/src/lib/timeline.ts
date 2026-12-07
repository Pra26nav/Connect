import type { ClientMessage } from "./cache";

export type TimelineItem =
  | { kind: "date"; key: string; dayKey: string; label: string }
  | { kind: "unread"; key: string }
  | { kind: "message"; key: string; message: ClientMessage; dayLabel: string };

function toLocalDayKey(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function formatDateDivider(isoString: string, now = new Date()): {
  dayKey: string;
  label: string;
} {
  const date = new Date(isoString);
  const dayKey = toLocalDayKey(date);
  const todayKey = toLocalDayKey(now);

  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const yesterdayKey = toLocalDayKey(yesterday);

  if (dayKey === todayKey) {
    return { dayKey, label: "Today" };
  }
  if (dayKey === yesterdayKey) {
    return { dayKey, label: "Yesterday" };
  }

  const label = date.toLocaleDateString(undefined, {
    weekday: "long",
    month: "short",
    day: "numeric",
    year: date.getFullYear() !== now.getFullYear() ? "numeric" : undefined,
  });
  return { dayKey, label };
}

export function buildTimelineItems(
  messages: ClientMessage[],
  unreadBoundarySeq: number | null
): TimelineItem[] {
  const items: TimelineItem[] = [];
  const now = new Date();
  let lastDayKey: string | null = null;
  let insertedUnread = false;

  for (const message of messages) {
    const { dayKey, label } = formatDateDivider(message.created_at, now);
    if (dayKey !== lastDayKey) {
      items.push({
        kind: "date",
        key: `date:${dayKey}`,
        dayKey,
        label,
      });
      lastDayKey = dayKey;
    }

    if (
      !insertedUnread &&
      unreadBoundarySeq !== null &&
      message.seq > 0 &&
      message.seq > unreadBoundarySeq
    ) {
      items.push({
        kind: "unread",
        key: "divider:unread",
      });
      insertedUnread = true;
    }

    items.push({
      kind: "message",
      key: message.client_msg_id ?? message.id,
      message,
      dayLabel: label,
    });
  }

  return items;
}
