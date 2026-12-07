from datetime import UTC, datetime, timedelta

from tenant_core import TenantScopedRepository

from connect_api.models import (
    AnalyticsEvent,
    AnalyticsEventType,
    AnalyticsMeta,
    Channel,
    DailyWorkspaceStats,
)
from connect_api.schemas import (
    AdminAnalyticsOut,
    AnalyticsTotalsOut,
    ChannelActivityOut,
    DailyAnalyticsPointOut,
)

daily_stats_repo = TenantScopedRepository(DailyWorkspaceStats)
analytics_event_repo = TenantScopedRepository(AnalyticsEvent)
channel_repo = TenantScopedRepository(Channel)


async def record_workspace_activity(
    *,
    workspace_id: str,
    actor_id: str,
    event_type: AnalyticsEventType,
    channel_id: str | None = None,
    occurred_at: datetime | None = None,
) -> None:
    """Increment daily bucket counters ($inc/$addToSet) and insert time-series event."""
    now = occurred_at or datetime.now(UTC)
    date_str = now.strftime("%Y-%m-%d")
    hour_key = now.strftime("%H")

    inc_fields: dict[str, int] = {}
    if event_type == "message.sent":
        inc_fields["message_count"] = 1
        inc_fields[f"hourly_counts.{hour_key}"] = 1
        if channel_id:
            inc_fields[f"channel_counts.{channel_id}"] = 1
    elif event_type == "reaction.added":
        inc_fields["reaction_count"] = 1
    elif event_type == "upload.presigned":
        inc_fields["upload_count"] = 1

    update_doc: dict[str, object] = {
        "$addToSet": {"active_user_ids": actor_id},
        "$setOnInsert": {"workspace_id": workspace_id, "date": date_str},
    }
    if inc_fields:
        update_doc["$inc"] = inc_fields

    collection = DailyWorkspaceStats.get_pymongo_collection()
    await collection.update_one(
        {"workspace_id": workspace_id, "date": date_str},
        update_doc,
        upsert=True,
    )

    await analytics_event_repo.insert(
        workspace_id,
        AnalyticsEvent(
            workspace_id=workspace_id,
            occurred_at=now,
            meta=AnalyticsMeta(
                workspace_id=workspace_id,
                event_type=event_type,
                channel_id=channel_id,
                actor_id=actor_id,
            ),
            event_type=event_type,
            channel_id=channel_id,
            actor_id=actor_id,
        ),
    )


async def get_admin_analytics(*, workspace_id: str, days: int = 14) -> AdminAnalyticsOut:
    today = datetime.now(UTC).date()
    date_list = [
        (today - timedelta(days=offset)).strftime("%Y-%m-%d")
        for offset in range(days - 1, -1, -1)
    ]
    start_date = date_list[0]

    docs = await daily_stats_repo.find_many(
        workspace_id,
        {"date": {"$gte": start_date}},
    )
    by_date = {doc.date: doc for doc in docs}

    channels = await channel_repo.find_many(workspace_id)
    channels_by_id = {str(ch.id): ch for ch in channels}

    channel_totals: dict[str, int] = {}
    daily_points: list[DailyAnalyticsPointOut] = []
    total_messages = 0
    total_reactions = 0
    total_uploads = 0
    dau_values: list[int] = []

    for d_str in date_list:
        doc = by_date.get(d_str)
        if doc is None:
            daily_points.append(
                DailyAnalyticsPointOut(
                    date=d_str,
                    message_count=0,
                    reaction_count=0,
                    upload_count=0,
                    dau=0,
                    hourly_counts={},
                )
            )
            dau_values.append(0)
            continue

        dau = len(doc.active_user_ids)
        dau_values.append(dau)
        total_messages += doc.message_count
        total_reactions += doc.reaction_count
        total_uploads += doc.upload_count

        for cid, count in doc.channel_counts.items():
            channel_totals[cid] = channel_totals.get(cid, 0) + count

        daily_points.append(
            DailyAnalyticsPointOut(
                date=d_str,
                message_count=doc.message_count,
                reaction_count=doc.reaction_count,
                upload_count=doc.upload_count,
                dau=dau,
                hourly_counts=doc.hourly_counts,
            )
        )

    busiest_channels: list[ChannelActivityOut] = []
    for cid, count in sorted(channel_totals.items(), key=lambda item: item[1], reverse=True)[:10]:
        ch = channels_by_id.get(cid)
        busiest_channels.append(
            ChannelActivityOut(
                channel_id=cid,
                channel_name=ch.name if ch is not None else cid,
                channel_slug=ch.slug if ch is not None else cid,
                message_count=count,
            )
        )

    peak_dau = max(dau_values, default=0)
    avg_dau = round(sum(dau_values) / len(dau_values), 2) if dau_values else 0.0

    return AdminAnalyticsOut(
        workspace_id=workspace_id,
        days_window=days,
        days=daily_points,
        busiest_channels=busiest_channels,
        totals=AnalyticsTotalsOut(
            total_messages=total_messages,
            total_reactions=total_reactions,
            total_uploads=total_uploads,
            peak_dau=peak_dau,
            avg_dau=avg_dau,
        ),
    )
