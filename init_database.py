import asyncio
import asyncpg
import os
from os import environ
from dotenv import load_dotenv

load_dotenv()
# For current ongoing raids
RAIDS = '''
CREATE TABLE IF NOT EXISTS raids(
  message_id BIGINT PRIMARY KEY,
  time_registered TIMESTAMPTZ NOT NULL,
  guild_id BIGINT NOT NULL,
  channel_id BIGINT NOT NULL,
  user_id BIGINT NOT NULL,
  time_to_remove TIMESTAMPTZ NOT NULL
);
'''
# For counting the amount of raids hosted
RAID_COUNTERS = '''
CREATE TABLE IF NOT EXISTS guild_raid_counters(
  guild_id BIGINT PRIMARY KEY,
  raid_counter INT DEFAULT 0
);
'''
# For logging the lobby data
RAID_LOBBY_USER_MAP = '''
DROP TABLE IF EXISTS raid_lobby_user_map;
CREATE TABLE IF NOT EXISTS raid_lobby_user_map (
  lobby_channel_id BIGINT PRIMARY KEY,
  host_user_id BIGINT NOT NULL,
  raid_message_id BIGINT NOT NULL,
  guild_id BIGINT NOT NULL,
  posted_at TIMESTAMPTZ NOT NULL,
  delete_at TIMESTAMPTZ NOT NULL,
  user_count INT NOT NULL,
  user_limit INT NOT NULL,
  applied_users INT NOT NULL,
  notified_users INT NOT NULL
);
'''

TRAINER_DATA = '''
CREATE TABLE IF NOT EXISTS trainer_data(
  user_id BIGINT PRIMARY KEY,
  last_time_recalled TIMESTAMPTZ NOT NULL,
  raids_hosted INT DEFAULT 0,
  friend_code CHAR(12),
  level INT,
  name VARCHAR(15),
  persistence INT DEFAULT 0,
  raids_participated_in INT DEFAULT 0
);
'''
# For trainers who are in the queue for the lobby
RAID_APPLICATIONS = '''
CREATE TABLE IF NOT EXISTS raid_application_user_map(
  user_id BIGINT PRIMARY KEY,
  raid_message_id BIGINT NOT NULL,
  guild_id BIGINT NOT NULL,
  is_requesting BOOLEAN NOT NULL,
  app_weight INT NOT NULL,
  has_been_notified BOOLEAN NOT NULL,
  checked_in BOOLEAN NOT NULL,
  activity_check_message_id BIGINT
);
'''
# For setting the logging for each server
RAID_LOBBY_CATEGORY = '''
CREATE TABLE IF NOT EXISTS raid_lobby_category(
  guild_id BIGINT PRIMARY KEY,
  category_id BIGINT NOT NULL,
  log_channel_id BIGINT NOT NULL,
  management_channel_id BIGINT,
  management_message_id BIGINT
);
'''
# For setting the 
RAID_CHANNELS = '''
CREATE TABLE IF NOT EXISTS valid_raid_channels(
  channel_id BIGINT PRIMARY KEY,
  guild_id BIGINT NOT NULL
);
'''
# For for getting the tags to get pinged for a specifc pokemon
REQUEST_CHANNELS = '''
CREATE TABLE IF NOT EXISTS valid_request_channels(
  channel_id BIGINT PRIMARY KEY,
  guild_id BIGINT NOT NULL
);
'''
# For getting the user's last time they were a participant in a raid
RECENT_PARTICIPATION_TABLE = '''
CREATE TABLE IF NOT EXISTS raid_participation_table(
  user_id BIGINT PRIMARY KEY,
  last_participation_time TIMESTAMPTZ NOT NULL
);
'''
# For getting all of the message ids for giving out the tags for specific pokemon
REQUEST_TABLE = '''
CREATE TABLE IF NOT EXISTS request_role_id_map(
  role_id BIGINT PRIMARY KEY,
  message_id BIGINT NOT NULL,
  guild_id BIGINT NOT NULL,
  role_name VARCHAR(20)
);
'''
# Uhhh to add some sort of messages to the top of channels or something? idk
RAID_STICKIES = '''
CREATE TABLE IF NOT EXISTS raid_placeholder_stickies(
  channel_id BIGINT PRIMARY KEY,
  message_id BIGINT NOT NULL,
  guild_id BIGINT NOT NULL
)
'''

# Reference data mirrored from pokebattler. Kept in its own schema
POKEDEX_SCHEMA = '''
CREATE SCHEMA IF NOT EXISTS pokedex;

-- One row per species (e.g. ZORUA).
CREATE TABLE IF NOT EXISTS pokedex.pokemon_list(
  id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  pokebattler_id TEXT NOT NULL UNIQUE,
  dex_num       INTEGER NOT NULL,
  rarity        TEXT,
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pokemon_list_dex_num_idx ON pokedex.pokemon_list(dex_num);

-- One row per pokebattler id
CREATE TABLE IF NOT EXISTS pokedex.pokemon_forms(
  id                INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  pokebattler_id    TEXT NOT NULL UNIQUE,
  species_id        INTEGER NOT NULL REFERENCES pokedex.pokemon_list(id),
  display_name      TEXT NOT NULL,
  icon_key          TEXT NOT NULL,
  shiny_icon_key    TEXT,
  form              TEXT,
  parent_species_id INTEGER REFERENCES pokedex.pokemon_list(id),
  types             TEXT[] NOT NULL DEFAULT '{}',
  tags              TEXT[] NOT NULL DEFAULT '{}',
  overrides         JSONB NOT NULL DEFAULT '{}',
  aliases           TEXT[] NOT NULL DEFAULT '{}',
  updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pokemon_forms_species_idx ON pokedex.pokemon_forms(species_id);

CREATE INDEX IF NOT EXISTS pokemon_forms_parent_idx ON pokedex.pokemon_forms(parent_species_id);

-- At most one row per form, so the form's id is also this table's primary key.
CREATE TABLE IF NOT EXISTS pokedex.pokemon_stats(
  form_id      INTEGER PRIMARY KEY REFERENCES pokedex.pokemon_forms(id) ON DELETE CASCADE,
  base_attack  INTEGER NOT NULL,
  base_defense INTEGER NOT NULL,
  base_stamina INTEGER NOT NULL,
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
'''


# /host listings: one-line posts people join with buttons, then a private squad channel once full.
HOST_TABLES = '''
CREATE SCHEMA IF NOT EXISTS hostdata;

CREATE TABLE IF NOT EXISTS hostdata.host_listings(
  message_id   BIGINT PRIMARY KEY,
  channel_id   BIGINT NOT NULL,
  host_user_id BIGINT NOT NULL,
  boss_name    TEXT NOT NULL,
  tier_label   TEXT NOT NULL,
  raid_type    TEXT NOT NULL,
  squad_size   INT NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL,
  expires_at   TIMESTAMPTZ NOT NULL,
  completed    BOOLEAN NOT NULL DEFAULT FALSE  -- TRUE once hosted. Listings that never fill are deleted.
);
-- One open listing per host.
CREATE UNIQUE INDEX IF NOT EXISTS host_listings_open_host_idx ON hostdata.host_listings(host_user_id) WHERE NOT completed;

-- A user can queue in several listings at once.
CREATE TABLE IF NOT EXISTS hostdata.host_listing_members(
  message_id BIGINT NOT NULL REFERENCES hostdata.host_listings(message_id) ON DELETE CASCADE,
  user_id    BIGINT NOT NULL,
  joined_at  TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (message_id, user_id)
);
CREATE INDEX IF NOT EXISTS host_listing_members_user_idx ON hostdata.host_listing_members(user_id);

CREATE TABLE IF NOT EXISTS hostdata.host_squads(
  id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  guild_id     BIGINT NOT NULL,
  guild_name   TEXT NOT NULL,
  host_user_id BIGINT NOT NULL,
  boss_name    TEXT NOT NULL,
  tier_label   TEXT NOT NULL,
  created_at   TIMESTAMPTZ NOT NULL,
  closes_at    TIMESTAMPTZ NOT NULL,
  channel_id   BIGINT NOT NULL,
  closed       BOOLEAN NOT NULL DEFAULT FALSE
);

-- user_id is the key, so a user is in at most one squad; joining a new one replaces the old.
CREATE TABLE IF NOT EXISTS hostdata.host_squad_members(
  user_id  BIGINT PRIMARY KEY,
  squad_id INTEGER NOT NULL REFERENCES hostdata.host_squads(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS host_squad_members_squad_idx ON hostdata.host_squad_members(squad_id);
'''


async def initialize_database():
  conn = await asyncpg.connect(database=os.getenv('DATABASE'),
                               port=os.getenv('PORT'),
                               host=os.getenv('HOST'),
                               user=os.getenv('DB_USER'),
                               password=os.getenv('PASSWORD'))
  await conn.execute(RAIDS)
  await conn.execute(RAID_CHANNELS)
  await conn.execute(RAID_COUNTERS)
  await conn.execute(RAID_LOBBY_USER_MAP)
  await conn.execute(TRAINER_DATA)
  await conn.execute(RAID_APPLICATIONS)
  await conn.execute(RAID_LOBBY_CATEGORY)
  await conn.execute(REQUEST_CHANNELS)
  await conn.execute(RECENT_PARTICIPATION_TABLE)
  await conn.execute(REQUEST_TABLE)
  await conn.execute(RAID_STICKIES)
  await conn.execute(POKEDEX_SCHEMA)
  await conn.execute(HOST_TABLES)
  #await conn.execute(friend_code_table_update)
  #await conn.execute(UPDATE_WEIGHT_COLUMN)
  await conn.close()
