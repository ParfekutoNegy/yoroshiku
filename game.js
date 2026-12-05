import { WILD, WINDOW_MS, FINAL_WINDOW_MS, hasEnoughCards, chooseCpuMove, makeDeck, makeTrie, checkAnswer, findMoves, cpuAnswerDelay } from "./engine.js";

const $ = id => document.getElementById(id);
const CPU_NAMES = {
  strong: ["タケル", "リュウジ", "レイナ"],
  medium: ["ヒロキ", "マコト", "ツヨシ"],
  weak: ["テッペイ", "アヤ", "ノブオ"],
};
const ui = Object.fromEntries([
  "start", "difficulty", "scores", "remaining", "timer", "bar", "board", "status",
  "selected", "reading", "undo", "clearSelection", "submit", "log",
  "wordReveal", "continueRound", "revealedPlayer", "revealedWord", "revealedReading", "revealedSpelling", "revealedMeaning",
].map(id => [id, $(id)]));
let cards;
let trie;
let deck = [];
let board = [];
let selection = [];
let players = playerNames(ui.difficulty.value);
let scores = players.map(() => 0);
let active = false;
let deadline = 0;
let roundMs = WINDOW_MS;
let cpuDifficulty;
let cpuAt = Infinity;
let cpuMove;
let tickId;
const buttons = new Map();

function playerNames(difficulty) {
  return ["あなた", ...CPU_NAMES[difficulty]];
}

function say(message, error = false) {
  ui.status.textContent = message;
  ui.status.dataset.error = error;
}

function log(message) {
  const item = document.createElement("li");
  item.textContent = message;
  ui.log.prepend(item);
}

function showScores() {
  ui.scores.replaceChildren(...players.map((name, index) => {
    const item = document.createElement("li");
    const title = document.createElement("span");
    const score = document.createElement("strong");
    title.textContent = name;
    score.textContent = scores[index] + "点";
    item.append(title, score);
    return item;
  }));
}

function showSelection() {
  const ranks = new Map(selection.map((card, index) => [card.id, index + 1]));
  for (const [id, button] of buttons) {
    button.disabled = !active || ui.wordReveal.open;
    const rank = ranks.get(id);
    button.setAttribute("aria-pressed", Boolean(rank));
    const number = button.querySelector(".order");
    number.hidden = !rank;
    number.textContent = rank ?? "";
  }
  ui.selected.textContent = selection.map(card => card.symbol).join(" ") || "カードを順番に選ぶ";
  const ordinary = selection.filter(card => card.symbol !== WILD);
  ui.reading.textContent = ordinary.map(card => card.readings.join("/")).join(" ＋ ");
  ui.submit.disabled = !active || !hasEnoughCards(selection.length, ordinary.length);
  ui.undo.disabled = !active || !selection.length;
  ui.clearSelection.disabled = ui.undo.disabled;
}

function renderBoard() {
  ui.remaining.textContent = deck.length;
  const present = new Set(board.map(card => card.id));
  for (const [id, button] of buttons) {
    if (!present.has(id)) {
      button.remove();
      buttons.delete(id);
    }
  }
  for (const card of board) {
    if (buttons.has(card.id)) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = card.symbol === WILD ? "card wild" : "card";
    const letter = document.createElement("span");
    const reading = document.createElement("span");
    const order = document.createElement("span");
    letter.textContent = card.symbol;
    reading.className = "kana";
    reading.textContent = card.readings.join("／")  ;
    order.className = "order";
    order.setAttribute("aria-hidden", "true");
    button.append(letter, reading, order);
    button.addEventListener("click", () => {
      if (!active || ui.wordReveal.open) return;
      if (selection.includes(card)) selection = selection.filter(item => item !== card);
      else selection.push(card);
      showSelection();
    });
    buttons.set(card.id, button);
    ui.board.append(button);
  }
  showSelection();
}

function clock(now) {
  const remaining = Math.max(0, deadline - now);
  ui.timer.textContent = Math.ceil(remaining / 1000) + " 秒";
  ui.bar.style.width = 100 * remaining / roundMs + "%";
}

function finish() {
  active = false;
  ui.difficulty.disabled = false;
  clearInterval(tickId);
  ui.timer.textContent = "終了";
  ui.bar.style.width = "0";
  for (const button of buttons.values()) button.disabled = true;
  const best = Math.max(...scores);
  const winners = players.filter((_, index) => scores[index] === best);
  const message = winners.length === 1
    ? winners[0] + "の勝ち！ " + best + "点"
    : winners.join("・") + "が同率首位（" + best + "点）";
  say(message);
  log(message);
  ui.start.textContent = "決闘開始";
  selection = [];
  showSelection();
}

function openWindow() {
  renderBoard();
  const moves = findMoves(board, trie);
  if (!deck.length && !moves.length) {
    finish();
    return;
  }
  const now = performance.now();
  roundMs = deck.length ? WINDOW_MS : FINAL_WINDOW_MS;
  deadline = now + roundMs;
  cpuMove = chooseCpuMove(moves);
  cpuAt = cpuMove ? now + cpuAnswerDelay(cpuDifficulty) : Infinity;
  clock(now);
}

function showReveal(player, points, spelling, answer) {
  ui.revealedPlayer.textContent = players[player] + "　＋" + points + "点";
  ui.revealedWord.textContent = spelling;
  ui.revealedReading.textContent = answer.reading;
  ui.revealedSpelling.textContent = answer.label;
  ui.revealedMeaning.textContent = answer.quality === "needs_review"
    ? "辞書に登録されている名詞です。意味の説明は確認中です。"
    : answer.meaning;
  ui.timer.textContent = "正解";
  ui.bar.style.width = "0";
  ui.wordReveal.showModal();
}

function take(player, played, answer) {
  const ids = new Set(played.map(card => card.id));
  board = board.filter(card => !ids.has(card.id));
  const points = played.length;
  scores[player] += points;
  selection = [];
  const reading = answer.reading && answer.reading !== answer.label ? "（" + answer.reading + "）" : "";
  const spelling = played.map(card => card.symbol).join("");
  const message = players[player] + "「" + spelling + "」 " +
    answer.label + reading + " ＋" + points + "点" + (answer.special ? " ／ 特別役" : "");
  say(message);
  log(message);
  while (board.length < 5 && deck.length) board.push(deck.pop());
  showScores();
  showReveal(player, points, spelling, answer);
  renderBoard();
}

function tick() {
  if (!active || ui.wordReveal.open) return false;
  const now = performance.now();
  if (now >= cpuAt && cpuAt < deadline) {
    const player = 1 + Math.floor(Math.random() * (players.length - 1));
    take(player, cpuMove.cards, cpuMove.answer);
    return true;
  }
  if (now >= deadline) {
    if (!deck.length) finish();
    else {
      board.push(deck.pop());
      say("正解が出なかったため、山札から1枚追加しました。");
      openWindow();
    }
    return true;
  }
  clock(now);
  return false;
}

function start() {
  cpuDifficulty = ui.difficulty.value;
  players = playerNames(cpuDifficulty);
  ui.difficulty.disabled = true;
  clearInterval(tickId);
  ui.wordReveal.close();
  deck = makeDeck(cards);
  board = deck.splice(-5);
  selection = [];
  scores = players.map(() => 0);
  active = true;
  ui.log.replaceChildren();
  ui.board.replaceChildren();
  buttons.clear();
  ui.start.textContent = "決闘終了";
  showScores();
  say("読みをつなげて、名詞を作りましょう。");
  openWindow();
  if (active) tickId = setInterval(tick, 100);
}

ui.wordReveal.addEventListener("cancel", event => event.preventDefault());
ui.continueRound.addEventListener("click", () => {
  if (!ui.wordReveal.open) return;
  ui.wordReveal.close();
  openWindow();
});
ui.start.addEventListener("click", () => {
  if (active) finish();
  else start();
});
ui.difficulty.addEventListener("change", () => {
  if (cpuDifficulty) return;
  players = playerNames(ui.difficulty.value);
  showScores();
});
ui.undo.addEventListener("click", () => {
  selection.pop();
  showSelection();
});
ui.clearSelection.addEventListener("click", () => {
  selection = [];
  showSelection();
});
ui.submit.addEventListener("click", () => {
  if (!active || ui.wordReveal.open || tick()) return;
  const answer = checkAnswer(selection, trie);
  if (answer.error) say(answer.error, true);
  else take(0, selection, answer);
});

async function load(file) {
  const response = await fetch(file);
  if (!response.ok) throw new Error(file);
  return response.json();
}

showScores();
try {
  const [cardData, dictionary, details] = await Promise.all([
    load("cards.json"), load("nouns.json"), load("word-details.json"),
  ]);
  cards = cardData;
  trie = makeTrie(dictionary, details);
  ui.start.disabled = false;
  ui.start.textContent = "決闘開始";
  say("「決闘開始」で、あなたとCPU3人の決闘が始まります。");
} catch (error) {
  console.error(error);
  say("カードか辞書を読み込めませんでした。ページを再読み込みしてください。", true);
}
