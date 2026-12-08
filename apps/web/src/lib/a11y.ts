import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from "react";

export const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

/** Global Escape key listener when `enabled` is true. */
export function useGlobalEscape(onEscape: () => void, enabled: boolean): void {
  const latestRef = useRef(onEscape);
  latestRef.current = onEscape;

  useEffect(() => {
    if (!enabled) return;
    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        latestRef.current();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [enabled]);
}

/** Traps keyboard Tab/Shift+Tab focus within `containerRef` while active and restores prior focus. */
export function useFocusTrap(
  containerRef: RefObject<HTMLElement | null>,
  active: boolean,
  onEscape?: () => void
): void {
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const escapeRef = useRef(onEscape);
  escapeRef.current = onEscape;

  useEffect(() => {
    if (!active) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;

    const container = containerRef.current;
    if (container) {
      const focusables = container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR);
      (focusables[0] ?? container).focus();
    }

    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape" && escapeRef.current) {
        event.preventDefault();
        escapeRef.current();
        return;
      }

      if (event.key === "Tab" && container) {
        const focusables = Array.from(
          container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        );
        if (focusables.length === 0) {
          event.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const current = document.activeElement;

        if (event.shiftKey) {
          if (current === first || !container.contains(current)) {
            event.preventDefault();
            last.focus();
          }
        } else if (current === last || !container.contains(current)) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [containerRef, active]);
}

/** Roving tabIndex helper for vertical listbox/navigation collections. */
export function useRovingTabIndex<T extends HTMLElement = HTMLButtonElement>(
  itemCount: number,
  activeIndex: number
) {
  const [focusedIndex, setFocusedIndex] = useState(0);
  const itemRefs = useRef<Array<T | null>>([]);
  const targetIndex = activeIndex >= 0 ? activeIndex : focusedIndex;

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (itemCount === 0) return;
    let nextIdx: number | null = null;
    if (event.key === "ArrowDown") {
      nextIdx = (targetIndex + 1) % itemCount;
    } else if (event.key === "ArrowUp") {
      nextIdx = (targetIndex - 1 + itemCount) % itemCount;
    } else if (event.key === "Home") {
      nextIdx = 0;
    } else if (event.key === "End") {
      nextIdx = itemCount - 1;
    }

    if (nextIdx !== null) {
      event.preventDefault();
      setFocusedIndex(nextIdx);
      itemRefs.current[nextIdx]?.focus();
    }
  };

  return {
    targetIndex,
    setFocusedIndex,
    itemRefs,
    handleKeyDown,
  };
}
