/* Not Built For This. No libraries, no outside requests.
   The data is prepared by src/notbuilt/build_page.py. */
"use strict";

const COORD_SCALE = 100000; // must match build_page.py
const LAT_SQUEEZE = Math.cos((43.72 * Math.PI) / 180); // a degree of longitude is shorter here
const ABOVE = 115; // an audience index this high or higher is "clearly above average"
const BELOW = 85; // and this low or lower is "clearly below"
const GROUP_NAMES = {
  students: "Students' age", tech: "Tech", finance: "Finance", health: "Health",
  trades: "Trades", sales: "Sales", seniors: "Seniors",
};
const CLASS_WORDS = {
  Local: "local street", Collector: "collector street", "Major Arterial": "major arterial road",
  "Minor Arterial": "minor arterial road", Expressway: "expressway", Ramp: "ramp",
};

const $ = (id) => document.getElementById(id);
const canvas = $("map");
const context = canvas.getContext("2d");
const snapshot = document.createElement("canvas"); // last full drawing, reused while moving

let data = null; // map.json
let page = null; // page.json
let who = null; // who.json, arrives later
let lines = []; // one Float32Array of x,y per segment
let boxes = []; // [minX, minY, maxX, maxY] per segment
let members = []; // segment rows of each street
let joints = new Map(); // "x,y" of a segment end -> street ids meeting there
let layers = {};
let oddRows = new Set();
let view = { k: 1, x: 0, y: 0 }; // screen = world * k + (x, y)
let drawnView = null;
let selected = null; // { street, row }
let spotRows = [];
let currentView = "street";

/* ---------- small helpers ---------- */

/** Make an element. Text always goes in as text, never as HTML. */
function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children.filter((child) => child !== null && child !== ""));
  return node;
}

const number = (value) => value.toLocaleString("en-CA");
const streetOf = (row) => data.streets[data.n[row]];
const statusOf = (row) => data.statuses[data.s[row]];
const percent = (p) => (p < 1 ? "under 1%" : p > 99 ? "over 99%" : `about ${p}%`);

/** The other streets at each end of a segment, to say which stretch we mean. */
function stretch(row) {
  const line = lines[row];
  const found = [];
  for (const at of [0, line.length - 2]) {
    const here = joints.get(`${line[at]},${line[at + 1]}`) || [];
    const other = [...here].map((s) => data.streets[s][0])
      .find((name) => name !== streetOf(row)[0] && !name.includes("Ramp") && !found.includes(name));
    if (other) found.push(other);
  }
  if (found.length === 2) return `between ${found[0]} and ${found[1]}`;
  return found.length ? `at ${found[0]}` : "";
}

/* ---------- reading the data ---------- */

function prepare() {
  members = data.streets.map(() => []);
  data.g.forEach((packed, row) => {
    const line = new Float32Array(packed.length);
    let lon = 0;
    let lat = 0;
    const box = [Infinity, Infinity, -Infinity, -Infinity];
    for (let i = 0; i < packed.length; i += 2) {
      lon += packed[i];
      lat += packed[i + 1];
      // Measured from a point downtown so the numbers stay small and precise.
      const x = (lon + 79.38 * COORD_SCALE) * LAT_SQUEEZE;
      const y = 43.72 * COORD_SCALE - lat;
      line[i] = x;
      line[i + 1] = y;
      box[0] = Math.min(box[0], x);
      box[1] = Math.min(box[1], y);
      box[2] = Math.max(box[2], x);
      box[3] = Math.max(box[3], y);
    }
    lines.push(line);
    boxes.push(box);
    members[data.n[row]].push(row);
    for (const at of [0, line.length - 2]) {
      const key = `${line[at]},${line[at + 1]}`;
      if (!joints.has(key)) joints.set(key, new Set());
      joints.get(key).add(data.n[row]);
    }
  });

  layers = { local: new Path2D(), collector: new Path2D(), main: new Path2D(), within: new Path2D(), over: new Path2D() };
  data.g.forEach((_, row) => {
    const status = statusOf(row);
    const roadClass = data.classes[data.c[row]];
    let layer = roadClass === "Local" ? layers.local : roadClass === "Collector" ? layers.collector : layers.main;
    if (status === "over" || status === "within") layer = layers[status];
    addLine(layer, lines[row]);
  });
}

function addLine(path, line) {
  path.moveTo(line[0], line[1]);
  for (let i = 2; i < line.length; i += 2) path.lineTo(line[i], line[i + 1]);
}

/* ---------- drawing ---------- */

function stroke(path, colour, pixels, alpha = 1) {
  context.strokeStyle = colour;
  context.lineWidth = pixels / view.k;
  context.globalAlpha = alpha;
  context.stroke(path);
  context.globalAlpha = 1;
}

/** The slow, sharp drawing of the whole map, kept as a picture for moving. */
function drawFull() {
  if (!data) return;
  const ratio = canvas.width / canvas.clientWidth;
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.setTransform(ratio * view.k, 0, 0, ratio * view.k, ratio * view.x, ratio * view.y);
  context.lineCap = "round";
  context.lineJoin = "round";
  const near = Math.min(3, Math.max(0.5, Math.sqrt(view.k / 0.02))); // thicker when zoomed in
  stroke(layers.local, "#323c49", 0.6 * near);
  stroke(layers.collector, "#465263", 0.9 * near);
  stroke(layers.main, "#647184", 1.2 * near);
  stroke(layers.within, "#56b8d6", 0.9 * near);
  stroke(layers.over, "#ff5a36", 6 * near, 0.28); // the glow
  stroke(layers.over, "#ff6a48", 1.9 * near);
  snapshot.width = canvas.width;
  snapshot.height = canvas.height;
  snapshot.getContext("2d").drawImage(canvas, 0, 0);
  drawnView = { ...view };
  drawMarks();
}

/** While moving: stretch the last picture, which is fast enough for a phone. */
function drawMoving() {
  if (!drawnView) return drawFull();
  const ratio = canvas.width / canvas.clientWidth;
  const scale = view.k / drawnView.k;
  context.setTransform(1, 0, 0, 1, 0, 0);
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.drawImage(snapshot, ratio * (view.x - drawnView.x * scale), ratio * (view.y - drawnView.y * scale),
    snapshot.width * scale, snapshot.height * scale);
  drawMarks();
}

/** Street names, the chosen street and the numbered spots, drawn on top. */
function drawMarks() {
  const ratio = canvas.width / canvas.clientWidth;
  context.setTransform(ratio * view.k, 0, 0, ratio * view.k, ratio * view.x, ratio * view.y);
  context.lineCap = "round";
  if (selected) {
    const whole = new Path2D();
    members[selected.street].forEach((row) => addLine(whole, lines[row]));
    stroke(whole, "#ffffff", 9, 0.22);
    const one = new Path2D();
    addLine(one, lines[selected.row]);
    stroke(one, "#ffffff", 9);
    stroke(one, statusOf(selected.row) === "over" ? "#ff5a36" : statusOf(selected.row) === "within" ? "#2f91b0" : "#59636f", 5);
  }
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  if (view.k > 0.12) drawNames();
  spotRows.forEach((row, i) => {
    const [x, y] = middle(row);
    context.beginPath();
    context.arc(x, y, 12, 0, 2 * Math.PI);
    context.fillStyle = "#ffffff";
    context.fill();
    context.fillStyle = "#090c10";
    context.font = "700 12px system-ui, sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText(String(i + 1), x, y);
  });
}

function middle(row) {
  const line = lines[row];
  const i = Math.floor((line.length / 2 - 1) / 2) * 2;
  return [((line[i] + line[i + 2]) / 2) * view.k + view.x, ((line[i + 1] + line[i + 3]) / 2) * view.k + view.y];
}

function drawNames() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const used = new Set();
  const placed = [];
  context.font = "12px system-ui, sans-serif";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.lineWidth = 4;
  context.strokeStyle = "#090c10";
  context.fillStyle = "#cdd5df";
  for (let row = 0; row < lines.length; row += 1) {
    const box = boxes[row];
    if (used.has(data.n[row])) continue;
    if (box[2] * view.k + view.x < 0 || box[0] * view.k + view.x > width) continue;
    if (box[3] * view.k + view.y < 0 || box[1] * view.k + view.y > height) continue;
    const line = lines[row];
    const last = line.length - 2;
    const dx = line[last] - line[0];
    const dy = line[last + 1] - line[1];
    const name = streetOf(row)[0];
    if (Math.hypot(dx, dy) * view.k < context.measureText(name).width + 10) continue;
    const [x, y] = middle(row);
    if (placed.some(([px, py]) => Math.hypot(px - x, py - y) < 70)) continue;
    let angle = Math.atan2(dy, dx);
    if (Math.abs(angle) > Math.PI / 2) angle += Math.PI; // never upside down
    context.save();
    context.translate(x, y);
    context.rotate(angle);
    context.strokeText(name, 0, 0);
    context.fillText(name, 0, 0);
    context.restore();
    used.add(data.n[row]);
    placed.push([x, y]);
  }
}

let frame = 0;
let settle = 0;
function moved() {
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(drawMoving);
  clearTimeout(settle);
  settle = setTimeout(drawFull, 140);
}

/* ---------- moving around ---------- */

/** The part of the screen the panel does not cover. */
function openArea() {
  const panel = $("panel").getBoundingClientRect();
  if (window.innerWidth <= 760) return { left: 0, top: 0, width: window.innerWidth, height: panel.top };
  return { left: panel.width, top: 0, width: window.innerWidth - panel.width, height: window.innerHeight };
}

function fit(rows, minSize = 500) {
  let [a, b, c, d] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const row of rows) {
    const box = boxes[row];
    [a, b, c, d] = [Math.min(a, box[0]), Math.min(b, box[1]), Math.max(c, box[2]), Math.max(d, box[3])];
  }
  const area = openArea();
  view.k = Math.min(area.width / Math.max(c - a, minSize), area.height / Math.max(d - b, minSize)) * 0.88;
  view.x = area.left + area.width / 2 - ((a + c) / 2) * view.k;
  view.y = area.top + area.height / 2 - ((b + d) / 2) * view.k;
  drawFull();
}

const fitCity = () => fit(lines.keys(), 1);

function zoom(factor, x, y) {
  const area = openArea();
  const cx = x ?? area.left + area.width / 2;
  const cy = y ?? area.top + area.height / 2;
  const k = Math.min(2, Math.max(0.005, view.k * factor));
  view.x = cx - ((cx - view.x) * k) / view.k;
  view.y = cy - ((cy - view.y) * k) / view.k;
  view.k = k;
  moved();
}

function pan(dx, dy) {
  view.x += dx;
  view.y += dy;
  moved();
}

/** The segment under a tap, or null. */
function segmentAt(x, y) {
  const wx = (x - view.x) / view.k;
  const wy = (y - view.y) / view.k;
  let best = null;
  let bestDistance = 14 / view.k;
  lines.forEach((line, row) => {
    const box = boxes[row];
    if (wx < box[0] - bestDistance || wx > box[2] + bestDistance) return;
    if (wy < box[1] - bestDistance || wy > box[3] + bestDistance) return;
    for (let i = 0; i < line.length - 2; i += 2) {
      const dx = line[i + 2] - line[i];
      const dy = line[i + 3] - line[i + 1];
      const t = Math.max(0, Math.min(1, ((wx - line[i]) * dx + (wy - line[i + 1]) * dy) / (dx * dx + dy * dy || 1)));
      const distance = Math.hypot(wx - line[i] - t * dx, wy - line[i + 1] - t * dy);
      if (distance < bestDistance) [best, bestDistance] = [row, distance];
    }
  });
  return best;
}

function listenToMap() {
  const pointers = new Map();
  let travelled = 0;
  canvas.addEventListener("pointerdown", (event) => {
    canvas.setPointerCapture(event.pointerId);
    if (!pointers.size) travelled = 0;
    pointers.set(event.pointerId, [event.clientX, event.clientY]);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!pointers.has(event.pointerId)) return;
    const before = [...pointers.values()];
    const old = pointers.get(event.pointerId);
    pointers.set(event.pointerId, [event.clientX, event.clientY]);
    const after = [...pointers.values()];
    travelled += Math.abs(event.clientX - old[0]) + Math.abs(event.clientY - old[1]);
    if (after.length === 1) pan(event.clientX - old[0], event.clientY - old[1]);
    if (after.length === 2) { // pinch
      const size = ([p, q]) => Math.hypot(p[0] - q[0], p[1] - q[1]);
      zoom(size(after) / (size(before) || 1), (after[0][0] + after[1][0]) / 2, (after[0][1] + after[1][1]) / 2);
      travelled += 10;
    }
  });
  canvas.addEventListener("pointerup", (event) => {
    pointers.delete(event.pointerId);
    if (travelled > 6 || pointers.size || !data) return;
    const row = segmentAt(event.clientX, event.clientY);
    if (row !== null) choose(data.n[row], row, false);
  });
  canvas.addEventListener("pointercancel", (event) => pointers.delete(event.pointerId));
  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    zoom(Math.exp(-event.deltaY * 0.0015), event.clientX, event.clientY);
  }, { passive: false });
  canvas.addEventListener("keydown", (event) => {
    const steps = { ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] };
    if (steps[event.key]) pan(...steps[event.key]);
    else if (event.key === "+" || event.key === "=") zoom(1.4);
    else if (event.key === "-") zoom(1 / 1.4);
    else return;
    event.preventDefault();
  });
  $("zoom-in").addEventListener("click", () => zoom(1.6));
  $("zoom-out").addEventListener("click", () => zoom(1 / 1.6));
  $("zoom-all").addEventListener("click", () => data && fitCity());
}

function resize() {
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(canvas.clientWidth * ratio);
  canvas.height = Math.round(canvas.clientHeight * ratio);
  drawFull();
}

/* ---------- search ---------- */

const SHORT = {
  street: "st", avenue: "ave", av: "ave", road: "rd", drive: "dr", boulevard: "blvd", crescent: "cres",
  court: "crt", ct: "crt", place: "pl", terrace: "ter", lane: "lane", parkway: "pkwy", square: "sq",
  gardens: "gdns", circle: "crcl", heights: "hts", west: "w", east: "e", north: "n", south: "s", saint: "st",
};
const words = (text) => text.toLowerCase().replace(/['’.]/g, "").split(/[^a-z0-9]+/).filter(Boolean);
let index = []; // per street: its words, each with the long spelling too

function buildIndex() {
  const long = {};
  for (const [full, short] of Object.entries(SHORT)) (long[short] ||= []).push(full);
  index = data.streets.map(([name], id) => ({
    id, parts: words(name).map((word) => [word, SHORT[word] || word, ...(long[SHORT[word] || word] || [])]),
  }));
}

/** Every typed word must start some word of the name, in the same order. */
function search(text) {
  const typed = words(text);
  if (!typed.length) return [];
  const hits = [];
  for (const { id, parts } of index) {
    let at = 0;
    let score = 0;
    const ok = typed.every((word, i) => {
      const short = SHORT[word] || word;
      while (at < parts.length) {
        const forms = parts[at];
        at += 1;
        if (forms.includes(word) || forms.includes(short)) return true;
        if (forms.some((form) => form.startsWith(word))) { score += 1; return true; }
        if (i === 0) score += 5; // matched a later word of the name
      }
      return false;
    });
    if (ok) hits.push([score * 100 + parts.length - typed.length, id]);
  }
  hits.sort((a, b) => a[0] - b[0] || data.streets[a[1]][0].localeCompare(data.streets[b[1]][0]));
  return hits.slice(0, 8).map((hit) => hit[1]);
}

function listenToSearch() {
  const input = $("search");
  const list = $("suggestions");
  let found = [];
  let active = 0;

  const close = () => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  };
  const mark = () => {
    [...list.children].forEach((item, i) => item.setAttribute("aria-selected", String(i === active)));
    input.setAttribute("aria-activedescendant", `option-${active}`);
  };
  const pick = (id) => {
    close();
    input.value = data.streets[id][0];
    input.blur();
    $("panel").classList.remove("typing");
    choose(id, data.streets[id][3], true);
  };
  const show = () => {
    found = search(input.value);
    active = 0;
    list.replaceChildren(...found.map((id, i) => {
      const item = el("li", { role: "option", id: `option-${i}` },
        el("span", {}, data.streets[id][0]), el("small", {}, data.streets[id][2]));
      item.addEventListener("pointerdown", (event) => event.preventDefault());
      item.addEventListener("click", () => pick(id));
      return item;
    }));
    const none = input.value.trim() && !found.length;
    $("search-status").textContent = none
      ? `No Toronto street matches “${input.value.trim()}”. Check the spelling, or type only the first part of the name.`
      : "";
    if (!found.length) return close();
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    mark();
  };

  input.addEventListener("input", show);
  input.addEventListener("focus", () => { $("panel").classList.add("typing"); input.select(); });
  input.addEventListener("blur", () => { $("panel").classList.remove("typing"); close(); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") return close();
    if (!found.length) return;
    if (event.key === "Enter") { event.preventDefault(); pick(found[active]); }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (list.hidden) return show();
      active = (active + (event.key === "ArrowDown" ? 1 : found.length - 1)) % found.length;
      mark();
    }
  });
}

/* ---------- the street card ---------- */

/** Words for one segment: a heading for the verdict and a sentence under it. */
function verdict(row) {
  const status = statusOf(row);
  const chance = data.p[row];
  const model = chance < 0 ? "" : `The model puts the chance it is over the guideline at ${percent(chance)}.`;
  if (status === "over") return ["Over the city's guideline", ""];
  if (status === "within") return ["Within the city's guideline", ""];
  if (status === "old_count") return [`Counted in ${data.y[row]}: too old to judge`, `Counts before ${page.recent_year} are not used for a verdict.`];
  if (status === "check_first") return ["Never counted: worth checking", model];
  if (status === "not_counted") return ["Never counted", model];
  return [data.v[row] ? "No guideline comparison" : "Never counted",
    "This page only compares local and collector streets with the guideline."];
}

function bar(volume, limit) {
  const top = Math.max(volume, limit) * 1.25;
  const fill = el("div", { class: volume > limit ? "fill over" : "fill" });
  fill.style.width = `${(100 * volume) / top}%`;
  const mark = el("div", { class: "mark" }, el("span", {}, `guideline ${number(limit)}`));
  mark.style.left = `${(100 * limit) / top}%`;
  return el("div", { class: "bar", role: "img", "aria-label": `${number(volume)} vehicles a day against a guideline of ${number(limit)}` }, fill, mark);
}

function guideline(row) {
  if (!data.l[row]) return "";
  return data.l[row] === 2500
    ? "Guideline for a local street: under 2,500 vehicles a day."
    : "Guideline for a collector street: 2,500 to 8,000 vehicles a day.";
}

function whoDrives(row) {
  const section = el("section", {}, el("h3", {}, "Who drives here"));
  if (!who) {
    section.append(el("p", { class: "note" }, "Loading the neighbourhood estimate…"));
    return section;
  }
  const entry = who.rows[row];
  if (!entry) {
    section.append(el("p", { class: "note" }, "There isn't enough data for this stretch."));
    return section;
  }
  const [indexes, hoods] = entry;
  if (hoods.length) {
    section.append(el("p", { class: "note" }, "Where simulated drivers live:"),
      el("ul", { class: "mix" }, ...hoods.map(([hood, share]) =>
        el("li", {}, el("span", {}, who.hoods[hood]), el("span", {}, `${share}%`)))));
  }
  const notable = who.groups.map((group, i) => [group, indexes[i]])
    .filter(([, value]) => value >= ABOVE || value <= BELOW)
    .sort((a, b) => Math.abs(b[1] - 100) - Math.abs(a[1] - 100));
  if (notable.length) {
    section.append(el("p", { class: "note" }, "Compared with the city average:"),
      el("ul", { class: "mix" }, ...notable.map(([group, value]) => el("li", {},
        el("span", {}, GROUP_NAMES[group]),
        el("span", {}, `${Math.abs(value - 100)}% ${value > 100 ? "above" : "below"}`)))));
  } else {
    section.append(el("p", { class: "note" }, "No group stands clearly above or below the city average."));
  }
  section.append(el("p", { class: "note" }, "An estimate from home neighbourhoods in a simulation plus 2021 census shares. It does not describe real people."));
  return section;
}

/** One line someone can paste into a message. */
function summary(row) {
  const [name, slug, hood] = streetOf(row);
  const where = [name, stretch(row)].filter(Boolean).join(" ");
  const status = statusOf(row);
  let text;
  if (data.v[row]) {
    text = `${number(data.v[row])} vehicles a day counted in ${data.y[row]}`;
    if (status === "over" || status === "within") text += `, ${status} the city's guideline for a ${data.l[row] === 2500 ? "local" : "collector"} street`;
  } else {
    text = status === "check_first" ? "never counted, worth checking" : "never counted";
  }
  return `${where} (${hood}): ${text}. ${location.origin}${location.pathname}#${slug}`;
}

function copyButton(row) {
  const button = el("button", { type: "button", class: "action" }, "Copy result");
  const fallback = el("p", { class: "note", role: "status" });
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(summary(row));
      fallback.textContent = "Copied.";
    } catch {
      fallback.textContent = `Copy this: ${summary(row)}`;
    }
  });
  return el("div", {}, button, fallback);
}

/** What the rest of the street looks like, so one stretch is not mistaken for all. */
function others(street) {
  const rows = members[street];
  if (rows.length < 2) return "";
  const judged = rows.filter((row) => statusOf(row) === "over" || statusOf(row) === "within");
  const over = judged.filter((row) => statusOf(row) === "over").length;
  const counted = judged.length
    ? `${over} of ${judged.length} recently counted stretches with a guideline ${over === 1 ? "is" : "are"} over it.`
    : "No stretch has a recent count that can be compared with a guideline.";
  return el("p", { class: "note" }, `${counted} This street has ${rows.length} stretches: tap one on the map to see it.`);
}

function renderCard() {
  const { street, row } = selected;
  const [name, , hood] = data.streets[street];
  const [title, detail] = verdict(row);
  const volume = data.v[row];
  const roadClass = data.classes[data.c[row]];
  const card = $("card");
  card.replaceChildren(
    el("h2", { tabindex: "-1" }, name),
    el("p", { class: "where" }, [hood, stretch(row), CLASS_WORDS[roadClass]].filter(Boolean).join(" · ")),
    volume
      ? el("p", { class: "big" }, number(volume), el("span", { class: "unit" }, ` vehicles a day, counted ${data.y[row]}`))
      : el("p", { class: "note" }, "No vehicle count has been taken on this stretch."),
    el("p", { class: `verdict ${statusOf(row)}` }, title),
    el("p", { class: "note" }, [detail, guideline(row)].filter(Boolean).join(" ")),
    volume && data.l[row] ? bar(volume, data.l[row]) : "",
    oddRows.has(row) ? el("p", { class: "note" }, "This count looks unusual next to its surroundings, so treat it with care.") : "",
    others(street),
    whoDrives(row),
    copyButton(row),
  );
  card.hidden = false;
}

function choose(street, row, move) {
  selected = { street, row };
  showView("street");
  $("search").value = data.streets[street][0];
  $("search-status").textContent = "";
  renderCard();
  history.replaceState(null, "", `#${data.streets[street][1]}`);
  if (move) {
    fit(members[street].length > 40 ? [row] : members[street], 900);
  } else {
    drawFull();
  }
  $("panel").scrollTop = $("card").offsetTop - document.querySelector("header").offsetHeight;
}

/* ---------- the two lists ---------- */

function listItem(row, detail, stretchName) {
  const where = [stretchName || stretch(row), streetOf(row)[2]].filter(Boolean).join(", ");
  const button = el("button", { type: "button" },
    el("strong", {}, streetOf(row)[0]), el("small", {}, where), el("small", {}, detail));
  button.addEventListener("click", () => {
    if (currentView === "audience") {
      // Stay on the list: just move the map to the spot.
      selected = { street: data.n[row], row };
      fit([row], 1500);
    } else {
      choose(data.n[row], row, true);
    }
  });
  return el("li", {}, button);
}

function showGroup(group) {
  const { spots, line, kept } = page.spots[group];
  for (const button of $("groups").children) button.setAttribute("aria-pressed", String(button.dataset.group === group));
  const [stay, of] = kept ? kept.split(" of ") : ["", ""];
  $("spot-note").textContent = of
    ? `${line} Of the ${of} picks not on the busiest-roads list, ${stay} stayed when the simulation started its trips from different points.`
    : line;
  $("spots").replaceChildren(...spots.map(([row, value, where]) => listItem(row,
    `${number(data.v[row])} vehicles a day (counted ${data.y[row]}) · index ${value} (100 is the city average)`, where)));
  spotRows = spots.map(([row]) => row);
  selected = null;
  fit(spotRows, 2000);
}

function fillLists() {
  $("groups").replaceChildren(...Object.keys(page.spots).map((group) => {
    const button = el("button", { type: "button", "data-group": group, "aria-pressed": "false" }, GROUP_NAMES[group]);
    button.addEventListener("click", () => showGroup(group));
    return button;
  }));
  $("test-result").textContent = page.test.sentence || "The test against random picks is not available yet.";
  $("next").replaceChildren(...page.next.map((row) =>
    listItem(row, `Chance it is over: ${percent(data.p[row])} (model estimate)`)));
}

function showView(name) {
  if (name === currentView) return;
  currentView = name;
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== `view-${name}`;
  for (const button of document.querySelectorAll("nav button")) button.setAttribute("aria-pressed", String(button.dataset.view === name));
  $("panel").scrollTop = 0;
  spotRows = [];
  if (!data) return;
  if (name === "audience") {
    const pressed = $("groups").querySelector('[aria-pressed="true"]');
    showGroup(pressed ? pressed.dataset.group : Object.keys(page.spots)[0]);
  } else if (name === "next") {
    selected = null;
    fit(page.next.length ? page.next : lines.keys());
  } else {
    drawFull();
  }
}

/* ---------- start ---------- */

function openFromLink() {
  const slug = decodeURIComponent(location.hash.slice(1));
  if (!slug) return false;
  const id = data.streets.findIndex((street) => street[1] === slug);
  if (id < 0) {
    $("search-status").textContent = "That link does not match a street. Try typing the name.";
    return false;
  }
  choose(id, data.streets[id][3], true);
  return true;
}

async function load(name) {
  const response = await fetch(`data/${name}.json`);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  return response.json();
}

async function start() {
  for (const button of document.querySelectorAll("nav button")) {
    button.addEventListener("click", () => showView(button.dataset.view));
  }
  listenToMap();
  resize();
  try {
    [data, page] = await Promise.all([load("map"), load("page")]);
  } catch {
    $("headline").textContent = "The street data did not load. Please reload the page.";
    return;
  }
  prepare();
  buildIndex();
  oddRows = new Set(page.odd);
  $("headline").textContent = page.headline
    || `${number(page.local_over)} of ${number(page.local_counted)} recently counted local street stretches carry more traffic than the city's guideline.`;
  for (const span of document.querySelectorAll(".recent-year")) span.textContent = page.recent_year;
  fillLists();
  listenToSearch();
  $("search").disabled = false;
  if (!openFromLink()) fitCity();
  window.addEventListener("hashchange", openFromLink);
  window.addEventListener("resize", resize);
  try {
    who = await load("who");
    if (selected && !$("card").hidden) renderCard();
  } catch {
    who = { rows: {}, hoods: [], groups: [] };
  }
}

start();
