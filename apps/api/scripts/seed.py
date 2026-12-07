import asyncio
import logging

from connect_api.config import get_settings
from connect_api.db import close_db, init_db
from connect_api.models import Channel, Message, User, Workspace, WorkspaceMember, WorkspaceRole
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


async def upsert_user(email: str, username: str, display_name: str) -> User:
    existing = await User.find_one(User.email == email)
    if existing is not None:
        return existing
    user = User(email=email, username=username, display_name=display_name)
    await user.insert()
    logger.info("Created user: %s (%s)", username, user.id)
    return user


async def upsert_member(
    repo: TenantScopedRepository[WorkspaceMember],
    workspace_id: str,
    user_id: str,
    role: WorkspaceRole,
    title: str,
) -> WorkspaceMember:
    existing = await repo.find_one(workspace_id, {"user_id": user_id})
    if existing is not None:
        return existing
    member = WorkspaceMember(
        workspace_id=workspace_id,
        user_id=user_id,
        role=role,
        title=title,
    )
    return await repo.insert(workspace_id, member)


async def upsert_channel(
    repo: TenantScopedRepository[Channel],
    workspace_id: str,
    name: str,
    slug: str,
    topic: str,
    is_private: bool,
    member_ids: list[str],
    created_by: str,
) -> Channel:
    existing = await repo.find_one(workspace_id, {"slug": slug})
    if existing is not None:
        return existing
    channel = Channel(
        workspace_id=workspace_id,
        name=name,
        slug=slug,
        topic=topic,
        is_private=is_private,
        channel_type="private" if is_private else "public",
        member_ids=member_ids,
        created_by=created_by,
    )
    return await repo.insert(workspace_id, channel)


async def seed() -> None:
    settings = get_settings()
    await init_db(settings)

    member_repo = TenantScopedRepository(WorkspaceMember)
    channel_repo = TenantScopedRepository(Channel)
    message_repo = TenantScopedRepository(Message)

    try:
        # 1. Workspaces
        acme = await upsert_workspace("acme", "Acme Corp", "pro")
        globex = await upsert_workspace("globex", "Globex Corporation", "enterprise")

        acme_id = str(acme.id)
        globex_id = str(globex.id)

        # 2. Users
        alice = await upsert_user("alice@connect.local", "alice", "Alice Mercer")
        bob = await upsert_user("bob@connect.local", "bob", "Bob Vance")
        carol = await upsert_user("carol@connect.local", "carol", "Carol Danvers")
        dave = await upsert_user("dave@connect.local", "dave", "Dave Guest")

        all_user_ids = [str(alice.id), str(bob.id), str(carol.id), str(dave.id)]
        privileged_ids = [str(alice.id), str(bob.id)]

        # 3. Workspace Memberships covering owner, admin, member, guest
        acme_roles: list[tuple[User, WorkspaceRole, str]] = [
            (alice, "owner", "Founder & CEO"),
            (bob, "admin", "VP of Engineering"),
            (carol, "member", "Staff Engineer"),
            (dave, "guest", "External Consultant"),
        ]
        for user, role, title in acme_roles:
            await upsert_member(member_repo, acme_id, str(user.id), role, title)

        globex_roles: list[tuple[User, WorkspaceRole, str]] = [
            (bob, "owner", "Managing Director"),
            (carol, "admin", "Platform Lead"),
            (alice, "member", "Advisor"),
            (dave, "guest", "Vendor Partner"),
        ]
        for user, role, title in globex_roles:
            await upsert_member(member_repo, globex_id, str(user.id), role, title)

        # 4. Channels (public + private)
        acme_general = await upsert_channel(
            channel_repo,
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
            globex_id,
            name="project-scorpio",
            slug="project-scorpio",
            topic="Confidential roadmap",
            is_private=True,
            member_ids=[str(bob.id), str(carol.id)],
            created_by=str(bob.id),
        )

        # 5. Sample Messages (idempotent check by channel count)
        if await message_repo.count(acme_id, {"channel_id": str(acme_general.id)}) == 0:
            welcome = await message_repo.insert(
                acme_id,
                Message(
                    workspace_id=acme_id,
                    channel_id=str(acme_general.id),
                    author_id=str(alice.id),
                    body="Welcome to the Acme Corp workspace on Connect!",
                ),
            )
            await message_repo.insert(
                acme_id,
                Message(
                    workspace_id=acme_id,
                    channel_id=str(acme_general.id),
                    author_id=str(bob.id),
                    body="Glad to be here—let's ship Q4 goals.",
                    thread_root_id=str(welcome.id),
                ),
            )
            await message_repo.insert(
                acme_id,
                Message(
                    workspace_id=acme_id,
                    channel_id=str(acme_general.id),
                    author_id=str(dave.id),
                    body="Thanks for the guest invite, Acme team!",
                ),
            )

        if await message_repo.count(acme_id, {"channel_id": str(acme_eng.id)}) == 0:
            await message_repo.insert(
                acme_id,
                Message(
                    workspace_id=acme_id,
                    channel_id=str(acme_eng.id),
                    author_id=str(carol.id),
                    body="MongoDB Change Streams and ARQ worker pipeline are online.",
                ),
            )

        if await message_repo.count(acme_id, {"channel_id": str(acme_leadership.id)}) == 0:
            await message_repo.insert(
                acme_id,
                Message(
                    workspace_id=acme_id,
                    channel_id=str(acme_leadership.id),
                    author_id=str(alice.id),
                    body="Private sync: reviewing multi-tenant isolation audits today.",
                ),
            )

        if await message_repo.count(globex_id, {"channel_id": str(globex_general.id)}) == 0:
            await message_repo.insert(
                globex_id,
                Message(
                    workspace_id=globex_id,
                    channel_id=str(globex_general.id),
                    author_id=str(bob.id),
                    body="Welcome to Globex Corporation!",
                ),
            )

        if await message_repo.count(globex_id, {"channel_id": str(globex_scorpio.id)}) == 0:
            await message_repo.insert(
                globex_id,
                Message(
                    workspace_id=globex_id,
                    channel_id=str(globex_scorpio.id),
                    author_id=str(carol.id),
                    body="Project Scorpio milestone 1 kickoff notes posted.",
                ),
            )

        logger.info("Seed completed successfully.")
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(seed())
