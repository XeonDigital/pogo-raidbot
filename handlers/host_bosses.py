from dataclasses import dataclass

from handlers.pokebattler.pokemon_lookup import suggest_pokemon
from handlers.pokebattler.raid_schedule import tier_label as schedule_tier_label

RAID = "raid"
DYNAMAX = "dynamax"
GIGANTAMAX = "gigantamax"

# Most people a host can invite.
MAX_INVITES = {RAID: 10, DYNAMAX: 3, GIGANTAMAX: 3}
# Same rule as /raid: more than this needs the "Verified Raid Host" role.
UNVERIFIED_MAX_INVITES = 5

_TYPE_WORDS = {
    "gmax": GIGANTAMAX, "g-max": GIGANTAMAX, "gigantamax": GIGANTAMAX,
    "dmax": DYNAMAX, "d-max": DYNAMAX, "dynamax": DYNAMAX, "max": DYNAMAX,
}
_TIER_WORDS = {"t1": "1", "t3": "3", "t5": "5", "tier1": "1", "tier3": "3", "tier5": "5"}
RAID_TIER_LABELS = {"1": "Tier 1", "3": "Tier 3", "5": "Tier 5", "mega": "Mega"}
_MAX_TIER_LABELS = {"RAID_LEVEL_6_5_MAX": "Legendary Gigantamax"}


@dataclass(frozen=True)
class HostTarget:
    """What the host typed, split into a name and optional qualifiers."""
    name: str
    raid_type: str = None
    tier: str = None

    @classmethod
    def parse(cls, text):
        words = (text or "").split()
        raid_type = tier = None
        while len(words) > 1:
            word = words[0].lower()
            if raid_type is None and word in _TYPE_WORDS:
                raid_type = _TYPE_WORDS[word]
            elif tier is None and word in _TIER_WORDS:
                tier = _TIER_WORDS[word]
            elif tier is None and word == "tier" and words[1] in ("1", "3", "5") and len(words) > 2:
                tier = words[1]
                words.pop(0)
            else:
                break
            words.pop(0)
        if tier and raid_type is None:
            raid_type = RAID
        return cls(" ".join(words), raid_type, tier)

    def find_bosses(self, dex):
        """Every boss on rotation this could mean, raids first."""
        bosses = []
        if self.raid_type in (None, RAID):
            for match in dex.matching_rotation_bosses(self.name):
                if self.tier and match.slash_tier != self.tier:
                    continue
                bosses.append(HostBoss.from_raid(match))
        if self.raid_type != RAID:
            bosses += [HostBoss.from_max_battle(match) for match in dex.matching_max_bosses(self.name, self.raid_type)]
        return list(dict.fromkeys(bosses))

    def not_found_message(self):
        kind = {RAID: "raid", DYNAMAX: "Dynamax battle", GIGANTAMAX: "Gigantamax battle"}.get(self.raid_type)
        what = f"a {kind} boss" if kind else "a raid or max battle boss"
        message = f"**{self.name}** isn't {what} right now. `/raid_bosses` lists the current raids."
        suggestion = suggest_pokemon(self.name)
        if suggestion and suggestion.lower() != self.name.lower():
            message += f"\nDid you mean **{suggestion}**?"
        return message


@dataclass(frozen=True)
class HostBoss:
    """A boss on rotation that a listing is for."""
    name: str
    tier_label: str
    raid_type: str

    @classmethod
    def from_raid(cls, match):
        """From ``Pokedex.matching_rotation_bosses``."""
        label = RAID_TIER_LABELS.get(str(match.slash_tier), f"Tier {match.slash_tier}")
        if match.shadow:
            return cls(f"Shadow {match.name}", f"Shadow {label}", RAID)
        return cls(match.name, label, RAID)

    @classmethod
    def from_max_battle(cls, match):
        """From ``Pokedex.matching_max_bosses``."""
        return cls(match.name, max_tier_label(match.tier), match.raid_type)


def max_tier_label(tier):
    return _MAX_TIER_LABELS.get(tier) or schedule_tier_label(tier)
