import type { WorkspaceThemeDTO } from "@connect/shared-types";

const THEME_VAR_MAP: Array<[keyof WorkspaceThemeDTO, string]> = [
  ["accent_color", "--color-brand-accent"],
  ["accent_hover_color", "--color-brand-accent-hover"],
  ["sidebar_color", "--color-bg-sidebar"],
  ["sidebar_active_color", "--color-bg-sidebar-active"],
];

/**
 * Imperatively injects workspace custom CSS custom properties onto :root
 * so runtime theming updates all components with zero React re-renders.
 */
export function applyWorkspaceThemeToRoot(
  theme: WorkspaceThemeDTO | null | undefined
): void {
  if (typeof document === "undefined") return;
  const rootStyle = document.documentElement.style;

  for (const [field, cssVar] of THEME_VAR_MAP) {
    const val = theme?.[field];
    if (typeof val === "string" && /^#[0-9a-fA-F]{6}$/.test(val.trim())) {
      rootStyle.setProperty(cssVar, val.trim());
    } else {
      rootStyle.removeProperty(cssVar);
    }
  }
}
