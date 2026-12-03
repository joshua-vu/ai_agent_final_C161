"""Local Gen 9 facts and seat-scoped context for the AltruAgent doubles draft."""

from functools import lru_cache
import json
from pathlib import Path
import re

GAME_TYPE = "pokemon_vgc_doubles_draft"
HAZARDS = {"stealthrock", "spikes", "stickyweb", "toxicspikes", "stoneaxe", "ceaselessedge"}
REMOVAL = {"rapidspin", "mortalspin", "defog", "tidyup", "courtchange"}
SPEED_CONTROL = {"tailwind", "trickroom", "icywind", "electroweb", "thunderwave", "stringshot", "bulldoze"}

# Team roles and doubles support are adapted from PS_files/random_battles_faq.md.
# The FAQ's random set, stat spread and level-generation rules do not govern this draft.
STRATEGY = {
    "draft": (
        "Draft a coherent doubles team. Balance physical and special pressure, defensive switches, "
        "and support like Fake Out, redirection, Protect and speed control. Find a potential closer "
        "and identify hazard setters and removal. Treat hazards as situational; prefer roles that "
        "work together and address the opposing roster."
    ),
    "team_preview": (
        "Pick four with complementary roles and choose two coordinated leads. Opposing roster members "
        "are candidates; their chosen four and leads are private. Plan a safe opening against several "
        "likely leads. Identify the closer (fast attacker, priority user, or Trick Room attacker) "
        "and any hazard setting/removal relevant to this matchup."
    ),
    "moving": (
        "Plan both actions together. Preserve your best closer and useful switch-ins while key threats "
        "are still unknown; take a reliable KO or strong position when offered. Judge effective move "
        "order using priority, Tailwind, Trick Room, paralysis and boosts. Use Stealth Rock, Spikes or "
        "Sticky Web when expected switches or specific KO thresholds justify the turn; remove hazards "
        "when they threaten the remaining plan. Compare with immediate pressure, Protect, and speed "
        "control. Treat preview candidates separately from Pokémon and sets confirmed in battle."
    ),
}


def showdown_id(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


@lru_cache(maxsize=1)
def _dex() -> dict:
    return json.loads(Path(__file__).with_name("pokemon_dex.json").read_text(encoding="utf-8"))


def _records(value):
    if isinstance(value, dict):
        value = value.values()
    return [row for row in (value or ()) if isinstance(row, dict)]


def _move_ids(mon: dict) -> list[str]:
    ids = []
    for move in mon.get("moves") or ():
        name = (move.get("id") or move.get("move_id") or move.get("move")) if isinstance(move, dict) else move
        if isinstance(name, str) and name:
            ids.append(showdown_id(name))
    return ids


def _species(mon: dict) -> str:
    return showdown_id(str(mon.get("species") or mon.get("name") or ""))


def _role_summary(mon: dict) -> dict:
    moves = _move_ids(mon)
    dex = _dex()
    summary = {}
    for label, choices in (("hazards", HAZARDS), ("removal", REMOVAL), ("speed_control", SPEED_CONTROL)):
        matching = [move for move in moves if move in choices]
        if matching:
            summary[label] = matching
    priority = [move for move in moves if (info := dex["moves"].get(move)) and info[2] and info[3] > 0]
    if priority:
        summary["priority_attacks"] = priority
    if info := dex["species"].get(_species(mon)):
        summary["base_speed"] = info[1]
    return summary


def _compact(mon: dict, fields: tuple[str, ...]) -> dict:
    return {key: mon[key] for key in fields if key in mon and mon[key] not in (None, "", [], {})}


_CARD_FIELDS = ("card_id", "species", "types", "item", "ability", "moves", "base_speed")
_BATTLER = (
    "species", "current_hp_fraction", "current_hp", "max_hp", "status", "item", "ability", "types", "moves",
    "active", "fainted", "boosts", "stats", "level", "is_terastallized", "tera_type",
)
_FIELD = ("turn", "weather", "fields", "side_conditions", "opponent_side_conditions")


def _card_row(card: dict) -> list:
    facts = _dex()["species"].get(_species(card))
    return [
        card.get("card_id"), card.get("species"), card.get("types") or (facts[0] if facts else None),
        card.get("item"), card.get("ability"), _move_ids(card), facts[1] if facts else None,
    ]


def compact_choices(prompt: dict, phase: str) -> dict:
    """Keep actionable IDs and slots while dropping duplicated raw state."""
    if phase == "draft":
        return {"legal_action_ids": [action["action_id"] for action in prompt["legal_actions"]]}
    if phase != "moving" or "slots" not in prompt:
        return prompt
    slots = []
    for slot in prompt["slots"]:
        options = []
        for option in slot["options"]:
            index = option["option"]
            if option["type"] == "move":
                targets = option["targets"]
                targets = [[target["target"], target["is"]] if isinstance(target, dict) else target for target in targets]
                options.append([index, "move", option["move_id"], targets, option.get("current_pp")])
            else:
                options.append([index, option["type"], option.get("species")])
        slots.append({"slot": slot["slot"], "force_switch": slot["force_switch"], "options": options})
    compact = {
        "slots": slots,
        "move_option_fields": ["option", "type", "move_id", "legal_targets", "pp"],
        "switch_option_fields": ["option", "type", "species"],
        "instructions": (
            "Choose an option index per slot. Copy its legal target number or use null if none. "
            "Positive targets are foes; negative targets are your own side. "
            "Coordinate both actions and never assign the same reserve to both slots."
        ),
    }
    if suggestions := prompt.get("cpu_suggestions"):
        compact["cpu_suggestions"] = suggestions
        compact["instructions"] += (
            " CPU suggestions are ordered estimates from visible information. Consider the full legal menu, "
            "opposing alternatives, and your endgame plan before choosing."
        )
    return compact


class MatchKnowledge:
    """Keep confirmed information and public preview species for one match."""

    def __init__(self):
        self.preview: tuple[str, ...] = ()
        self.revealed: dict[str, dict] = {}

    def context(self, observation: dict, phase: str, *, agent_id: str, move_ids: set[str]) -> dict:
        dex = _dex()
        own = _records(observation.get("your_roster"))
        opposing = _records(observation.get("opponent_roster"))
        available = _records(observation.get("available_cards"))
        data = {}
        if phase == "draft":
            rosters = observation.get("rosters") or {}
            own = _records(rosters.get(agent_id))
            opposing = [card for key, roster in rosters.items() if key != agent_id for card in _records(roster)]
            data["card_fields"] = _CARD_FIELDS
            data["available_cards"] = list(map(_card_row, available))
            data["your_roster"] = list(map(_card_row, own))
            data["opponent_roster"] = list(map(_card_row, opposing))
        if phase == "team_preview":
            self.preview = tuple(dict.fromkeys(filter(None, map(_species, opposing))))
            data["card_fields"] = _CARD_FIELDS
            data["your_roster"] = list(map(_card_row, own))
            data["opponent_roster"] = list(map(_card_row, opposing))
            data["your_roles"] = {_species(mon): _role_summary(mon) for mon in own}
        if phase == "moving":
            own = _records(observation.get("team"))
            opposing = _records(observation.get("opponent_team"))
            shown_active = _records(observation.get("opponent_active_pokemon"))
            for mon in [*opposing, *shown_active]:
                species = _species(mon)
                if not species or mon.get("revealed") is False:
                    continue
                known = self.revealed.setdefault(species, {})
                known["moves"] = sorted(set(known.get("moves", ())) | set(_move_ids(mon)))
                known.update(_compact(mon, ("fainted",)))
                for attribute in ("ability", "item"):
                    value = mon.get(attribute)
                    if isinstance(value, str) and showdown_id(value) not in {"", "unknown", "unrevealed"}:
                        known[f"last_revealed_{attribute}"] = value
            data.update(_compact(observation, _FIELD))
            data["your_team"] = [{**_compact(mon, _BATTLER), **_role_summary(mon)} for mon in own]
            for key in ("active_pokemon", "opponent_active_pokemon"):
                # Preserve empty slots so the positions line up with legal target IDs.
                rows = observation.get(key)
                if isinstance(rows, list):
                    data[key] = [_compact(mon, _BATTLER) if isinstance(mon, dict) else None for mon in rows]
            data["opponent_reveals"] = self.revealed
            data["preview_candidates_unseen"] = [name for name in self.preview if name not in self.revealed]
        if phase == "moving":
            moves = move_ids | {move for mon in own for move in _move_ids(mon)}
            moves.update(move for info in self.revealed.values() for move in info.get("moves", ()))
            data["dex_moves_type_category_power_priority_target_accuracy"] = {
                key: dex["moves"][key] for key in sorted(moves) if key in dex["moves"]
            }
        return data
