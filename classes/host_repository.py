from dataclasses import dataclass, field
from enum import Enum


class JoinOutcome(Enum):
    JOINED = "joined"
    FULL = "full"
    ALREADY = "already"
    IS_HOST = "host"
    CLOSED = "closed"


@dataclass
class FilledSquad:
    squad_id: int
    listing: dict
    user_ids: list                                   # host first, then members in join order
    old_squads: dict = field(default_factory=dict)   # old squad id -> user ids that moved out of it
    left_listings: set = field(default_factory=set)  # other listings those users were queued in
    hosted_listings: list = field(default_factory=list)  # open listings those users were hosting


def _column(rows, name="user_id"):
    return [row[name] for row in rows]


class Repository:
    def __init__(self, database):
        self.db = database


class ListingRepository(Repository):
    """Listings (``host_listings``) and who joined them (``host_listing_members``).

    Hosted listings stay in the table as a log (``completed``); the rest are deleted. Lookups only see open ones.
    """

    GET = "SELECT * FROM hostdata.host_listings WHERE message_id = $1 AND NOT completed"
    LOCK = "SELECT * FROM hostdata.host_listings WHERE message_id = $1 AND NOT completed FOR UPDATE"
    BY_HOST = "SELECT * FROM hostdata.host_listings WHERE host_user_id = $1 AND NOT completed"
    INSERT = """
    INSERT INTO hostdata.host_listings(message_id, channel_id, host_user_id, boss_name, tier_label,
                              raid_type, squad_size, created_at, expires_at)
    VALUES($1, $2, $3, $4, $5, $6, $7, $8, $9)
    """
    COMPLETE = "UPDATE hostdata.host_listings SET completed = TRUE WHERE message_id = $1"
    DELETE = "DELETE FROM hostdata.host_listings WHERE message_id = $1"
    MEMBERS = "SELECT user_id FROM hostdata.host_listing_members WHERE message_id = $1 ORDER BY joined_at, user_id"
    ADD_MEMBER = """
    INSERT INTO hostdata.host_listing_members(message_id, user_id, joined_at) VALUES($1, $2, $3)
    ON CONFLICT DO NOTHING
    """
    REMOVE_MEMBER = "DELETE FROM hostdata.host_listing_members WHERE message_id = $1 AND user_id = $2"
    REMOVE_FROM_OPEN = """
    DELETE FROM hostdata.host_listing_members m USING hostdata.host_listings l
    WHERE l.message_id = m.message_id AND NOT l.completed AND m.user_id = ANY($1::BIGINT[])
    RETURNING m.message_id
    """
    HOSTED_BY = "SELECT message_id FROM hostdata.host_listings WHERE host_user_id = ANY($1::BIGINT[]) AND NOT completed"
    DUE = "SELECT message_id FROM hostdata.host_listings WHERE expires_at <= $1 AND NOT completed"

    async def get(self, message_id):
        return await self.db.fetchrow(self.GET, int(message_id))

    async def by_host(self, user_id):
        return await self.db.fetchrow(self.BY_HOST, int(user_id))

    async def members(self, message_id):
        return _column(await self.db.fetch(self.MEMBERS, int(message_id)))

    async def create(self, message_id, channel_id, host_id, boss, squad_size, created_at, expires_at):
        """Raises ``asyncpg.UniqueViolationError`` if the host already has an open listing."""
        await self.db.execute(self.INSERT, int(message_id), int(channel_id), int(host_id),
                              boss.name, boss.tier_label, boss.raid_type, int(squad_size), created_at, expires_at)

    async def join(self, message_id, user_id, now):
        """(JoinOutcome, member count). Locks the listing so two people can't take the last slot."""
        async with self.db.transaction() as conn:
            listing = await conn.fetchrow(self.LOCK, int(message_id))
            if not listing:
                return JoinOutcome.CLOSED, 0
            if listing["host_user_id"] == int(user_id):
                return JoinOutcome.IS_HOST, 0
            members = _column(await conn.fetch(self.MEMBERS, int(message_id)))
            if int(user_id) in members:
                return JoinOutcome.ALREADY, len(members)
            if len(members) >= listing["squad_size"]:
                return JoinOutcome.FULL, len(members)
            await conn.execute(self.ADD_MEMBER, int(message_id), int(user_id), now)
            return JoinOutcome.JOINED, len(members) + 1

    async def leave(self, message_id, user_id):
        """True if the user was queued in the listing."""
        result = await self.db.execute(self.REMOVE_MEMBER, int(message_id), int(user_id))
        return result.endswith(" 1")

    async def cancel(self, message_id):
        """Delete a listing that didn't become a squad: (listing, queued user ids), or (None, []) if it wasn't open."""
        async with self.db.transaction() as conn:
            listing = await conn.fetchrow(self.LOCK, int(message_id))
            if not listing:
                return None, []
            members = _column(await conn.fetch(self.MEMBERS, int(message_id)))
            await conn.execute(self.DELETE, int(message_id))
            return listing, members

    async def due(self, now):
        return _column(await self.db.fetch(self.DUE, now), "message_id")


class SquadRepository(Repository):
    """Squads (``host_squads``) and who is in their channel now (``host_squad_members``, one squad per user).

    Closed squads stay in the table as a log, without members; the listing keeps who joined.
    """

    INSERT = """
    INSERT INTO hostdata.host_squads(guild_id, guild_name, host_user_id, boss_name, tier_label, created_at, closes_at, channel_id)
    VALUES($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id
    """
    CURRENT_SQUADS = "SELECT user_id, squad_id FROM hostdata.host_squad_members WHERE user_id = ANY($1::BIGINT[])"
    ADD_MEMBERS = """
    INSERT INTO hostdata.host_squad_members(user_id, squad_id) SELECT unnest($1::BIGINT[]), $2
    ON CONFLICT (user_id) DO UPDATE SET squad_id = EXCLUDED.squad_id
    """
    GET = "SELECT * FROM hostdata.host_squads WHERE id = $1 AND NOT closed"
    BY_CHANNEL = "SELECT * FROM hostdata.host_squads WHERE channel_id = $1 AND NOT closed"
    OF_USER = "SELECT s.* FROM hostdata.host_squads s JOIN hostdata.host_squad_members m ON m.squad_id = s.id WHERE m.user_id = $1"
    MEMBERS = "SELECT user_id FROM hostdata.host_squad_members WHERE squad_id = $1"
    REMOVE_MEMBER = "DELETE FROM hostdata.host_squad_members WHERE user_id = $1"
    CLOSE = "UPDATE hostdata.host_squads SET closed = TRUE WHERE id = $1 AND NOT closed RETURNING *"
    CLEAR_MEMBERS = "DELETE FROM hostdata.host_squad_members WHERE squad_id = $1"
    DUE = "SELECT id FROM hostdata.host_squads WHERE closes_at <= $1 AND NOT closed"

    async def create_from_listing(self, message_id, guild_id, guild_name, channel_id, now, closes_at):
        """Turn a listing into a squad in one transaction. None if it was already filled or closed.

        Everyone in the new squad leaves their old squad and every other listing queue.
        """
        async with self.db.transaction() as conn:
            listing = await conn.fetchrow(ListingRepository.LOCK, int(message_id))
            if not listing:
                return None
            host_id = listing["host_user_id"]
            members = _column(await conn.fetch(ListingRepository.MEMBERS, int(message_id)))
            user_ids = [host_id, *members]
            await conn.execute(ListingRepository.COMPLETE, int(message_id))
            squad_id = await conn.fetchval(self.INSERT, int(guild_id), guild_name, host_id,
                                           listing["boss_name"], listing["tier_label"], now, closes_at, int(channel_id))
            filled = FilledSquad(squad_id, dict(listing), user_ids)
            for row in await conn.fetch(self.CURRENT_SQUADS, user_ids):
                filled.old_squads.setdefault(row["squad_id"], []).append(row["user_id"])
            # Sorted so two squads forming at once lock shared users in the same order.
            await conn.execute(self.ADD_MEMBERS, sorted(user_ids), squad_id)
            filled.hosted_listings = _column(await conn.fetch(ListingRepository.HOSTED_BY, user_ids), "message_id")
            filled.left_listings = set(_column(await conn.fetch(ListingRepository.REMOVE_FROM_OPEN, user_ids), "message_id"))
            return filled

    async def get(self, squad_id):
        return await self.db.fetchrow(self.GET, int(squad_id))

    async def by_channel(self, channel_id):
        return await self.db.fetchrow(self.BY_CHANNEL, int(channel_id))

    async def of_user(self, user_id):
        return await self.db.fetchrow(self.OF_USER, int(user_id))

    async def members(self, squad_id):
        return _column(await self.db.fetch(self.MEMBERS, int(squad_id)))

    async def remove_member(self, user_id):
        """True if the user was in a squad."""
        result = await self.db.execute(self.REMOVE_MEMBER, int(user_id))
        return result.endswith(" 1")

    async def close(self, squad_id):
        """The squad if this call closed it, else None."""
        async with self.db.transaction() as conn:
            await conn.execute(self.CLEAR_MEMBERS, int(squad_id))
            return await conn.fetchrow(self.CLOSE, int(squad_id))

    async def due(self, now):
        return _column(await self.db.fetch(self.DUE, now), "id")


class TrainerRepository(Repository):
    """Read-only view of ``trainer_data`` names and friend codes."""

    GET_MANY = "SELECT user_id, name, friend_code FROM trainer_data WHERE user_id = ANY($1::BIGINT[])"

    async def get_many(self, user_ids):
        rows = await self.db.fetch(self.GET_MANY, [int(u) for u in user_ids])
        return {row["user_id"]: row for row in rows}
