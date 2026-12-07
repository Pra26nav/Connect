import { useEffect, useRef, useState } from "react";

interface EmojiPickerProps {
  onSelect: (emoji: string) => void;
  onClose: () => void;
}

const EMOJI_GROUPS = [
  {
    label: "Quick",
    items: [
      { emoji: "👍", keywords: "thumbs up like yes" },
      { emoji: "❤️", keywords: "heart love" },
      { emoji: "🎉", keywords: "party tada celebrate" },
      { emoji: "🚀", keywords: "rocket ship launch" },
      { emoji: "👀", keywords: "eyes look review" },
      { emoji: "😄", keywords: "smile happy laugh" },
    ],
  },
  {
    label: "Reactions",
    items: [
      { emoji: "🔥", keywords: "fire lit hot" },
      { emoji: "👏", keywords: "clap applause" },
      { emoji: "✅", keywords: "check done approved" },
      { emoji: "💯", keywords: "100 perfect" },
      { emoji: "🤔", keywords: "thinking hmm" },
      { emoji: "🙌", keywords: "hands hooray" },
      { emoji: "⚡", keywords: "zap fast lightning" },
      { emoji: "🐛", keywords: "bug issue" },
      { emoji: "🛠️", keywords: "tools fix build" },
      { emoji: "💡", keywords: "idea light" },
      { emoji: "🙏", keywords: "thanks please" },
      { emoji: "😅", keywords: "sweat grin" },
    ],
  },
] as const;

export default function EmojiPicker({ onSelect, onClose }: EmojiPickerProps) {
  const [search, setSearch] = useState("");
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleOutside = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        onClose();
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [onClose]);

  const q = search.trim().toLowerCase();

  return (
    <div
      ref={containerRef}
      className="emoji-picker-popover"
      role="dialog"
      aria-label="Choose an emoji reaction"
    >
      <input
        type="search"
        className="emoji-picker-search"
        placeholder="Search emoji..."
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        autoFocus
        aria-label="Search emoji"
      />
      <div className="emoji-picker-groups">
        {EMOJI_GROUPS.map((group) => {
          const filtered = q
            ? group.items.filter((i) => i.keywords.includes(q) || i.emoji.includes(q))
            : group.items;
          if (filtered.length === 0) return null;
          return (
            <div key={group.label} className="emoji-group">
              <div className="emoji-group-label">{group.label}</div>
              <div className="emoji-grid">
                {filtered.map((item) => (
                  <button
                    key={item.emoji}
                    type="button"
                    className="emoji-option"
                    onClick={() => {
                      onSelect(item.emoji);
                      onClose();
                    }}
                    title={item.keywords}
                    aria-label={`React with ${item.emoji}`}
                  >
                    {item.emoji}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
