import discord

import handlers.host_handler as HH

# Discord's default grey button.
DEFAULT_STYLE = discord.ButtonStyle.secondary


class MembersMenu(discord.ui.Select):
    """Dropdown on the listing that anyone can open to see who is in the squad."""

    def __init__(self, entries=(), count=0, size=0):
        """``entries`` is [(user_id, name, is_host)], host first."""
        options = [
            discord.SelectOption(label=name[:100], value=str(user_id), emoji="👑" if is_host else "👤",
                                 description="Host" if is_host else None)
            for user_id, name, is_host in entries
        ]
        super().__init__(custom_id="host:members_menu", placeholder=f"👥 Squad {count}/{size}",
                         options=options or [discord.SelectOption(label="Nobody yet", value="none")],
                         min_values=1, max_values=1, row=0)

    async def callback(self, interaction):
        await HH.handle_members_menu(interaction, interaction.client)


class HostListingView(discord.ui.View):
    def __init__(self, entries=(), count=0, size=0):
        super().__init__(timeout=None)
        self.add_item(MembersMenu(entries, count, size))

    @discord.ui.button(emoji="✅", style=DEFAULT_STYLE, custom_id="host:join", row=1)
    async def join(self, interaction, _button):
        await HH.handle_join(interaction, interaction.client)

    @discord.ui.button(emoji="❌", style=DEFAULT_STYLE, custom_id="host:leave", row=1)
    async def leave(self, interaction, _button):
        await HH.handle_leave(interaction, interaction.client)

    @discord.ui.button(emoji="▶️", label="Start", style=DEFAULT_STYLE, custom_id="host:start", row=1)
    async def start(self, interaction, _button):
        await HH.handle_start(interaction, interaction.client)


class HostBossButton(discord.ui.Button):
    def __init__(self, boss):
        super().__init__(label=f"{boss.name} ({boss.tier_label})"[:80], style=DEFAULT_STYLE)
        self.boss = boss

    async def callback(self, interaction):
        await interaction.response.edit_message(view=None)
        self.view.stop()
        await HH.publish_listing(interaction, interaction.client, self.boss)


class HostBossPickView(discord.ui.View):
    def __init__(self, bosses):
        super().__init__(timeout=600)
        for boss in bosses[:25]:
            self.add_item(HostBossButton(boss))


class SquadView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Leave squad", style=DEFAULT_STYLE, custom_id="squad:leave")
    async def leave(self, interaction, _button):
        await HH.handle_squad_leave(interaction, interaction.client)
