# Dashboard build

The Grafana dashboard of the lab, [charts/telemetry-stack/files/grafana/dashboards/eda-telemetry.json](../../charts/telemetry-stack/files/grafana/dashboards/eda-telemetry.json), is generated. Change the scripts here rather than the JSON file, and rebuild.

| File | Role |
| --- | --- |
| `build-dashboard.py` | Defines every panel, the tabs and the variables, draws the front panel view and writes the dashboard. |
| `export-bundle.mjs` | Exports the topology map from the topology file as a Grafana bundle for the flow panel. |
| `topology-bundle/eda-st.grafana.json` | The exported bundle: the topology SVG and the flow panel configuration. |
| `faceplates/` | Faceplates of the 7220 IXR-D2L and IXR-D3L for the front panel view. |

## Rebuild the dashboard

The build hands the panels to Grafana to convert them to its dashboard v2 format (tabs), so the lab must be deployed. Forward the port of Grafana, build, and let Helm update the telemetry stack:

```bash
kubectl -n eda-telemetry port-forward service/grafana 3000:3000 &
python3 tools/dashboard/build-dashboard.py
helm upgrade telemetry-stack charts/telemetry-stack -n eda-telemetry --reuse-values
```

Grafana restarts with the new dashboard. `init.sh` does the same when you run it again.

Helm keeps the chart and what it renders to in a Secret of at most 1 MiB, and the dashboard is most of it. The build stops when the dashboard gets too large for that.

## Export the topology map again

Needed when the topology changes: nodes, links or their position in [eda-st.clab.yaml.annotations.json](../../eda-st.clab.yaml.annotations.json). The map is the same for the containerlab and the CX variant of the lab.

The export runs the topology viewer of [containerlab-app](https://github.com/srl-labs/containerlab-app) in its UI harness, with the same Grafana bundle export as **Export SVG > Grafana bundle** in the [containerlab app](https://containerlab.app):

```bash
# in a checkout of containerlab-app
pnpm install
pnpm --dir packages/clab-ui run dev:ui-harness

# in this repository
npm ci --prefix tools
npx --prefix tools playwright install chromium
node tools/dashboard/export-bundle.mjs
python3 tools/dashboard/build-dashboard.py
```

The canvas shows boxed nodes, groups, texts and script buttons; the export switches to the telemetry style (icons with port bubbles and rate labels) and leaves the rest out. `build-dashboard.py` then

* adds the AS numbers of the switches and the addresses of the servers,
* lets the server ends of the access links follow the leaf ports, as EDA does not manage the servers,
* spreads the rate labels along their links, so that they do not cover each other, and gives them a halo in the background colour of the panel.

The smoke test, [tools/smoke-test.mjs](../smoke-test.mjs), checks on the rendered dashboard that no rate label covers another label, a text or a node icon.

Traffic colour thresholds of the map, in kbit/s: green from 10, yellow from 500, orange from 2000, red from 5000.
