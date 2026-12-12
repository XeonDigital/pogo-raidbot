import discord
from discord import app_commands
from discord.ext import commands

import handlers.host_handler as HH


class HostCommands(commands.Cog):
    def __init__(self, bot):
        self.__bot = bot

    @app_commands.command(name="host", description="List a raid or max battle that people join with a button.")
    @app_commands.guild_only()
    @app_commands.describe(pokemon="The boss, e.g. T5 Giratina, Gmax Charizard, Dmax Toxtricity, Shadow Raikou")
    async def host(self, interaction: discord.Interaction, pokemon: str):
        await interaction.response.defer(ephemeral=True)
        await HH.process_host(interaction, self.__bot, pokemon)


async def setup(bot):
    await bot.add_cog(HostCommands(bot))
