export interface TenantThemeTokens {
  primary_color?: string | null;
  accent_color?: string | null;
  accent_hover_color?: string | null;
  sidebar_color?: string | null;
  sidebar_active_color?: string | null;
  logo_url?: string | null;
}

const TENANT_CSS_VAR_MAP: Array<[keyof TenantThemeTokens, string]> = [
  ["primary_color", "--color-brand-primary"],
  ["accent_color", "--color-brand-accent"],
  ["accent_hover_color", "--color-brand-accent-hover"],
  ["sidebar_color", "--color-bg-sidebar"],
  ["sidebar_active_color", "--color-bg-sidebar-active"],
];

const HEX_COLOR_PATTERN = /^#[0-9a-fA-F]{6}$/;

/**
 * Imperatively sets workspace-specific accent/brand CSS variables on
 * document.documentElement at runtime without causing React re-renders.
 */
export function applyTenantTheme(
  theme: TenantThemeTokens | null | undefined
): void {
  if (typeof document === "undefined") return;
  const rootStyle = document.documentElement.style;

  for (const [field, cssVar] of TENANT_CSS_VAR_MAP) {
    const val = theme?.[field];
    if (typeof val === "string" && HEX_COLOR_PATTERN.test(val.trim())) {
      rootStyle.setProperty(cssVar, val.trim());
    } else {
      rootStyle.removeProperty(cssVar);
    }
  }
}
