const readline = require("node:readline");
const { Battle, Dex, Teams, toID } = require("pokemon-showdown");
const Calc = require("@smogon/calc");
const pool = require("./pool.cjs");

const gen = Calc.Generations.get(9);
const dex = Dex.forGen(9);
const spread = new Set(["all", "allAdjacent", "allAdjacentFoes"]);
const aimed = new Set(["adjacentAlly", "adjacentAllyOrSelf", "adjacentFoe", "any", "normal"]);
const hazards = new Set(["stealthrock", "spikes", "stickyweb", "toxicspikes"]);
const speedControl = new Set(["tailwind", "trickroom", "icywind", "electroweb", "thunderwave"]);
const seedNumber = Number(process.argv[2]);
const first = Number(process.argv[3]);
const agentName = ["p1", "p2"][first];
const seed = [seedNumber & 0xffff, (seedNumber >>> 16) & 0xffff, 0xa57, 0x6e5];
let randomState = seedNumber >>> 0;
let version = 0;
const limit = 40;
const mode = process.argv[4];
const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity })[Symbol.asyncIterator]();

function random() {
  randomState = (Math.imul(1664525, randomState) + 1013904223) >>> 0;
  return randomState / 4294967296;
}

function emit(payload) {
  process.stdout.write(JSON.stringify(payload) + "\n");
}

async function decision(phase, observation, actions, fallback) {
  if (mode === "first") return fallback;
  emit({ phase, state_version: ++version, observation, legal_actions: { actions }, fallback });
  const result = await lines.next();
  if (result.done) throw new Error("Benchmark controller disconnected.");
  return JSON.parse(result.value);
}

function card(set) {
  return { ...set, card_id: toID(set.species), tera_type: set.teraType };
}

function offensiveValue(set, foes) {
  const species = dex.species.get(set.species);
  const attacks = set.moves.map((name) => dex.moves.get(name)).filter((move) => move.basePower > 0);
  const damage = (move, foe) => {
    if (!dex.getImmunity(move, foe)) return 0;
    const stab = species.types.includes(move.type) ? 1.5 : 1;
    return move.basePower * stab * 2 ** dex.getEffectiveness(move, foe);
  };
  const coverage = foes.length
    ? foes.reduce((sum, foe) => sum + Math.max(0, ...attacks.map((move) => damage(move, dex.species.get(foe.species)))), 0) / foes.length
    : Math.max(0, ...attacks.map((move) => move.basePower * (species.types.includes(move.type) ? 1.5 : 1)));
  const support = set.moves.filter((move) => speedControl.has(move) || ["fakeout", "spore", "followme", "ragepowder"].includes(move));
  return coverage + species.baseStats.spe * 0.38 + support.length * 15;
}

function rankTeam(choices, foes, current = []) {
  const existingTypes = new Set(current.flatMap((set) => dex.species.get(set.species).types));
  return [...choices].sort((a, b) => rank(b) - rank(a));
  function rank(set) {
    const uniqueTypes = dex.species.get(set.species).types.filter((type) => !existingTypes.has(type));
    return offensiveValue(set, foes) + uniqueTypes.length * 9;
  }
}

async function draft() {
  let available = Array.from(pool, (set) => [random(), set]).sort((a, b) => a[0] - b[0]).slice(0, 18).map(([, set]) => set);
  const rosters = [[], []];
  const order = [0, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0];
  // Alternate both seats and which side gets the first pick across paired seeds.
  for (const [pick, start] of order.entries()) {
    const seat = start ^ (seedNumber & 1);
    const legal = available.filter((set) => !rosters[seat].some((taken) => taken.item === set.item));
    const toAction = (set) => ({ type: "draft_pick", card_id: toID(set.species) });
    const ranked = rankTeam(legal, rosters[1 - seat], rosters[seat]);
    let action = toAction(ranked[0]);
    if (seat === first) {
      action = await decision("draft", {
        pick_number: pick + 1,
        available_cards: legal.map(card),
        rosters: { p1: rosters[0].map(card), p2: rosters[1].map(card) },
      }, legal.map((set) => {
        const input = toAction(set);
        const action_id = `draft_pick:${input.card_id}`;
        return { action_id, label: set.species, input: { action_id, action: input } };
      }), toAction(mode === "first" ? legal[0] : ranked[0]));
    }
    const selected = legal.find((set) => toID(set.species) === action.card_id);
    if (!selected) throw new Error(`Invalid draft decision at pick ${pick + 1}.`);
    rosters[seat].push(selected);
    available = available.filter((set) => set !== selected);
  }
  return rosters;
}

function lineup(own, foes, isFirst) {
  const chosen = (isFirst ? own : rankTeam(own, foes)).slice(0, 4);
  const bring = chosen.map((set) => toID(set.species));
  return { type: "select_lineup", bring, leads: bring.slice(0, 2) };
}

function template(action) {
  return [{ action_id: action.type, label: action.type, input: { action_id: action.type, action } }];
}

function playLineup(battle, side, own, action) {
  const order = [...action.leads, ...action.bring.filter((id) => !action.leads.includes(id))];
  const slots = order.map((id) => own.findIndex((set) => toID(set.species) === id) + 1);
  if (new Set(slots).size !== 4 || slots.includes(0) || !battle.choose(side.id, `team ${slots.join("")}`)) {
    throw new Error(`Invalid Team Preview choice for ${side.id}.`);
  }
}

function hp(mon) {
  return mon && !mon.fainted ? Math.round(1000 * mon.hp / mon.maxhp) / 1000 : 0;
}

function sideConditions(side) {
  return Object.fromEntries(Object.entries(side.sideConditions).map(([name, data]) => [
    name, data.layers ?? data.duration ?? true,
  ]));
}

function collectReveals(log, publicFacts) {
  for (const line of log) {
    const [, event, label, value] = line.split("|");
    if (!["move", "switch", "drag", "-ability", "-item", "-enditem"].includes(event) || !/^p[12][ab]: /.test(label)) continue;
    const key = label.slice(0, 2) + ":" + toID(label.slice(5));
    const known = publicFacts.get(key) || { moves: new Set() };
    if (event === "move") {
      known.lastMove = toID(value);
      known.moves.add(known.lastMove);
    }
    if (event === "switch" || event === "drag") delete known.lastMove;
    if (event === "-ability") known.ability = value;
    if (event === "-item") known.item = value;
    if (event === "-enditem") delete known.item;
    publicFacts.set(key, known);
  }
}

function summary(mon, known = {}, own = false) {
  if (!mon) return null;
  const { id } = mon.species;
  const info = {
    species: id, types: mon.getTypes(), current_hp_fraction: hp(mon), level: mon.level,
    active: mon.isActive, fainted: mon.fainted, status: mon.status, boosts: { ...mon.boosts },
    moves: own ? mon.moveSlots.map((move) => move.id) : Array.from(known.moves || []),
    last_move: known.lastMove,
    item: own ? mon.getItem().name : known.item,
    ability: own ? mon.getAbility().name : known.ability,
    revealed: true,
  };
  if (own) Object.assign(info, {
    current_hp: mon.hp, max_hp: mon.maxhp, stats: mon.storedStats, active_turns: mon.activeTurns,
    grounded: mon.isGrounded() === true, protect_stall_counter: mon.volatiles.stall?.counter ?? 1,
  });
  return info;
}

function clocklessView(battle, side, publicFacts, seen) {
  const reveal = (mon) => mon && summary(mon, publicFacts.get(`${mon.side.id}:${toID(mon.name)}`));
  return {
    turn: battle.turn,
    weather: battle.field.weather,
    fields: Object.keys(battle.field.pseudoWeather).concat(battle.field.terrain || []).filter(Boolean),
    side_conditions: sideConditions(side),
    opponent_side_conditions: sideConditions(side.foe),
    active_pokemon: side.active.map((mon) => summary(mon, {}, true)),
    opponent_active_pokemon: side.foe.active.map(reveal),
    team: side.pokemon.map((mon) => summary(mon, {}, true)),
    opponent_team: side.foe.pokemon.filter((mon) => seen.has(mon)).map(reveal),
  };
}

function legalSlots(battle, side) {
  const request = side.activeRequest;
  const reserves = side.pokemon.filter((mon) => !mon.fainted && !mon.isActive);
  const forced = request.forceSwitch || [];
  return side.active.map((mon, slot) => {
    const options = [];
    const active = request.active?.[slot];
    if (active && mon && !mon.fainted) {
      for (const record of active.moves.filter((move) => !move.disabled)) {
        const move = dex.moves.get(record.id);
        const targetOptions = aimed.has(record.target) ? [1, 2, -1, -2].flatMap((target) => {
          const targetMon = target > 0 ? side.foe.active[target - 1] : side.active[-target - 1];
          if (!targetMon || targetMon.fainted || !battle.validTargetLoc(target, mon, record.target)) return [];
          return [{
            target, species: targetMon.species.id, side: target > 0 ? "opponent" : (targetMon === mon ? "self" : "ally"),
          }];
        }) : [];
        if (aimed.has(record.target) && !targetOptions.length) continue;
        options.push({
          type: "move", move_id: record.id, targets: targetOptions.map((loc) => loc.target),
          target_options: targetOptions, base_power: move.basePower, category: move.category,
          move_type: move.type, current_pp: record.pp, accuracy: move.accuracy, priority: move.priority,
        });
      }
    }
    if (forced[slot] || (active && mon && !mon.fainted && !active.trapped)) {
      options.push(...reserves.map((reserve) => ({ type: "switch", species: reserve.species.id })));
    }
    if (!options.length || (forced[slot] && reserves.length < forced.filter(Boolean).length)) {
      options.push({ type: "pass" });
    }
    return { slot, board_position: -slot - 1, active: summary(mon, {}, true), force_switch: !!forced[slot], options };
  });
}

function pokemonForCalc(mon) {
  return new Calc.Pokemon(gen, mon.species, {
    level: mon.level, item: mon.item, ability: mon.ability, status: mon.status, boosts: mon.boosts,
    evs: mon.evs, nature: mon.nature,
  });
}

function scoreHit(user, foe, name, field, ownSet) {
  if (!user || !foe || user.fainted || foe.fainted) return 0;
  const move = dex.moves.get(name);
  if (!move.basePower && !move.damage) return 0;
  const attacker = pokemonForCalc({ ...user, ...ownSet });
  const target = pokemonForCalc(foe);
  const calcMove = new Calc.Move(gen, move.name, { ability: attacker.ability, item: attacker.item });
  const [min, max] = Calc.calculate(gen, attacker, target, calcMove, field).range();
  const damage = (min + max) / 2 / target.maxHP();
  const accuracy = typeof move.accuracy === "number" ? move.accuracy / 100 : 1;
  return damage * accuracy;
}

function speed(mon, conditions, dexSpecies) {
  const boost = mon.boosts?.spe || 0;
  const base = mon.stats?.spe ?? dexSpecies.baseStats.spe + 50;
  return base * (boost >= 0 ? (2 + boost) / 2 : 2 / (2 - boost))
    * (conditions.tailwind ? 2 : 1) * (mon.status === "par" ? 0.5 : 1)
    * (toID(mon.item) === "choicescarf" ? 1.5 : 1);
}

// Score legal pairs using expected damage and KOs, known threats, and support.
// Estimates use the CPU's set and public opposing facts. Showdown resolves the turns.
function cpuChoice(side, slots, view, own) {
  const findSet = (mon) => own.find((set) => toID(set.species) === mon?.species);
  const foes = view.opponent_active_pokemon;
  const allies = view.active_pokemon;
  const living = view.team.filter((mon) => !mon.fainted).length;
  const activeFoes = foes.filter((mon) => mon && !mon.fainted).length;
  const field = new Calc.Field({ gameType: "Doubles" });
  const foeMoves = (foe) => foe?.moves?.length ? foe.moves :
    dex.species.get(foe?.species || "").types.map((type) => ({
      Fire: "flamethrower", Water: "surf", Grass: "energyball", Electric: "thunderbolt",
      Flying: "airslash", Dark: "darkpulse", Steel: "flashcannon", Ground: "earthpower",
      Fairy: "dazzlinggleam", Ghost: "shadowball", Fighting: "aurasphere", Ice: "icebeam",
      Psychic: "psychic", Normal: "hypervoice", Poison: "sludgebomb", Dragon: "dragonpulse",
      Rock: "powergem", Bug: "bugbuzz",
    })[type]).filter(Boolean);
  const danger = (mon) => foes.reduce((sum, foe) => {
    if (!foe || foe.fainted) return sum;
    return sum + Math.max(0, ...foeMoves(foe).map((move) => scoreHit(foe, mon, move, field)));
  }, 0);
  const pressures = allies.map((mon) => mon && !mon.fainted ? danger(mon) : 0);
  const earliest = (mon, conditions) => speed(mon, conditions, dex.species.get(mon.species));
  const choices = slots.map((slot, i) => slot.options.flatMap((option) => {
    const user = allies[i];
    const isFast = user && foes.filter((foe) => foe && !foe.fainted).every((foe) => {
      const delta = earliest(user, view.side_conditions) - earliest(foe, view.opponent_side_conditions);
      return view.fields.includes("trickroom") ? delta < 0 : delta > 0;
    });
    if (option.type === "switch") {
      const incoming = view.team.find((mon) => mon.species === option.species);
      const bestHit = Math.max(0, ...foes.flatMap((foe) =>
        incoming.moves.map((move) => scoreHit(incoming, foe, move, field, findSet(incoming)))));
      return [{ action: option, damage: [0, 0], score: 0.33 * bestHit + 0.45 * (pressures[i] - danger(incoming)) - 0.23 }];
    }
    if (option.type === "pass") return [{ action: option, damage: [0, 0], score: 0 }];
    const id = option.move_id;
    const move = dex.moves.get(id);
    if (id === "fakeout" && side.active[i].activeTurns > 1) return [];
    return (option.targets.length ? option.targets : [null]).map((target) => {
      const damage = foes.map((foe, j) => {
        if (target === j + 1 || (target === null && spread.has(move.target))) {
          return scoreHit(user, foe, id, field, findSet(user));
        }
        return 0;
      });
      let score = isFast ? 0.07 : 0;
      if (target < 0 && move.basePower) score -= 1;
      if (id === "fakeout") score += damage.some((value) => value > 0) ? 0.43 : 0;
      if (speedControl.has(id)) score += activeFoes === 2 && living >= 3 && !view.side_conditions[id]
        && (id === "trickroom" ? !isFast && !view.fields.includes(id) : !isFast) ? 0.43 : 0;
      if (hazards.has(id)) score += !view.opponent_side_conditions[id] && activeFoes === 2 && view.turn <= 2 ? 0.25 : 0;
      if (["protect", "detect", "spikyshield"].includes(id)) {
        const stall = side.active[i].volatiles.stall;
        score += !stall && pressures[i] >= hp(side.active[i]) ? 0.45 : -0.15;
      }
      if (["spore", "thunderwave"].includes(id) && target > 0) {
        const foe = foes[target - 1];
        const immune = id === "spore" ? foe.types.includes("Grass") : !dex.getImmunity("Electric", dex.species.get(foe.species));
        if (!immune && !foe.status) score += 0.65;
      }
      if (["partingshot", "uturn", "voltswitch"].includes(id) && living > activeFoes) score += 0.15;
      if (move.category === "Status" && score === (isFast ? 0.07 : 0)) score -= 0.25;
      const action = { type: "move", move_id: id };
      if (target !== null) action.target = target;
      return { action, damage, score };
    });
  }));
  let best = -Infinity;
  let result;
  for (const left of choices[0]) {
    for (const right of choices[1]) {
      if (left.action.type === "switch" && right.action.type === "switch" && left.action.species === right.action.species) continue;
      if (left.action.type === "pass" && right.action.type === "pass") continue;
      let score = left.score + right.score;
      for (let i = 0; i < 2; i++) {
        const remaining = foes[i]?.current_hp_fraction || 0;
        const total = left.damage[i] + right.damage[i];
        score += Math.min(total, remaining) + (remaining > 0 && total >= remaining ? 0.55 : 0);
      }
      if (score > best) {
        best = score;
        result = { type: "doubles_turn", slot_0: left.action, slot_1: right.action };
      }
    }
  }
  return result;
}

function command(side, action) {
  return [action.slot_0, action.slot_1].map((order, index) => {
    if (order.type === "pass") return "pass";
    if (order.type === "switch") return `switch ${side.pokemon.findIndex((mon) => mon.species.id === order.species) + 1}`;
    const choices = side.activeRequest.active?.[index]?.moves || [];
    const move = choices.findIndex((option) => option.id === order.move_id) + 1;
    return `move ${move}${order.target ? ` ${order.target}` : ""}`;
  }).join(", ");
}

async function run() {
  const rosters = await draft();
  const battle = new Battle({ formatid: "gen9doublescustomgame@@@Picked Team Size = 4", seed, send() {} });
  const publicFacts = new Map();
  const seen = new Set();
  let eventOffset = 0;
  let repairs = 0;
  const counts = {};
  for (const [index, roster] of rosters.entries()) {
    const id = `p${index + 1}`;
    battle.setPlayer(id, { name: id, team: Teams.pack(roster) });
  }
  const side = battle.sides[first];
  const foe = side.foe;
  const own = rosters[first];
  const other = rosters[1 - first];
  const pick = await decision("team_preview", {
    your_roster: own.map(card), opponent_roster: other.map(card),
  }, template({ type: "select_lineup", roster: own.map((set) => toID(set.species)) }),
  lineup(own, other, mode === "first"));
  playLineup(battle, side, own, pick);
  playLineup(battle, foe, other, lineup(other, own, false));
  while (!battle.ended && battle.turn <= limit) {
    collectReveals(battle.log.slice(eventOffset), publicFacts);
    eventOffset = battle.log.length;
    battle.sides.forEach((seat) => seat.active.filter(Boolean).forEach((mon) => seen.add(mon)));
    // Prepare both choices before submitting either one.
    const next = [];
    for (const [index, seat] of battle.sides.entries()) {
      if (seat.activeRequest?.wait) continue;
      const view = clocklessView(battle, seat, publicFacts, seen);
      const slots = legalSlots(battle, seat);
      const fallback = cpuChoice(seat, slots, view, rosters[index]);
      let choice = fallback;
      if (seat === side && mode !== "first") {
        choice = await decision("moving", view, template({ type: "doubles_turn", slots }), fallback);
      } else if (seat === side) {
        const picks = slots.map((slot) => slot.options.find((option) => option.targets?.includes(1))
          || slot.options.find((option) => option.type === "move") || slot.options[0]);
        if (picks[0].type !== "switch" || picks[0].species !== picks[1].species) {
          const pickTarget = (option) => ({ ...option, target: option.targets?.find((x) => x > 0) ?? option.targets?.[0] });
          choice = { slot_0: pickTarget(picks[0]), slot_1: pickTarget(picks[1]) };
        }
      }
      next.push([seat, choice]);
    }
    if (!next.length) throw new Error("Simulator asked neither side for a decision.");
    for (const [seat, choice] of next) {
      if (!choice || !battle.choose(seat.id, command(seat, choice))) {
        repairs++;
        seat.clearChoice();
        seat.autoChoose();
        if (battle.allChoicesDone()) battle.commitChoices();
        continue;
      }
      if (seat === side) {
        for (const action of [choice.slot_0, choice.slot_1]) {
          const key = action.move_id ?? action.type;
          counts[key] = (counts[key] ?? 0) + 1;
        }
      }
    }
  }
  const result = battle.winner === agentName ? "win" : battle.winner ? "loss" : "tie";
  let openingKoMargin = 0;
  for (const event of battle.log) {
    if (event === "|turn|3") break;
    if (event.startsWith("|faint|")) openingKoMargin += event.slice(7, 9) === agentName ? -1 : 1;
  }
  emit({
    result, turns: Math.min(battle.turn, limit), reached_limit: !battle.ended, repairs,
    moves: counts, opening_ko_margin: openingKoMargin,
  });
}

run().then(() => process.stdin.destroy(), (error) => {
  console.error(error.stack);
  process.exitCode = 1;
  process.stdin.destroy();
});
