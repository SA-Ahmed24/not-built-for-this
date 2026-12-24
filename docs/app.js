/* Not Built For This. No libraries, no outside requests.
   The data is prepared by src/notbuilt/build_page.py. */
"use strict";

const COORD_SCALE = 100000; // must match build_page.py
const LAT_SQUEEZE = Math.cos((43.72 * Math.PI) / 180); // a degree of longitude is shorter here
// Toronto's street grid leans about 17 degrees. Turning the map makes it sit straight,
// the way the city's own transit maps draw it. The arrow on the page shows north.
const TURN = (16.7 * Math.PI) / 180;
// Place names for the whole-city view: [text, longitude, latitude].
const PLACES = [["Etobicoke", -79.555, 43.655], ["North York", -79.435, 43.752], ["Scarborough", -79.235, 43.772], ["Downtown", -79.379, 43.658]];
const LAKE = ["Lake Ontario", -79.30, 43.60];
const INK = "#10243a";
const COLOURS = {
  water: "#0b4a86", shadow: "#073763", land: "#ffffff", name: "#33475c",
  local: "#dde4eb", collector: "#c6d0db", main: "#a3b1c0", expressway: "#8595a7",
  within: "#5b9fd0", over: "#e0162b", estimated: "#5d6f82",
};
const ABOVE = 115; // an audience index this high or higher is "clearly above average"
const BELOW = 85; // and this low or lower is "clearly below"
const TOP_SINCE = 2022; // the same years as the headline
// Too few streets with higher chances were tested to say more than "more than half".
const HALF = 50;
// The city publishes other counts too, so we only speak for the file we use.
const NO_COUNT = "No usable count in the city's street count file";
const GROUP_NAMES = {
  students: "Students' age", tech: "Tech", finance: "Finance", health: "Health",
  trades: "Trades", sales: "Sales", seniors: "Seniors",
};
const PEOPLE = {
  students: "people of student age", tech: "tech workers", finance: "finance workers", health: "health workers",
  trades: "trades workers", sales: "sales workers", seniors: "seniors",
};
const CLASS_WORDS = {
  Local: "local street", Collector: "collector street", "Major Arterial": "major arterial road",
  "Minor Arterial": "minor arterial road", Expressway: "expressway", Ramp: "ramp",
};

// "?v=8" from index.html. Raise it there with every release, so that no browser
// mixes a new page with old data it has kept.
const VERSION = new URL(document.currentScript.src).search;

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
let besideRows = new Set(); // next block of the same street counted over
let noNumber = new Set(); // high chance, but too few similar streets tested to quote it
let unusable = new Set(); // counted by the city, with no weekday figure we can use
let view = { k: 1, x: 0, y: 0 }; // screen = world * k + (x, y)
let drawnView = null;
let selected = null; // { street, row }
let spotRows = [];
let currentView = "street";
let spotGroup = "trades"; // the strongest and steadiest case
let spotKind = "dense"; // or "most"
let fitted = null; // what the map was last fitted to, until the visitor moves it
let area = null; // the open map area at the last drawing size
let shade = null; // five Path2D, lowest to highest, while "Most concentrated" is shown
let unsure = null; // main roads too close to call, drawn dashed grey
let land = null; // the city's outline
let topRows = []; // the highest recent counts on local streets
let flight = 0; // the running map animation, if any
const SHADES = ["#c9bfe6", "#a48fd4", "#7d5fbd", "#56349c", "#2b0f63"]; // same as style.css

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
const hoodOf = (row) => data.hoods[data.h[row]]; // of this stretch, not the whole street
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

/** Longitude and latitude (in 1e-5 degrees) to the map's own flat x, y. */
function toMap(lon, lat) {
  // Measured from a point downtown so the numbers stay small and precise.
  const x = (lon + 79.38 * COORD_SCALE) * LAT_SQUEEZE;
  const y = 43.72 * COORD_SCALE - lat;
  return [x * Math.cos(TURN) - y * Math.sin(TURN), x * Math.sin(TURN) + y * Math.cos(TURN)];
}

/** Unpack [x0, y0, dx1, dy1, ...] into map points. */
function unpack(packed) {
  const line = new Float32Array(packed.length);
  let lon = 0;
  let lat = 0;
  for (let i = 0; i < packed.length; i += 2) {
    lon += packed[i];
    lat += packed[i + 1];
    line.set(toMap(lon, lat), i);
  }
  return line;
}

function prepare() {
  land = new Path2D();
  data.land.forEach((ring) => addLine(land, unpack(ring)));
  members = data.streets.map(() => []);
  data.g.forEach((packed, row) => {
    const line = unpack(packed);
    const box = [Infinity, Infinity, -Infinity, -Infinity];
    for (let i = 0; i < line.length; i += 2) {
      box[0] = Math.min(box[0], line[i]);
      box[1] = Math.min(box[1], line[i + 1]);
      box[2] = Math.max(box[2], line[i]);
      box[3] = Math.max(box[3], line[i + 1]);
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

  for (const name of ["local", "collector", "main", "expressway", "estimated", "within", "over"]) layers[name] = new Path2D();
  data.g.forEach((_, row) => {
    const status = statusOf(row);
    const roadClass = data.classes[data.c[row]];
    let layer = { Local: layers.local, Collector: layers.collector, Expressway: layers.expressway }[roadClass] || layers.main;
    if (status === "over" || status === "within") layer = layers[status];
    addLine(layer, lines[row]);
    if (page.intersection[row]) addLine(layers.estimated, lines[row]);
  });
}

function addLine(path, line) {
  path.moveTo(line[0], line[1]);
  for (let i = 2; i < line.length; i += 2) path.lineTo(line[i], line[i + 1]);
}

/* ---------- drawing ---------- */

const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';
const DETAIL = 0.05; // zoomed in past this, the map shows street-level detail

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
  // A flat shadow lifts the city off the lake.
  const lift = Math.min(7, 0.4 * Math.sqrt(area.width)) / view.k;
  context.translate(lift * 0.6, lift);
  context.fillStyle = COLOURS.shadow;
  context.fill(land);
  context.translate(-lift * 0.6, -lift);
  context.fillStyle = COLOURS.land;
  context.fill(land);
  // Streets widen as you zoom in, but more slowly than the map does.
  const near = Math.min(6, Math.max(0.5, Math.sqrt(view.k / 0.022)));
  if (currentView === "audience") {
    // Pale streets, so nothing competes with the audience pattern or its dots.
    for (const layer of Object.values(layers)) stroke(layer, COLOURS.local, 0.5 * near);
    if (!shade) { // the ranked list: dots only
      stroke(layers.main, COLOURS.main, near);
      keepPicture();
      return;
    }
    context.setLineDash([5 / view.k, 4 / view.k]);
    stroke(unsure, "#7d8b9a", 0.9 * near);
    context.setLineDash([]);
    shade.forEach((path, i) => stroke(path, SHADES[i], (1.2 + i * 0.5) * near));
    keepPicture();
    return;
  }
  stroke(layers.local, COLOURS.local, 0.6 * near);
  stroke(layers.collector, COLOURS.collector, 0.9 * near);
  stroke(layers.main, COLOURS.main, 1.2 * near);
  stroke(layers.expressway, COLOURS.expressway, 1.9 * near);
  stroke(layers.within, COLOURS.within, 0.8 * near);
  if (view.k > DETAIL) {
    // Dashed, so "only the intersection was counted" does not rest on colour.
    // Left out of the whole-city view, where the dashes are too small to read.
    context.setLineDash([5 / view.k, 5 / view.k]);
    stroke(layers.estimated, COLOURS.estimated, 0.45 * near);
    context.setLineDash([]);
  }
  const bold = Math.min(3 * near, near + 5); // very thick in the whole-city view only
  stroke(layers.over, "#ffffff", bold * 1.5); // a white edge, so these always stand clear
  stroke(layers.over, COLOURS.over, bold);
  keepPicture();
}

function keepPicture() {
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
  $("tip").hidden = true; // the map moved, so it may be over another street now
  const ratio = canvas.width / canvas.clientWidth;
  context.setTransform(ratio * view.k, 0, 0, ratio * view.k, ratio * view.x, ratio * view.y);
  context.lineCap = "round";
  if (selected) {
    const near = Math.min(6, Math.max(2, Math.sqrt(view.k / 0.022)));
    const whole = new Path2D();
    members[selected.street].forEach((row) => addLine(whole, lines[row]));
    stroke(whole, INK, 3.6 * near, 0.22);
    const one = new Path2D();
    addLine(one, lines[selected.row]);
    stroke(one, INK, 4.2 * near);
    stroke(one, "#ffffff", 3.2 * near);
    stroke(one, COLOURS[statusOf(selected.row)] || COLOURS.expressway, 2.2 * near);
  }
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.textAlign = "center";
  context.textBaseline = "middle";
  if (view.k > DETAIL) drawNames();
  else drawPlaces();
  drawSpots();
}

/** Text with an outline in the ground's colour, so it reads over lines. */
function label(text, x, y, font, colour, edge) {
  context.font = `${font} ${FONT}`;
  context.lineWidth = 4;
  context.lineJoin = "round";
  context.strokeStyle = edge;
  context.fillStyle = colour;
  context.strokeText(text, x, y);
  context.fillText(text, x, y);
}

/** The big area names, for the whole-city view. */
function drawPlaces() {
  const size = Math.max(13, Math.min(17, area.width / 60));
  const at = ([, lon, lat]) => {
    const [x, y] = toMap(lon * COORD_SCALE, lat * COORD_SCALE);
    return [x * view.k + view.x, y * view.k + view.y];
  };
  const dots = spotRows.map(middle);
  for (const place of PLACES) {
    const [x, y] = at(place);
    // A numbered dot or its street name matters more than an area name under it.
    if (dots.some(([a, b]) => Math.abs(b - y) < 24 && x - a < 190 && x - a > -60)) continue;
    label(place[0], x, y, `700 ${size}px`, INK, "rgba(255, 255, 255, .85)");
  }
  label(LAKE[0], ...at(LAKE), `italic 400 ${size * 1.2}px`, "#b9d6ee", COLOURS.water);
}

/** Numbered dots that match the numbers in the list, with names if there is room. */
function drawSpots() {
  const named = spotRows.length <= 10 && area.width > 600;
  const small = spotRows.length > 10 && area.width <= 600; // no room for 30 numbers on a phone
  const used = [];
  [...spotRows.entries()].reverse().forEach(([i, row]) => { // number 1 ends up on top
    const [x, y] = middle(row);
    const plain = small && i >= 10;
    context.beginPath();
    context.arc(x, y, plain ? 5 : 12, 0, 2 * Math.PI);
    context.fillStyle = INK;
    context.fill();
    context.lineWidth = 2;
    context.strokeStyle = "#ffffff";
    context.stroke();
    if (plain) return;
    context.fillStyle = "#ffffff";
    context.font = `700 13px ${FONT}`;
    context.fillText(String(i + 1), x, y + 0.5);
    if (!named) return;
    // Leave the name off if it would run into another name or dot.
    context.font = `700 14px ${FONT}`;
    const end = x + 30 + context.measureText(streetOf(row)[0]).width;
    if (used.some(([a, b]) => Math.abs(a - x) < 150 && Math.abs(b - y) < 24)) return;
    if (spotRows.some((other) => {
      const [a, b] = middle(other);
      return other !== row && a > x && a < end && Math.abs(b - y) < 24;
    })) return;
    used.push([x, y]);
    context.textAlign = "left";
    label(streetOf(row)[0], x + 18, y, "700 14px", INK, "#ffffff");
    context.textAlign = "center";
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
  const mainOnly = view.k < 0.12; // side streets have no room for a name yet
  context.font = `600 13px ${FONT}`;
  for (let row = 0; row < lines.length; row += 1) {
    const box = boxes[row];
    if (used.has(data.n[row])) continue;
    if (mainOnly && !data.classes[data.c[row]].includes("Arterial")) continue;
    if (box[2] * view.k + view.x < 0 || box[0] * view.k + view.x > width) continue;
    if (box[3] * view.k + view.y < 0 || box[1] * view.k + view.y > height) continue;
    const line = lines[row];
    const last = line.length - 2;
    const dx = line[last] - line[0];
    const dy = line[last + 1] - line[1];
    const name = streetOf(row)[0];
    // A main road's name may run past the end of its stretch: the road carries on.
    if (Math.hypot(dx, dy) * view.k < (mainOnly ? 0.4 : 1) * context.measureText(name).width + 10) continue;
    const [x, y] = middle(row);
    if (placed.some(([px, py]) => Math.hypot(px - x, py - y) < (mainOnly ? 110 : 70))) continue;
    let angle = Math.atan2(dy, dx);
    if (Math.abs(angle) > Math.PI / 2) angle += Math.PI; // never upside down
    context.save();
    context.translate(x, y);
    context.rotate(angle);
    label(name, 0, 0, "600 13px", COLOURS.name, "#ffffff");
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
  // The strip along the bottom belongs to the legend.
  return { left: panel.width, top: 0, width: window.innerWidth - panel.width, height: window.innerHeight - 64 };
}

/** Glide to a new view, so it is clear where on the map you have gone. */
function flyTo(target) {
  cancelAnimationFrame(flight);
  clearTimeout(settle);
  const from = { ...view };
  if (!drawnView || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    view = target;
    drawFull();
    return;
  }
  // Hold the zoom's centre steady: this point is at the same place in both views.
  const cx = area.left + area.width / 2;
  const cy = area.top + area.height / 2;
  const centre = (v) => [(cx - v.x) / v.k, (cy - v.y) / v.k];
  const [x0, y0] = centre(from);
  const [x1, y1] = centre(target);
  const began = performance.now();
  const step = (now) => {
    const t = Math.min(1, Math.max(0, (now - began) / 550));
    const ease = 1 - (1 - t) ** 3;
    const k = from.k * (target.k / from.k) ** ease;
    // Move sideways in step with the zoom, so nothing swings off screen.
    const share = Math.abs(target.k - from.k) < from.k * 0.01 ? ease : (1 / from.k - 1 / k) / (1 / from.k - 1 / target.k);
    view = { k, x: cx - (x0 + (x1 - x0) * share) * k, y: cy - (y0 + (y1 - y0) * share) * k };
    if (t < 1) {
      drawMoving();
      flight = requestAnimationFrame(step);
    } else {
      view = target;
      drawFull();
    }
  };
  flight = requestAnimationFrame(step);
}

function fit(rows, minSize = 500, fill = 0.88) {
  rows = [...rows];
  fitted = [rows, minSize, fill];
  let [a, b, c, d] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const row of rows) {
    const box = boxes[row];
    [a, b, c, d] = [Math.min(a, box[0]), Math.min(b, box[1]), Math.max(c, box[2]), Math.max(d, box[3])];
  }
  area = openArea();
  const k = Math.min(area.width / Math.max(c - a, minSize), area.height / Math.max(d - b, minSize)) * fill;
  flyTo({
    k,
    x: area.left + area.width / 2 - ((a + c) / 2) * k,
    y: area.top + area.height / 2 - ((b + d) / 2) * k,
  });
}

const fitCity = () => fit(lines.keys(), 1, 0.96);

function zoom(factor, x, y) {
  cancelAnimationFrame(flight);
  fitted = null;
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
  cancelAnimationFrame(flight);
  fitted = null;
  view.x += dx;
  view.y += dy;
  moved();
}

/** The segment under a tap, or null. A numbered dot counts as its street. */
function segmentAt(x, y) {
  const spot = spotRows.find((row) => Math.hypot(middle(row)[0] - x, middle(row)[1] - y) < 14);
  if (spot !== undefined) return spot;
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

/** With a mouse: the name and count of the street under the pointer. */
function showTip(x, y) {
  const tip = $("tip");
  const row = data && segmentAt(x, y);
  tip.hidden = row === null || !data;
  canvas.style.cursor = tip.hidden ? "" : "pointer";
  if (tip.hidden) return;
  const status = statusOf(row);
  const count = data.v[row] ? `${number(data.v[row])} vehicles a day, counted ${data.y[row]}` : "No usable street count";
  tip.replaceChildren(el("strong", {}, streetOf(row)[0]), el("span", {}, count),
    status === "over" || status === "within" ? el("span", { class: status }, `${status === "over" ? "Over" : "Within"} the guideline`) : "");
  tip.style.left = `${Math.min(x + 16, window.innerWidth - tip.offsetWidth - 8)}px`;
  tip.style.top = `${Math.min(y + 16, window.innerHeight - tip.offsetHeight - 8)}px`;
}

function listenToMap() {
  let hover = 0;
  canvas.addEventListener("pointermove", (event) => {
    cancelAnimationFrame(hover);
    if (event.pointerType !== "mouse" || event.buttons) $("tip").hidden = true;
    else hover = requestAnimationFrame(() => showTip(event.clientX, event.clientY));
  });
  canvas.addEventListener("pointerleave", () => { cancelAnimationFrame(hover); $("tip").hidden = true; });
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
    if (row !== null) choose(data.n[row], row, spotRows.includes(row)); // a dot also zooms in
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

/** The window changed size or a phone turned: keep the same thing in view. */
function resize() {
  const before = area;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(canvas.clientWidth * ratio);
  canvas.height = Math.round(canvas.clientHeight * ratio);
  cancelAnimationFrame(flight);
  drawnView = null; // the kept picture is the wrong size now
  area = openArea();
  if (fitted) {
    fit(...fitted);
    return;
  }
  if (before) { // the visitor had moved the map: keep its centre where it was
    view.x += area.left + area.width / 2 - (before.left + before.width / 2);
    view.y += area.top + area.height / 2 - (before.top + before.height / 2);
  }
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

/** People type their address, so if nothing matches, try again without the house number. */
function search(text) {
  const found = match(text);
  return found.length ? found : match(text.replace(/^\s*\d+[a-z]?(-\d+)?[\s,]+/i, ""));
}

/** Every typed word must start some word of the name, in the same order. */
function match(text) {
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

/** "about 3,100 vehicles a day", when only the intersection was counted. */
function intersectionWords(row) {
  const found = page.intersection[row];
  if (!found) return "";
  const [volume, year] = found;
  return `The city counted this intersection in ${year}: about ${number(volume)} vehicles a day on this street, an estimate.`;
}

const worthChecking = (row) => statusOf(row) === "check_first" || noNumber.has(row);

/** A chance as a plain count of streets: the only place a chance is put into words. */
function chanceWords(row) {
  if (noNumber.has(row)) return "Too few similar streets were tested to give a number.";
  const chance = data.p[row];
  if (chance < 0) return "";
  let share = "more than half of";
  if (chance <= HALF) share = chance < 5 ? "fewer than 1 in 20" : `about ${Math.round(chance / 10) || 1} in 10`;
  return `The model's estimate: ${share} streets like this turn out to be over.`;
}

/** Why an uncounted stretch is, or isn't, worth checking. */
function whyUncounted(row) {
  const reason = besideRows.has(row) ? "A nearby block of this street was counted over the guideline. " : "";
  return reason + chanceWords(row);
}

/** Words for one segment: the verdict, a sentence under it, and its colour. */
function verdict(row) {
  const status = statusOf(row);
  if (status === "over") return ["Over the city's guideline", "", status];
  if (status === "within") return ["Within the city's guideline", "", status];
  if (status === "old_count") return [`Counted in ${data.y[row]}: too old to judge`, `Counts before ${page.recent_year} are not used for a verdict.`, status];
  if (worthChecking(row)) return [`${NO_COUNT}: worth checking`, whyUncounted(row), "check_first"];
  if (status === "not_counted") return [NO_COUNT, whyUncounted(row), status];
  return [data.v[row] ? "No guideline comparison" : NO_COUNT,
    ["Local", "Collector"].includes(data.classes[data.c[row]])
      ? "The city has not given this street an official class yet, so there is no guideline to compare with."
      : "This page only compares local and collector streets with the guideline.", status];
}

/** A count against its guideline. In a list, every bar shares the same `longest`. */
function bar(volume, limit, longest) {
  const top = longest || Math.max(volume, limit) * 1.25;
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

/** Draw a share (0 to 100) as a bar along the bottom of a list item. */
function withBar(item, share) {
  const line = el("i", { "aria-hidden": "true" });
  line.style.width = `${share}%`;
  item.append(line);
  return item;
}

function whoDrives(row) {
  const section = el("section", { id: "who" }, el("h3", {}, "Who drives here"));
  if (!who) {
    section.append(el("p", { class: "note" }, "Loading the neighbourhood estimate…"));
    return section;
  }
  const entry = who.rows[row];
  if (!entry) {
    section.append(el("p", { class: "note" }, "There isn't enough data for this stretch."));
    return section;
  }
  const [indexes, hoods, holds] = entry;
  if (hoods.length) {
    section.append(el("p", { class: "note" }, "Where simulated drivers live (Toronto homes only; cars from outside the city are left out):"),
      el("ul", { class: "mix" }, ...hoods.map(([hood, share]) =>
        withBar(el("li", {}, el("span", {}, who.hoods[hood]), el("span", {}, `${share}%`)), share))));
  }
  const notable = who.groups.map((group, i) => [group, indexes[i], holds[i]])
    .filter(([, value]) => value >= ABOVE || value <= BELOW)
    .sort((a, b) => Math.abs(b[1] - 100) - Math.abs(a[1] - 100));
  if (notable.length) {
    section.append(el("p", { class: "note" }, "Compared with the city average:"),
      el("ul", { class: "mix" }, ...notable.map(([group, value, sure]) => el("li", {},
        el("span", {}, GROUP_NAMES[group]),
        el("span", {}, sure ? `${Math.abs(value - 100)}% ${value > 100 ? "above" : "below"}` : "too close to call")))));
  } else {
    section.append(el("p", { class: "note" }, "No group stands clearly above or below the city average."));
  }
  section.append(el("p", { class: "note" }, "An estimate from home neighbourhoods in a simulation plus 2021 census shares. It does not describe real people."));
  return section;
}

/** One line someone can paste into a message. */
function summary(row) {
  const [name, slug] = streetOf(row);
  const where = [name, stretch(row)].filter(Boolean).join(" ");
  const status = statusOf(row);
  let text;
  if (data.v[row]) {
    text = `${number(data.v[row])} vehicles a day counted in ${data.y[row]}`;
    if (status === "over" || status === "within") text += `, ${status} the city's guideline for a ${data.l[row] === 2500 ? "local" : "collector"} street`;
  } else {
    text = "no usable count in the city's street count file";
    if (worthChecking(row)) text += ", worth checking";
    if (page.intersection[row]) text += `. ${intersectionWords(row).replace(/\.$/, "")}`;
  }
  return `${where} (${hoodOf(row)}): ${text}. ${location.origin}${location.pathname}#${slug}`;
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
  return el("p", { class: "note" }, `${counted} This street has ${rows.length} stretches: tap one on the map, or step through them here.`);
}

/** A street's stretches in order from one end to the other (west-east or north-south). */
function inOrder(street) {
  const rows = members[street];
  const extent = (axis) => Math.max(...rows.map((row) => boxes[row][axis + 2])) - Math.min(...rows.map((row) => boxes[row][axis]));
  const axis = extent(0) >= extent(1) ? 0 : 1;
  return [...rows].sort((a, b) => boxes[a][axis] + boxes[a][axis + 2] - boxes[b][axis] - boxes[b][axis + 2]);
}

/** Buttons to reach every stretch without tapping the map. */
function stepper(street, row) {
  const rows = inOrder(street);
  if (rows.length < 2) return "";
  const at = rows.indexOf(row);
  const button = (id, label, step) => {
    const node = el("button", { type: "button", class: "action", id }, label);
    node.addEventListener("click", () => {
      selected = { street, row: rows[(at + step + rows.length) % rows.length] };
      renderCard();
      fit([selected.row], 900);
      $(id).focus({ preventScroll: true });
    });
    return node;
  };
  return el("div", { class: "stepper" }, button("previous", "Previous stretch", -1),
    el("span", { class: "note" }, `${at + 1} of ${rows.length}`), button("next-stretch", "Next stretch", 1));
}

function renderCard() {
  const { street, row } = selected;
  const [name] = data.streets[street];
  const [title, detail, tone] = verdict(row);
  const volume = data.v[row];
  const roadClass = data.classes[data.c[row]];
  const card = $("card");
  card.replaceChildren(
    el("h2", { tabindex: "-1" }, name),
    el("p", { class: "where" }, [hoodOf(row), stretch(row), CLASS_WORDS[roadClass]].filter(Boolean).join(" · ")),
    volume
      ? el("p", { class: "big" }, number(volume), el("span", { class: "unit" }, ` vehicles a day, counted ${data.y[row]}`))
      : el("p", { class: "note" }, unusable.has(row)
        ? "The city counted this stretch, but there is no weekday figure we can use."
        : "That file has no count for this stretch."),
    page.intersection[row] ? el("p", { class: "estimate" }, intersectionWords(row)) : "",
    el("p", { class: `verdict ${tone}` }, title),
    el("p", { class: "note" }, [detail, guideline(row)].filter(Boolean).join(" ")),
    volume && data.l[row] ? bar(volume, data.l[row]) : "",
    page.odd[row] ? el("p", { class: "note" }, `Treat this count with care: ${page.odd[row]}.`) : "",
    others(street),
    stepper(street, row),
    whoDrives(row),
    copyButton(row),
  );
  card.hidden = false;
  $("opening").hidden = $("highest").hidden = true;
}

function choose(street, row, move) {
  selected = { street, row };
  spotRows = [];
  showView("street");
  $("search").value = data.streets[street][0];
  $("search-status").textContent = "";
  renderCard();
  // A new history entry per street, so the back button returns to the last one.
  const link = `#${data.streets[street][1]}`;
  if (location.hash !== link) history.pushState(null, "", link);
  if (move) {
    fit(members[street].length > 40 ? [row] : members[street], 900);
  } else {
    drawFull();
  }
  // Keyboard and screen reader users land on the answer, not back at the top.
  $("card").querySelector("h2").focus({ preventScroll: true });
  $("panel").scrollTop = $("card").offsetTop - document.querySelector("header").offsetHeight;
}

/* ---------- the two lists ---------- */

function listItem(row, detail, stretchName) {
  const where = [stretchName || stretch(row), hoodOf(row)].filter(Boolean).join(", ");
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

function showGroup(group, kind = spotKind) {
  [spotGroup, spotKind] = [group, kind];
  for (const button of $("groups").children) button.setAttribute("aria-pressed", String(button.dataset.group === group));
  for (const button of $("kinds").children) button.setAttribute("aria-pressed", String(button.dataset.kind === kind));
  const dense = kind === "dense";
  $("shade-key").hidden = !dense;
  selected = null;
  if (dense) {
    showShading(group);
    return;
  }
  shade = null;
  const { spots, line } = page.spots[group];
  // One plain sentence first; the reliability figures sit below in smaller text.
  const stop = line.indexOf(". ") + 1 || line.length;
  $("spot-note").textContent = `Estimate: ${line.slice(0, stop)}`;
  $("spot-detail").textContent = line.slice(stop).trim();
  $("spots").replaceChildren(...spots.map(([row, value, where]) => listItem(row,
    `${number(data.v[row])} vehicles a day (counted ${data.y[row]}) · index ${value} (100 is the city average)`, where)));
  spotRows = spots.map(([row]) => row);
  fit(spotRows, 2000);
}

function showShading(group) {
  const { fifth, part, percent: inPart, pattern, calls } = page.shading.groups[group];
  shade = SHADES.map(() => new Path2D());
  unsure = new Path2D();
  page.shading.rows.forEach((row, i) => addLine(fifth[i] === "x" ? unsure : shade[Number(fifth[i])], lines[row]));
  const where = inPart > 50 ? `mostly in the ${part} of the city` : `more in the ${part} than in any other part of the city`;
  $("spot-note").textContent = `Estimate: the main roads where ${PEOPLE[group]} are most concentrated are ${where}.`;
  $("spot-detail").textContent = `${inPart}% of the top fifth is in the ${part}. ${calls} ${pattern} Exact spots change between reruns, so none are ranked.`;
  $("spots").replaceChildren();
  spotRows = [];
  fitCity();
}

/** The highest recent count on each local street over the guideline, highest first. */
function findTop() {
  const best = new Map();
  data.v.forEach((volume, row) => {
    // Counts the review flagged as odd are left out, like everything older than 2022.
    if (statusOf(row) !== "over" || data.classes[data.c[row]] !== "Local" || data.y[row] < TOP_SINCE || page.odd[row]) return;
    if (!best.has(data.n[row]) || volume > data.v[best.get(data.n[row])]) best.set(data.n[row], row);
  });
  return [...best.values()].sort((a, b) => data.v[b] - data.v[a]).slice(0, 5);
}

/** The opening view: a picture of "1 in 13" and the five highest counts. */
function fillOpening() {
  topRows = findTop();
  const [, parts] = page.headline.match(/^1 in (\d+)/) || [];
  if (parts) $("one-in").replaceChildren(...Array.from({ length: Number(parts) }, () => el("i")));
  $("top").replaceChildren(...topRows.map((row) => {
    const item = listItem(row, `${number(data.v[row])} vehicles a day, counted ${data.y[row]}`);
    item.querySelector("button").append(bar(data.v[row], data.l[row], data.v[topRows[0]]));
    return item;
  }));
}

function fillLists() {
  $("groups").replaceChildren(...Object.keys(page.spots).map((group) => {
    const button = el("button", { type: "button", "data-group": group, "aria-pressed": "false" }, GROUP_NAMES[group]);
    button.addEventListener("click", () => showGroup(group));
    return button;
  }));
  for (const button of $("kinds").children) {
    button.addEventListener("click", () => showGroup(spotGroup, button.dataset.kind));
  }
  const { model, neighbour, counts, random, drew, first } = page.compared;
  const verdictWords = drew.length === 2
    ? "Version 2 drew with both rules: the differences are too small to call, partly because the test is small."
    : drew.length ? "Version 2 did not clearly beat both rules." : "Version 2 beat both rules.";
  $("test-result").textContent = `The only test on locked-away counts scored version 2 of the model, not the current one, which has no locked score because those streets were already used twice. Version 2: ${model}% of its top picks were over the guideline. Two rules that need no AI managed ${counts}% (read the intersection count, else look next door) and ${neighbour}% (look next to streets already over). Random picks: ${random}%. ${verdictWords} The locked counts were scored twice because of a data bug; the first time version 2 got ${first}%.`;
  $("blend").textContent = `When a street's intersection was counted but no street count exists on the same street within 500 m, we move our estimate ${page.own_count_percent}% of the way to that count. We picked ${page.own_count_percent}% after seeing test results.`;
  $("area-result").textContent = page.area;
  $("ceiling").textContent = `No method can be certain: when the city recounts a local street it found over, within six months, it is over again ${page.over_again}% of the time.`;
  $("next").replaceChildren(...page.next.map((row) => listItem(row, [
    `${NO_COUNT}.`,
    intersectionWords(row),
    besideRows.has(row) ? "Next block counted over." : "",
    chanceWords(row),
  ].filter(Boolean).join(" "))));
}

function showView(name) {
  if (name === currentView) return;
  currentView = name;
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== `view-${name}`;
  for (const button of document.querySelectorAll("nav button")) button.setAttribute("aria-pressed", String(button.dataset.view === name));
  document.querySelector(`#view-${name} .finder-slot`).append($("finder"));
  if (name === "street" || name === "next") document.querySelector(`#view-${name} .legend-slot`).append($("legend"));
  $("panel").scrollTop = 0;
  spotRows = [];
  shade = null;
  if (!data) return;
  if (name === "audience") {
    showGroup(spotGroup);
  } else if (name === "next") {
    selected = null;
    spotRows = page.next;
    fitCity();
  } else if (selected) {
    drawFull();
  } else {
    showOpening();
  }
}

/* ---------- start ---------- */

/** The opening page: the whole city, with the five highest counts marked. */
function showOpening() {
  selected = null;
  $("card").hidden = true;
  $("opening").hidden = $("highest").hidden = false;
  $("search").value = "";
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  spotRows = topRows;
  fitCity();
}

/** Back to the opening page, for the back button. */
function clearStreet() {
  showView("street");
  showOpening();
}

function openFromLink() {
  let slug = location.hash.slice(1);
  if (!slug) return false;
  try {
    slug = decodeURIComponent(slug);
  } catch {
    // A damaged link: leave it as typed, so it simply matches no street.
  }
  const id = data.streets.findIndex((street) => street[1] === slug);
  if (id < 0) {
    showView("street");
    $("search-status").textContent = "That link does not match a street. Try typing the name.";
    return false;
  }
  choose(id, data.streets[id][3], true);
  return true;
}

async function load(name) {
  const response = await fetch(`data/${name}.json${VERSION}`);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  return response.json();
}

async function start() {
  for (const button of document.querySelectorAll("nav button")) {
    button.addEventListener("click", () => {
      if (currentView === "audience") selected = null; // a spot from that list, not a looked-up street
      showView(button.dataset.view);
    });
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
  besideRows = new Set(page.beside);
  noNumber = new Set(page.no_number);
  unusable = new Set(page.unusable);
  $("headline").textContent = page.headline;
  $("details").textContent = page.details;
  $("downloaded").textContent = page.downloaded;
  $("trips").textContent = page.trips;
  for (const span of document.querySelectorAll(".recent-year")) span.textContent = page.recent_year;
  fillLists();
  fillOpening();
  listenToSearch();
  $("search").disabled = false;
  if (!openFromLink()) showOpening();
  // Back and forward between links; typing a new link also fires this.
  window.addEventListener("popstate", () => {
    if (!openFromLink()) clearStreet();
  });
  new ResizeObserver(resize).observe(canvas);
  window.addEventListener("resize", resize);
  try {
    who = await load("who");
  } catch {
    who = { rows: {}, hoods: [], groups: [] };
  }
  // Fill in only this part of an open card, so nobody loses their place in it.
  if (selected && $("who")) $("who").replaceWith(whoDrives(selected.row));
}

start();
