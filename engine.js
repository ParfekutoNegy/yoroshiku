export const WILD = "卍";
export const WINDOW_MS = 15000;
export const FINAL_WINDOW_MS = 20000;
const MIN_WORD_CARDS = 3;
const MIN_KANJI_CARDS = 2;
const SMALL_KANA = { "つ": "っ", "や": "ゃ", "ゆ": "ゅ", "よ": "ょ" };
const DEFINITION_PRIORITY = {
  needs_review: 0,
  draft: 1,
  reviewed: 2,
  reviewed_common: 3,
};

function readingVariants(reading) {
  let variants = [""];
  for (const kana of reading) {
    const small = SMALL_KANA[kana];
    variants = variants.flatMap(prefix => small ? [prefix + kana, prefix + small] : [prefix + kana]);
  }
  return variants;
}

export function hasEnoughCards(total, kanji) {
  return total >= MIN_WORD_CARDS && kanji >= MIN_KANJI_CARDS;
}

const CPU_DELAY_RANGES = {
  strong: [3000, 12000],
  medium: [5000, 20000],
  weak: [10000, 25000],
};

export function cpuAnswerDelay(difficulty, random = Math.random) {
  const [min, max] = CPU_DELAY_RANGES[difficulty];
  const delay = min + random() * (max - min);
  return delay < WINDOW_MS ? delay : Infinity;
}
export const SPECIALS = new Map([
  ["夜露死苦", { reading: "よろしく", label: "宜しく", meaning: "あいさつやお願いをするときに使う言葉。" }],
  ["愛羅武勇", { reading: "アイラブユー", label: "I love you", meaning: "「あなたを愛しています」という気持ちを伝える言葉。" }],
]);

export const choose = (items, random = Math.random) => items[Math.floor(random() * items.length)];

function answerPriority(answer) {
  return answer.special
    ? DEFINITION_PRIORITY.reviewed_common
    : DEFINITION_PRIORITY[answer.quality] ?? DEFINITION_PRIORITY.draft;
}

export function chooseCpuMove(moves, random = Math.random) {
  let bestPriority = DEFINITION_PRIORITY.needs_review;
  let candidates = [];
  for (const move of moves) {
    const priority = answerPriority(move.answer);
    if (priority === DEFINITION_PRIORITY.needs_review || priority < bestPriority) continue;
    if (priority > bestPriority) {
      bestPriority = priority;
      candidates = [];
    }
    candidates.push(move);
  }
  return candidates.length ? choose(candidates, random) : undefined;
}

export function makeDeck(cards, random = Math.random) {
  const deck = [];
  for (const [symbol, [count, ...readings]] of Object.entries(cards)) {
    const variants = [...new Set(readings.flatMap(readingVariants))];
    for (let index = 0; index < count; index++) {
      deck.push({ id: deck.length, symbol, readings, variants });
    }
  }
  for (let index = deck.length - 1; index > 0; index--) {
    const other = Math.floor(random() * (index + 1));
    [deck[index], deck[other]] = [deck[other], deck[index]];
  }
  return deck;
}

export function makeTrie(words, details) {
  const root = { children: new Map() };
  for (const [reading, spellings] of Object.entries(words)) {
    let node = root;
    for (const kana of reading) {
      if (!node.children.has(kana)) node.children.set(kana, { children: new Map() });
      node = node.children.get(kana);
    }
    const [label, meaning, language, quality = "draft"] = details[reading] ?? [spellings[0], "", "ja"];
    node.answer = { reading, label, meaning, language, quality: meaning ? quality : "needs_review" };
  }
  return root;
}

function read(node, reading) {
  for (const kana of reading) {
    node = node.children.get(kana);
    if (!node) return null;
  }
  return node;
}

export function checkAnswer(cards, trie) {
  const ordinary = cards.filter(card => card.symbol !== WILD);
  const wildCount = cards.length - ordinary.length;
  if (wildCount && (wildCount !== 2 || cards[0].symbol !== WILD || cards.at(-1).symbol !== WILD)) {
    return { error: "卍は2枚選び、言葉の前後に1枚ずつ置いてください。" };
  }
  if (!hasEnoughCards(cards.length, ordinary.length)) {
    return { error: "漢字カードを2枚以上使い、合計3枚以上にしてください。" };
  }
  const special = SPECIALS.get(ordinary.map(card => card.symbol).join(""));
  if (special) return { ...special, special: true };
  let nodes = new Set([trie]);
  for (const card of ordinary) {
    const next = new Set();
    for (const node of nodes) {
      for (const reading of card.variants) {
        const child = read(node, reading);
        if (child) next.add(child);
      }
    }
    nodes = next;
  }
  let bestAnswer;
  for (const { answer } of nodes) {
    if (answer && (!bestAnswer || answerPriority(answer) > answerPriority(bestAnswer))) bestAnswer = answer;
  }
  if (bestAnswer) return bestAnswer;
  return { error: "選んだ読みで作れる名詞が辞書にありません。" };
}

export function findMoves(board, trie) {
  const groups = new Map();
  for (const card of board) {
    if (!groups.has(card.symbol)) groups.set(card.symbol, []);
    groups.get(card.symbol).push(card);
  }
  const wilds = groups.get(WILD) ?? [];
  const decorations = wilds.length >= 2 ? wilds.slice(0, 2) : [];
  groups.delete(WILD);
  const moves = new Map();
  const path = [];
  function add(cards, answer) {
    if (!hasEnoughCards(cards.length + decorations.length, cards.length)) return;
    const key = cards.map(card => card.symbol).join("");
    const previous = moves.get(key);
    if (previous && (previous.answer.special || answerPriority(previous.answer) >= answerPriority(answer))) return;
    const played = decorations.length ? [decorations[0], ...cards, decorations[1]] : [...cards];
    moves.set(key, { cards: played, answer });
  }
  for (const [spelling, special] of SPECIALS) {
    const counts = new Map();
    const cards = [];
    for (const symbol of spelling) {
      const count = counts.get(symbol) ?? 0;
      const card = groups.get(symbol)?.[count];
      if (!card) break;
      cards.push(card);
      counts.set(symbol, count + 1);
    }
    if (cards.length === spelling.length) add(cards, { ...special, special: true });
  }
  function walk(node) {
    if (node.answer) add(path, node.answer);
    if (!node.children.size) return;
    for (const group of groups.values()) {
      if (!group.length) continue;
      const card = group.pop();
      path.push(card);
      for (const reading of card.variants) {
        const child = read(node, reading);
        if (child) walk(child);
      }
      path.pop();
      group.push(card);
    }
  }
  walk(trie);
  return [...moves.values()];
}
