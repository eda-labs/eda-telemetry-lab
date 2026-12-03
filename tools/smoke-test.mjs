// Smoke test of the deployed lab: telemetry, logs, alarms, deviations, alerts,
// the dashboard and the control panel. Works with the containerlab and the CX
// variant.
//
// usage: EDA_URL=https://eda.example.com:9443 node tools/smoke-test.mjs
//
// environment:
//   EDA_URL          address of EDA, as for init.sh. The test reaches Grafana
//                    through EDA, and Prometheus and Loki through Grafana.
//   START_TRAFFIC=1  start the server traffic once the fabric is up
//   TIMEOUT          seconds to wait for the fabric to converge, default 600
//
// The test changes the fabric and repairs it again: it disables an uplink in
// EDA and shuts a port on a switch, to see both arrive in the telemetry. In the
// control panel it stops a flow and starts it again.
// Screenshots of the dashboard tabs and the control panel go to
// tools/smoke-test-results.
import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium, request } from "playwright";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.dirname(here);
const results = path.join(here, "smoke-test-results");
if (!process.env.EDA_URL) {
  console.error("Set EDA_URL to the address of EDA, for example EDA_URL=https://eda.example.com:9443");
  process.exit(2);
}
const EDA = process.env.EDA_URL.replace(/\/$/, "");
const GRAFANA = `${EDA}/core/httpproxy/v1/grafana`;
const CONTROL_PANEL = `${EDA}/core/httpproxy/v1/control-panel/`;
const TIMEOUT = Number(process.env.TIMEOUT ?? 600) * 1000;
const DASHBOARD = "eda-telemetry";
// The tabs and a viewport height that shows each of them without scrolling.
const TABS = { Fabric: 1560, EDA: 1700, Switches: 3100, Ports: 1500, EVPN: 1600, Logs: 1300 };

// What the fabric looks like when it is up.
const SWITCHES = 6;
const BGP_SESSIONS = 16; // 8 inter-switch links, counted on both ends
const CABLED_PORTS = 32; // 16 inter-switch and 8 server ports, 8 LAGs
const VIRTUAL_NETWORKS = 2; // macvrf1001 and ipvrf2001
const LEARNT_MACS = 16; // 4 servers x 2 VLANs, each learnt on 2 leaves
const FLOWS = 4; // two bridged and two routed, as traffic.sh starts them
const RATE_LABELS = 32; // both ends of the 16 links on the topology map

const failures = [];
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function check(name, ok, detail = "") {
  console.log(`${ok ? "ok  " : "FAIL"} ${name}${detail ? `: ${detail}` : ""}`);
  if (!ok) failures.push(name);
}

// EDA serves Grafana with its own certificate, which is self-signed in a lab.
const http = await request.newContext({ ignoreHTTPSErrors: true });

// Queries a data source of Grafana: "prometheus" or "loki".
async function query(datasource, api, expression) {
  const url = `${GRAFANA}/api/datasources/proxy/uid/${datasource}/${api}?query=${encodeURIComponent(expression)}`;
  const response = await http.get(url, { timeout: 30000 });
  const body = await response.json();
  if (body.status !== "success") throw new Error(`${expression}: ${body.error ?? response.status()}`);
  return body.data.result;
}

const promql = (expression) => query("prometheus", "api/v1/query", expression);
const logql = (expression) => query("loki", "loki/api/v1/query", expression);

// The value of a query that returns one number, 0 when it returns nothing.
async function scalar(read, expression) {
  const result = await read(expression);
  return result.length ? Number(result[0].value[1]) : 0;
}

// Polls until the value matches, and reports the last value it saw.
async function waitFor(name, read, ok, timeout = 120000) {
  const deadline = Date.now() + timeout;
  let value;
  for (;;) {
    value = await read().catch((error) => error.message);
    if (ok(value) || Date.now() > deadline) break;
    await sleep(5000);
  }
  check(name, ok(value), JSON.stringify(value));
  return ok(value);
}

function run(script, ...args) {
  console.log(`running ${script} ${args.join(" ")}`);
  execFileSync("bash", [path.join(repo, script), ...args], { stdio: "inherit" });
}

// Log lines of a stream since a point in time.
const logged = (selector, since) =>
  scalar(logql, `sum(count_over_time(${selector}[${Math.ceil((Date.now() - since) / 1000) + 5}s]))`);

const firing = async () =>
  (await promql('ALERTS{alertstate="firing"}')).map((r) => `${r.metric.alertname} ${r.metric.node_name ?? ""}`.trim());

// --- telemetry -------------------------------------------------------------------
console.log(`waiting for the fabric to converge, as seen by ${GRAFANA}`);
await waitFor(
  `EDA in sync with ${SWITCHES} switches`,
  () => scalar(promql, "count(fabric:node:synced == 1)"),
  (value) => value === SWITCHES,
  TIMEOUT
);
const bgpUp = await waitFor(
  `${BGP_SESSIONS} BGP sessions established`,
  () => scalar(promql, "sum(fabric:bgp:session_established)"),
  (value) => value === BGP_SESSIONS,
  TIMEOUT
);
await waitFor(
  "EDA reports the fabric as healthy",
  () => scalar(promql, "min(eda_fabric_status_health)"),
  (value) => value === 100,
  TIMEOUT
);
await waitFor(
  `${VIRTUAL_NETWORKS} virtual networks up`,
  () => scalar(promql, "count(eda_virtualnetwork_status_operationalState == 1)"),
  (value) => value === VIRTUAL_NETWORKS,
  TIMEOUT
);
await waitFor(
  `${SWITCHES} switches without problems`,
  async () => {
    const result = await promql("fabric:node:problems");
    return { switches: result.length, problems: result.reduce((sum, r) => sum + Number(r.value[1]), 0) };
  },
  (value) => value.switches === SWITCHES && value.problems === 0
);
await waitFor(
  `${CABLED_PORTS} ports and LAGs know what they connect to`,
  () => scalar(promql, "count(fabric:port:peer)"),
  (value) => value === CABLED_PORTS
);

if (bgpUp && process.env.START_TRAFFIC === "1") {
  run("traffic.sh", "start");
}
await waitFor(
  "server traffic flows",
  () => scalar(promql, 'sum(node_srl_interface_traffic_rate_in_bps{interface_name=~"lag.+"})'),
  (value) => value > 1e6
);
await waitFor(
  `${LEARNT_MACS} MAC addresses of the servers learnt`,
  () => scalar(promql, "count(node_srl_network_instance_bridge_table_mac_table_mac_type == 1)"),
  (value) => value === LEARNT_MACS
);
await waitFor(
  "VXLAN traffic between the leaves",
  () => scalar(promql, "sum(rate(node_srl_tunnel_vxlan_tunnel_vtep_statistics_out_octets_total[1m])) * 8"),
  (value) => value > 1e6
);
await waitFor(
  `syslog of ${SWITCHES} switches in Loki`,
  async () => (await logql('sum by (source) (count_over_time({job="syslog"}[10m]))')).length,
  (value) => value === SWITCHES
);

// --- a change in EDA: metrics, syslog, alarms and alerts ---------------------------
let since = Date.now();
run("scenario.sh", "port-down");
await waitFor(
  "uplink of leaf1 down: both ends in Prometheus",
  () => scalar(promql, "sum(fabric:port:down)"),
  (value) => value === 2
);
await waitFor(
  "portDown event of leaf1 in Loki",
  () => logged('{job="syslog", kind="event", event="portDown", source="leaf1"}', since),
  (value) => value > 0
);
await waitFor(
  "alarm of EDA in Loki",
  () => logged('{job="eda-alarms", state="raised"}', since),
  (value) => value > 0
);
await waitFor(
  "PortDown and BGPSessionDown alerts fire",
  firing,
  (value) => Array.isArray(value) && ["PortDown leaf1", "BGPSessionDown leaf1"].every((alert) => value.includes(alert))
);
run("scenario.sh", "port-up");
await waitFor(
  `${BGP_SESSIONS} BGP sessions established again`,
  () => scalar(promql, "sum(fabric:bgp:session_established)"),
  (value) => value === BGP_SESSIONS,
  240000
);

// --- a change on a switch: the deviation -------------------------------------------
since = Date.now();
run("scenario.sh", "drift");
await waitFor(
  "deviation of leaf2 in Prometheus",
  () => scalar(promql, 'sum(fabric:node:deviations{node_name="leaf2"})'),
  (value) => value > 0
);
await waitFor(
  "deviation of leaf2 in Loki",
  () => logged('{job="eda-deviations", state="detected", source="leaf2"}', since),
  (value) => value > 0
);
run("scenario.sh", "reject");
await waitFor(
  "no deviation left",
  () => scalar(promql, "sum(fabric:node:deviations)"),
  (value) => value === 0
);
await waitFor("no alert firing", firing, (value) => Array.isArray(value) && value.length === 0, 300000);

// --- dashboard -------------------------------------------------------------------
mkdirSync(results, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1700, height: 1300 }, ignoreHTTPSErrors: true });
const queryErrors = [];
page.on("response", async (response) => {
  if (!response.url().includes("/api/ds/query")) return;
  const body = await response.json().catch(() => null);
  for (const [ref, result] of Object.entries(body?.results ?? {})) {
    if (result.error) queryErrors.push(`${ref}: ${result.error}`);
  }
});
page.on("pageerror", (error) => queryErrors.push(`page error: ${error.message}`));

await page.goto(`${GRAFANA}/d/${DASHBOARD}/x?orgId=1&kiosk`, { waitUntil: "domcontentloaded" });
await page.waitForTimeout(10000);
for (const [tab, height] of Object.entries(TABS)) {
  const button = page.getByRole("tab", { name: tab, exact: true });
  if (!(await button.count())) {
    check(`dashboard tab ${tab}`, false, "missing");
    continue;
  }
  queryErrors.length = 0;
  await page.setViewportSize({ width: 1700, height });
  await button.first().click();
  await page.waitForTimeout(8000);
  await page.screenshot({ path: path.join(results, `${tab}.png`) });
  const panelErrors = await page.locator('[data-testid*="Panel status error"]').count();
  check(
    `dashboard tab ${tab}`,
    panelErrors === 0 && queryErrors.length === 0,
    [panelErrors ? `${panelErrors} panel errors` : "", ...new Set(queryErrors)].filter(Boolean).join("; ")
  );
  if (tab === "Fabric") await checkRateLabels();
}

// --- control panel ---------------------------------------------------------------
// The page asks the switches for the state of their ports and the traffic
// agents of the servers for their flows.
const panelErrors = [];
const panel = await browser.newPage({ viewport: { width: 1500, height: 1000 }, ignoreHTTPSErrors: true });
panel.on("pageerror", (error) => panelErrors.push(`page error: ${error.message}`));
panel.on("console", (message) => {
  if (message.type() === "error") panelErrors.push(message.text());
});
await panel.goto(CONTROL_PANEL, { waitUntil: "load" });
await panel.waitForTimeout(8000);
const shown = await panel.evaluate(() => ({
  switches: [...document.querySelectorAll("#switches .choice")].map((button) => button.dataset.state),
  flows: [...document.querySelectorAll("#flows .flow:not([hidden])")].map((flow) => flow.dataset.state),
}));
check(
  `control panel: all ports of ${SWITCHES} switches up`,
  shown.switches.length === SWITCHES && shown.switches.every((state) => state === "up") && panelErrors.length === 0,
  [shown.switches.join(" "), ...new Set(panelErrors)].join("; ")
);
check(
  `control panel: ${FLOWS} flows sending`,
  shown.flows.length === FLOWS && shown.flows.every((state) => state === "sending"),
  shown.flows.join(" ")
);
// Stops a flow and starts it again, through the traffic agent of its server.
const flow = panel.locator("#flows .flow:not([hidden])").first();
const flowElement = await flow.elementHandle();
const flowReaches = (state) =>
  panel
    .waitForFunction(([element, wanted]) => element.dataset.state === wanted, [flowElement, state], { timeout: 30000 })
    .then(() => true)
    .catch(() => false);
await flow.locator("button.stop").click();
const stopped = await flowReaches("idle");
await flow.locator("button.start").click();
const started = await flowReaches("sending");
check("control panel: stops and starts a flow", stopped && started, `stopped: ${stopped}, sends again: ${started}`);
// Enabling a port that is up changes nothing on the switch.
await panel.click("#enable");
await panel
  .waitForFunction(() => document.getElementById("json-response").textContent.includes("jsonrpc"), null, { timeout: 20000 })
  .catch(() => {});
const answer = (await panel.textContent("#json-response")).replace(/\s+/g, " ");
check("control panel: a switch takes a JSON-RPC request", answer.includes('"result"') && !answer.includes('"error"'), answer);
await panel.screenshot({ path: path.join(results, "control-panel.png"), fullPage: true });
await browser.close();
await http.dispose();

// The rate labels of the topology map must not cover each other, the other
// texts or the node icons: with the rates of the moment, and with a rate as
// wide as they get.
async function checkRateLabels() {
  const panel = page.locator('[data-testid*="Panel header Fabric topology"]').first();
  const report = await panel.evaluate((root, widest) => {
    const box = (element) => element.getBoundingClientRect();
    const hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    const texts = [...root.querySelectorAll("text")].filter((text) => box(text).width > 0);
    const labels = texts.filter((text) => text.id.endsWith(":label"));
    const fixed = [
      ...texts.filter((text) => !text.id.endsWith(":label")),
      ...root.querySelectorAll("svg.export-node-icon"),
    ].map((element) => ({ name: element.textContent.trim() || "node icon", box: box(element) }));
    const overlaps = new Set();
    for (const sample of [null, widest]) {
      const boxes = labels.map((label) => {
        const shown = label.textContent;
        if (sample) label.textContent = sample;
        const result = { name: `${label.id.split(":").slice(1, 3).join(" ")} (${shown})`, box: box(label) };
        label.textContent = shown;
        return result;
      });
      boxes.forEach((a, index) => {
        for (const b of [...boxes.slice(index + 1), ...fixed]) {
          if (hit(a.box, b.box)) overlaps.add(`${a.name} and ${b.name}`);
        }
      });
    }
    return { labels: labels.length, overlaps: [...overlaps] };
  }, "888.8 kb/s");
  check(
    `topology map: ${RATE_LABELS} rate labels without overlap`,
    report.labels === RATE_LABELS && report.overlaps.length === 0,
    report.labels === RATE_LABELS ? report.overlaps.join("; ") : `${report.labels} labels`
  );
}

console.log(failures.length ? `\n${failures.length} check(s) failed: ${failures.join(", ")}` : "\nall checks passed");
process.exit(failures.length ? 1 : 0);
