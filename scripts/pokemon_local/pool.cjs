// A representative local draft pool with conventional doubles sets.
const entries = [
  ["Incineroar", "Sitrus Berry", "Intimidate", "Careful", "fakeout flareblitz knockoff partingshot"],
  ["Rillaboom", "Assault Vest", "Grassy Surge", "Adamant", "fakeout grassyglide woodhammer uturn"],
  ["Urshifu-Rapid-Strike", "Mystic Water", "Unseen Fist", "Jolly", "surgingstrikes closecombat aquajet protect"],
  ["Amoonguss", "Rocky Helmet", "Regenerator", "Relaxed", "spore ragepowder pollenpuff protect"],
  ["Tornadus", "Covert Cloak", "Prankster", "Timid", "tailwind bleakwindstorm taunt protect"],
  ["Flutter Mane", "Booster Energy", "Protosynthesis", "Timid", "moonblast shadowball dazzlinggleam protect"],
  ["Gholdengo", "Life Orb", "Good as Gold", "Modest", "makeitrain shadowball nastyplot protect"],
  ["Landorus-Therian", "Choice Scarf", "Intimidate", "Jolly", "stompingtantrum rockslide uturn earthquake"],
  ["Dragonite", "Choice Band", "Inner Focus", "Adamant", "extremespeed dragonclaw icespinner stompingtantrum"],
  ["Ogerpon-Wellspring", "Wellspring Mask", "Water Absorb", "Jolly", "ivycudgel hornleech followme spikyshield"],
  ["Chi-Yu", "Choice Specs", "Beads of Ruin", "Timid", "heatwave darkpulse overheat snarl"],
  ["Farigiraf", "Safety Goggles", "Armor Tail", "Quiet", "trickroom psychic helpinghand protect"],
  ["Ursaluna-Bloodmoon", "Throat Spray", "Mind's Eye", "Quiet", "bloodmoon hypervoice earthpower protect"],
  ["Glimmora", "Focus Sash", "Toxic Debris", "Timid", "powergem sludgebomb stealthrock mortalspin"],
  ["Iron Treads", "Clear Amulet", "Quark Drive", "Jolly", "highhorsepower ironhead rapidspin stealthrock"],
  ["Tyranitar", "Weakness Policy", "Sand Stream", "Adamant", "rockslide knockoff lowkick protect"],
  ["Pelipper", "Damp Rock", "Drizzle", "Modest", "hurricane weatherball tailwind wideguard"],
  ["Gyarados", "Lum Berry", "Intimidate", "Adamant", "waterfall icywind taunt protect"],
  ["Ribombee", "Mental Herb", "Shield Dust", "Timid", "stickyweb moonblast pollenpuff protect"],
  ["Samurott-Hisui", "Black Glasses", "Sharpness", "Adamant", "ceaselessedge aquacutter aquajet protect"],
];

module.exports = entries.map(([species, item, ability, nature, moves]) => {
  const physical = ["Adamant", "Jolly"].includes(nature);
  const slow = ["Quiet", "Relaxed"].includes(nature);
  return {
    name: species,
    species,
    item,
    ability,
    nature,
    moves: moves.split(" "),
    level: 50,
    evs: {
      hp: slow || nature === "Careful" ? 252 : 4,
      [physical ? "atk" : "spa"]: 252,
      spe: slow || nature === "Careful" ? 0 : 252,
    },
    ivs: { spe: slow ? 0 : 31 },
  };
});
