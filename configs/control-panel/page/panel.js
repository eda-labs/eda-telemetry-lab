// Control panel of the EDA telemetry lab.
//
// Shuts and enables ports on the switches with JSON-RPC requests, and sets the
// rate of the iperf3 traffic between the servers through their traffic agents.
// The web server of the page passes both on: switch/<name>/jsonrpc to the
// JSON-RPC server of a switch, server/<name>/flows to the agent of a server.
//
// switches.json lists the switches and their ports. init.sh writes flows.json
// from the flows of traffic.sh.
"use strict";

const POLL_MS = 3000;
const STREAMS = 8; // TCP streams of a flow, as traffic.sh starts them
const NORMAL_RATE = 1.6; // Mbit/s of a flow that "traffic.sh start" starts
const MAX_RATE = 20; // Mbit/s of a flow at the end of a slider
const LIMIT = 80; // Mbit/s of a flow that the traffic agent takes: the buttons go on from a rate of traffic.sh
const STEP = 0.2; // Mbit/s of a flow, 25 kbit/s per stream
const THEME_KEY = "eda-telemetry-lab.control-panel.theme";
const UNITS = { "": 1, k: 1e3, m: 1e6, g: 1e9 };
const PORT_STATES = { up: "Up", down: "Enabled, link down", shut: "Shut down", unknown: "No answer" };

// --- theme -----------------------------------------------------------------------

// The page shares its address with EDA, hence the long key. A browser may
// refuse the storage: the theme then lasts until the page is closed.
function storedTheme() {
  try {
    return localStorage.getItem(THEME_KEY);
  } catch {
    return null;
  }
}

function setTheme(theme, keep = false) {
  document.documentElement.dataset.theme = theme;
  if (!keep) return;
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // not kept
  }
}

// Before the page is drawn, so that it does not flash in the other theme.
setTheme(
  ["dark", "light"].includes(storedTheme())
    ? storedTheme()
    : matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light"
);

// --- helpers ---------------------------------------------------------------------

const byId = (id) => document.getElementById(id);

function el(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

async function load(file) {
  const response = await fetch(file, { cache: "no-store" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

function setChip(chip, state, text) {
  chip.dataset.state = state;
  chip.textContent = text;
}

// 1.6 as "1.6 Mbit/s"
const mbit = (rate) => `${Number(rate.toFixed(2))} Mbit/s`;

// A measured rate in bit/s
function rateText(bits) {
  if (bits >= 1e6) return `${(bits / 1e6).toFixed(2)} Mbit/s`;
  if (bits >= 1e3) return `${Math.round(bits / 1e3)} kbit/s`;
  return `${Math.round(bits)} bit/s`;
}

// --- ports -----------------------------------------------------------------------

let switches = [];
const chosen = { device: null, port: null };

async function jsonRpc(device, body) {
  const response = await fetch(`switch/${device.name}/jsonrpc`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(10000),
  });
  const text = await response.text();
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`HTTP ${response.status}`);
  }
}

function portState(admin, oper) {
  if (admin === "disable") return "shut";
  if (admin !== "enable") return "unknown";
  return oper === "up" ? "up" : "down";
}

// Reads the state of the ports of a switch: one request with two values per port.
async function readPorts(device) {
  const round = (device.round = (device.round ?? 0) + 1);
  const commands = device.ports.flatMap((port) =>
    ["admin-state", "oper-state"].map((leaf) => ({ path: `/interface[name=${port.name}]/${leaf}`, datastore: "state" }))
  );
  let result = [];
  try {
    result = (await jsonRpc(device, { jsonrpc: "2.0", id: 1, method: "get", params: { commands } })).result ?? [];
  } catch {
    // no answer: the state of the ports is unknown
  }
  if (round !== device.round) return; // a later request is on its way
  device.ports.forEach((port, index) => {
    port.state = portState(result[2 * index], result[2 * index + 1]);
  });
  // what stands out most among its ports
  device.state = ["shut", "down", "unknown", "up"].find((state) => device.ports.some((port) => port.state === state));
  showPorts();
}

function choose(device, port) {
  if (device !== chosen.device) {
    byId("ports").replaceChildren(...device.ports.map((candidate) => candidate.button));
  }
  device.port = port ?? device.port;
  Object.assign(chosen, { device, port: device.port });
  showPorts();
}

function showPorts() {
  for (const device of switches) {
    device.button.dataset.state = device.state;
    device.button.title = { up: "All ports up", shut: "A port is shut down", down: "A port is down" }[device.state] ?? "No answer";
    device.button.setAttribute("aria-pressed", device === chosen.device);
    for (const port of device.ports) {
      port.button.dataset.state = port.state;
      port.button.title = `${port.name} to ${port.peer}: ${PORT_STATES[port.state].toLowerCase()}`;
      port.button.setAttribute("aria-pressed", port === device.port);
    }
  }
  setChip(byId("port-state"), chosen.port.state, PORT_STATES[chosen.port.state]);
}

function buildPorts() {
  for (const device of switches) {
    device.state = "unknown";
    device.button = el("button", { className: "choice", type: "button" }, el("span", { className: "dot" }), device.name);
    device.button.addEventListener("click", () => choose(device));
    for (const port of device.ports) {
      port.state = "unknown";
      port.button = el(
        "button",
        { className: "choice", type: "button" },
        el("span", { className: "dot" }),
        // ethernet-1/49 as e-1/49, and where the port leads to
        el("span", { className: "port" }, el("span", {}, port.name.replace(/^ethernet/, "e")), el("span", {}, port.peer))
      );
      port.button.addEventListener("click", () => choose(device, port));
    }
    // an uplink first: the port that the fabric notices most
    device.port = device.ports.find((port) => port.peer.startsWith("spine")) ?? device.ports[0];
  }
  byId("switches").replaceChildren(...switches.map((device) => device.button));
  choose(switches[0]);
}

// Shuts or enables the chosen port on the switch itself.
async function setPort(enable) {
  const { device, port } = chosen;
  const request = {
    jsonrpc: "2.0",
    id: 0,
    method: "set",
    params: {
      commands: [{ action: "update", path: `/interface[name=${port.name}]/admin-state:${enable ? "enable" : "disable"}` }],
    },
  };
  const buttons = [byId("shut"), byId("enable")];
  buttons.forEach((button) => (button.disabled = true));
  inspect(device, request);
  let response;
  try {
    response = await jsonRpc(device, request);
  } catch (error) {
    response = { error: `${device.name} does not answer: ${error.message}` };
  }
  inspect(device, request, response);
  buttons.forEach((button) => (button.disabled = false));
  await readPorts(device);
}

// --- JSON-RPC inspector ----------------------------------------------------------

// JSON with colours for its keys and values.
function highlight(value) {
  const text = JSON.stringify(value, null, 2);
  const parts = [];
  let end = 0;
  for (const match of text.matchAll(/("(?:[^"\\]|\\.)*")(\s*:)?|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g)) {
    const [token, string, colon] = match;
    const kind = !string ? "json-number" : colon ? "json-key" : "json-string";
    parts.push(text.slice(end, match.index), el("span", { className: kind }, string ?? token), colon ?? "");
    end = match.index + token.length;
  }
  parts.push(text.slice(end));
  return parts;
}

function showInspector(show) {
  byId("inspector").hidden = !show;
  byId("toggle-json").setAttribute("aria-expanded", show);
  byId("toggle-json-text").textContent = show ? "Hide JSON" : "Show JSON";
}

// Shows a request to a switch, and its answer once it is there.
function inspect(device, request, response) {
  byId("json-url").hidden = false;
  byId("json-url").textContent = `POST ${new URL(`switch/${device.name}/jsonrpc`, document.baseURI).pathname}`;
  byId("json-request").replaceChildren(...highlight(request));
  byId("json-response").replaceChildren(...(response === undefined ? ["waiting for the answer"] : highlight(response)));
  showInspector(true);
}

// --- traffic ---------------------------------------------------------------------

let flows = [];
let allFlows;

// A button that starts or stops traffic.
function trafficButton(start, text) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const shape = document.createElementNS(svg.namespaceURI, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("solid");
  shape.setAttribute("d", start ? "M7 4l13 8-13 8z" : "M5 5h14v14H5z");
  svg.append(shape);
  return el("button", { className: `button small ${start ? "start good" : "stop danger"}`, type: "button" }, svg, text);
}

// A slider with its rate, a note, buttons for steps and buttons to start and
// stop, of one flow or of all.
function controller(title, subtitle, actions, all = false) {
  const view = {
    chip: el("span", { className: "chip rate" }),
    note: el("span", { className: "flow-note" }),
    slider: el("input", { type: "range", min: 0, max: MAX_RATE, step: STEP, value: 0 }),
  };
  view.slider.setAttribute("aria-label", `Rate of ${title} in Mbit/s`);
  view.slider.addEventListener("input", () => actions.drag(Number(view.slider.value)));
  view.slider.addEventListener("change", () => actions.set(Number(view.slider.value)));
  view.steps = [-1, -STEP, STEP, 1].map((amount) => {
    const button = el("button", { className: "button small", type: "button" }, `${amount > 0 ? "+" : "−"}${Math.abs(amount)}`);
    button.setAttribute("aria-label", `${amount > 0 ? "Increase" : "Decrease"} ${title} by ${Math.abs(amount)} Mbit/s`);
    button.addEventListener("click", () => actions.step(amount));
    return button;
  });
  view.start = trafficButton(true, all ? "Start all" : "Start");
  view.start.addEventListener("click", actions.start);
  view.stop = trafficButton(false, all ? "Stop all" : "Stop");
  view.stop.addEventListener("click", actions.stop);
  view.root = el(
    "div",
    { className: "flow" },
    el(
      "div",
      { className: "flow-head" },
      el("div", { className: "flow-name" }, title, el("small", {}, subtitle)),
      el("div", { className: "flow-rate" }, view.note, view.chip)
    ),
    view.slider,
    el("div", { className: "steps" }, ...view.steps, el("div", { className: "run" }, view.start, view.stop))
  );
  return view;
}

function showController(view, rate, state, note, enabled) {
  view.root.dataset.state = state;
  view.chip.textContent = state === "unreachable" ? "Unknown" : rate ? mbit(rate) : "Stopped";
  view.note.textContent = note;
  view.slider.value = Math.min(rate, MAX_RATE);
  view.slider.style.setProperty("--ratio", Math.min(rate / MAX_RATE, 1));
  [view.slider, ...view.steps, view.start, view.stop].forEach((control) => (control.disabled = !enabled));
}

// The rate that the page shows for a flow: where the slider is dragged to,
// what is asked for, then what the server sends at.
const shownRate = (flow) => flow.dragged ?? flow.wanted ?? flow.applying ?? flow.rate;

// Whether a flow sends, or is about to when a change is on its way.
const isOn = (flow) =>
  (flow.dragged ?? flow.wanted ?? flow.applying) === undefined ? flow.running : shownRate(flow) > 0;

// The rate that a stopped flow starts at: the one that it ran at before.
const startRate = (flow) => flow.last ?? NORMAL_RATE;

// The flows of "scenario.sh service-add" show while they run.
const listed = (flow) => flow.group !== "new" || flow.running || flow.busy || flow.wanted !== undefined;

function flowState(flow) {
  if (flow.reachable === undefined) return ["unknown", ""];
  if (!flow.reachable) return ["unreachable", `${flow.client} does not answer`];
  if (flow.busy || flow.wanted !== undefined) return ["changing", "applying"];
  if (flow.error) return ["error", flow.error];
  if (!flow.running) return ["idle", "idle"];
  if (flow.measured === null) return ["starting", "starting"];
  return ["sending", `sends ${rateText(flow.measured)}`];
}

function showFlows() {
  for (const flow of flows) {
    flow.view.root.hidden = !listed(flow);
    showController(flow.view, shownRate(flow), ...flowState(flow), Boolean(flow.reachable));
    // started by hand without a rate, which iperf3 takes as no limit
    if (isOn(flow) && !shownRate(flow)) flow.view.chip.textContent = "No limit";
    flow.view.start.hidden = isOn(flow);
    flow.view.start.title = `Start at ${mbit(startRate(flow))}`;
    flow.view.stop.hidden = !isOn(flow);
  }
  const shown = flows.filter(listed);
  const total = shown.reduce((sum, flow) => sum + shownRate(flow), 0);
  const sending = shown.filter((flow) => flow.running && flow.measured !== null);
  const note = sending.length ? `sends ${rateText(sending.reduce((sum, flow) => sum + flow.measured, 0))}` : "";
  const reachable = shown.some((flow) => flow.reachable);
  showController(allFlows, shown.length ? total / shown.length : 0, reachable ? "known" : "unknown", note, reachable);
  allFlows.chip.textContent = total ? `${mbit(total)} in total` : "Stopped";
  allFlows.start.disabled ||= shown.every(isOn);
  allFlows.stop.disabled ||= !shown.some(isOn);

  const chip = byId("servers-state");
  const silent = [...new Set(flows.filter((flow) => flow.reachable === false).map((flow) => flow.client))];
  if (flows.some((flow) => flow.reachable === undefined)) {
    setChip(chip, "unknown", "Checking");
  } else if (silent.length) {
    setChip(chip, "shut", `${silent.join(" and ")} ${silent.length > 1 ? "do" : "does"} not answer`);
  } else {
    setChip(chip, "up", "Servers reachable");
  }
}

// Asks the traffic agents of the servers which iperf3 clients run: the ones
// that the page started and the ones of traffic.sh.
let reading = 0;
async function readFlows() {
  const round = ++reading;
  const clients = [...new Set(flows.map((flow) => flow.client))];
  const running = new Map(
    await Promise.all(
      clients.map(async (client) => {
        try {
          const response = await fetch(`server/${client}/flows`, { signal: AbortSignal.timeout(8000) });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          return [client, (await response.json()).flows];
        } catch {
          return [client, null];
        }
      })
    )
  );
  if (round !== reading) return; // a later request is on its way, with a later state
  for (const flow of flows) {
    const answer = running.get(flow.client);
    const match = answer?.find((candidate) => candidate.address === flow.address);
    flow.reachable = answer !== null;
    flow.running = Boolean(match);
    flow.measured = match?.measured ?? null;
    // the rate of a stream as iperf3 takes it, such as 200K, 2M or 1.5m
    const [, number, unit] = /^(\d+(?:\.\d+)?)([kmg]?)/i.exec(match?.rate ?? "") ?? [];
    flow.rate = match ? (Number(number ?? 0) * UNITS[(unit ?? "").toLowerCase()] * match.streams) / 1e6 : 0;
    if (flow.rate) flow.last = flow.rate;
    if (flow.running) flow.error = "";
  }
  showFlows();
}

// Sends the rate that is asked for to the server. A rate that is asked for
// meanwhile follows when the server has answered.
async function apply(flow) {
  if (flow.busy) return;
  flow.busy = true;
  while (flow.wanted !== undefined) {
    const rate = (flow.applying = flow.wanted);
    flow.wanted = undefined;
    // back where it is, for example after a slider went there and back
    if (rate === flow.rate && rate > 0 === flow.running && flow.reachable) continue;
    const url = `server/${flow.client}/flows/${flow.address}/${flow.port}`;
    try {
      const response = rate
        ? await fetch(url, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rate: `${Math.round((rate * 1000) / STREAMS)}K` }),
          })
        : await fetch(url, { method: "DELETE" });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(answer.error ?? `HTTP ${response.status}`);
      Object.assign(flow, { rate, running: rate > 0, measured: null, error: "" });
    } catch (error) {
      flow.error = `${flow.server} does not get the traffic: ${error.message}`;
    }
  }
  flow.applying = undefined;
  flow.busy = false;
  await readFlows();
}

// Asks for a rate, 0 to stop. Several steps in a row become one request, and
// the last rate that is asked for is the one that stays.
function want(flow, rate, delay = 400) {
  flow.dragged = undefined;
  rate = Number((Math.round(Math.min(Math.max(rate, 0), LIMIT) / STEP) * STEP).toFixed(1));
  // nothing to do, for example at the end of the range
  const there = rate === flow.rate && rate > 0 === flow.running;
  if (there && !flow.busy && flow.wanted === undefined && !flow.error) return showFlows();
  if (rate) flow.last = rate;
  flow.wanted = rate;
  flow.error = "";
  clearTimeout(flow.timer);
  flow.timer = setTimeout(() => apply(flow), delay);
  showFlows();
}

function buildFlows() {
  for (const flow of flows) {
    Object.assign(flow, { rate: 0, running: false, measured: null, error: "" });
    flow.view = controller(`${flow.client} → ${flow.server}`, `${flow.group === "l3" ? "routed by" : "bridged in"} ${flow.service}`, {
      drag: (rate) => {
        flow.dragged = rate;
        showFlows();
      },
      set: (rate) => want(flow, rate),
      step: (amount) => want(flow, shownRate(flow) + amount),
      start: () => want(flow, startRate(flow), 0),
      stop: () => want(flow, 0, 0),
    });
  }
  const each = (action) => flows.filter(listed).forEach(action);
  allFlows = controller(
    "All flows",
    "one rate for every flow",
    {
      drag: (rate) => {
        each((flow) => (flow.dragged = rate));
        showFlows();
      },
      set: (rate) => each((flow) => want(flow, rate)),
      step: (amount) => each((flow) => want(flow, shownRate(flow) + amount)),
      // the flows that run keep their rate
      start: () => each((flow) => isOn(flow) || want(flow, startRate(flow), 0)),
      stop: () => each((flow) => want(flow, 0, 0)),
    },
    true
  );
  allFlows.root.classList.add("all");
  byId("all-flows").replaceChildren(allFlows.root);
  byId("flows").replaceChildren(...flows.map((flow) => flow.view.root));
  showFlows();
}

// --- start -----------------------------------------------------------------------

async function poll() {
  try {
    if (!document.hidden) await Promise.all([...switches.map(readPorts), flows.length ? readFlows() : null]);
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  byId("theme").addEventListener("click", () =>
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true)
  );
  byId("toggle-json").addEventListener("click", () => showInspector(byId("inspector").hidden));
  byId("shut").addEventListener("click", () => setPort(false));
  byId("enable").addEventListener("click", () => setPort(true));
  byId("json-url").hidden = true;
  byId("json-request").textContent = "The request shows here when you shut or enable a port.";
  byId("json-response").textContent = "The answer of the switch follows.";

  try {
    switches = await load("switches.json");
    buildPorts();
  } catch (error) {
    byId("switches").textContent = `The list of switches did not load: ${error.message}`;
    [byId("shut"), byId("enable")].forEach((button) => (button.disabled = true));
  }
  try {
    flows = await load("flows.json");
    buildFlows();
  } catch (error) {
    byId("flows").textContent = `The list of flows did not load: ${error.message}`;
  }
  poll();
});
