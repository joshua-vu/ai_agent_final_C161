"""Structured-action adapters for Pokémon's templates.

GameAPI offers Pokémon Team Preview and doubles turns as ONE legal action
whose ``input["action"]`` describes what to fill in (Agent_ACP gameapi
``pokemon_adapter/teampreview_mapper.py`` ``teampreview_action_schema`` and
``pokemon_adapter/doubles_action_mapper.py`` ``build_doubles_legal_actions``).
These adapters turn each template into a ``Choice``: the model picks from
the template's own options (roster species; per-slot option indices and
legal targets), and ``build`` enforces the rules GameAPI would otherwise
reject — the model never writes the payload itself.

Draft picks need nothing here: they're ordinary legal actions, handled by
the generic path. Fallbacks are ``examples/smoke_agent.py``'s deterministic
choice, which also validates the template before any model call.
"""

from __future__ import annotations

from altruagent import GameState, LegalAction
from examples import smoke_agent

from .base import Choice, InvalidChoice, object_schema
from .pokemon_strategy import SPREAD_TARGETS, _dex, _species, attack_multiplier, showdown_id
from .pokemon_tactics import preview_matchups, protect_known, rank_pairs, switch_candidates


def lineup_choice(action: LegalAction, state: GameState) -> Choice:
    fallback = smoke_agent.choose_action(state, None)  # validates the template
    template = action.input["action"]
    roster = list(dict.fromkeys(template["roster"]))
    species = {"type": "array", "items": {"type": "string", "enum": roster}}

    def build(answer: dict) -> dict:
        bring, leads = answer.get("bring"), answer.get("leads")
        if not isinstance(bring, list) or len(bring) != 4 or len(set(bring)) != 4 or not set(bring) <= set(roster):
            raise InvalidChoice(f"bring must be 4 different species from the roster {roster}, got {bring!r}")
        if not isinstance(leads, list) or len(leads) != 2 or len(set(leads)) != 2 or not set(leads) <= set(bring):
            raise InvalidChoice(f"leads must be 2 different species from bring {bring}, got {leads!r}")
        return {"type": "select_lineup", "bring": list(bring), "leads": list(leads)}

    prompt = {"roster": roster, "instructions": template.get("instructions")}
    observation = state.raw.get("observation")
    if isinstance(observation, dict) and (matchups := preview_matchups(observation, roster)):
        prompt["preview_matchups"] = matchups
        ratings = matchups["opening"].get("risk_by_lead_pair", [])
        current = next((row for row in ratings if set(row["leads"]) == set(fallback["leads"])), None)
        if current and current["plausible_double_ko_against"]:
            safer = next((row for row in ratings if set(row["leads"]) <= set(fallback["bring"])), None)
            if safer and safer["estimated_opening_risk"] < current["estimated_opening_risk"]:
                fallback = build({**fallback, "leads": safer["leads"]})

    return Choice(
        kind="select_lineup",
        prompt=prompt,
        schema=object_schema({"bring": species, "leads": species}),
        build=build,
        fallback=lambda: fallback,
    )


# How each legal target is spelled out to the model. In real play a model
# reading only the raw ints (-2/-1 own side, 1/2 opponent) attacked its own
# ally repeatedly, believing -1 was a foe. GameAPI names every target for the
# acting slot (`target_options`), so the model reads who it is, not a number.
_TARGET_SIDE = {
    "self": "SELF {species} — this Pokémon itself",
    "ally": "ALLY {species} — your OTHER active Pokémon (legal, but it hits your own side)",
    "opponent": "OPPONENT {species}",
    "none": "no target needed (self, field or spread move)",
}

TARGET_GUIDE = (
    "Each move lists its legal targets with who they are: SELF is the Pokémon "
    "using the move, ALLY is your other active Pokémon, OPPONENT is a foe. "
    "Answer with the target's integer exactly as listed next to it. Targeting "
    "your ALLY or SELF is allowed but affects your own side, so only do it on "
    "purpose. In reasoning_summary, name the target as listed (e.g. "
    "'OPPONENT cresselia')."
)


def _describe_target(target_option: dict) -> str:
    template = _TARGET_SIDE.get(target_option.get("side"), "target {target}")
    species = target_option.get("species") or "(empty position)"
    return template.format(species=species, target=target_option.get("target"))


def _active_at(observation: dict, position: int) -> dict:
    key = "opponent_active_pokemon" if position > 0 else "active_pokemon"
    rows = observation.get(key)
    index = abs(position) - 1
    if position and isinstance(rows, list) and index < len(rows) and isinstance(rows[index], dict):
        return rows[index]
    return {}


def _prompt_option(option: dict, observation: dict, slot: int) -> dict:
    """Add matchup facts to the prompt without changing the legal target IDs."""
    if option.get("type") != "move":
        return option
    move_id = option["move_id"]
    facts = _dex()["moves"].get(showdown_id(move_id))
    category = facts[1] if facts else option.get("category")
    attack_type = (facts[0] if facts else option.get("move_type")) if category in {"Physical", "Special"} else None
    attacker = _active_at(observation, -slot - 1)

    def matchup(position: int, target_option: dict) -> dict:
        active = _active_at(observation, position)
        defender = {"species": target_option.get("species"), **active}
        described = {**target_option, "species": defender.get("species")}
        result = {"target": position, "is": _describe_target(described)}
        heals_ally = showdown_id(move_id) == "pollenpuff" and position < 0
        if attack_type and position and not heals_ally and (value := attack_multiplier(move_id, attack_type, defender, attacker=attacker)) is not None:
            result["effectiveness"] = value
        return result

    shown = {k: v for k, v in option.items() if k not in ("targets", "target_options")}
    metadata = {row.get("target"): row for row in option.get("target_options") or () if isinstance(row, dict)}
    shown["targets"] = []
    for position in option.get("targets") or ():
        target = metadata.get(position)
        if target is None and _active_at(observation, position):
            side = "opponent" if position > 0 else ("self" if position == -slot - 1 else "ally")
            target = {"target": position, "side": side}
        shown["targets"].append(matchup(position, target) if target is not None else position)

    if attack_type and facts and facts[4] in SPREAD_TARGETS:
        positions = (1, 2) if facts[4] == "allAdjacentFoes" else (1, 2, slot - 2)
        affected = [
            matchup(position, {"target": position, "side": "opponent" if position > 0 else "ally"})
            for position in positions
            if (mon := _active_at(observation, position)) and not mon.get("fainted")
        ]
        if affected:
            shown["spread_matchups"] = [[row["target"], row["is"], row.get("effectiveness")] for row in affected]
    return shown


def doubles_choice(
    action: LegalAction, state: GameState, *, opponent_preview: tuple[str, ...] = (),
    recent_protect: frozenset[str] = frozenset(), newly_active: frozenset[str] = frozenset(),
    weakened_switches: int = 0,
) -> Choice:
    fallback = smoke_agent.choose_action(state, None)  # validates the template
    template = action.input["action"]
    slots = sorted(template["slots"], key=lambda slot: slot.get("slot", 0))
    options = [slot["options"] for slot in slots]
    slot_schema = object_schema(
        {"option": {"type": "integer"}, "target": {"type": ["integer", "null"]}}, reasoning=False
    )

    def build_slot(number: int, answer: object) -> dict:
        if not isinstance(answer, dict):
            raise InvalidChoice(f"slot_{number} must be an object with option and target")
        index, target = answer.get("option"), answer.get("target")
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(options[number]):
            raise InvalidChoice(f"slot_{number}.option must be an index 0..{len(options[number]) - 1}, got {index!r}")
        option = options[number][index]
        if option["type"] == "pass":
            return {"type": "pass"}
        if option["type"] == "switch":
            return {"type": "switch", "species": option["species"]}
        choice = {"type": "move", "move_id": option["move_id"]}
        targets = option.get("targets") or []
        if targets:
            if isinstance(target, bool) or target not in targets:
                raise InvalidChoice(
                    f"slot_{number}: target {target!r} is not legal for {option['move_id']}; choose one of {targets}"
                )
            choice["target"] = target
        return choice

    def build(answer: dict) -> dict:
        slot_0, slot_1 = build_slot(0, answer.get("slot_0")), build_slot(1, answer.get("slot_1"))
        if slot_0["type"] == slot_1["type"] == "switch" and slot_0["species"] == slot_1["species"]:
            raise InvalidChoice(f"both slots cannot switch in the same Pokémon ({slot_0['species']})")
        if slot_0["type"] == slot_1["type"] == "pass" and not all(
            all(option["type"] == "pass" for option in slot_options) for slot_options in options
        ):
            raise InvalidChoice("both slots cannot pass while a move or switch is available")
        return {"type": "doubles_turn", "slot_0": slot_0, "slot_1": slot_1}

    ranked = []
    replies = {}
    observation = state.raw.get("observation")
    if isinstance(observation, dict):
        try:
            ranked = rank_pairs(observation, slots, opponent_preview=opponent_preview,
                                recent_protect=recent_protect, newly_active=newly_active,
                                weakened_switches=weakened_switches)
            if ranked:
                fallback = build(ranked[0])
                replies = {
                    "possible_reserves": [
                        {"species": _species(mon), "preview_only": bool(mon.get("preview_only"))}
                        for mon in switch_candidates(observation, opponent_preview)
                    ],
                    "protect_observed_by_opponent_position": [
                        protect_known(mon) if isinstance(mon, dict) else None
                        for mon in observation.get("opponent_active_pokemon") or ()
                    ],
                }
                if weakened_switches:
                    replies["observed_low_hp_switches"] = weakened_switches
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, ZeroDivisionError):
            # Older or partial observations can still use the validated template fallback.
            ranked = []

    return Choice(
        kind="doubles_turn",
        prompt={
            "slots": [
                {
                    "slot": number,
                    "active": slot.get("active"),
                    "force_switch": slot.get("force_switch"),
                    "options": [
                        {"option": index, **_prompt_option(option, observation if isinstance(observation, dict) else {}, number)}
                        for index, option in enumerate(slot["options"])
                    ],
                }
                for number, slot in enumerate(slots)
            ],
            "target_legend": template.get("target_legend"),
            "cpu_suggestions": ranked,
            "opponent_reply_context": replies,
            "recent_protect_users": sorted(recent_protect),
            "newly_active": sorted(newly_active),
            "instructions": (
                "For each of slot_0 and slot_1, pick one option index from that slot's options. "
                "For a move whose targets list is non-empty, target must be one of those integers; "
                "otherwise target is null. Both slots cannot switch into the same Pokémon. "
                f"{TARGET_GUIDE} "
                f"Server instructions: {template.get('instructions')}"
            ),
        },
        schema=object_schema({"slot_0": slot_schema, "slot_1": slot_schema}),
        build=build,
        fallback=lambda: fallback,
    )


ADAPTERS = {
    "select_lineup": lineup_choice,
    "doubles_turn": doubles_choice,
}
