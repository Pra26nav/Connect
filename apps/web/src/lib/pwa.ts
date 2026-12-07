import { Workbox } from "workbox-window";

let registered = false;

export function registerPwaServiceWorker(onUpdateReady?: () => void): void {
  if (registered || typeof window === "undefined") return;
  if (!import.meta.env.PROD || !("serviceWorker" in navigator)) return;

  registered = true;
  const wb = new Workbox("/sw.js");
  wb.addEventListener("waiting", () => {
    wb.messageSkipWaiting();
    onUpdateReady?.();
  });
  wb.register().catch(() => {
    registered = false;
  });
}
