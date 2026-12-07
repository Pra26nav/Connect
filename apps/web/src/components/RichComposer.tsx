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
  members: WorkspaceMemberDTO[];
  channels: ChannelDTO[];
  onChange: (next: string) => void;
  onSubmit: (e: FormEvent) => void;
  onArrowUpEmpty: () => void;
  onAttachClick: () => void;
}

type AutocompleteMatch =
  | { kind: "mention"; key: string; label: string; sublabel: string }
  | { kind: "channel"; key: string; label: string; sublabel: string };

interface ActiveToken {
  trigger: "@" | "#";
  query: string;
  start: number;
  end: number;
}

function detectActiveToken(text: string, caret: number): ActiveToken | null {
  const beforeCaret = text.slice(0, caret);
  const match = /(?:^|\s)([@#])([a-zA-Z0-9_-]*)$/.exec(beforeCaret);
  if (!match) return null;
  const trigger = match[1] as "@" | "#";
  const query = match[2];
  const start = caret - query.length - 1;
  return { trigger, query, start, end: caret };
}

export function RichComposer({
  value,
  placeholder,
  disabled,
  canSend,
  members,
  channels,
  onChange,
  onSubmit,
  onArrowUpEmpty,
  onAttachClick,
}: RichComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [caretPos, setCaretPos] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [dismissedTokenStart, setDismissedTokenStart] = useState<number | null>(null);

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
      };
      trie.insert(ch.slug, item);
      trie.insert(ch.name, item);
    }
    return trie;
  }, [channels]);

  const activeToken = useMemo(() => detectActiveToken(value, caretPos), [value, caretPos]);

  const suggestions = useMemo(() => {
    if (!activeToken || dismissedTokenStart === activeToken.start) return [];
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
    const inserted = `${item.label} `;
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

  return (
    <div className="rich-composer-wrap">
      {suggestions.length > 0 && (
        <div
          className="autocomplete-popover"
          role="listbox"
          aria-label={activeToken?.trigger === "@" ? "Mention suggestions" : "Channel suggestions"}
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
            Type <code>@</code> or <code>#</code> for autocomplete · <code>Shift+Enter</code> for
            newline
          </span>
        </div>

        <div className="composer-input-row">
          <button
            type="button"
            className="icon-button"
            onClick={onAttachClick}
            disabled={disabled}
            title="Attach file (or drag and drop)"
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
          <button className="composer-button" type="submit" disabled={!canSend || disabled}>
            Send
          </button>
        </div>
      </form>
    </div>
  );
}
