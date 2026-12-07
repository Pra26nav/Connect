import {
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import type { ChannelDTO, WorkspaceMemberDTO } from "@connect/shared-types";
import { PrefixTrie } from "../lib/trie";

interface RichComposerProps {
  value: string;
  placeholder: string;
  disabled: boolean;
  canSend: boolean;
  isOnline: boolean;
  scheduledCount: number;
  draftSyncedLabel?: string | null;
  members: WorkspaceMemberDTO[];
  channels: ChannelDTO[];
  onChange: (next: string) => void;
  onSubmit: (e: FormEvent) => void;
  onSchedule: (runAtIso: string) => Promise<void>;
  onOpenScheduledList: () => void;
  onArrowUpEmpty: () => void;
  onAttachClick: () => void;
}

type AutocompleteMatch =
  | { kind: "mention" | "channel" | "command"; key: string; label: string; sublabel: string; insertText: string };

interface ActiveToken {
  trigger: "@" | "#" | "/";
  query: string;
  start: number;
  end: number;
}

const SLASH_COMMANDS: AutocompleteMatch[] = [
  {
    kind: "command",
    key: "poll",
    label: "/poll",
    sublabel: "/poll Question | Option 1 | Option 2",
    insertText: "/poll ",
  },
  {
    kind: "command",
    key: "remind",
    label: "/remind",
    sublabel: "/remind in 10m Check deploy",
    insertText: "/remind in 10m ",
  },
  {
    kind: "command",
    key: "giphy",
    label: "/giphy",
    sublabel: "/giphy celebrate",
    insertText: "/giphy ",
  },
];

function detectActiveToken(text: string, caret: number): ActiveToken | null {
  const beforeCaret = text.slice(0, caret);
  if (beforeCaret.startsWith("/") && !/\s/.test(beforeCaret)) {
    return {
      trigger: "/",
      query: beforeCaret.slice(1).toLowerCase(),
      start: 0,
      end: caret,
    };
  }
  const match = /(?:^|\s)([@#])([a-zA-Z0-9_-]*)$/.exec(beforeCaret);
  if (!match) return null;
  const trigger = match[1] as "@" | "#";
  const query = match[2];
  const start = caret - query.length - 1;
  return { trigger, query, start, end: caret };
}

function defaultCustomLocalDatetime(): string {
  const target = new Date(Date.now() + 30 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(target.getDate())}T${pad(
    target.getHours()
  )}:${pad(target.getMinutes())}`;
}

export function RichComposer({
  value,
  placeholder,
  disabled,
  canSend,
  isOnline,
  scheduledCount,
  draftSyncedLabel,
  members,
  channels,
  onChange,
  onSubmit,
  onSchedule,
  onOpenScheduledList,
  onArrowUpEmpty,
  onAttachClick,
}: RichComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [caretPos, setCaretPos] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [dismissedTokenStart, setDismissedTokenStart] = useState<number | null>(null);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [customScheduleAt, setCustomScheduleAt] = useState<string>(defaultCustomLocalDatetime);
  const [scheduling, setScheduling] = useState(false);

  const mentionTrie = useMemo(() => {
    const trie = new PrefixTrie<AutocompleteMatch>((item) => item.key);
    for (const m of members) {
      const username = m.user?.username ?? m.user_id;
      const displayName = m.user?.display_name ?? username;
      const item: AutocompleteMatch = {
        kind: "mention",
        key: username,
        label: `@${username}`,
        sublabel: `${displayName} · ${m.role}`,
        insertText: `@${username} `,
      };
      trie.insert(username, item);
      trie.insert(displayName, item);
    }
    return trie;
  }, [members]);

  const channelTrie = useMemo(() => {
    const trie = new PrefixTrie<AutocompleteMatch>((item) => item.key);
    for (const ch of channels) {
      const item: AutocompleteMatch = {
        kind: "channel",
        key: ch.slug,
        label: `#${ch.slug}`,
        sublabel: ch.topic ?? ch.channel_type,
        insertText: `#${ch.slug} `,
      };
      trie.insert(ch.slug, item);
      trie.insert(ch.name, item);
    }
    return trie;
  }, [channels]);

  const activeToken = useMemo(() => detectActiveToken(value, caretPos), [value, caretPos]);

  const suggestions = useMemo(() => {
    if (!activeToken || dismissedTokenStart === activeToken.start) return [];
    if (activeToken.trigger === "/") {
      return SLASH_COMMANDS.filter((cmd) => cmd.key.startsWith(activeToken.query));
    }
    return activeToken.trigger === "@"
      ? mentionTrie.search(activeToken.query, 6)
      : channelTrie.search(activeToken.query, 6);
  }, [activeToken, dismissedTokenStart, mentionTrie, channelTrie]);

  const applyWrap = (before: string, after: string, fallback = "text") => {
    const el = textareaRef.current;
    if (!el) return;
    const start = el.selectionStart ?? value.length;
    const end = el.selectionEnd ?? value.length;
    const selected = value.slice(start, end) || fallback;
    const next = value.slice(0, start) + before + selected + after + value.slice(end);
    onChange(next);
    window.requestAnimationFrame(() => {
      el.focus();
      const selStart = start + before.length;
      const selEnd = selStart + selected.length;
      el.setSelectionRange(selStart, selEnd);
      setCaretPos(selEnd);
    });
  };

  const applySuggestion = (item: AutocompleteMatch) => {
    if (!activeToken) return;
    const inserted = item.insertText;
    const next =
      value.slice(0, activeToken.start) + inserted + value.slice(activeToken.end);
    const nextCaret = activeToken.start + inserted.length;
    onChange(next);
    setSelectedIndex(0);
    setDismissedTokenStart(null);
    window.requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(nextCaret, nextCaret);
        setCaretPos(nextCaret);
      }
    });
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Trie autocomplete navigation
    if (suggestions.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSelectedIndex((prev) => (prev + 1) % suggestions.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSelectedIndex((prev) => (prev - 1 + suggestions.length) % suggestions.length);
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        applySuggestion(suggestions[selectedIndex] ?? suggestions[0]);
        return;
      }
      if (e.key === "Escape" && activeToken) {
        e.preventDefault();
        setDismissedTokenStart(activeToken.start);
        return;
      }
    }

    // Markdown formatting shortcuts
    const mod = e.metaKey || e.ctrlKey;
    if (mod && !e.shiftKey && e.key.toLowerCase() === "b") {
      e.preventDefault();
      applyWrap("**", "**", "bold");
      return;
    }
    if (mod && !e.shiftKey && e.key.toLowerCase() === "i") {
      e.preventDefault();
      applyWrap("*", "*", "italic");
      return;
    }
    if (mod && !e.shiftKey && e.key.toLowerCase() === "e") {
      e.preventDefault();
      applyWrap("`", "`", "code");
      return;
    }
    if (mod && e.shiftKey && e.key.toLowerCase() === "c") {
      e.preventDefault();
      applyWrap("```\n", "\n```", "code block");
      return;
    }

    // ArrowUp in empty composer edits last own message
    if (e.key === "ArrowUp" && value === "") {
      e.preventDefault();
      onArrowUpEmpty();
      return;
    }

    // Enter sends, Shift+Enter inserts newline
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (canSend) {
        onSubmit(e as unknown as FormEvent);
      }
    }
  };

    const triggerSchedule = async (isoDate: string) => {
      if (!value.trim() || scheduling) return;
      setScheduling(true);
      try {
        await onSchedule(isoDate);
        setScheduleOpen(false);
      } finally {
        setScheduling(false);
      }
    };

    return (
      <div className="rich-composer-wrap">
        {suggestions.length > 0 && (
          <div
            className="autocomplete-popover"
            role="listbox"
            aria-label={
              activeToken?.trigger === "/"
                ? "Slash command suggestions"
                : activeToken?.trigger === "@"
                  ? "Mention suggestions"
                  : "Channel suggestions"
            }
          >
          {suggestions.map((item, idx) => (
            <button
              key={item.key}
              type="button"
              role="option"
              aria-selected={idx === selectedIndex}
              className={`autocomplete-option ${idx === selectedIndex ? "active" : ""}`}
              onMouseDown={(e) => {
                e.preventDefault();
                applySuggestion(item);
              }}
            >
              <span className="autocomplete-label">{item.label}</span>
              <span className="autocomplete-sublabel">{item.sublabel}</span>
            </button>
          ))}
        </div>
      )}

      <form className="rich-composer-form" onSubmit={onSubmit}>
        <div className="composer-format-bar" role="toolbar" aria-label="Formatting">
          <button
            type="button"
            className="format-btn"
            onClick={() => applyWrap("**", "**", "bold")}
            title="Bold (Ctrl/Cmd+B)"
            aria-label="Bold"
          >
            <strong>B</strong>
          </button>
          <button
            type="button"
            className="format-btn"
            onClick={() => applyWrap("*", "*", "italic")}
            title="Italic (Ctrl/Cmd+I)"
            aria-label="Italic"
          >
            <em>I</em>
          </button>
          <button
            type="button"
            className="format-btn"
            onClick={() => applyWrap("`", "`", "code")}
            title="Inline code (Ctrl/Cmd+E)"
            aria-label="Inline code"
          >
            {"</>"}
          </button>
          <button
            type="button"
            className="format-btn"
            onClick={() => applyWrap("```\n", "\n```", "code block")}
            title="Code block (Ctrl/Cmd+Shift+C)"
            aria-label="Code block"
          >
            {"{ }"}
          </button>
          <span className="format-hint">
            Type <code>@</code>, <code>#</code>, or <code>/poll</code> <code>/remind</code>{" "}
            <code>/giphy</code>
          </span>
          {draftSyncedLabel && <span className="draft-sync-badge">{draftSyncedLabel}</span>}
          {scheduledCount > 0 && (
            <button
              type="button"
              className="link-button scheduled-count-btn"
              onClick={onOpenScheduledList}
              title="View scheduled messages and reminders"
            >
              ⏰ {scheduledCount} scheduled
            </button>
          )}
        </div>

        {scheduleOpen && (
          <div className="schedule-popover" role="dialog" aria-label="Send later">
            <div className="schedule-popover-header">
              <strong>Send Later</strong>
              <button
                type="button"
                className="link-button"
                onClick={() => setScheduleOpen(false)}
                aria-label="Close schedule picker"
              >
                ✕
              </button>
            </div>
            <div className="schedule-presets">
              <button
                type="button"
                className="btn-secondary"
                disabled={!value.trim() || scheduling}
                onClick={() =>
                  void triggerSchedule(new Date(Date.now() + 15 * 60 * 1000).toISOString())
                }
              >
                In 15 minutes
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={!value.trim() || scheduling}
                onClick={() =>
                  void triggerSchedule(new Date(Date.now() + 60 * 60 * 1000).toISOString())
                }
              >
                In 1 hour
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={!value.trim() || scheduling}
                onClick={() => {
                  const tomorrow = new Date();
                  tomorrow.setDate(tomorrow.getDate() + 1);
                  tomorrow.setHours(9, 0, 0, 0);
                  void triggerSchedule(tomorrow.toISOString());
                }}
              >
                Tomorrow 9:00 AM
              </button>
            </div>
            <div className="schedule-custom-row">
              <input
                type="datetime-local"
                className="field-input"
                value={customScheduleAt}
                onChange={(e) => setCustomScheduleAt(e.target.value)}
                aria-label="Custom schedule date and time"
              />
              <button
                type="button"
                className="btn-primary"
                disabled={!value.trim() || !customScheduleAt || scheduling}
                onClick={() => {
                  const dt = new Date(customScheduleAt);
                  if (!Number.isNaN(dt.getTime())) {
                    void triggerSchedule(dt.toISOString());
                  }
                }}
              >
                {scheduling ? "Scheduling…" : "Schedule"}
              </button>
            </div>
          </div>
        )}

        <div className="composer-input-row">
          <button
            type="button"
            className="icon-button"
            onClick={onAttachClick}
            disabled={disabled || !isOnline}
            title={isOnline ? "Attach file (or drag and drop)" : "Uploads require connection"}
            aria-label="Attach file"
          >
            📎
          </button>
          <textarea
            ref={textareaRef}
            rows={2}
            className="composer-textarea"
            placeholder={placeholder}
            value={value}
            onChange={(e) => {
              setDismissedTokenStart(null);
              setSelectedIndex(0);
              setCaretPos(e.target.selectionStart ?? e.target.value.length);
              onChange(e.target.value);
            }}
            onClick={(e) => setCaretPos(e.currentTarget.selectionStart ?? 0)}
            onKeyUp={(e) => setCaretPos(e.currentTarget.selectionStart ?? 0)}
            onKeyDown={handleKeyDown}
            disabled={disabled}
            aria-label={placeholder}
          />
          <button
            type="button"
            className="icon-button"
            disabled={disabled || !isOnline}
            onClick={() => {
              setCustomScheduleAt(defaultCustomLocalDatetime());
              setScheduleOpen((prev) => !prev);
            }}
            title="Send later (schedule message)"
            aria-label="Send later"
          >
            ⏰
          </button>
          <button className="composer-button" type="submit" disabled={!canSend || disabled}>
            {isOnline ? "Send" : "Queue"}
          </button>
        </div>
      </form>
    </div>
  );
}
