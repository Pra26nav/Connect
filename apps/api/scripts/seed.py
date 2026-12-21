import asyncio
import logging

import boto3
from botocore.config import Config
from connect_api.config import Settings, get_settings
from connect_api.db import close_db, init_db
from connect_api.models import (
    Channel,
    ChannelMember,
    LastMessageSummary,
    Membership,
    Message,
    User,
    Workspace,
    WorkspaceRole,
)
from connect_api.security import hash_password
from tenant_core import TenantScopedRepository

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("seed")


async def upsert_workspace(slug: str, name: str, plan: str) -> Workspace:
    existing = await Workspace.find_one(Workspace.slug == slug)
    if existing is not None:
        return existing
    ws = Workspace(slug=slug, name=name, plan=plan)  # type: ignore[arg-type]
    await ws.insert()
    logger.info("Created workspace: %s (%s)", slug, ws.id)
    return ws


async def upsert_user(email: str, username: str, display_name: str, password: str) -> User:
    existing = await User.find_one(User.email == email)
    if existing is not None:
        return existing
    user = User(
        email=email,
        username=username,
        display_name=display_name,
        password_hash=hash_password(password),
    )
    await user.insert()
    logger.info("Created user: %s (%s)", username, user.id)
    return user


async def upsert_membership(
    repo: TenantScopedRepository[Membership],
    workspace_id: str,
    user_id: str,
    role: WorkspaceRole,
    title: str,
) -> Membership:
    existing = await repo.find_one(workspace_id, {"user_id": user_id})
    if existing is not None:
        return existing
    member = Membership(
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        title=title,
    )
    return await repo.insert(workspace_id, member)


async def upsert_channel(
    channel_repo: TenantScopedRepository[Channel],
    cm_repo: TenantScopedRepository[ChannelMember],
    workspace_id: str,
    name: str,
    slug: str,
    topic: str,
    is_private: bool,
    member_ids: list[str],
    created_by: str,
    channel_type: str = "public",
    dm_participant_ids: list[str] | None = None,
) -> Channel:
    existing = await channel_repo.find_one(workspace_id, {"slug": slug})
    if existing is not None:
        return existing
    resolved_type = "private" if (is_private and channel_type == "public") else channel_type
    channel = await channel_repo.insert(
        workspace_id,
        Channel(
            workspace_id=workspace_id,
            name=name,
            slug=slug,
            topic=topic,
            channel_type=resolved_type,  # type: ignore[arg-type]
            is_private=is_private or resolved_type in {"private", "dm", "group_dm"},
            dm_participant_ids=dm_participant_ids or [],
            created_by=created_by,
        ),
    )
    for uid in member_ids:
        await cm_repo.insert(
            workspace_id,
            ChannelMember(
                workspace_id=workspace_id,
                channel_id=str(channel.id),
                user_id=uid,
                last_read_seq=0,
            ),
        )
    return channel


async def append_seed_message(
    channel_repo: TenantScopedRepository[Channel],
    message_repo: TenantScopedRepository[Message],
    workspace_id: str,
    channel: Channel,
    author_id: str,
    text: str,
    thread_root_id: str | None = None,
) -> Message:
    updated = await channel_repo.update_by_id(
        workspace_id, channel.id, {"$inc": {"last_seq": 1}}
    )
    assert updated is not None
    seq = updated.last_seq
    msg = await message_repo.insert(
        workspace_id,
        Message(
            workspace_id=workspace_id,
            channel_id=str(channel.id),
            seq=seq,
            author_id=author_id,
            text=text,
            thread_root_id=thread_root_id,
        ),
    )
    if thread_root_id:
        await message_repo.update_by_id(
            workspace_id, thread_root_id, {"$inc": {"reply_count": 1}}
        )
    else:
        summary = LastMessageSummary(
            message_id=str(msg.id),
            seq=seq,
            author_id=author_id,
            text=text,
            created_at=msg.created_at,
        )
        await channel_repo.update_by_id(
            workspace_id,
            channel.id,
            {"$set": {"last_message": summary.model_dump(mode="json")}},
        )
    return msg


def ensure_minio_bucket_best_effort(settings: Settings) -> None:
    """Create the default MinIO bucket if MinIO is reachable without blocking offline dev."""
    try:
        s3 = boto3.client(
            "s3",
            endpoint_url=settings.minio_endpoint,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name=settings.minio_region,
            config=Config(signature_version="s3v4", connect_timeout=2, read_timeout=2),
        )
        existing = {b.get("Name") for b in s3.list_buckets().get("Buckets", [])}
        if settings.minio_bucket not in existing:
            s3.create_bucket(Bucket=settings.minio_bucket)
            logger.info("Created MinIO bucket: %s", settings.minio_bucket)
    except Exception as exc:
        logger.info("Skipping MinIO bucket init (MinIO unavailable): %s", exc)


async def seed() -> None:
    settings = get_settings()
    ensure_minio_bucket_best_effort(settings)
    await init_db(settings)

    membership_repo = TenantScopedRepository(Membership)
    channel_repo = TenantScopedRepository(Channel)
    cm_repo = TenantScopedRepository(ChannelMember)
    message_repo = TenantScopedRepository(Message)

    try:
        acme = await upsert_workspace("acme", "Acme Corp", "pro")
        globex = await upsert_workspace("globex", "Globex Corporation", "enterprise")

        acme_id = str(acme.id)
        globex_id = str(globex.id)

        alice = await upsert_user("alice@connect.local", "alice", "Alice Mercer", "password123!")
        bob = await upsert_user("bob@connect.local", "bob", "Bob Vance", "password123!")
        carol = await upsert_user("carol@connect.local", "carol", "Carol Danvers", "password123!")
        dave = await upsert_user("dave@connect.local", "dave", "Dave Guest", "password123!")

        all_user_ids = [str(alice.id), str(bob.id), str(carol.id), str(dave.id)]
        privileged_ids = [str(alice.id), str(bob.id)]

        acme_roles: list[tuple[User, WorkspaceRole, str]] = [
            (alice, "owner", "Founder & CEO"),
            (bob, "admin", "VP of Engineering"),
            (carol, "member", "Staff Engineer"),
            (dave, "guest", "External Consultant"),
        ]
        for user, role, title in acme_roles:
            await upsert_membership(membership_repo, acme_id, str(user.id), role, title)

        globex_roles: list[tuple[User, WorkspaceRole, str]] = [
            (bob, "owner", "Managing Director"),
            (carol, "admin", "Platform Lead"),
            (alice, "member", "Advisor"),
            (dave, "guest", "Vendor Partner"),
        ]
        for user, role, title in globex_roles:
            await upsert_membership(membership_repo, globex_id, str(user.id), role, title)

        acme_general = await upsert_channel(
            channel_repo,
            cm_repo,
            acme_id,
            name="general",
            slug="general",
            topic="Company-wide announcements and updates",
            is_private=False,
            member_ids=all_user_ids,
            created_by=str(alice.id),
        )
        acme_eng = await upsert_channel(
            channel_repo,
            cm_repo,
            acme_id,
            name="engineering",
            slug="engineering",
            topic="Architecture, releases, and incidents",
            is_private=False,
            member_ids=[str(alice.id), str(bob.id), str(carol.id)],
            created_by=str(bob.id),
        )
        acme_leadership = await upsert_channel(
            channel_repo,
            cm_repo,
            acme_id,
            name="leadership",
            slug="leadership",
            topic="Private leadership planning",
            is_private=True,
            member_ids=privileged_ids,
            created_by=str(alice.id),
        )

        globex_general = await upsert_channel(
            channel_repo,
            cm_repo,
            globex_id,
            name="general",
            slug="general",
            topic="Globex town square",
            is_private=False,
            member_ids=all_user_ids,
            created_by=str(bob.id),
        )
        globex_scorpio = await upsert_channel(
            channel_repo,
            cm_repo,
            globex_id,
            name="project-scorpio",
            slug="project-scorpio",
            topic="Confidential roadmap",
            is_private=True,
            member_ids=[str(bob.id), str(carol.id)],
            created_by=str(bob.id),
        )

        acme_dm = await upsert_channel(
            channel_repo,
            cm_repo,
            acme_id,
            name="alice, bob",
            slug="dm-alice-bob",
            topic="Direct message",
            is_private=True,
            member_ids=[str(alice.id), str(bob.id)],
            created_by=str(alice.id),
            channel_type="dm",
            dm_participant_ids=[str(alice.id), str(bob.id)],
        )

        globex_dm = await upsert_channel(
            channel_repo,
            cm_repo,
            globex_id,
            name="bob, carol",
            slug="dm-bob-carol",
            topic="Direct message",
            is_private=True,
            member_ids=[str(bob.id), str(carol.id)],
            created_by=str(bob.id),
            channel_type="dm",
            dm_participant_ids=[str(bob.id), str(carol.id)],
        )

        if await message_repo.count(acme_id, {"channel_id": str(acme_general.id)}) == 0:
            welcome = await append_seed_message(
                channel_repo,
                message_repo,
                acme_id,
                acme_general,
                str(alice.id),
                "Welcome to the Acme Corp workspace on Connect!",
            )
            await append_seed_message(
                channel_repo,
                message_repo,
                acme_id,
                acme_general,
                str(bob.id),
                "Glad to be here—let's ship Q4 goals.",
                thread_root_id=str(welcome.id),
            )
            await append_seed_message(
                channel_repo,
                message_repo,
                acme_id,
                acme_general,
                str(dave.id),
                "Thanks for the guest invite, Acme team!",
            )

        if await message_repo.count(acme_id, {"channel_id": str(acme_eng.id)}) == 0:
            await append_seed_message(
                channel_repo,
                message_repo,
                acme_id,
                acme_eng,
                str(carol.id),
                "MongoDB Change Streams and ARQ worker pipeline are online.",
            )

        if await message_repo.count(acme_id, {"channel_id": str(acme_leadership.id)}) == 0:
            await append_seed_message(
                channel_repo,
                message_repo,
                acme_id,
                acme_leadership,
                str(alice.id),
                "Private sync: reviewing multi-tenant isolation audits today.",
            )

        if await message_repo.count(globex_id, {"channel_id": str(globex_general.id)}) == 0:
            await append_seed_message(
                channel_repo,
                message_repo,
                globex_id,
                globex_general,
                str(bob.id),
                "Welcome to Globex Corporation!",
            )

        if await message_repo.count(globex_id, {"channel_id": str(globex_scorpio.id)}) == 0:
            await append_seed_message(
                channel_repo,
                message_repo,
                globex_id,
                globex_scorpio,
                str(carol.id),
                "Project Scorpio milestone 1 kickoff notes posted.",
            )

        if await message_repo.count(acme_id, {"channel_id": str(acme_dm.id)}) == 0:
            await append_seed_message(
                channel_repo,
                message_repo,
                acme_id,
                acme_dm,
                str(bob.id),
                "Hey Alice, ready for the Acme architecture review?",
            )

        if await message_repo.count(globex_id, {"channel_id": str(globex_dm.id)}) == 0:
            await append_seed_message(
                channel_repo,
                message_repo,
                globex_id,
                globex_dm,
                str(carol.id),
                "Hey Bob, Globex staging cluster is green.",
            )

        logger.info("Seed completed successfully.")
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(seed())
