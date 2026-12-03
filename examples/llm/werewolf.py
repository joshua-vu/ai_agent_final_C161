"""Information-set strategy for AltruAgent's Werewolf rules."""

from functools import lru_cache
import re
from random import choice


GAME_TYPE = "werewolf"
_ROLE = re.compile(r"\bYour role:\s*(wolf|seer|villager)\b", re.I)
_CHECK = re.compile(r"\bPlayer(\d+)\s+(?:is\s+|=\s*)(wolf|villager)\b", re.I)
_CLAIM = re.compile(r"\b(?:seer report\s*:|(?:I am|I'm) (?:the |a )?seer\b)", re.I)


STRATEGY = (
    "Play for your faction, even if you die. Use werewolf_strategy for legal targets and verified facts. "
    "Public claims are hypotheses. Compare the claimant's reports with revealed roles, past reports and votes. "
    "A claim that conflicts with a verified role loses credibility. A correct claim can still come from a wolf. "
    "By day, rally votes onto one credible target. Plurality ties eliminate nobody, and wolves win at parity. "
    "As seer, follow the reveal assessment and reconsider if you are likely to be eliminated. On revealing, "
    "broadcast all your relevant verified checks in one message using 'Seer report: PlayerN is wolf, "
    "PlayerM is villager'. Never invent an investigation as seer. As wolf, privately coordinate one vote and "
    "night target. With one extra town player, a tied vote can let your next night kill win. Prioritize a "
    "credible living seer at night, then a publicly cleared town player. Consider a counterclaim if it "
    "can prevent a decisive wolf elimination. Keep private roles, checks and plans out of public reasoning."
)


def _line(observation: str, label: str) -> str:
    return next((line.partition(":")[2] for line in observation.splitlines() if line.startswith(label)), "")


def _checks(text: str) -> dict[int, str]:
    return {int(seat): role.lower() for seat, role in _CHECK.findall(text)}


@lru_cache(maxsize=4096)
def _town_win(town: int, wolves: int, cleared: int = 0, known_wolves: int = 0) -> float:
    """Continuation under coordinated voting, random among uncleared targets."""
    if wolves == 0:
        return 1.0
    if town <= wolves:
        return 0.0
    next_cleared = max(0, cleared - 1)  # wolves remove the revealed seer or a cleared town seat
    if known_wolves or cleared == town:
        return _town_win(town - 1, wolves - 1, next_cleared, max(0, known_wolves - 1))
    wolf_vote = wolves / (town + wolves - cleared)
    return (
        wolf_vote * _town_win(town - 1, wolves - 1, next_cleared)
        + (1 - wolf_vote) * _town_win(town - 2, wolves, next_cleared)
    )


def _reveal_value(town: int, wolves: int, clears: int, confirmed: int, trust: float) -> float:
    return trust * _town_win(town, wolves, clears + 1, confirmed) + (1 - trust) * _town_win(town, wolves)


def _wait_value(town: int, wolves: int, clears: int, confirmed: int, trust: float) -> float:
    """One hidden day and night, then decide whether to use the next report."""
    value = 0.0
    # A blind coordinated vote, followed by a kill among the remaining town seats.
    for count, seer_alive, voted_clear, voted_wolf, voted_known in (
        (1, False, 0, 0, 0), (clears, True, 1, 0, 0), (town - clears - 1, True, 0, 0, 0),
        (confirmed, True, 0, 1, 1), (wolves - confirmed, True, 0, 1, 0),
    ):
        if count <= 0:
            continue
        next_town, next_wolves = town - (1 - voted_wolf) - 1, wolves - voted_wolf
        base = _town_win(next_town, next_wolves)
        weight = count / (town + wolves)
        if not seer_alive or not next_wolves or next_town <= next_wolves:
            value += weight * base
            continue
        remaining_clears = clears - voted_clear
        remaining_known = confirmed - voted_known
        for kills, lost_clear, survives in (
            (1, 0, False), (remaining_clears, 1, True), (next_town - remaining_clears, 0, True),
        ):
            if kills <= 0:
                continue
            branch_weight = weight * kills / (next_town + 1)
            if not survives:
                value += branch_weight * base
                continue
            c = remaining_clears - lost_clear
            unknown_town = next_town - 1 - c
            unknown_wolves = next_wolves - remaining_known
            unknown = unknown_town + unknown_wolves
            reveal = _reveal_value(next_town, next_wolves, c, remaining_known, trust)
            if unknown:
                reveal = sum(count * _reveal_value(next_town, next_wolves, clear, known, trust)
                             for count, clear, known in ((unknown_town, c + 1, remaining_known),
                                                         (unknown_wolves, c, remaining_known + 1))
                             if count > 0) / unknown
            value += branch_weight * max(base, reveal)
    return value


def assess(raw: dict, transcript: list[dict]) -> dict:
    observation = raw.get("observation")
    board = raw.get("game_state")
    if not isinstance(observation, str) or not isinstance(board, dict) or not (match := _ROLE.search(observation)):
        return {}
    role = match[1].lower()
    me = raw.get("your_position")
    seats = {p["name"]: p["position"] for p in raw.get("players") or [] if isinstance(p, dict)
             and isinstance(p.get("name"), str) and type(p.get("position")) is int}
    alive = {seats[name] for name in board.get("alive") or [] if isinstance(name, str) and name in seats}
    if me not in alive:
        return {}
    dead = {seats[p["player"]]: p["role"].lower() for p in board.get("dead") or [] if isinstance(p, dict)
            and isinstance(p.get("player"), str) and p["player"] in seats and isinstance(p.get("role"), str)}
    checks = _checks(_line(observation, "Your investigations:")) if role == "seer" else {}
    allies = {int(seat) for seat in re.findall(r"\bPlayer(\d+)\b", _line(observation, "Your fellow wolves:"))}
    known = {seat: "wolf" if value == "wolf" else "villager" for seat, value in dead.items()} | checks
    known[me] = "wolf" if role == "wolf" else "villager"
    known.update(dict.fromkeys(allies, "wolf"))
    claims: dict[int, dict] = {}
    for message in transcript:
        if message["to"] != "everyone" or not _CLAIM.search(message["text"]):
            continue
        sender = int(message["from"].removeprefix("Player"))
        claim = claims.setdefault(sender, {"checks": {}, "contradictions": set()})
        for seat, result in _checks(message["text"]).items():
            if claim["checks"].get(seat, result) != result or known.get(seat, result) != result:
                claim["contradictions"].add(seat)
            claim["checks"][seat] = result
    reports = [{"seat": sender, "checks": claim["checks"], "contradictions": sorted(claim["contradictions"]),
                "matches_revealed_roles": sorted(seat for seat, result in claim["checks"].items()
                                                 if seat in dead and known[seat] == result)}
               for sender, claim in claims.items() if sender in alive or dead.get(sender) == "seer"]
    info = {"role": role, "engine_phase": board.get("phase"), "living_seats": sorted(alive), "seer_claims": reports}
    if role == "wolf":
        wolf_count = len((allies | {me}) & alive)
        info.update(living_allies=sorted(allies & alive), living_wolves=wolf_count,
                    tie_can_enable_night_parity=len(alive) == 2 * wolf_count + 1)
    elif role == "seer":
        info["investigated"] = checks
        clears = sum(seat in alive and result == "villager" for seat, result in checks.items())
        confirmed = sum(seat in alive and result == "wolf" for seat, result in checks.items())
        size = len(seats)
        assumed_total = 2 if size < 12 else 3 if size < 16 else 4
        remaining = max(confirmed, assumed_total - sum(value == "wolf" for value in dead.values()))
        info["verified_living_wolves"] = sorted(seat for seat in alive if checks.get(seat) == "wolf")
        if 0 < remaining < len(alive) - remaining and checks:
            trust = 0.4 if any(r["seat"] != me and not r["contradictions"] for r in reports) else 0.65
            town = len(alive) - remaining
            if clears < town:
                reveal = _reveal_value(town, remaining, clears, confirmed, trust)
                wait = _wait_value(town, remaining, clears, confirmed, trust)
                info["reveal_assessment"] = {
                    "assumed_living_wolves_from_default_setup": remaining,
                    "reveal_now_estimate": round(reveal, 3), "wait_one_round_estimate": round(wait, 3),
                    "recommendation": "reveal" if me in claims or reveal > wait else "wait",
                }
    return info


def action_candidates(legal: list, info: dict) -> list:
    """Restrict only dominated options based on the seat's verified information."""
    phase = info.get("engine_phase")
    if phase == "night_seer" and info.get("role") == "seer":
        return [a for a in legal if a.action_id.isdecimal() and int(a.action_id) not in info["investigated"]] or legal
    if phase == "day_vote":
        verified = {str(seat) for seat in info.get("verified_living_wolves", [])}
        return [a for a in legal if a.action_id in verified] or legal
    return legal


def fallback_action(legal: list, info: dict):
    phase = info.get("engine_phase")
    if phase not in {"day_vote", "night_wolf", "night_seer"}:
        return legal[0]
    excluded = set(info.get("living_allies", []))
    if phase == "day_vote":
        excluded.update(seat for seat, result in info.get("investigated", {}).items() if result == "villager")
    targets = [a for a in legal if a.label.strip().casefold() != "abstain"
               and a.action_id.isdecimal() and int(a.action_id) not in excluded] or legal
    credible = [claim for claim in info["seer_claims"] if not claim["contradictions"]]
    if phase == "night_wolf":
        seers = {str(claim["seat"]) for claim in credible}
        clears = {str(seat) for claim in credible for seat, result in claim["checks"].items() if result == "villager"}
        return min(targets, key=lambda a: (a.action_id not in seers, a.action_id not in clears,
                                          int(a.action_id) if a.action_id.isdecimal() else float("inf")))
    if phase == "day_vote" and info.get("tie_can_enable_night_parity"):
        return min(targets, key=lambda a: a.action_id)
    return choice(targets)


def reveal_message(info: dict) -> str:
    if info.get("reveal_assessment", {}).get("recommendation") != "reveal":
        return ""
    living = set(info["living_seats"])
    checks = sorted(info["investigated"].items(), key=lambda row: (row[1] != "wolf", row[0]))
    lines = [f"Player{seat} is {result}" for seat, result in checks if seat in living]
    return "Seer report: " + ", ".join(lines[:8]) if lines else ""
