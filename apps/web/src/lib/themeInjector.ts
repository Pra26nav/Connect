import { applyTenantTheme } from "@connect/design-tokens";
import type { WorkspaceThemeDTO } from "@connect/shared-types";

export { applyTenantTheme };

/**
 * Imperatively injects workspace custom CSS custom properties onto :root
 * so runtime theming updates all components with zero React re-renders.
 */
export function applyWorkspaceThemeToRoot(
  theme: WorkspaceThemeDTO | null | undefined
): void {
  applyTenantTheme(theme);
}
