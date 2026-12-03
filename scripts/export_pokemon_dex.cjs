// Run from the repository root with Pokémon Showdown installed (see GAMES.md).
const fs = require("node:fs");
const path = require("node:path");
const { Dex } = require("pokemon-showdown");
const { version } = require("pokemon-showdown/package.json");

const gen9 = Dex.forGen(9);
const species = gen9.species.all().filter((entry) => entry.exists && entry.gen <= 9);
const moves = gen9.moves.all().filter((entry) => entry.exists && entry.gen <= 9);
const types = gen9.types.all().filter((entry) => entry.exists);
const snapshot = {
  source: `pokemon-showdown@${version} (Gen 9)`,
  species: Object.fromEntries(species.map((entry) => [entry.id, [entry.types, entry.baseStats.spe, entry.baseStats]])),
  moves: Object.fromEntries(moves.map((entry) => [
    entry.id,
    [entry.type, entry.category, entry.basePower, entry.priority, entry.target, entry.accuracy],
  ])),
  multi_hit: Object.fromEntries(moves.filter((entry) => entry.multihit).map((entry) => [entry.id, entry.multihit])),
  guaranteed_critical: moves.filter((entry) => entry.willCrit).map((entry) => entry.id),
  effectiveness: Object.fromEntries(types.map((attack) => [
    attack.name,
    Object.fromEntries(types.map((defense) => [
      defense.name,
      gen9.getImmunity(attack.name, defense.name) ? 2 ** gen9.getEffectiveness(attack.name, defense.name) : 0,
    ])),
  ])),
};
fs.writeFileSync(path.join(__dirname, "../examples/llm/pokemon_dex.json"), JSON.stringify(snapshot) + "\n");
