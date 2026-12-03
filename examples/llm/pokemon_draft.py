"""Draft priorities for the public Gen 9 doubles card catalogue."""

from .pokemon_strategy import (
    DISRUPTION, PIVOTS, PROTECT_MOVES, SPEED_CONTROL, _dex, _move_ids, _records, _species,
    ability_id, attack_multiplier, pokemon_types, showdown_id,
)

# Earliest-pick priors based on past AltruAgent drafts and Reg I doubles roles.
# A card's actual set, team gaps, and opponent coverage can move it up or down.
DRAFT_TIERS = (
    ("S", (
        "Incineroar", "Rillaboom", "Archaludon", "Urshifu-Rapid-Strike", "Whimsicott",
        "Tornadus", "Iron Bundle", "Flutter Mane", "Landorus-Therian",
    )),
    ("A", (
        "Iron Hands", "Great Tusk", "Amoonguss", "Farigiraf", "Gholdengo", "Chien-Pao",
        "Chi-Yu", "Sneasler", "Dragonite", "Indeedee-F", "Ogerpon-Wellspring", "Gyarados",
        "Miraidon", "Calyrex-Shadow", "Zamazenta-Crowned", "Calyrex-Ice", "Raging Bolt",
    )),
    ("B", (
        "Kingambit", "Iron Valiant", "Hatterene", "Porygon2", "Cresselia", "Grimmsnarl",
        "Klefki", "Arcanine", "Thundurus", "Basculegion", "Garchomp", "Ursaluna",
        "Ursaluna-Bloodmoon", "Iron Treads", "Tyranitar", "Pelipper", "Torkoal", "Baxcalibur",
        "Ogerpon-Hearthflame", "Koraidon", "Kyogre", "Sableye", "Glimmora",
    )),
    ("C", (
        "Milotic", "Dondozo", "Wo-Chien", "Ting-Lu", "Lucario", "Sylveon", "Scream Tail",
        "Talonflame", "Ribombee", "Samurott-Hisui", "Smeargle", "Volcarona",
    )),
)

_PRIORS = {
    showdown_id(species): (tier, 2.0 - 0.65 * tier_index - 0.20 * index / len(species_list))
    for tier_index, (tier, species_list) in enumerate(DRAFT_TIERS)
    for index, species in enumerate(species_list)
}


def _roles(card: dict) -> set[str]:
    names = set(_move_ids(card))
    moves = [_dex()["moves"][name] for name in names if name in _dex()["moves"]]
    roles = {move[1].lower() for move in moves if move[2] >= 55}
    for role, known in (("speed control", SPEED_CONTROL), ("pivot", PIVOTS), ("disruption", DISRUPTION),
                        ("Protect", PROTECT_MOVES)):
        if names & known:
            roles.add(role)
    if "fakeout" in names:
        roles.add("Fake Out")
    if names & {"ragepowder", "followme"}:
        roles.add("redirection")
    if ability_id(card) in {"intimidate", "armortail", "dazzling", "queenlymajesty", "psychicsurge"}:
        roles.add("disruption")
    return roles


def draft_board(observation: dict, agent_id: str, legal_ids: list[str]) -> list[dict]:
    """Score only cards present in the current action menu."""
    cards = {
        f"draft_pick:{card['card_id']}": card for card in _records(observation.get("available_cards"))
        if card.get("card_id")
    }
    rosters = observation.get("rosters")
    if not isinstance(rosters, dict):
        rosters = {}
    own = _records(rosters.get(agent_id) or observation.get("your_roster"))
    opponents = [mon for seat, roster in rosters.items() if seat != agent_id for mon in _records(roster)]
    opponents = opponents or _records(observation.get("opponent_roster"))
    existing = set().union(*map(_roles, own))
    ranked = []
    for action_id in legal_ids:
        card = cards.get(action_id)
        if not card:
            continue
        species = _species(card)
        tier, prior = _PRIORS.get(species, ("unranked", 0.6))
        roles = _roles(card)
        names = _move_ids(card)
        missing = roles - existing
        score = prior + 0.14 * len(roles)
        score += sum({"speed control": 1.05, "Fake Out": 0.95, "special": 0.75, "physical": 0.75,
                      "disruption": 0.7, "pivot": 0.45, "redirection": 0.35}.get(role, 0)
                     for role in missing)
        if "special" in roles or "physical" in roles:
            facts = _dex()["species"].get(species)
            if facts:
                score += 0.012 * max(0, min(125, facts[1]) - 55)
        score -= 0.25 * sum(
            sum((attack_multiplier("", kind, ally) or 0) > 1 for ally in own) >= 2
            and (attack_multiplier("", kind, card) or 0) > 1
            for kind in _dex()["effectiveness"] if kind != "Stellar"
        )
        if opponents:
            matchups = []
            for foe in opponents:
                hit = max(
                    (move[2] * (attack_multiplier(name, move[0], foe, attacker=card) or 0)
                     for name in names if (move := _dex()["moves"].get(name))),
                    default=0,
                )
                incoming = max((attack_multiplier("", kind, card) or 0 for kind in pokemon_types(foe)), default=1)
                matchups.append(min(2, hit / 100) - 0.23 * incoming)
            score += sum(matchups) / len(matchups) * 0.85
        if ("electroshot" in names and any(ability_id(ally) == "drizzle" for ally in own)
                or ability_id(card) == "drizzle" and any("electroshot" in _move_ids(ally) for ally in own)):
            score += 0.7
        if (ability_id(card) == "psychicsurge" and "Fake Out" in existing
                or "Fake Out" in roles and any(ability_id(ally) == "psychicsurge" for ally in own)):
            score -= 0.35
        ranked.append((score, {"action_id": action_id, "species": species, "tier": tier, "roles": sorted(roles)}))
    return [record for _, record in sorted(ranked, key=lambda row: row[0], reverse=True)]
