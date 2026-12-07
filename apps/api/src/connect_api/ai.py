import hashlib
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import faiss
import httpx
import numpy as np
import orjson
from beanie import PydanticObjectId
from pymongo import ASCENDING, DESCENDING
from tenant_core import TenantScopedRepository

from connect_api.config import Settings, get_settings
from connect_api.db import clients
from connect_api.models import Channel, Message, MessageChunk, User

MAX_MESSAGES_PER_CHUNK = 6
CATCHUP_CACHE_TTL_SECONDS = 3600

channel_repo = TenantScopedRepository(Channel)
message_repo = TenantScopedRepository(Message)
chunk_repo = TenantScopedRepository(MessageChunk)

_TOKEN_RE = re.compile(r"[a-z0-9_@#]+")


def compute_local_embedding(text: str, dim: int = 256) -> list[float]:
    """Deterministic L2-normalized dense embedding using word & char-trigram hashing."""
    vec = np.zeros(dim, dtype=np.float32)
    normalized = text.lower()
    words = _TOKEN_RE.findall(normalized)

    features: list[str] = list(words)
    for w in words:
        if len(w) >= 3:
            for i in range(len(w) - 2):
                features.append(w[i : i + 3])

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little", signed=False)
        bucket = val % dim
        sign = 1.0 if ((val >> 63) & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return vec.tolist()


async def generate_embedding(
    text: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    settings: Settings | None = None,
) -> list[float]:
    cfg = settings or get_settings()
    if cfg.ai_api_key:
        try:
            async with (
                httpx.AsyncClient() if http_client is None else _NoopCM(http_client)
            ) as client:
                resp = await client.post(
                    f"{cfg.ai_base_url.rstrip('/')}/embeddings",
                    headers={"Authorization": f"Bearer {cfg.ai_api_key}"},
                    json={
                        "model": cfg.ai_embedding_model,
                        "input": text,
                        "dimensions": cfg.ai_embedding_dim,
                    },
                    timeout=10.0,
                )
                if resp.status_code == 200:
                    data = resp.json()["data"][0]["embedding"]
                    arr = np.asarray(data, dtype=np.float32)
                    norm = float(np.linalg.norm(arr))
                    if norm > 0.0:
                        arr /= norm
                    return arr.tolist()
        except Exception:
            pass

    return compute_local_embedding(text, dim=cfg.ai_embedding_dim)


class TenantFaissStore:
    """Maintains strictly isolated per-workspace FAISS inner-product indexes."""

    def __init__(self) -> None:
        self._indexes: dict[str, faiss.IndexIDMap2] = {}

    def _index_path(self, workspace_id: str, settings: Settings) -> Path:
        safe_ws = re.sub(r"[^a-zA-Z0-9_-]", "_", workspace_id)
        return Path(settings.faiss_index_dir) / f"{safe_ws}.index"

    def _create_empty_index(self, dim: int) -> faiss.IndexIDMap2:
        return faiss.IndexIDMap2(faiss.IndexFlatIP(dim))

    def clear(self, workspace_id: str | None = None) -> None:
        if workspace_id is None:
            self._indexes.clear()
        else:
            self._indexes.pop(workspace_id, None)

    def _get_or_load_index(self, workspace_id: str, dim: int) -> faiss.IndexIDMap2:
        idx = self._indexes.get(workspace_id)
        if idx is not None and idx.d == dim:
            return idx

        cfg = get_settings()
        path = self._index_path(workspace_id, cfg)
        if path.exists():
            try:
                loaded = faiss.read_index(str(path))
                if isinstance(loaded, faiss.IndexIDMap2) and loaded.d == dim:
                    self._indexes[workspace_id] = loaded
                    return loaded
            except Exception:
                pass

        created = self._create_empty_index(dim)
        self._indexes[workspace_id] = created
        return created

    def _persist(self, workspace_id: str, index: faiss.IndexIDMap2) -> None:
        cfg = get_settings()
        path = self._index_path(workspace_id, cfg)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            faiss.write_index(index, str(path))
        except Exception:
            pass

    def upsert_vector(
        self, workspace_id: str, faiss_id: int, embedding: list[float]
    ) -> None:
        vec = np.asarray([embedding], dtype=np.float32)
        dim = vec.shape[1]
        index = self._get_or_load_index(workspace_id, dim)
        ids_arr = np.asarray([faiss_id], dtype=np.int64)
        if index.ntotal > 0:
            index.remove_ids(ids_arr)
        index.add_with_ids(vec, ids_arr)
        self._persist(workspace_id, index)

    async def ensure_hydrated(self, workspace_id: str, dim: int) -> faiss.IndexIDMap2:
        index = self._get_or_load_index(workspace_id, dim)
        chunks = await chunk_repo.find_many(workspace_id)
        if not chunks:
            return index
        # Reconcile if worker populated chunks in another process
        if index.ntotal < len(chunks):
            fresh = self._create_empty_index(dim)
            valid_chunks = [c for c in chunks if len(c.embedding) == dim]
            if valid_chunks:
                mat = np.asarray([c.embedding for c in valid_chunks], dtype=np.float32)
                ids = np.asarray([c.faiss_id for c in valid_chunks], dtype=np.int64)
                fresh.add_with_ids(mat, ids)
            self._indexes[workspace_id] = fresh
            return fresh
        return index

    async def search(
        self,
        workspace_id: str,
        query_embedding: list[float],
        *,
        allowed_channel_ids: set[str],
        top_k: int = 5,
    ) -> list[tuple[MessageChunk, float]]:
        if not allowed_channel_ids:
            return []

        q = np.asarray([query_embedding], dtype=np.float32)
        dim = q.shape[1]
        index = await self.ensure_hydrated(workspace_id, dim)
        if index.ntotal == 0:
            return []

        k = min(int(index.ntotal), max(top_k * 5, 25))
        scores, raw_ids = index.search(q, k)

        score_by_id: dict[int, float] = {}
        hit_ids: list[int] = []
        for score, fid in zip(scores[0], raw_ids[0], strict=False):
            if int(fid) < 0:
                continue
            fid_int = int(fid)
            hit_ids.append(fid_int)
            score_by_id[fid_int] = float(score)

        if not hit_ids:
            return []

        chunks = await chunk_repo.find_many(
            workspace_id,
            {
                "faiss_id": {"$in": hit_ids},
                "channel_id": {"$in": list(allowed_channel_ids)},
            },
        )
        ranked: list[tuple[MessageChunk, float]] = []
        for ch in chunks:
            if ch.workspace_id == workspace_id and ch.channel_id in allowed_channel_ids:
                ranked.append((ch, score_by_id.get(ch.faiss_id, 0.0)))

        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked[:top_k]


faiss_store = TenantFaissStore()


async def _resolve_usernames(author_ids: list[str]) -> dict[str, str]:
    oids: list[PydanticObjectId] = []
    for aid in set(author_ids):
        try:
            oids.append(PydanticObjectId(aid))
        except Exception:
            continue
    if not oids:
        return {}
    users = await User.find({"_id": {"$in": oids}}).to_list()
    return {str(u.id): u.username for u in users}


def _format_chunk_text(
    messages: list[Message],
    channel_slug: str | None,
    usernames: dict[str, str],
) -> str:
    prefix = f"#{channel_slug}" if channel_slug else "channel"
    lines = []
    for m in messages:
        uname = usernames.get(m.author_id, m.author_id)
        lines.append(f"[{prefix} seq={m.seq}] @{uname}: {m.text}")
    return "\n".join(lines)


async def index_channel_message_chunk(
    *,
    workspace_id: str,
    channel_id: str,
    message_id: str,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Chunk new messages by channel, embed, store in MongoDB + per-tenant FAISS index."""
    message = await message_repo.get_by_id(workspace_id, message_id)
    if message is None or message.is_deleted or message.channel_id != channel_id:
        return {"indexed": False, "reason": "message_unavailable"}

    existing_for_msg = await chunk_repo.find_one(
        workspace_id,
        {"message_ids": message_id},
    )
    if existing_for_msg is not None:
        return {"indexed": True, "chunk_id": str(existing_for_msg.id), "deduplicated": True}

    channel = await channel_repo.get_by_id(workspace_id, channel_id)
    channel_slug = channel.slug if channel is not None else None

    latest_chunks = await chunk_repo.find_many(
        workspace_id,
        {"channel_id": channel_id},
        sort=[("seq_end", DESCENDING)],
        limit=1,
    )
    latest_chunk = latest_chunks[0] if latest_chunks else None

    if latest_chunk is not None and len(latest_chunk.message_ids) < MAX_MESSAGES_PER_CHUNK:
        new_msg_ids = [*latest_chunk.message_ids, message_id]
        msg_oids = [PydanticObjectId(mid) for mid in new_msg_ids]
        window_msgs = await message_repo.find_many(
            workspace_id,
            {"_id": {"$in": msg_oids}, "is_deleted": False},
            sort=[("seq", ASCENDING)],
        )
        usernames = await _resolve_usernames([m.author_id for m in window_msgs])
        chunk_text = _format_chunk_text(window_msgs, channel_slug, usernames)
        embedding = await generate_embedding(chunk_text, http_client=http_client)

        updated = await chunk_repo.update_by_id(
            workspace_id,
            latest_chunk.id,
            {
                "$set": {
                    "seq_end": max(latest_chunk.seq_end, message.seq),
                    "message_ids": new_msg_ids,
                    "author_ids": sorted({*latest_chunk.author_ids, message.author_id}),
                    "text": chunk_text,
                    "embedding": embedding,
                }
            },
        )
        assert updated is not None
        faiss_store.upsert_vector(workspace_id, updated.faiss_id, embedding)
        return {"indexed": True, "chunk_id": str(updated.id), "faiss_id": updated.faiss_id}

    usernames = await _resolve_usernames([message.author_id])
    chunk_text = _format_chunk_text([message], channel_slug, usernames)
    embedding = await generate_embedding(chunk_text, http_client=http_client)

    top_faiss = await chunk_repo.find_many(
        workspace_id,
        sort=[("faiss_id", DESCENDING)],
        limit=1,
    )
    next_faiss_id = (top_faiss[0].faiss_id + 1) if top_faiss else 1

    created = await chunk_repo.insert(
        workspace_id,
        MessageChunk(
            workspace_id=workspace_id,
            channel_id=channel_id,
            channel_slug=channel_slug,
            seq_start=message.seq,
            seq_end=message.seq,
            message_ids=[message_id],
            author_ids=[message.author_id],
            text=chunk_text,
            embedding=embedding,
            faiss_id=next_faiss_id,
        ),
    )
    faiss_store.upsert_vector(workspace_id, created.faiss_id, embedding)
    return {"indexed": True, "chunk_id": str(created.id), "faiss_id": created.faiss_id}


def _sse_event(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {orjson.dumps(payload).decode('utf-8')}\n\n"


async def _stream_llm_or_fallback(
    *,
    prompt: str,
    system_prompt: str,
    fallback_text: str,
    settings: Settings,
) -> AsyncIterator[str]:
    if settings.ai_api_key:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client, client.stream(
                "POST",
                f"{settings.ai_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                json={
                    "model": settings.ai_chat_model,
                    "stream": True,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                },
            ) as resp:
                if resp.status_code == 200:
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        raw = line[6:].strip()
                        if raw == "[DONE]":
                            return
                        try:
                            chunk = orjson.loads(raw)
                            delta = chunk["choices"][0]["delta"].get("content")
                            if delta:
                                yield delta
                        except Exception:
                            continue
                    return
        except Exception:
            pass

    # Deterministic token-chunked streaming fallback
    words = fallback_text.split(" ")
    for idx in range(0, len(words), 4):
        piece = " ".join(words[idx : idx + 4])
        if idx + 4 < len(words):
            piece += " "
        yield piece


def catchup_cache_key(
    workspace_id: str, channel_id: str, last_read_seq: int, last_seq: int
) -> str:
    return f"catchup:v1:{workspace_id}:{channel_id}:{last_read_seq}:{last_seq}"


async def stream_catch_me_up_sse(
    *,
    workspace_id: str,
    channel: Channel,
    last_read_seq: int,
) -> AsyncIterator[str]:
    cfg = get_settings()
    channel_id = str(channel.id)
    cache_key = catchup_cache_key(workspace_id, channel_id, last_read_seq, channel.last_seq)

    if clients.redis_client is not None:
        cached = await clients.redis_client.get(cache_key)
        if cached is not None:
            yield _sse_event(
                "meta",
                {
                    "channel_id": channel_id,
                    "channel_slug": channel.slug,
                    "from_seq": last_read_seq,
                    "to_seq": channel.last_seq,
                    "cached": True,
                },
            )
            words = cached.split(" ")
            for idx in range(0, len(words), 5):
                piece = " ".join(words[idx : idx + 5])
                if idx + 5 < len(words):
                    piece += " "
                yield _sse_event("token", {"delta": piece})
            yield _sse_event("done", {"cached": True})
            return

    unread = await message_repo.find_many(
        workspace_id,
        {
            "channel_id": channel_id,
            "seq": {"$gt": last_read_seq},
            "is_deleted": False,
        },
        sort=[("seq", ASCENDING)],
        limit=100,
    )

    yield _sse_event(
        "meta",
        {
            "channel_id": channel_id,
            "channel_slug": channel.slug,
            "from_seq": last_read_seq,
            "to_seq": channel.last_seq,
            "unread_count": len(unread),
            "cached": False,
        },
    )

    if not unread:
        msg = f"You're all caught up in #{channel.slug} — no unread messages."
        yield _sse_event("token", {"delta": msg})
        yield _sse_event("done", {"cached": False})
        return

    usernames = await _resolve_usernames([m.author_id for m in unread])
    transcript = _format_chunk_text(unread, channel.slug, usernames)

    participants = sorted({f"@{usernames.get(m.author_id, m.author_id)}" for m in unread})
    highlights = [
        f"- [seq {m.seq}] @{usernames.get(m.author_id, m.author_id)}: {m.text[:140]}"
        for m in unread[:5]
    ]
    if len(unread) > 5:
        highlights.append(f"- ...and {len(unread) - 5} more messages up to seq {unread[-1].seq}.")

    fallback_summary = (
        f"Summary for #{channel.slug} ({len(unread)} unread messages from "
        f"{', '.join(participants)}):\n" + "\n".join(highlights)
    )

    assembled: list[str] = []
    async for token in _stream_llm_or_fallback(
        prompt=f"Summarize these unread Slack messages in #{channel.slug}:\n\n{transcript}",
        system_prompt=(
            "You are a concise workspace assistant. Summarize unread channel messages "
            "into bullet points citing [seq N] references."
        ),
        fallback_text=fallback_summary,
        settings=cfg,
    ):
        assembled.append(token)
        yield _sse_event("token", {"delta": token})

    full_summary = "".join(assembled)
    if clients.redis_client is not None and full_summary:
        await clients.redis_client.set(cache_key, full_summary, ex=CATCHUP_CACHE_TTL_SECONDS)

    yield _sse_event("done", {"cached": False})


async def stream_ask_workspace_sse(
    *,
    workspace_id: str,
    query: str,
    allowed_channels: dict[str, Channel],
    top_k: int = 5,
) -> AsyncIterator[str]:
    cfg = get_settings()
    allowed_ids = set(allowed_channels.keys())
    query_emb = await generate_embedding(query, settings=cfg)

    hits = await faiss_store.search(
        workspace_id,
        query_emb,
        allowed_channel_ids=allowed_ids,
        top_k=top_k,
    )

    # Fallback: if messages exist that haven't been chunked by worker yet, embed on-the-fly
    if not hits and allowed_ids:
        recent_msgs = await message_repo.find_many(
            workspace_id,
            {"channel_id": {"$in": list(allowed_ids)}, "is_deleted": False},
            sort=[("created_at", DESCENDING)],
            limit=20,
        )
        for m in recent_msgs:
            await index_channel_message_chunk(
                workspace_id=workspace_id,
                channel_id=m.channel_id,
                message_id=str(m.id),
            )
        hits = await faiss_store.search(
            workspace_id,
            query_emb,
            allowed_channel_ids=allowed_ids,
            top_k=top_k,
        )

    citations = [
        {
            "index": idx + 1,
            "channel_id": chunk.channel_id,
            "channel_slug": chunk.channel_slug
            or (
                allowed_channels[chunk.channel_id].slug
                if chunk.channel_id in allowed_channels
                else None
            ),
            "seq_start": chunk.seq_start,
            "seq_end": chunk.seq_end,
            "message_id": chunk.message_ids[-1] if chunk.message_ids else None,
            "excerpt": chunk.text[:220],
            "score": round(score, 4),
        }
        for idx, (chunk, score) in enumerate(hits)
    ]

    yield _sse_event("citations", {"citations": citations})

    if not citations:
        no_data = "No relevant messages were found in your accessible workspace channels."
        yield _sse_event("token", {"delta": no_data})
        yield _sse_event("done", {"total_citations": 0})
        return

    context_blocks = "\n\n".join(
        f"[{c['index']}] (#{c['channel_slug']} seq {c['seq_start']}-{c['seq_end']}):\n"
        f"{hits[i][0].text}"
        for i, c in enumerate(citations)
    )

    # Grounded deterministic answer referencing the top retrieved chunks
    top_lines = [
        f"[{c['index']}] In #{c['channel_slug']} (seq {c['seq_start']}-{c['seq_end']}): "
        f"{hits[i][0].text.splitlines()[0][:180]}"
        for i, c in enumerate(citations[:3])
    ]
    fallback_answer = (
        f"Based on your accessible workspace channels for \"{query}\":\n"
        + "\n".join(top_lines)
    )

    async for token in _stream_llm_or_fallback(
        prompt=f"Question: {query}\n\nSources:\n{context_blocks}",
        system_prompt=(
            "Answer the question strictly using the provided workspace sources. "
            "Cite sources inline as [1], [2], etc."
        ),
        fallback_text=fallback_answer,
        settings=cfg,
    ):
        yield _sse_event("token", {"delta": token})

    yield _sse_event("done", {"total_citations": len(citations)})


class _NoopCM:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._client

    async def __aexit__(self, *_args: object) -> None:
        return None
