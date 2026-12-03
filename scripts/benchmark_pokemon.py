"""Run local seeded doubles games against a damage-aware Showdown CPU."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
from threading import Lock
import time

import httpx
from dotenv import load_dotenv

from altruagent import DecisionContext, GameState, LegalAction
from examples.llm.pokemon import doubles_choice
from examples.llm.pokemon_draft import draft_board
from examples.llm.pokemon_strategy import GAME_TYPE, _species
from examples.llm.pokemon_tactics import OpponentPivots, preview_matchups
from examples.llm.providers import ANTHROPIC_BASE_URL, SONNET_MODEL, ProviderError, SonnetProvider
from examples.llm_agent import LLMAgent

ROOT = Path(__file__).resolve().parent.parent
SIMULATOR = ROOT / "scripts" / "pokemon_local" / "battle.cjs"
PHASES = ("draft", "team_preview", "moving")
# Standard non-cached Sonnet 5.5 rates, in USD millionths per token.
INPUT_RATE = 2
OUTPUT_RATE = 10


class SonnetBudget:
    """One shared request and estimated spend limit, including in-flight requests."""

    def __init__(self, http: httpx.Client, dollars: Decimal, max_calls: int):
        self.http = http
        self.limit = int(dollars * 1_000_000)
        self.max_calls = max_calls
        self.lock = Lock()
        self.calls = 0
        self.usage = Counter()
        self.reserved = 0
        self.unconfirmed = 0
        self.spent = 0
        self.hold = False

    def send(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) != f"{ANTHROPIC_BASE_URL}/messages":
            raise ProviderError("Benchmark can only call Anthropic.")
        payload = json.loads(request.content)
        if payload["model"] != SONNET_MODEL:
            raise ProviderError("Benchmark can only call Sonnet 5.5.")
        # Reserve for JSON payload bytes plus overhead for Anthropic's schema instructions.
        # Reconcile with reported usage; keep the reserve on ambiguous network failures.
        upper_estimate = (len(request.content) + 2048) * INPUT_RATE + payload["max_tokens"] * OUTPUT_RATE
        with self.lock:
            if self.hold or self.calls >= self.max_calls or self.spent + self.reserved + self.unconfirmed + upper_estimate > self.limit:
                raise ProviderError("Benchmark budget reserved or exhausted")
            self.calls += 1
            self.reserved += upper_estimate
        recorded = False
        try:
            response = self.http.send(request)
            data = response.json()
            usage = data.get("usage") or {}
            prompt = usage.get("input_tokens")
            completion = usage.get("output_tokens")
            with self.lock:
                if isinstance(prompt, int) and isinstance(completion, int):
                    self.usage.update(input_tokens=prompt, output_tokens=completion)
                    cost = prompt * INPUT_RATE + completion * OUTPUT_RATE
                    self.spent += cost
                    self.hold |= cost > upper_estimate
                    recorded = True
                elif 400 <= response.status_code < 500:
                    # Stop making calls if authentication, billing or schema configuration is wrong.
                    self.hold = True
                    recorded = True
            return response
        except ValueError:
            raise ProviderError("Benchmark did not receive a JSON response.") from None
        finally:
            with self.lock:
                self.reserved -= upper_estimate
                if not recorded:
                    self.unconfirmed += upper_estimate


def match(
    seed: int, seat: int, mode: str, provider: SonnetProvider | None, phases: set[str], *, preview_leads: bool = False,
    ranked_draft: bool = False,
) -> dict:
    agent_name = f"p{seat + 1}"
    session = f"local-{seed}-{seat}"
    context = DecisionContext(session, None, GAME_TYPE, agent_name, seat_position=seat)
    log: list[str] = []
    player = LLMAgent(provider, log=log.append) if provider else None
    count = Counter()
    failures = Counter()
    opponent_preview = ()
    opponent_pivots = OpponentPivots()
    started = time.monotonic()
    child_env = {key: value for key, value in os.environ.items() if key in {"PATH", "NODE_PATH", "SYSTEMROOT"}}
    with subprocess.Popen(
        ["node", str(SIMULATOR), str(seed), str(seat), mode],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=child_env,
    ) as process:
        try:
            for raw in process.stdout:
                event = json.loads(raw)
                if "result" in event:
                    if process.wait(timeout=5):
                        raise RuntimeError("Showdown simulator reported an error.")
                    return {
                        "seed": seed, "seat": seat, **event, **count, "fallback_reasons": dict(failures),
                        "seconds": round(time.monotonic() - started, 2),
                    }
                answer = event.pop("fallback")
                count["decisions"] += 1
                phase = event["phase"]
                if phase == "draft" and ranked_draft:
                    legal = {action["action_id"]: action for action in event["legal_actions"]["actions"]}
                    ranking = draft_board(event["observation"], agent_name, list(legal))
                    if ranking:
                        pick = legal[ranking[0]["action_id"]]["input"]["action"]
                        count["draft_pick_changes"] += pick != answer
                        answer = pick
                if phase == "team_preview":
                    opponent_preview = tuple(_species(mon) for mon in event["observation"]["opponent_roster"])
                    if preview_leads:
                        matchups = preview_matchups(event["observation"], answer["bring"]) or {}
                        ranks = matchups.get("opening", {}).get("risk_by_lead_pair", [])
                        if ranks:
                            count["opening_lead_changes"] += set(answer["leads"]) != set(ranks[0]["leads"])
                            answer = {**answer, "leads": ranks[0]["leads"]}
                if player and phase in phases or mode == "tactical" and phase == "moving":
                    state = GameState.from_mcp_state({
                        **event, "is_current_actor": True, "session_id": session, "status": "in_progress",
                    })
                if mode == "tactical" and phase == "moving":
                    legal = state.legal_actions[0]
                    choice = doubles_choice(legal, state, opponent_preview=opponent_preview,
                                            weakened_switches=opponent_pivots.observe(event["observation"]))
                    if choice.prompt["cpu_suggestions"]:
                        answer = choice.fallback()
                        count["tactical_decisions"] += 1
                elif player and phase in phases:
                    log.clear()
                    reply = player.choose_action(state, context)
                    if any("FALLBACK" in line for line in log):
                        count["fallbacks"] += 1
                        reason = next((line.split("): ", 1)[-1] for line in log if "invalid model response" in line), "deadline")
                        failures[reason[:150]] += 1
                    else:
                        count["sonnet_decisions"] += 1
                        count[f"sonnet_{phase}"] += 1
                        selected = reply.action
                        answer = selected.input["action"] if isinstance(selected, LegalAction) else selected
                elif player:
                    count["heuristic_by_design"] += 1
                process.stdin.write(json.dumps(answer) + "\n")
                process.stdin.flush()
            raise RuntimeError("Showdown simulator exited before reporting a result.")
        finally:
            if process.poll() is None:
                process.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("first", "heuristic", "tactical", "sonnet"), default="heuristic")
    parser.add_argument("--games", type=int, default=20, help="Run each seed with both seats before moving to the next.")
    parser.add_argument("--seed", type=int, default=161)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--preview-leads", action="store_true", help="Choose CPU leads by opening risk within the same four.")
    parser.add_argument("--ranked-draft", action="store_true", help="Draft using the agent's ranked board.")
    parser.add_argument("--budget-usd", type=Decimal, default=Decimal("0"))
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--sonnet-phases", nargs="+", choices=PHASES, default=PHASES,
                        help="Which phases use Sonnet. Other phases use the local heuristic.")
    args = parser.parse_args()
    if min(args.games, args.workers) < 1 or not 0 <= args.seed < 2**32:
        parser.error("Use a positive game and worker count and a 32-bit unsigned starting seed.")
    if args.preview_leads and args.mode != "tactical":
        parser.error("--preview-leads requires --mode tactical.")
    if args.ranked_draft and args.mode != "tactical":
        parser.error("--ranked-draft requires --mode tactical.")
    if args.mode == "sonnet" and (not args.budget_usd.is_finite() or args.budget_usd <= 0 or args.max_calls < 1):
        parser.error("Sonnet needs positive --budget-usd and --max-calls limits.")
    run_args = [((args.seed + index // 2) % 2**32, index % 2) for index in range(args.games)]
    budget = None
    with httpx.Client(follow_redirects=False) as http:
        provider = None
        if args.mode == "sonnet":
            load_dotenv(ROOT / ".env")
            key = os.environ.get("OPENAI_API_KEY")
            if not key or os.environ.get("OPENAI_MODEL") != SONNET_MODEL or os.environ.get("OPENAI_BASE_URL", "").rstrip("/") != ANTHROPIC_BASE_URL:
                parser.error("Configure your Claude key, Anthropic endpoint and Sonnet 5.5 in .env.")
            budget = SonnetBudget(http, args.budget_usd, args.max_calls)
            provider = SonnetProvider(key, transport=httpx.MockTransport(budget.send))
        outcomes = Counter()
        totals = Counter()
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(match, seed, seat, args.mode, provider, set(args.sonnet_phases),
                                   preview_leads=args.preview_leads, ranked_draft=args.ranked_draft)
                       for seed, seat in run_args]
            for future in futures:
                result = future.result()
                print(json.dumps({"mode": args.mode, **result}), flush=True)
                outcomes[result["result"]] += 1
                for key in ("decisions", "tactical_decisions", "sonnet_decisions", "heuristic_by_design", "fallbacks",
                            "repairs", "reached_limit", "opening_lead_changes", "draft_pick_changes"):
                    totals[key] += result.get(key, 0)
        summary = {"mode": args.mode, "games": args.games, **dict(outcomes), **dict(totals)}
        if budget:
            summary.update(
                api_calls=budget.calls, **budget.usage,
                estimated_usd=budget.spent / 1_000_000, unconfirmed_reserved_usd=budget.unconfirmed / 1_000_000,
            )
        print(json.dumps({"summary": summary}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
