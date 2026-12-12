"""
Contains async task entry task entry points.
"""
import asyncpg
import os
from os import environ
from dotenv import load_dotenv
import sys

import classes.database as database
from handlers import startup_handler as SH
from os import environ
from dotenv import load_dotenv
from init_database import initialize_database

async def startup_process(bot):
    load_dotenv()
    """
    DATABASE: name of the database
    """
    
    """Startup process. Linear process."""
    try:
        pool = await asyncpg.create_pool(database=os.getenv('DATABASE'),
                                     port=os.getenv('PORT'),
                                     host=os.getenv('HOST'),
                                     user=os.getenv('DB_USER'),
                                     password=os.getenv('PASSWORD'))
    except:
        print(f"[!] Unable to connect to database please ensure the database is running and the credentials are valid")
        sys.exit()
    bot.database = database.Database(pool)
    await initialize_database()
    await bot.dex.sync_pokemon_list(bot.database)
    await SH.set_up_guild_raid_counters(bot)

    if bot.live:
        await SH.spin_up_message_deletions(bot)
    cog_list = []
    for root, _, files in os.walk("cogs"):
        for filename in files:
            filepath = os.path.join(root, filename)
            if filepath.endswith(".py"):
                cog_list.append(filepath.split(".py")[0].replace(os.sep, "."))
    for cog in cog_list:
        try:
            await bot.load_extension(cog)
            print(f'Loaded: {cog}')
        except Exception as error:
            print(f"[!] An error occurred while loading COG [{cog}]: [{error}]")
            print("[!] An error occurred during cog initialization. Exiting.")
            sys.exit()
    # syncing commands globally
    if bot.should_sync:
            print("[i]Syncing application commands globally...")
            await bot.tree.sync()
            print("[i]Global Commands synced.")
            """ 
                syncs to the specified test discord server
                since syncing commands globally will take a while 
            """
            if not bot.live and bot.test_server is not None:
                print(f"[i]Syncing to Test Server...")
                bot.tree.copy_global_to(guild=bot.test_server)
                print(f"[i]Commands Synced to test server")
            else:
                print(f"[!] Please fill in the test server's ID when running the bot in debug mode")


async def status_update_loop(bot):
    """Updates status continually every ten minutes."""
    await bot.wait_until_ready()
    await SH.start_status_update_loop(bot)

async def pokedex_refresh_loop(bot):
    """Periodically refreshes the pokemon name lookup."""
    await bot.wait_until_ready()
    await SH.start_pokedex_refresh_loop(bot)

async def lobby_removal_loop(bot):
    """Removes lobbies as their time expires."""
    await bot.wait_until_ready()
    await SH.start_lobby_removal_loop(bot)

async def host_expiry_loop(bot):
    """Closes /host listings and squad channels as their time runs out."""
    await bot.wait_until_ready()
    from handlers import host_handler as HH
    await HH.start_host_expiry_loop(bot)

async def applicant_loop(bot):
    """Processes raid applicants and adds them to raids."""
    await bot.wait_until_ready()
    await SH.start_applicant_loop(bot)
