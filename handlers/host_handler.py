import asyncio
from datetime import datetime, timedelta, timezone

import asyncpg
import discord

import classes.host_views as HV
from classes.host_repository import JoinOutcome, ListingRepository, SquadRepository, TrainerRepository
from handlers import helpers as H
from handlers import raid_handler as RH
from handlers import raid_lobby_handler as RLH
from handlers.host_bosses import MAX_INVITES, UNVERIFIED_MAX_INVITES, HostTarget

LISTING_DURATION = timedelta(minutes=15)
SQUAD_DURATION = timedelta(minutes=10)
EXPIRY_CHECK_SECONDS = 30
SQUAD_CHANNEL_PREFIX = "squad-"

NO_MENTIONS = discord.AllowedMentions.none()


def utcnow():
    return datetime.now(tz=timezone.utc)


def timestamp(when):
    return f"<t:{int(when.timestamp())}:f>"


def listings(bot):
    return ListingRepository(bot.database)


def squads(bot):
    return SquadRepository(bot.database)

def listing_content(host_id, boss_name, tier_label, count, size, expires_at):
    return (f"<@{host_id}> hosts: **{boss_name}** ({tier_label}) **{count}/{size}**"
            f" · ends at {timestamp(expires_at)}")


async def display_name(bot, user_id, guild):
    member = guild.get_member(int(user_id)) if guild else None
    if member:
        return member.display_name
    user = await bot.retrieve_user(int(user_id))
    return user.display_name if user else f"User {user_id}"


async def dm(bot, user_id, guild_name, text):
    """DM a user by id, ignoring people who can't be reached."""
    user = await bot.retrieve_user(int(user_id))
    await bot.send_ignore_error(user, H.guild_member_dm(guild_name, text))


def listing_guild(bot, listing):
    """The server a listing is in, or None if its channel is gone."""
    channel = bot.get_channel(int(listing["channel_id"]))
    return channel.guild if channel else None


async def listing_view(bot, listing, members):
    """The listing's buttons, with the host and ``members`` in the members menu."""
    host_id = listing["host_user_id"]
    guild = listing_guild(bot, listing)
    entries = [(user_id, await display_name(bot, user_id, guild), user_id == host_id)
               for user_id in [host_id, *members]]
    return HV.HostListingView(entries, len(members), listing["squad_size"])


async def refresh_listing_message(bot, listing_id):
    """Rewrite a listing's count and members menu after people joined or left."""
    listing = await listings(bot).get(listing_id)
    if not listing:
        return
    members = await listings(bot).members(listing_id)
    channel = await bot.retrieve_channel(int(listing["channel_id"]))
    if not channel:
        return
    content = listing_content(listing["host_user_id"], listing["boss_name"], listing["tier_label"],
                              len(members), listing["squad_size"], listing["expires_at"])
    try:
        await channel.get_partial_message(int(listing_id)).edit(content=content,
                                                               view=await listing_view(bot, listing, members),
                                                               allowed_mentions=NO_MENTIONS)
    except discord.DiscordException as error:
        print(f"[!] Could not update host listing {listing_id}. [{error}]")


async def delete_listing_message(bot, listing):
    try:
        await bot.http.delete_message(int(listing["channel_id"]), int(listing["message_id"]))
    except discord.DiscordException:
        pass


# /host

async def process_host(interaction, bot, pokemon):
    """/host <pokemon>. The interaction is already deferred (ephemeral)."""
    if not await RH.check_if_valid_raid_channel(bot, interaction.channel.id):
        await interaction.followup.send("Use `/host` in a raid channel.", ephemeral=True)
        return
    if not await lobby_category(bot, interaction.guild):
        await interaction.followup.send("Squads need a lobby category. Ask a mod to run `/register_raid_lobby_category`.", ephemeral=True)
        return
    if await listings(bot).by_host(interaction.user.id):
        await interaction.followup.send("You already have an open listing. Press ❌ on it to cancel it first.", ephemeral=True)
        return
    target = HostTarget.parse(pokemon)
    if not target.name:
        await interaction.followup.send("Which boss? For example `/host T5 Giratina` or `/host Gmax Charizard`.", ephemeral=True)
        return
    bosses = target.find_bosses(bot.dex)
    if not bosses:
        await interaction.followup.send(target.not_found_message(), ephemeral=True)
        return
    if len(bosses) > 1:
        await interaction.followup.send("That name matches more than one boss right now. Which one are you hosting?",
                                        view=HV.HostBossPickView(bosses), ephemeral=True)
        return
    await publish_listing(interaction, bot, bosses[0])


async def publish_listing(interaction, bot, boss):
    guild = interaction.guild
    size = MAX_INVITES[boss.raid_type]
    if not discord.utils.get(interaction.user.roles, name="Verified Raid Host"):
        size = min(size, UNVERIFIED_MAX_INVITES)
    created_at = utcnow()
    expires_at = created_at + LISTING_DURATION
    content = listing_content(interaction.user.id, boss.name, boss.tier_label, 0, size, expires_at)
    try:
        view = HV.HostListingView([(interaction.user.id, interaction.user.display_name, True)], 0, size)
        message = await interaction.channel.send(content, view=view, allowed_mentions=NO_MENTIONS)
    except discord.DiscordException as error:
        print(f"[!][{guild.name}][{interaction.user}] Could not post a host listing. [{error}]")
        await interaction.followup.send("I couldn't post in this channel.", ephemeral=True)
        return
    try:
        await listings(bot).create(message.id, interaction.channel.id, interaction.user.id,
                                   boss, size, created_at, expires_at)
    except asyncpg.UniqueViolationError:
        await bot.delete_ignore_error(message)
        await interaction.followup.send("You already have an open listing.", ephemeral=True)
        return
    note = ""
    if size < MAX_INVITES[boss.raid_type]:
        note = f"\nYou can take {size} people. The Verified Raid Host role raises that to {MAX_INVITES[boss.raid_type]}."
    await interaction.followup.send("Listed. I'll DM you when your squad is ready. Press ▶ on the listing to start early." + note, ephemeral=True)
    print(f"[*][{guild.name}][{interaction.user.name}] Host listing posted: {boss.name} ({boss.tier_label}) 0/{size}.")


# Listing buttons

_JOIN_REPLIES = {
    JoinOutcome.CLOSED: "This listing is closed.",
    JoinOutcome.IS_HOST: "You're the host. Press ▶ to start early or ❌ to cancel.",
    JoinOutcome.ALREADY: "You're already in this squad. Press ❌ to leave.",
    JoinOutcome.FULL: "This squad is full.",
}


async def handle_join(interaction, bot):
    await interaction.response.defer(ephemeral=True, thinking=True)
    listing_id = interaction.message.id
    user = interaction.user
    outcome, count = await listings(bot).join(listing_id, user.id, utcnow())
    if outcome in _JOIN_REPLIES:
        await interaction.followup.send(_JOIN_REPLIES[outcome], ephemeral=True)
        return

    listing = await listings(bot).get(listing_id)
    if not listing:
        # The squad filled while we were working; the fill already DMed this user.
        await interaction.followup.send("You're in! Check your DMs.", ephemeral=True)
        return
    trainer = (await TrainerRepository(bot.database).get_many([user.id])).get(user.id)
    note = "" if trainer and trainer["friend_code"] else "\nSet your friend code with `/setfc` so the host can add you."
    if count >= listing["squad_size"]:
        reply = await start_squad(bot, interaction.guild, listing_id)
    else:
        reply = f"You're in ({count}/{listing['squad_size']}). I'll DM you when the squad is ready."
    await interaction.followup.send(reply + note, ephemeral=True)
    await refresh_listing_message(bot, listing_id)


async def open_listing(interaction, bot):
    """The listing this button is on, or None after telling the user it's closed."""
    listing = await listings(bot).get(interaction.message.id)
    if not listing:
        await interaction.response.send_message("This listing is closed.", ephemeral=True)
    return listing


async def handle_leave(interaction, bot):
    listing_id = interaction.message.id
    listing = await open_listing(interaction, bot)
    if not listing:
        return
    if listing["host_user_id"] == interaction.user.id:
        await interaction.response.send_message("Listing cancelled.", ephemeral=True)
        await close_listing(bot, listing_id, "The host cancelled", None)
        return
    if await listings(bot).leave(listing_id, interaction.user.id):
        await interaction.response.send_message("You left the squad.", ephemeral=True)
        await refresh_listing_message(bot, listing_id)
    else:
        await interaction.response.send_message("You're not in this squad.", ephemeral=True)


async def handle_members_menu(interaction, bot):
    """Picking a name in the members menu does nothing; redraw the menu so it shows the squad count again."""
    listing_id = interaction.message.id
    listing = await open_listing(interaction, bot)
    if not listing:
        return
    members = await listings(bot).members(listing_id)
    await interaction.response.edit_message(view=await listing_view(bot, listing, members))


async def handle_start(interaction, bot):
    listing_id = interaction.message.id
    listing = await open_listing(interaction, bot)
    if not listing:
        return
    if listing["host_user_id"] != interaction.user.id:
        await interaction.response.send_message("Only the host can start the squad.", ephemeral=True)
        return
    if not await listings(bot).members(listing_id):
        await interaction.response.send_message("Nobody has joined yet.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    await interaction.followup.send(await start_squad(bot, interaction.guild, listing_id), ephemeral=True)


async def close_listing(bot, listing_id, reason, host_reason):
    """Remove an open listing and tell everyone queued, and the host unless ``host_reason`` is None.

    Reasons start a sentence, like "Time ran out on".
    """
    listing, members = await listings(bot).cancel(listing_id)
    if not listing:
        return
    await delete_listing_message(bot, listing)
    guild = listing_guild(bot, listing)
    guild_name = guild.name if guild else "Raid"
    for user_id in members:
        await dm(bot, user_id, guild_name, f"{reason} the **{listing['boss_name']}** listing before it filled.")
    if host_reason:
        await dm(bot, listing["host_user_id"], guild_name, f"{host_reason} your **{listing['boss_name']}** listing before it filled.")


# Squads

def squad_embed(listing, user_ids, names, trainers, closes_at):
    host_id = listing["host_user_id"]
    embed = discord.Embed(
        title=f"{listing['boss_name']} ({listing['tier_label']})",
        description=(f"**{names[host_id]}** hosts. Host: add everyone below as a friend, then invite them from the lobby.\n"
                     "Everyone else: send the host a friend request if you aren't friends yet."),
        color=0x2ecc71,
    )
    for user_id in user_ids:
        trainer = trainers.get(user_id)
        name = (trainer["name"] if trainer and trainer["name"] else None) or names[user_id]
        code = trainer["friend_code"] if trainer and trainer["friend_code"] else None
        role = " (host)" if user_id == host_id else ""
        embed.add_field(name=f"{name}{role}", value=f"```{code}```" if code else "No friend code set (`/setfc`)", inline=False)
    embed.add_field(name="Channel closes", value=timestamp(closes_at), inline=False)
    return embed


async def lobby_category(bot, guild):
    """The category /raid lobbies and squad channels go in, or None if the server hasn't registered one."""
    data = await RLH.get_raid_lobby_category_by_guild_id(bot, guild.id)
    return bot.get_channel(int(data["category_id"])) if data else None


async def create_squad_channel(bot, guild, boss_name):
    category = await lobby_category(bot, guild)
    if not category:
        return None
    try:
        return await category.create_text_channel(SQUAD_CHANNEL_PREFIX + boss_name.lower().replace(" ", "-"),
                                                  overwrites=RLH.lobby_overwrites(bot, guild), reason="New /host squad")
    except discord.DiscordException as error:
        print(f"[!][{guild.name}] Could not create a squad channel. [{error}]")
        return None


ALREADY_STARTED = "This squad already started, or its listing was closed. Check your DMs."


async def start_squad(bot, guild, listing_id):
    """Turn the listing into a squad with its own channel. Returns the reply for whoever triggered it."""
    listing = await listings(bot).get(listing_id)
    if not listing:
        return ALREADY_STARTED
    channel = await create_squad_channel(bot, guild, listing["boss_name"])
    if not channel:
        # The listing stays open, so nobody loses their place.
        return "I couldn't open a squad channel right now. The host can press ▶ to try again."

    now = utcnow()
    closes_at = now + SQUAD_DURATION
    filled = None
    try:
        filled = await squads(bot).create_from_listing(listing_id, guild.id, guild.name, channel.id, now, closes_at)
    finally:
        if not filled:
            await bot.delete_ignore_error(channel)
    if not filled:
        return ALREADY_STARTED

    names = {user_id: await display_name(bot, user_id, guild) for user_id in filled.user_ids}
    trainers = await TrainerRepository(bot.database).get_many(filled.user_ids)
    overwrites = RLH.lobby_overwrites(bot, guild)
    for member in filter(None, map(guild.get_member, filled.user_ids)):
        overwrites[member] = RLH.LOBBY_MEMBER_PERMISSIONS
    text = f"Your **{listing['boss_name']}** squad is ready: {channel.mention}"
    try:
        # One edit lets everyone in, instead of a request per person.
        await channel.edit(overwrites=overwrites)
        await channel.send(" ".join(f"<@{user_id}>" for user_id in filled.user_ids),
                           embed=squad_embed(filled.listing, filled.user_ids, names, trainers, closes_at), view=HV.SquadView())
    except discord.DiscordException as error:
        print(f"[!][{guild.name}] Could not set up squad channel {channel.id}. [{error}]")
        await close_squad(bot, filled.squad_id)
        text = f"Something went wrong opening your **{listing['boss_name']}** squad channel. The host needs to list it again."

    await delete_listing_message(bot, filled.listing)
    for user_id in filled.user_ids:
        await dm(bot, user_id, guild.name, text)

    # People who moved here left their old squads, their own listings and other queues.
    for hosted in filled.hosted_listings:
        await close_listing(bot, hosted, "The host joined another squad, which ended", "You joined another squad, which ended")
    for other_listing in filled.left_listings:
        await refresh_listing_message(bot, other_listing)
    for old_squad_id, moved in filled.old_squads.items():
        old_squad = await squads(bot).get(old_squad_id)
        if old_squad:
            await remove_from_channel(bot, old_squad, moved, "joined another squad")
    print(f"[*][{guild.name}] Host squad {filled.squad_id} started: {listing['boss_name']} with {len(filled.user_ids)} trainers.")
    return text


async def squad_channel(bot, squad):
    return await bot.retrieve_channel(int(squad["channel_id"]))


async def remove_from_channel(bot, squad, user_ids, what_happened):
    """Take people who left a squad out of its channel; close it if at most one person is left."""
    remaining = await squads(bot).members(squad["id"])
    if len(remaining) <= 1:
        await close_squad(bot, squad["id"])
        for user_id in remaining:
            await dm(bot, user_id, squad["guild_name"], f"Everyone else left your **{squad['boss_name']}** squad, so its channel is closed.")
        return
    channel = await squad_channel(bot, squad)
    if not channel:
        return
    try:
        for user_id in user_ids:
            member = channel.guild.get_member(user_id)
            if member:
                await channel.set_permissions(member, overwrite=None)
            await channel.send(f"<@{user_id}> {what_happened}.", allowed_mentions=NO_MENTIONS)
    except discord.DiscordException as error:
        print(f"[!] Could not update squad channel {channel.id}. [{error}]")


async def close_squad(bot, squad_id):
    squad = await squads(bot).close(squad_id)
    channel = await squad_channel(bot, squad) if squad else None
    if channel:
        await bot.delete_ignore_error(channel)


async def handle_squad_leave(interaction, bot):
    squad = await squads(bot).of_user(interaction.user.id)
    if not squad or not await squads(bot).remove_member(interaction.user.id):
        await interaction.response.send_message("You're not in a squad right now.", ephemeral=True)
        return
    await interaction.response.send_message("You left the squad.", ephemeral=True)
    await remove_from_channel(bot, squad, [interaction.user.id], "left the squad")


async def log_squad_message(message, bot):
    """Copy a squad channel message to the lobby log. True if the message was in a squad channel."""
    # The name check saves a query for every message in the server.
    if not (getattr(message.channel, "name", None) or "").startswith(SQUAD_CHANNEL_PREFIX):
        return False
    squad = await squads(bot).by_channel(message.channel.id)
    if not squad:
        return False
    await RLH.log_message_in_raid_lobby_channel(bot, message, message.channel, squad)
    return True


async def squad_channel_deleted(bot, channel):
    """A squad channel was deleted by hand: close the squad. True if it was a squad channel."""
    squad = await squads(bot).by_channel(channel.id)
    if squad:
        await squads(bot).close(squad["id"])
    return bool(squad)


# Expiry

async def expire_due(bot):
    now = utcnow()
    for listing_id in await listings(bot).due(now):
        await close_listing(bot, listing_id, "Time ran out on", "Time ran out on")
    for squad_id in await squads(bot).due(now):
        await close_squad(bot, squad_id)


async def start_host_expiry_loop(bot):
    """Closes listings and squad channels that have run out."""
    while True:
        if bot.database:
            try:
                await expire_due(bot)
            except Exception as error:
                print(f"[!] Host expiry pass failed: {error}")
        await asyncio.sleep(EXPIRY_CHECK_SECONDS)


async def listing_message_deleted(bot, message_id):
    """Someone deleted a listing message by hand: drop the listing."""
    if await listings(bot).get(message_id):
        await close_listing(bot, message_id, "A moderator removed", "A moderator removed")
