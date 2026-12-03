"""Local Gen 9 facts and seat-scoped context for the AltruAgent doubles draft."""

from functools import lru_cache
import json
from pathlib import Path
import re

GAME_TYPE = "pokemon_vgc_doubles_draft"
HAZARDS = {"stealthrock", "spikes", "stickyweb", "toxicspikes", "stoneaxe", "ceaselessedge"}
REMOVAL = {"rapidspin", "mortalspin", "defog", "tidyup", "courtchange"}
SPEED_CONTROL = {"tailwind", "trickroom", "icywind", "electroweb", "thunderwave", "stringshot", "bulldoze"}
PROTECT_MOVES = {"protect", "detect", "spikyshield", "kingsshield", "banefulbunker", "silktrap", "burningbulwark"}
PIVOTS = {"uturn", "voltswitch", "flipturn", "partingshot", "chillyreception"}
DISRUPTION = {"fakeout", "encore", "taunt", "spore", "willowisp", "thunderwave", "disable", "imprison",
              "yawn", "wideguard", "snarl", "haze", "clearsmog", "partingshot"}
SPREAD_TARGETS = {"all", "allAdjacent", "allAdjacentFoes"}
_IMMUNE_ABILITY = {
    "levitate": "Ground", "flashfire": "Fire", "waterabsorb": "Water", "stormdrain": "Water",
    "dryskin": "Water", "voltabsorb": "Electric", "lightningrod": "Electric",
    "motordrive": "Electric", "sapsipper": "Grass", "eartheater": "Ground", "wellbakedbody": "Fire",
}

# Team roles and doubles support are adapted from PS_files/random_battles_faq.md.
# The FAQ's random set, stat spread and level-generation rules do not govern this draft.
STRATEGY = {
    "draft": (
        "Draft a coherent doubles team. Balance physical and special pressure, defensive switches, "
        "and support like Fake Out, redirection, Protect and speed control. Find a potential closer "
        "and a backup closer. Read the actual cards' levels, moves, items and abilities. Cover shared "
        "weaknesses with useful pivots or resists; prioritize a speed-control plan and answers to opposing picks. "
        "Use the draft board as a shortlist. A lower-tier or unfamiliar card can be the best pick if its actual set "
        "fills a missing role or completes a strong pairing. Pair disruption with attackers that exploit the opening."
    ),
    "team_preview": (
        "Pick four with complementary roles and choose two coordinated leads. Opposing roster members "
        "are candidates; their chosen four and leads are private. Scan all six on both sides. Check "
        "which opposing lead can score an immediate KO even after Fake Out or redirection. Use the "
        "opening risk table to compare leads. Bring a safe switch-in and an answer to likely speed control. "
        "Choose a lead pair with a specific first-turn plan, such as Fake Out plus a KO or Tailwind. Against Gholdengo, "
        "bring a Fire, Dark, or Ghost attack and preserve its user. Choose a primary and backup closer. Keep the "
        "primary in reserve if leading it exposes it to a likely check."
    ),
    "moving": (
        "Plan both actions together. Keep your closer in reserve while key checks remain; pivot to "
        "a backup closer if the matchup changes. Scout unrevealed items and moves via safe pivots and "
        "track confirmed reveals. When ahead, favor reliable KOs and keep useful reserves. When behind, "
        "take a calculated risk if safer lines leave no path to win. When a target is threatened, "
        "compare what your two moves accomplish if it stays, uses Protect, or switches into a likely "
        "reserve. If the opponent has switched out weakened Pokémon, favor an attack that also hits its likely replacement. "
        "When one ally has a strong attack and the other is exposed, keep the attack and switch the exposed ally "
        "into a resist or Intimidate user. Double-target a key threat when both hits are needed and the likely reply "
        "still leaves you a good position. If priority reliably KOs one foe, pressure the other. Check if an enemy spread "
        "attack can KO both allies this turn, and consider Protect, Wide Guard, a switch, or an earlier KO. "
        "Name the action to deny and what your partner gains. Use Fake Out only on the user's first turn after "
        "entering. Use Taunt against setup or Encore after a "
        "confirmed Protect. Check priority blockers, move order, and attack multipliers before committing. "
        "Body Press cannot hit Ghost-types, and Ground moves fail against an intact Air Balloon. Judge effective move "
        "order using priority, Tailwind, Trick Room, paralysis and boosts. Use Stealth Rock, Spikes or "
        "Sticky Web when expected switches or specific KO thresholds justify the turn; remove hazards "
        "when they threaten the remaining plan. Grassy Terrain weakens Earthquake, Bulldoze and Magnitude "
        "against grounded targets and boosts grounded users' Grass attacks. Consecutive Protect is unreliable. "
        "Compare hazards with immediate pressure, Protect, and speed "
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


def pokemon_types(mon: dict) -> tuple[str, ...]:
    tera = mon.get("tera_type")
    if mon.get("is_terastallized") and isinstance(tera, str) and tera.title() in _dex()["effectiveness"] and tera.title() != "Stellar":
        return (tera.title(),)
    facts = _dex()["species"].get(_species(mon))
    types = mon.get("types") or (facts[0] if facts else ())
    if isinstance(types, str):
        types = [types]
    return tuple(value.title() for value in types if isinstance(value, str))


def ability_id(mon: dict) -> str:
    return showdown_id(str(mon.get("ability") or ""))


def attack_multiplier(
    move_id: str, attack_type: str, defender: dict, *, attacker: dict | None = None,
) -> float | None:
    """Known type matchup, with select move-specific interactions and revealed abilities."""
    chart = _dex()["effectiveness"]
    kind = attack_type.title()
    types = pokemon_types(defender)
    if kind not in chart or not types:
        return None
    name = showdown_id(move_id)
    user_ability = ability_id(attacker or {})
    if user_ability not in {"moldbreaker", "teravolt", "turboblaze"} and _IMMUNE_ABILITY.get(ability_id(defender)) == kind:
        return 0.0
    factor = 1.0
    for defense in types:
        value = chart[kind].get(defense, 1)
        if name == "freezedry" and defense == "Water":
            value = 2
        if name == "flyingpress":
            value *= chart["Flying"].get(defense, 1)
        if kind in {"Normal", "Fighting"} and defense == "Ghost" and user_ability in {"scrappy", "mindseye"}:
            value = 1
        factor *= value
    return factor


def _role_summary(mon: dict) -> dict:
    moves = _move_ids(mon)
    dex = _dex()
    summary = {}
    for label, choices in (("hazards", HAZARDS), ("removal", REMOVAL), ("speed_control", SPEED_CONTROL),
                           ("pivot", PIVOTS), ("disruption", DISRUPTION)):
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


_CARD_FIELDS = ("card_id", "species", "types", "level", "item", "ability", "moves", "base_speed")
_BATTLER = (
    "species", "current_hp_fraction", "current_hp", "max_hp", "status", "item", "ability", "types", "moves",
    "active", "fainted", "boosts", "stats", "level", "is_terastallized", "tera_type", "last_move",
)
_FIELD = ("turn", "weather", "terrain", "fields", "side_conditions", "opponent_side_conditions")


def _card_row(card: dict) -> list:
    facts = _dex()["species"].get(_species(card))
    return [
        card.get("card_id"), card.get("species"), card.get("types") or (facts[0] if facts else None),
        card.get("level"), card.get("item"), card.get("ability"), _move_ids(card), facts[1] if facts else None,
    ]


def compact_choices(prompt: dict, phase: str) -> dict:
    """Keep actionable IDs and slots while dropping duplicated raw state."""
    if phase == "draft":
        choices = {"legal_action_ids": [action["action_id"] for action in prompt["legal_actions"]]}
        if board := prompt.get("draft_board"):
            choices["draft_board"] = board
        return choices
    if phase != "moving" or "slots" not in prompt:
        return prompt
    slots = []
    for slot in prompt["slots"]:
        options = []
        for option in slot["options"]:
            index = option["option"]
            if option["type"] == "move":
                targets = option["targets"]
                targets = [
                    [target["target"], target["is"], target.get("effectiveness")]
                    if isinstance(target, dict) else target for target in targets
                ]
                row = [index, "move", option["move_id"], targets, option.get("current_pp")]
                if "spread_matchups" in option:
                    row.append(option["spread_matchups"])
                options.append(row)
            else:
                options.append([index, option["type"], option.get("species")])
        slots.append({"slot": slot["slot"], "force_switch": slot["force_switch"], "options": options})
    compact = {
        "slots": slots,
        "move_option_fields": ["option", "type", "move_id", "legal_targets", "pp", "spread_matchups_if_any"],
        "target_fields": ["position", "pokemon", "attack_multiplier"],
        "switch_option_fields": ["option", "type", "species"],
        "instructions": (
            "Choose an option index per slot. Copy its legal target number or use null if none. "
            "Positive targets are foes; negative targets are your own side. "
            "Attack multipliers use visible types and known immunities: 0 is immune, below 1 is resisted, "
            "above 1 is super effective. A null multiplier means unknown or a status move. "
            "Spread matchup rows show affected positions; they do not require selecting a target. "
            "Coordinate both actions and never assign the same reserve to both slots."
        ),
    }
    if suggestions := prompt.get("cpu_suggestions"):
        compact["cpu_suggestions"] = suggestions
        compact["instructions"] += (
            " CPU suggestions are ordered estimates from visible information. Consider the full legal menu, "
            "opposing alternatives, and your endgame plan before choosing."
        )
    if replies := prompt.get("opponent_reply_context"):
        compact["opponent_reply_context"] = replies
        compact["instructions"] += (
            " Preview-only reserves are possible picks. A null Protect flag means its moveset is incomplete."
        )
    if recent := prompt.get("recent_protect_users"):
        compact["attempted_protect_last_turn"] = recent
    if entrants := prompt.get("newly_active"):
        compact["newly_active_since_last_decision"] = entrants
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
            rosters = observation.get("rosters")
            if isinstance(rosters, dict):
                own = _records(rosters.get(agent_id)) or own
                opposing = [card for key, roster in rosters.items() if key != agent_id for card in _records(roster)] or opposing
            data["card_fields"] = _CARD_FIELDS
            data["available_cards"] = list(map(_card_row, available))
            data["your_roster"] = list(map(_card_row, own))
            data["opponent_roster"] = list(map(_card_row, opposing))
            if len(own) > 1:
                weaknesses = {
                    kind: sum((attack_multiplier("", kind, mon) or 0) > 1 for mon in own)
                    for kind in dex["effectiveness"] if kind != "Stellar"
                }
                data["shared_weaknesses"] = {kind: count for kind, count in weaknesses.items() if count > 1}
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
