"""Fast, public-information doubles scoring for legal action pairs."""

from dataclasses import dataclass
from itertools import product

from .pokemon_strategy import (
    HAZARDS, REMOVAL, SPEED_CONTROL, SPREAD_TARGETS, _dex, _move_ids, _species,
    ability_id, attack_multiplier, pokemon_types, showdown_id,
)

_PROTECT = {"protect", "detect", "spikyshield", "kingsshield", "banefulbunker", "silktrap", "burningbulwark"}


def _hp(mon: dict) -> float:
    if not mon or mon.get("fainted"):
        return 0.0
    if isinstance(value := mon.get("current_hp_fraction"), (int, float)):
        return max(0.0, min(1.0, value))
    current, maximum = mon.get("current_hp"), mon.get("max_hp")
    if isinstance(current, (int, float)) and isinstance(maximum, (int, float)) and maximum > 0:
        return max(0.0, min(1.0, current / maximum))
    return 1.0


def _stat(mon: dict, name: str) -> float:
    stats = mon.get("stats") or {}
    facts = _dex()["species"].get(_species(mon))
    base = mon.get("base_stats") or (facts[2] if facts else {})
    # Unknown opposing investment is estimated. An observed own stat takes precedence.
    number = stats.get(name) or (base.get(name) or 80) + (75 if name == "hp" else 30)
    if name == "hp":
        maximum = mon.get("max_hp")
        return maximum if isinstance(maximum, (int, float)) and maximum > 0 else number
    stage = (mon.get("boosts") or {}).get(name) or 0
    return number * (2 + max(stage, 0)) / (2 - min(stage, 0))


def _ids(value) -> set[str]:
    return {showdown_id(key) for key in (value or ()) if isinstance(key, str)}


def _speed(mon: dict, conditions: set[str]) -> float:
    modifiers = (2 if "tailwind" in conditions else 1) * (0.5 if mon.get("status") == "par" else 1)
    scarf = str(mon.get("item") or "").lower() in {"choice scarf", "choicescarf"}
    return _stat(mon, "spe") * modifiers * (1.5 if scarf else 1)


def _damage(user: dict, foe: dict, move: list, spread: bool, weather: str, move_id: str = "") -> float:
    if not _hp(user) or not _hp(foe):
        return 0.0
    kind, category, power, _, _, accuracy = move
    if not power:
        return 0.0
    multiplier = attack_multiplier(move_id, kind, foe, attacker=user)
    physical = category == "Physical"
    offense, defense = ("atk", "def") if physical else ("spa", "spd")
    level = user.get("level") or 50
    base = (((2 * level / 5 + 2) * power * _stat(user, offense) / _stat(foe, defense)) / 50 + 2)
    stab = 1.5 if kind in pokemon_types(user) else 1.0
    burn = 0.5 if physical and user.get("status") == "brn" and ability_id(user) != "guts" else 1.0
    weather_effect = 1.0
    if kind in {"Fire", "Water"} and weather in {"raindance", "sunnyday", "primordialsea", "desolateland"}:
        favors_water = weather in {"raindance", "primordialsea"}
        weather_effect = 1.5 if (kind == "Water") == favors_water else 0.5
    expected_accuracy = float(accuracy) / 100 if type(accuracy) in {int, float} else 1.0
    return base / _stat(foe, "hp") * (1 if multiplier is None else multiplier) * stab * burn * weather_effect * expected_accuracy * (0.69 if spread else 0.92)


@dataclass(frozen=True)
class Option:
    index: int
    target: int | None
    move: str
    switch: str
    incoming: dict
    hits: tuple[float, float]
    priority: int = 0
    utility: float = 0.0

    def payload(self) -> dict:
        return {"option": self.index, "target": self.target}


class TurnScore:
    def __init__(self, view: dict):
        self.own = [mon or {} for mon in view["active_pokemon"]]
        self.foes = [mon or {} for mon in view["opponent_active_pokemon"]]
        team = view.get("team") or ()
        self.team = {_species(mon): mon for mon in (team.values() if isinstance(team, dict) else team) if isinstance(mon, dict)}
        self.field = _ids(view.get("fields"))
        self.own_conditions = _ids(view.get("side_conditions"))
        self.foe_conditions = _ids(view.get("opponent_side_conditions"))
        self.weather = showdown_id(str(view.get("weather") or ""))
        self.turn = view.get("turn")
        self.moves = _dex()["moves"]

    def options(self, slot: dict, seat: int) -> list[Option]:
        choices = []
        user = self.own[seat]
        for index, option in enumerate(slot["options"]):
            if option["type"] != "move":
                switch = option.get("species") if option["type"] == "switch" else ""
                incoming = self.team.get(showdown_id(switch), {}) if switch else user
                choices.append(Option(index, None, option["type"], switch, incoming, (0, 0), utility=-0.18 if switch and _hp(user) else 0))
                continue
            name = showdown_id(option["move_id"])
            move = self.moves.get(name)
            if not move:
                move = [str(option.get("move_type") or "").title(), option.get("category"), option.get("base_power") or 0,
                        option.get("priority") or 0, None, option.get("accuracy", True)]
            _, category, power, priority, target_kind, _ = move
            spread = target_kind in SPREAD_TARGETS
            for target in option.get("targets") or [None]:
                damage = tuple(
                    _damage(user, foe, move, spread and sum(bool(_hp(mon)) for mon in self.foes) > 1, self.weather, name)
                    if spread or target == i + 1 else 0.0 for i, foe in enumerate(self.foes)
                )
                utility = self.support_value(name, target, user) if category == "Status" or name == "fakeout" else 0.0
                if power and target and target > 0 and attack_multiplier(name, move[0], self.foes[target - 1], attacker=user) == 0:
                    utility -= 0.6
                if name == "fakeout" and self.turn != 1 and user.get("active_turns") != 1:
                    damage = (0, 0)
                    utility -= 0.5
                if name == "pollenpuff" and target is not None and target < 0:
                    ally = self.own[-target - 1]
                    utility += 0.7 * min(0.5, 1 - _hp(ally))
                elif power and (target is not None and target < 0 or target_kind in {"all", "allAdjacent"}):
                    ally = self.own[-target - 1] if target is not None and target < 0 else self.own[1 - seat]
                    utility -= 1.2 * min(_hp(ally), _damage(user, ally, move, spread, self.weather, name))
                choices.append(Option(index, target, name, "", user, damage, priority, utility))
        return choices

    def support_value(self, name: str, target: int | None, user: dict) -> float:
        if name in _PROTECT:
            return -0.14  # survival is scored separately
        if name == "fakeout":
            return 0.25 if target and target > 0 and attack_multiplier(name, "Normal", self.foes[target - 1], attacker=user) else 0
        if name in HAZARDS:
            return 0.15 if self.turn in {1, 2} and name not in self.foe_conditions else -0.25
        if name in REMOVAL:
            return 0.21 if self.own_conditions & HAZARDS else -0.2
        if name in SPEED_CONTROL:
            us = max(_speed(mon, self.own_conditions) for mon in self.own)
            them = max(_speed(mon, self.foe_conditions) for mon in self.foes)
            already = name in self.own_conditions or name in self.field
            return 0.41 if them > us and not already else -0.15
        if name in {"spore", "willowisp", "taunt"} and target and target > 0:
            foe = self.foes[target - 1]
            immune = name == "spore" and "Grass" in pokemon_types(foe) or name == "willowisp" and "Fire" in pokemon_types(foe)
            return 0.44 if _hp(foe) and not immune and not foe.get("status") else -0.25
        return -0.11

    def threaten(self, position: int, pair: tuple[Option, Option]) -> tuple[float, float]:
        foe = self.foes[position]
        if not _hp(foe):
            return 0.0, 0.0
        known = [(name, self.moves[name]) for name in _move_ids(foe) if name in self.moves]
        priors = [("", [kind, category, 80, 0, None, True]) for kind in pokemon_types(foe) for category in ("Physical", "Special")]
        moves = known if len(known) == 4 else [*known, *priors]
        return tuple(max(
            (_damage(foe, order.incoming, move, move[4] in SPREAD_TARGETS, self.weather, name) for name, move in moves), default=0.0
        ) for order in pair)

    def score(self, pair: tuple[Option, Option], threats: tuple) -> float:
        score = sum(order.utility for order in pair)
        own_hp = tuple(_hp(order.incoming) for order in pair)
        for i, foe in enumerate(self.foes):
            remaining = _hp(foe)
            damage = sum(order.hits[i] for order in pair)
            early = sum(
                order.hits[i] for order in pair
                if (order.priority, self.speed_order(order.incoming, self.own_conditions))
                > (0, self.speed_order(foe, self.foe_conditions))
            )
            score += min(damage, remaining) + (0.65 if remaining > 0 and damage >= remaining else 0)
            foe_can_act = 0.28 if early >= remaining > 0 else 1.0
            if any(order.move == "fakeout" and order.hits[i] > 0 for order in pair):
                foe_can_act *= 0.5
            losses = []
            for j, order in enumerate(pair):
                damage_taken = threats[i][j] * (0.08 if order.move in _PROTECT else 1.0)
                losses.append(min(damage_taken, own_hp[j]) + (0.3 if damage_taken >= own_hp[j] > 0 else 0))
            # Mix the most punishing target with the alternative to account for uncertain targeting.
            score -= foe_can_act * (0.72 * max(losses) + 0.19 * min(losses))
        if pair[0].move == pair[1].move and pair[0].move in SPEED_CONTROL | HAZARDS:
            score -= 0.55
        return score

    def speed_order(self, mon: dict, conditions: set[str]) -> float:
        return _speed(mon, conditions) * (-1 if "trickroom" in self.field else 1)


def rank_pairs(view: dict, slots: list[dict], *, count: int = 3) -> list[dict]:
    if len(slots) != 2 or any(
        not isinstance(view.get(key), list) or len(view[key]) != 2
        or any(mon is not None and not isinstance(mon, dict) for mon in view[key])
        for key in ("active_pokemon", "opponent_active_pokemon")
    ):
        return []
    turn = TurnScore(view)
    menu = [turn.options(slot, index) for index, slot in enumerate(slots)]
    scored = []
    threats = {}
    for left, right in product(*menu):
        if (left.switch and left.switch == right.switch) or left.move == right.move == "pass":
            continue
        pair = left, right
        matchup = (left.switch, right.switch)
        if matchup not in threats:
            threats[matchup] = (turn.threaten(0, pair), turn.threaten(1, pair))
        scored.append((turn.score(pair, threats[matchup]), pair))
    return [
        {"slot_0": pair[0].payload(), "slot_1": pair[1].payload()}
        for _, pair in sorted(scored, key=lambda item: item[0], reverse=True)[:count]
    ]


def preview_matchups(observation: dict, legal_roster: list[str]) -> dict | None:
    """Summarize the strongest visible attacks in each Team Preview matchup."""
    roster = observation.get("your_roster") or ()
    foes = observation.get("opponent_roster") or ()
    if not isinstance(roster, list) or not isinstance(foes, list) or not foes:
        return None
    by_species = {_species(mon): mon for mon in roster if isinstance(mon, dict)}
    choices = {slot: by_species[showdown_id(slot)] for slot in legal_roster if showdown_id(slot) in by_species}
    foes = [foe for foe in foes if isinstance(foe, dict) and pokemon_types(foe)]
    if not choices or not foes:
        return None
    moves = _dex()["moves"]

    def strongest(attacker: dict, defender: dict) -> list | None:
        options = [(name, moves[name]) for name in _move_ids(attacker) if name in moves and moves[name][2]]
        hits = [(_damage(attacker, defender, move, move[4] in SPREAD_TARGETS, "", name), name)
                for name, move in options]
        if not hits:
            return None
        damage, name = max(hits)
        return [name, min(150, round(100 * damage))]

    return {
        "opponents_in_column_order": [_species(foe) for foe in foes],
        "cell_fields": ["our_best_known_hit", "their_best_known_hit"],
        "hit_fields": ["move", "estimated_damage_percent_before_field_effects"],
        "rows": {
            identifier: [[strongest(mon, foe), strongest(foe, mon)] for foe in foes]
            for identifier, mon in choices.items()
        },
    }
