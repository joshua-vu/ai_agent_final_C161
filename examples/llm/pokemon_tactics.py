"""Fast, public-information doubles scoring for legal action pairs."""

from dataclasses import dataclass
from itertools import combinations, product

from .pokemon_strategy import (
    DISRUPTION, HAZARDS, PROTECT_MOVES, REMOVAL, SPEED_CONTROL, SPREAD_TARGETS, _dex, _move_ids, _records, _species,
    ability_id, attack_multiplier, pokemon_types, showdown_id,
)

_BREAKS_PROTECT = {"feint", "hyperspacefury", "hyperspacehole", "phantomforce", "shadowforce"}
_GRASSY_WEAKENED = {"earthquake", "bulldoze", "magnitude"}
_BLOCKS_PRIORITY = {"armortail", "dazzling", "queenlymajesty"}
_BLOCKS_INTIMIDATE = {"clearbody", "whitesmoke", "fullmetalbody", "hypercutter", "innerfocus", "oblivious",
                      "owntempo", "scrappy"}
_TAUNT_TARGETS = SPEED_CONTROL | DISRUPTION | {"swordsdance", "nastyplot", "dragondance", "calmmind",
                                             "bulkup", "recover", "roost", "followme", "ragepowder"}


def switch_candidates(view: dict, preview: tuple[str, ...]) -> list[dict]:
    """Find healthy reserves and possible preview picks using only the seat's view."""
    active = {_species(mon) for mon in _records(view.get("opponent_active_pokemon"))}
    seen = {name: mon for mon in _records(view.get("opponent_team")) if mon.get("revealed") is not False
            and (name := _species(mon))}
    brought = active | seen.keys()
    reserves = [mon for name, mon in seen.items() if name not in active and not mon.get("active") and _hp(mon)]
    if len(brought) < 4:
        reserves.extend({"species": name, "preview_only": True} for name in preview if name not in brought)
    return reserves


def protect_known(mon: dict) -> bool | None:
    moves = _move_ids(mon)
    return True if PROTECT_MOVES.intersection(moves) else (False if len(set(moves)) >= 4 else None)


def _hp(mon: dict) -> float:
    if not mon or mon.get("fainted"):
        return 0.0
    if isinstance(value := mon.get("current_hp_fraction"), (int, float)):
        return max(0.0, min(1.0, value))
    current, maximum = mon.get("current_hp"), mon.get("max_hp")
    if isinstance(current, (int, float)) and isinstance(maximum, (int, float)) and maximum > 0:
        return max(0.0, min(1.0, current / maximum))
    return 1.0


class OpponentPivots:
    """Count observed turns where a weakened foe left the field alive."""

    def __init__(self):
        self.turn: int | None = None
        self.active: dict[str, float] = {}
        self.weakened_switches = 0

    def observe(self, view: dict) -> int:
        turn = view.get("turn")
        if type(turn) is not int or not isinstance(view.get("opponent_active_pokemon"), list):
            return self.weakened_switches
        active = {_species(mon): _hp(mon) for mon in _records(view["opponent_active_pokemon"]) if _species(mon)}
        if self.turn == turn - 1:
            living_reserves = {_species(mon) for mon in _records(view.get("opponent_team"))
                               if mon.get("revealed") is not False and _hp(mon) and not mon.get("active")}
            self.weakened_switches += sum(
                0 < hp <= 0.45 and name not in active and name in living_reserves for name, hp in self.active.items()
            )
        self.turn, self.active = turn, active
        return self.weakened_switches


def _intimidated(mon: dict, entries: int) -> dict:
    ability = ability_id(mon)
    if (not entries or ability in _BLOCKS_INTIMIDATE
            or showdown_id(str(mon.get("item") or "")) == "clearamulet"):
        return mon
    shifts = dict(mon.get("boosts") or {})
    for _ in range(entries):
        attack = shifts.get("atk", 0)
        if ability in {"contrary", "guarddog"}:
            shifts["atk"] = min(6, attack + 1)
        elif attack > -6:
            shifts["atk"] = attack - 1
            if ability == "defiant":
                shifts["atk"] = min(6, attack + 1)
            elif ability == "competitive":
                shifts["spa"] = min(6, shifts.get("spa", 0) + 2)
    return {**mon, "boosts": shifts}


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
    speed = _stat(mon, "spe")
    if not (mon.get("stats") or {}).get("spe") and isinstance(mon.get("evs"), dict):
        dex_stats = _dex()["species"].get(_species(mon))
        if dex_stats:
            nature = showdown_id(str(mon.get("nature") or ""))
            nature_effect = 1.1 if nature in {"timid", "jolly", "hasty", "naive"} else (
                0.9 if nature in {"brave", "relaxed", "quiet", "sassy"} else 1
            )
            iv = (mon.get("ivs") or {}).get("spe", 31)
            ev = mon["evs"].get("spe", 0)
            speed = int(((2 * dex_stats[1] + iv + ev // 4) * (mon.get("level") or 50) // 100 + 5) * nature_effect)
    modifiers = (2 if "tailwind" in conditions else 1) * (0.5 if mon.get("status") == "par" else 1)
    scarf = str(mon.get("item") or "").lower() in {"choice scarf", "choicescarf"}
    return speed * modifiers * (1.5 if scarf else 1)


def _grounded(mon: dict) -> bool:
    if isinstance(mon.get("grounded"), bool):
        return mon["grounded"]
    item = showdown_id(str(mon.get("item") or ""))
    return item == "ironball" or (
        "Flying" not in pokemon_types(mon) and ability_id(mon) != "levitate" and item != "airballoon"
    )


def _flinchable(mon: dict) -> bool:
    return (ability_id(mon) not in {"innerfocus", "shielddust"}
            and showdown_id(str(mon.get("item") or "")) != "covertcloak")


def grassy_terrain_factor(move_id: str, attack_type: str, user: dict, foe: dict) -> float:
    if move_id in _GRASSY_WEAKENED and _grounded(foe):
        return 0.5
    return 1.3 if attack_type == "Grass" and _grounded(user) else 1.0


def _damage(user: dict, foe: dict, move: list, spread: bool, weather: str, move_id: str = "",
            *, grassy: bool = False) -> float:
    if not _hp(user) or not _hp(foe):
        return 0.0
    kind, category, power, _, _, accuracy = move
    if not power:
        return 0.0
    multiplier = attack_multiplier(move_id, kind, foe, attacker=user)
    physical = category == "Physical"
    offense, defense = ("atk", "def") if physical else ("spa", "spd")
    if move_id == "bodypress":
        offense = "def"
    level = user.get("level") or 50
    if grassy:
        power *= grassy_terrain_factor(move_id, kind, user, foe)
    attack_stat, defense_stat = _stat(user, offense), _stat(foe, defense)
    guaranteed_crit = move_id in _dex().get("guaranteed_critical", ())
    if guaranteed_crit:
        if (user.get("boosts") or {}).get(offense, 0) < 0:
            attack_stat = _stat({**user, "boosts": {}}, offense)
        if (foe.get("boosts") or {}).get(defense, 0) > 0:
            defense_stat = _stat({**foe, "boosts": {}}, defense)
    base = (((2 * level / 5 + 2) * power * attack_stat / defense_stat) / 50 + 2)
    hit_count = _dex().get("multi_hit", {}).get(move_id, 1)
    if isinstance(hit_count, list):
        hit_count = 3.1 if hit_count == [2, 5] else sum(hit_count) / len(hit_count)
    critical = 1.5 if guaranteed_crit else 1
    stab = 1.5 if kind in pokemon_types(user) else 1.0
    burn = 0.5 if physical and user.get("status") == "brn" and ability_id(user) != "guts" else 1.0
    weather_effect = 1.0
    if kind in {"Fire", "Water"} and weather in {"raindance", "sunnyday", "primordialsea", "desolateland"}:
        favors_water = weather in {"raindance", "primordialsea"}
        weather_effect = 1.5 if (kind == "Water") == favors_water else 0.5
    expected_accuracy = float(accuracy) / 100 if type(accuracy) in {int, float} else 1.0
    return base / _stat(foe, "hp") * (1 if multiplier is None else multiplier) * stab * burn * weather_effect * expected_accuracy * hit_count * critical * (0.69 if spread else 0.92)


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
    reserve_hits: tuple[float, ...] = ()
    protect_success: float = 0.0
    flinch: bool = False

    def payload(self) -> dict:
        return {"option": self.index, "target": self.target}


class TurnScore:
    def __init__(self, view: dict, reserves: list[dict], recent_protect: frozenset[str],
                 newly_active: frozenset[str] = frozenset(), weakened_switches: int = 0):
        self.own = [mon or {} for mon in view["active_pokemon"]]
        self.foes = [mon or {} for mon in view["opponent_active_pokemon"]]
        team = view.get("team") or ()
        self.team = {_species(mon): mon for mon in (team.values() if isinstance(team, dict) else team) if isinstance(mon, dict)}
        self.field = _ids(view.get("fields"))
        self.field.add(showdown_id(str(view.get("terrain") or "")))
        self.grassy = "grassyterrain" in self.field
        self.own_conditions = _ids(view.get("side_conditions"))
        self.foe_conditions = _ids(view.get("opponent_side_conditions"))
        self.weather = showdown_id(str(view.get("weather") or ""))
        self.turn = view.get("turn")
        self.moves = _dex()["moves"]
        self.reserves = reserves
        self.protect = [protect_known(mon) for mon in self.foes]
        self.recent_protect = recent_protect
        self.newly_active = newly_active
        self.weakened_switches = weakened_switches

    def blocks_priority(self, foe: dict) -> bool:
        return (any(_hp(mon) and ability_id(mon) in _BLOCKS_PRIORITY for mon in self.foes)
                or "psychicterrain" in self.field and _grounded(foe))

    def options(self, slot: dict, seat: int) -> list[Option]:
        choices = []
        user = self.own[seat]
        stall = user.get("protect_stall_counter")
        if not isinstance(stall, int) or isinstance(stall, bool):
            stall = 3 if _species(user) in self.recent_protect else 1
        protection = 1 / max(stall, 1)
        first_active_turn = user.get("active_turns", int(self.turn == 1 or _species(user) in self.newly_active)) == 1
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
                    _damage(user, foe, move, spread and sum(bool(_hp(mon)) for mon in self.foes) > 1,
                            self.weather, name, grassy=self.grassy)
                    if spread or target == i + 1 else 0.0 for i, foe in enumerate(self.foes)
                )
                utility = self.support_value(name, target, user) if category == "Status" else 0.0
                foe = self.foes[target - 1] if target in {1, 2} else None
                if power and foe is not None and attack_multiplier(name, move[0], foe, attacker=user) == 0:
                    utility -= 0.6
                if (power and priority > 0 and foe is not None and self.blocks_priority(foe)
                        or name == "fakeout" and not first_active_turn):
                    damage = (0, 0)
                    utility -= 0.5
                flinch = name == "fakeout" and foe is not None and damage[target - 1] > 0 and _flinchable(foe)
                if name == "pollenpuff" and target is not None and target < 0:
                    ally = self.own[-target - 1]
                    utility += 0.7 * min(0.5, 1 - _hp(ally))
                elif power and (target is not None and target < 0 or target_kind in {"all", "allAdjacent"}):
                    ally = self.own[-target - 1] if target is not None and target < 0 else self.own[1 - seat]
                    utility -= 1.2 * min(_hp(ally), _damage(user, ally, move, spread, self.weather, name, grassy=self.grassy))
                reserve_hits = ()
                if (spread or target in {1, 2}) and power and (name != "fakeout" or first_active_turn):
                    reserve_hits = tuple(
                        _damage(_intimidated(user, int(ability_id(reserve) == "intimidate")), reserve, move,
                                spread and sum(bool(_hp(mon)) for mon in self.foes) > 1,
                                self.weather, name, grassy=self.grassy)
                        for reserve in self.reserves
                    )
                protect_success = protection if name in PROTECT_MOVES else 0.0
                if 0 < protect_success < 1:
                    utility -= 0.22 * (1 - protect_success)
                choices.append(Option(index, target, name, "", user, damage, priority, utility, reserve_hits,
                                      protect_success, flinch))
        return choices

    def support_value(self, name: str, target: int | None, user: dict) -> float:
        if name in PROTECT_MOVES:
            return -0.14  # survival is scored separately
        if name == "wideguard":
            return -0.14  # weigh visible spread threats when scoring both actions
        if name in HAZARDS:
            return 0.15 if self.turn in {1, 2} and name not in self.foe_conditions else -0.25
        if name in REMOVAL:
            return 0.21 if self.own_conditions & HAZARDS else -0.2
        if name in SPEED_CONTROL:
            us = max(_speed(mon, self.own_conditions) for mon in self.own)
            them = max(_speed(mon, self.foe_conditions) for mon in self.foes)
            already = name in self.own_conditions or name in self.field
            return 0.41 if them > us and not already else -0.15
        if name in {"taunt", "encore"} and target in {1, 2}:
            foe = self.foes[target - 1]
            prankster = ability_id(user) == "prankster"
            if not _hp(foe) or ability_id(foe) == "goodasgold" or any(
                _hp(mon) and ability_id(mon) == "aromaveil" for mon in self.foes
            ) or (
                prankster and ("Dark" in pokemon_types(foe) or self.blocks_priority(foe))
            ):
                return -0.3
            faster = prankster or self.speed_order(user, self.own_conditions) > self.speed_order(foe, self.foe_conditions)
            if name == "taunt":
                known = {name for name in set(_move_ids(foe)) & _TAUNT_TARGETS if self.moves[name][1] == "Status"}
                slow_setup = known & {"trickroom"}
                return 0.29 if (slow_setup or faster and known) and ability_id(foe) != "oblivious" else -0.19
            last = showdown_id(str(foe.get("last_move") or ""))
            return 0.37 if faster and last in self.moves and self.moves[last][1] == "Status" else -0.23
        if name in {"spore", "willowisp"} and target in {1, 2}:
            foe = self.foes[target - 1]
            immune = name == "spore" and "Grass" in pokemon_types(foe) or name == "willowisp" and "Fire" in pokemon_types(foe)
            return 0.44 if _hp(foe) and not immune and not foe.get("status") else -0.25
        return -0.11

    def threaten(self, position: int, pair: tuple[Option, Option], *, guard: bool = False) -> tuple[float, float]:
        foe = self.foes[position]
        if not _hp(foe):
            return 0.0, 0.0
        foe = _intimidated(foe, sum(bool(order.switch) and ability_id(order.incoming) == "intimidate" for order in pair))
        known = [(name, self.moves[name]) for name in _move_ids(foe) if name in self.moves]
        priors = [("", [kind, category, 80, 0, None, True]) for kind in pokemon_types(foe) for category in ("Physical", "Special")]
        moves = known if len(known) == 4 else [*known, *priors]
        return tuple(max(
            (_damage(foe, order.incoming, move, move[4] in SPREAD_TARGETS, self.weather, name, grassy=self.grassy)
             for name, move in moves if not guard or move[4] not in SPREAD_TARGETS), default=0.0
        ) for order in pair)

    def score(self, pair: tuple[Option, Option], threats: tuple) -> float:
        score = sum(order.utility for order in pair)
        own_hp = tuple(_hp(order.incoming) for order in pair)
        for j, order in enumerate(pair):
            # Preserve a weakened reserve when the incoming slot can absorb both
            # estimated hits and its partner can still threaten meaningful damage.
            outgoing_hp = _hp(self.own[j])
            if (order.switch and 0 < outgoing_hp <= 0.5 and outgoing_hp < own_hp[j]
                    and sum(row[j] for row in threats) < 0.75 * own_hp[j]
                    and max(pair[1 - j].hits) >= 0.5):
                score += 0.55 * (1 - outgoing_hp)
        for i, foe in enumerate(self.foes):
            remaining = _hp(foe)
            damage = sum(order.hits[i] for order in pair)
            early = sum(
                order.hits[i] for order in pair
                if (order.priority, self.speed_order(order.incoming, self.own_conditions))
                > (0, self.speed_order(foe, self.foe_conditions))
            )
            hit_value = self.hit_value(damage, remaining)
            foe_can_act = 0.28 if early >= remaining > 0 else 1.0
            if any(order.flinch and order.target == i + 1 for order in pair):
                foe_can_act *= 0.15
            losses = []
            for j, order in enumerate(pair):
                damage_taken = threats[i][j] * (1 - 0.92 * order.protect_success)
                losses.append(min(damage_taken, own_hp[j]) + (0.3 if damage_taken >= own_hp[j] > 0 else 0))
            # Mix the most punishing target with the alternative to account for uncertain targeting.
            losses_if_stays = foe_can_act * (0.72 * max(losses) + 0.19 * min(losses))
            stay = hit_value - losses_if_stays
            score += self.reply_adjusted_value(pair, i, stay, damage, remaining)
        if pair[0].move == pair[1].move and pair[0].move in SPEED_CONTROL | HAZARDS | {"wideguard"}:
            score -= 0.55
        return score

    @staticmethod
    def hit_value(damage: float, remaining: float) -> float:
        return min(damage, remaining) + (0.65 if damage >= remaining > 0 else 0)

    def reply_adjusted_value(
        self, pair: tuple[Option, Option], position: int, stay: float, damage: float, remaining: float,
    ) -> float:
        if not remaining or not damage:
            return stay
        # A threatened KO is a stronger reason to leave than modest chip.
        pressure = min(1.0, damage / remaining)
        chance_protect = {True: 0.42, None: 0.17, False: 0.0}[self.protect[position]] * pressure
        through = sum(order.hits[position] for order in pair if order.move in _BREAKS_PROTECT)
        if any(order.move == "feint" and order.hits[position] > 0 for order in pair):
            through = damage
        protect_value = self.hit_value(through, remaining)
        chance_switch = 0.0
        switch_value = stay
        hits_slot = [order for order in pair if (order.target == position + 1
                     or order.target in {None, 0} and order.reserve_hits)]
        if (remaining <= 0.45 or pressure >= 0.8) and self.reserves and hits_slot:
            switch_damage, reserve = min((
                (sum(order.reserve_hits[j] for order in hits_slot if order.reserve_hits), reserve)
                for j, reserve in enumerate(self.reserves)
            ), key=lambda row: self.hit_value(row[0], _hp(row[1])))
            switch_value = self.hit_value(switch_damage, _hp(reserve))
            if switch_value < self.hit_value(damage, remaining):
                base = 0.12 if reserve.get("preview_only") else 0.24
                recent_pattern = 0.10 * min(self.weakened_switches, 2) if remaining <= 0.45 else 0.0
                chance_switch = (base + recent_pattern) * pressure
        return (1 - chance_protect - chance_switch) * stay + chance_protect * protect_value + chance_switch * switch_value

    def speed_order(self, mon: dict, conditions: set[str]) -> float:
        return _speed(mon, conditions) * (-1 if "trickroom" in self.field else 1)


def rank_pairs(
    view: dict, slots: list[dict], *, count: int = 3, opponent_preview: tuple[str, ...] = (),
    recent_protect: frozenset[str] = frozenset(), newly_active: frozenset[str] = frozenset(), weakened_switches: int = 0,
) -> list[dict]:
    if len(slots) != 2 or any(
        not isinstance(view.get(key), list) or len(view[key]) != 2
        or any(mon is not None and not isinstance(mon, dict) for mon in view[key])
        for key in ("active_pokemon", "opponent_active_pokemon")
    ):
        return []
    turn = TurnScore(view, switch_candidates(view, opponent_preview), recent_protect, newly_active, weakened_switches)
    menu = [turn.options(slot, index) for index, slot in enumerate(slots)]
    scored = []
    threats = {}
    for left, right in product(*menu):
        if (left.switch and left.switch == right.switch) or left.move == right.move == "pass":
            continue
        pair = left, right
        guard = left.move == "wideguard" or right.move == "wideguard"
        matchup = (left.switch, right.switch, guard)
        if matchup not in threats:
            matchup_threats = [turn.threaten(position, pair) for position in (0, 1)]
            if guard:
                matchup_threats = [
                    tuple(0.30 * ordinary + 0.70 * guarded for ordinary, guarded in zip(
                        matchup_threats[position], turn.threaten(position, pair, guard=True), strict=True,
                    ))
                    for position in (0, 1)
                ]
            threats[matchup] = matchup_threats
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
        "opening": opening_risks(choices, foes),
    }


def opening_risks(choices: dict[str, dict], foes: list[dict]) -> dict:
    """Compare visible turn-one attacks and Fake Out against each legal lead pair."""
    moves = _dex()["moves"]
    candidates = [foe for foe in foes if _move_ids(foe)]
    if len(candidates) < 2:
        return {}
    speed = {name: _speed(mon, set()) for name, mon in choices.items()}
    offense = {}
    for index, foe in enumerate(candidates):
        foe_speed = _speed(foe, set())
        for name, ally in choices.items():
            threats = []
            for move_id in _move_ids(foe):
                if not (move := moves.get(move_id)) or not move[2]:
                    continue
                is_spread = move[4] in SPREAD_TARGETS
                damage = _damage(foe, ally, move, is_spread, "", move_id)
                order = (move[3], foe_speed) > (0, speed[name])
                threats.append((move_id, is_spread, damage, order))
            offense[index, name] = threats

    def threats_for(foe_index: int, lead_names: tuple[str, str]) -> list[tuple]:
        options = {}
        blocks_priority = any(ability_id(choices[name]) in _BLOCKS_PRIORITY for name in lead_names)
        for target, name in enumerate(lead_names):
            for move_id, spread, damage, early in offense[foe_index, name]:
                if blocks_priority and moves[move_id][3] > 0:
                    continue
                key = move_id, -1 if spread else target
                hits, timely, flinch = options.setdefault(key, ([0.0, 0.0], [False, False], None))
                hits[target], timely[target] = damage, early
                if move_id == "fakeout" and damage and early and _flinchable(choices[name]):
                    options[key] = (hits, timely, target)
        return list(options.values()) or [([0, 0], [False, False], None)]

    rows = []
    indexed_pairs = list(combinations(range(len(candidates)), 2))
    for leads in combinations(choices, 2):
        worst = 0.0
        total = 0.0
        dangers = []
        menus = [threats_for(index, leads) for index in range(len(candidates))]
        for left, right in indexed_pairs:
            worst_pair_loss = 0.0
            for first, second in product(menus[left], menus[right]):
                flinched = {index for index in (first[2], second[2]) if index is not None}
                early_damage = [
                    sum(hits[index] for hits, timely, _ in (first, second) if timely[index] or index in flinched)
                    for index in (0, 1)
                ]
                knocks = sum(hit >= 1 for hit in early_damage)
                damage = sum(min(1, hit) for hit in early_damage)
                disrupted = len(flinched)
                danger = knocks * 0.8 + damage * 0.30 + disrupted * 0.20
                worst_pair_loss = max(worst_pair_loss, danger)
                if all(hit >= 0.9 for hit in early_damage):
                    counters = [_species(candidates[left]), _species(candidates[right])]
                    if counters not in dangers:
                        dangers.append(counters)
            worst = max(worst, worst_pair_loss)
            total += worst_pair_loss
        rows.append({
            "leads": list(leads), "estimated_opening_risk": round((total / len(indexed_pairs) + worst) / 2, 2),
            "plausible_double_ko_against": dangers[:3],
        })
    return {
        "speed_estimates": {name: round(value) for name, value in speed.items()},
        "opposing_speed_estimates": {_species(mon): round(_speed(mon, set())) for mon in candidates},
        "risk_by_lead_pair": sorted(rows, key=lambda row: row["estimated_opening_risk"]),
    }
