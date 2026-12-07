import { Modal } from "./Modal";

interface ShortcutsModalProps {
  open: boolean;
  onClose: () => void;
}

const SHORTCUT_GROUPS = [
  {
    title: "Navigation",
    items: [
      { keys: ["Cmd / Ctrl", "K"], description: "Open Command Palette & Search" },
      { keys: ["?"], description: "Open Keyboard Shortcuts" },
      { keys: ["↑", "↓"], description: "Navigate channels in sidebar" },
      { keys: ["Esc"], description: "Close modal, picker, or inline edit" },
    ],
  },
  {
    title: "Messaging & Formatting",
    items: [
      { keys: ["Enter"], description: "Send message" },
      { keys: ["Shift", "Enter"], description: "Insert new line" },
      { keys: ["↑"], description: "Edit your last message (when composer empty)" },
      { keys: ["@", "#"], description: "Autocomplete mentions and channels" },
      { keys: ["Cmd / Ctrl", "B"], description: "Bold selection (**text**)" },
      { keys: ["Cmd / Ctrl", "I"], description: "Italic selection (*text*)" },
      { keys: ["Cmd / Ctrl", "E"], description: "Inline code (`code`)" },
      { keys: ["Cmd / Ctrl", "Shift", "C"], description: "Code block (```code```)" },
    ],
  },
] as const;

export function ShortcutsModal({ open, onClose }: ShortcutsModalProps) {
  return (
    <Modal open={open} title="Keyboard Shortcuts" onClose={onClose}>
      <div className="shortcuts-list">
        {SHORTCUT_GROUPS.map((group) => (
          <section key={group.title} className="shortcuts-group">
            <h3 className="shortcuts-heading">{group.title}</h3>
            <div className="shortcuts-rows">
              {group.items.map((item) => (
                <div key={item.description} className="shortcut-row">
                  <span className="shortcut-desc">{item.description}</span>
                  <span className="shortcut-keys">
                    {item.keys.map((k) => (
                      <kbd key={k} className="kbd-badge">
                        {k}
                      </kbd>
                    ))}
                  </span>
                </div>
              ))}
            </div>
          </section>
        ))}
      </div>
    </Modal>
  );
}
