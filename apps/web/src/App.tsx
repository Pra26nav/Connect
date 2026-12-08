import { AppShell } from "./app/AppShell";
import { ErrorBoundary } from "./components/ErrorBoundary";

export function App() {
  return (
    <ErrorBoundary fallbackTitle="Connect workspace error">
      <AppShell />
    </ErrorBoundary>
  );
}
