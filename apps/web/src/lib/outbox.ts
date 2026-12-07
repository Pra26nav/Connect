import { openDB, type DBSchema, type IDBPDatabase } from "idb";
import type { QueryClient } from "@tanstack/react-query";
import type { MessageAttachmentDTO } from "@connect/shared-types";
import { apiClient, ApiError } from "./api";
import { upsertOptimisticMessage } from "./cache";

export interface OutboxItem {
  client_msg_id: string;
  workspace_slug: string;
  workspace_id: string;
  channel_id: string;
  author_id: string;
  text: string;
  thread_root_id?: string | null;
  attachments: MessageAttachmentDTO[];
  created_at: string;
  attempts: number;
  last_error?: string;
}

interface ConnectOfflineDB extends DBSchema {
  outbox: {
    key: string;
    value: OutboxItem;
    indexes: {
      "by-workspace": string;
      "by-created": string;
    };
  };
}

const DB_NAME = "connect-offline-db";
const DB_VERSION = 1;

let dbPromise: Promise<IDBPDatabase<ConnectOfflineDB>> | null = null;

function getDb(): Promise<IDBPDatabase<ConnectOfflineDB>> {
  if (!dbPromise) {
    dbPromise = openDB<ConnectOfflineDB>(DB_NAME, DB_VERSION, {
      upgrade(db) {
        if (!db.objectStoreNames.contains("outbox")) {
          const store = db.createObjectStore("outbox", { keyPath: "client_msg_id" });
          store.createIndex("by-workspace", "workspace_slug");
          store.createIndex("by-created", "created_at");
        }
      },
    });
  }
  return dbPromise;
}

export async function enqueueOutboxMessage(item: OutboxItem): Promise<void> {
  if (typeof indexedDB === "undefined") return;
  const db = await getDb();
  await db.put("outbox", item);
}

export async function listOutboxMessages(workspaceSlug?: string): Promise<OutboxItem[]> {
  if (typeof indexedDB === "undefined") return [];
  const db = await getDb();
  const rows = workspaceSlug
    ? await db.getAllFromIndex("outbox", "by-workspace", workspaceSlug)
    : await db.getAll("outbox");
  return rows.sort((a, b) => a.created_at.localeCompare(b.created_at));
}

export async function removeOutboxMessage(clientMsgId: string): Promise<void> {
  if (typeof indexedDB === "undefined") return;
  const db = await getDb();
  await db.delete("outbox", clientMsgId);
}

export async function updateOutboxAttempt(clientMsgId: string, lastError: string): Promise<void> {
  if (typeof indexedDB === "undefined") return;
  const db = await getDb();
  const existing = await db.get("outbox", clientMsgId);
  if (!existing) return;
  existing.attempts += 1;
  existing.last_error = lastError;
  await db.put("outbox", existing);
}

let flushInFlight: Promise<number> | null = null;

export async function flushOutboxQueue(
  workspaceSlug: string,
  accessToken: string,
  queryClient: QueryClient,
  onCountChange?: (remaining: number) => void
): Promise<number> {
  if (flushInFlight) return flushInFlight;

  flushInFlight = (async () => {
    const items = await listOutboxMessages(workspaceSlug);
    if (items.length === 0) {
      onCountChange?.(0);
      return 0;
    }

    let sentCount = 0;
    for (const item of items) {
      if (typeof navigator !== "undefined" && !navigator.onLine) {
        break;
      }
      try {
        const confirmed = await apiClient.sendMessage(
          item.workspace_slug,
          accessToken,
          item.channel_id,
          {
            text: item.text,
            client_msg_id: item.client_msg_id,
            thread_root_id: item.thread_root_id,
            attachments: item.attachments,
          }
        );
        upsertOptimisticMessage(queryClient, item.workspace_slug, item.channel_id, {
          ...confirmed,
          client_status: "sent",
        });
        await removeOutboxMessage(item.client_msg_id);
        sentCount += 1;
      } catch (err) {
        if (err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 429) {
          upsertOptimisticMessage(queryClient, item.workspace_slug, item.channel_id, {
            id: `optimistic:${item.client_msg_id}`,
            workspace_id: item.workspace_id,
            channel_id: item.channel_id,
            seq: 0,
            author_id: item.author_id,
            text: item.text,
            client_msg_id: item.client_msg_id,
            thread_root_id: item.thread_root_id,
            reply_count: 0,
            attachments: item.attachments,
            reactions: {},
            schema_version: 1,
            created_at: item.created_at,
            client_status: "failed",
            error_message: err.message,
          });
          await removeOutboxMessage(item.client_msg_id);
        } else {
          const msg = err instanceof Error ? err.message : "Network unavailable";
          await updateOutboxAttempt(item.client_msg_id, msg);
          break;
        }
      }
    }

    const remaining = (await listOutboxMessages(workspaceSlug)).length;
    onCountChange?.(remaining);
    return sentCount;
  })();

  try {
    return await flushInFlight;
  } finally {
    flushInFlight = null;
  }
}
