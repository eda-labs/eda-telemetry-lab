# Nokia EDA Telemetry Lab

[![Codespaces][codespaces-8vcpu-svg]][codespaces-8vcpu-url] [![Discord][discord-svg]][discord-url]

[codespaces-8vcpu-svg]: https://gitlab.com/-/project/7617705/uploads/81362429e362ce7c5750bc51d23a4905/codespaces-btn-8vcpu-export.svg
[codespaces-8vcpu-url]: https://codespaces.new/eda-labs/eda-telemetry-lab?machine=premiumLinux
[discord-svg]: https://gitlab.com/rdodin/pics/-/wikis/uploads/b822984bc95d77ba92d50109c66c7afe/join-discord-btn.svg
[discord-url]: https://eda.dev/discord

Network engineers configure the network with one set of tools and monitor it with another, and the two rarely know of each other. An automation platform that builds a fabric and the services on top of it also knows what healthy looks like for them, not only for a single port or a single switch.

[**Nokia EDA (Event Driven Automation)**](https://docs.eda.dev/) configures the network from intents and keeps the state that belongs to them. In this lab EDA builds a leaf and spine fabric of six [Nokia SR Linux](https://learn.srlinux.dev/) switches and exports what it knows to a telemetry and logging stack of [Prometheus](https://prometheus.io), [Kafka](https://kafka.apache.org), [Grafana Alloy](https://grafana.com/docs/alloy/latest/), [Loki](https://grafana.com/oss/loki/) and [Grafana](https://grafana.com).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/topology-view-dark.webp">
  <img alt="The lab in the containerlab app: the fabric, EDA with the telemetry and logging pipelines, and the script buttons" src="docs/topology-view-light.webp">
</picture>

The fabric runs in the digital twin of EDA (CX) or in [containerlab](https://containerlab.dev). The picture shows [eda-st.clab.yaml](eda-st.clab.yaml) in the [containerlab app](https://containerlab.app), where the buttons start traffic and run the [scenarios](#scenarios) described below.

Goals of this lab:

1. Use EDA as the single source of telemetry: the state of the switches, the health of its own intents, alarms and deviations.
2. Give practical examples of the EDA Prometheus and Kafka exporter apps.
3. Build advanced Grafana dashboards: a live topology map and faceplates with the [flow panel](https://grafana.com/grafana/plugins/andrewbmchugh-flow-panel/) plugin, the health of fabric and services, the EVPN overlay, alerts and logs.
4. Collect the SR Linux syslog with Grafana Alloy and Loki, and tell events from debug traces.
5. Change the fabric through EDA and behind its back, and watch both in the telemetry.

## Requirements

> [!IMPORTANT]
> **Nokia EDA 26.8.2 or later**, installed and running. The [EDA playground](https://docs.eda.dev/26.8/getting-started/try-eda/) is free and installs it for you.

* [kubectl](https://docs.eda.dev/26.8/user-guide/command-line-tools/#kubectl) and [helm](https://docs.eda.dev/26.8/user-guide/command-line-tools/#helm), with the cluster of EDA as the current context. Both are in the `tools` directory of the playground.
* For the digital twin: the node profile `srlinux-ghcr-26.7.1`, which comes with the playground 26.8.2 and later.
* For containerlab: see [clab/README.md](clab/README.md).

EDA is ready when its engine reports `Started`:

```bash
kubectl -n eda-system get engineconfig engine-config -o jsonpath='{.status.run-status}{"\n"}'
```

## Deploying the lab

`init.sh` deploys the lab. Give it the address of the EDA UI as you open it in your browser; Grafana is reached through EDA and builds its links with it:

```bash
EDA_URL=https://eda.example.com:9443 ./init.sh
```

The script

* creates the `eda-telemetry` namespace in EDA,
* creates the switches and servers in the digital twin and configures the servers,
* installs the telemetry stack in the same namespace with the Helm chart in [charts/telemetry-stack](charts/telemetry-stack),
* installs the Prometheus and Kafka exporter apps of EDA,
* creates the [EDA resources](#eda-resources) that build the fabric and the services and export the telemetry.

It prints the address of Grafana when it is done and can be run again, for example after a change to the manifests: what is in place stays, the switches and servers keep running.

> [!NOTE]
> Without the digital twin, that is with an EDA installed with `Simulate=False`, the fabric runs in containerlab. `init.sh` notices this and tells what to do next; [clab/README.md](clab/README.md) has the details.

To remove the lab, with the namespace and all that is in it:

```bash
./destroy.sh
```

All scripts of the lab work on the EDA of the current `kubectl` context.

## Accessing the lab

EDA serves the web pages of the lab under its own address:

| Service       | Address                                                 | Notes                                                         |
| ------------- | ------------------------------------------------------- | ------------------------------------------------------------- |
| Grafana       | `${EDA_URL}/core/httpproxy/v1/grafana/d/eda-telemetry`  | The dashboard. Anonymous access, no login needed              |
| Prometheus    | `${EDA_URL}/core/httpproxy/v1/prometheus/query`         | Queries, alerts, and the rules under **Status**               |
| Control panel | `${EDA_URL}/core/httpproxy/v1/control-panel/`           | Shuts ports and sets the traffic, see [below](#control-panel) |

The `eda-telemetry` namespace in the EDA UI shows the fabric, the virtual networks and all other resources of the lab.

The switches and servers of the digital twin are reached with two scripts:

```bash
./cx/node-ssh leaf1            # SSH to a switch: admin / NokiaSrl1!
./cx/container-shell server1   # shell in a server
./cx/container-shell leaf1     # shell in a switch, "sudo sr_cli" opens its CLI
```

With containerlab they are containers on its host: `ssh admin@clab-eda-st-leaf1` and `docker exec -it clab-eda-st-server1 bash`.

## Fabric and services

Two spines and four leaves, 7220 IXR-D3L and IXR-D2L running SR Linux 26.7.1. EDA builds the fabric from one [Fabric](manifests/common/0030_fabric.yaml) resource: an eBGP underlay over unnumbered inter-switch links, which also carries the EVPN routes of the VXLAN overlay.

Four Linux servers attach to the leaves, each with an LACP bond to two of them (EVPN multihoming, all-active). Two [virtual networks](manifests/common) connect them:

* `macvrf1001` bridges VLAN 1001 between all four servers.
* `ipvrf2001` routes between VLAN 201 (server1, server3) and VLAN 202 (server2, server4), each a bridge domain with an anycast gateway on the leaves.

![The services of the lab and their VLANs](https://gitlab.com/-/project/7617705/uploads/641816f3d1380ed2ebdacbee7f7d28c9/CleanShot_2025-10-01_at_15.35.43.png)

<details>
<summary><b>Detailed connectivity diagram</b></summary>
<a href="https://gitlab.com/-/project/7617705/uploads/1f1ccf12b0261b861ae6652d427b79ea/CleanShot_2025-10-01_at_15.36.18.png"><img alt="How servers, LAGs, ethernet segments, bridge domains and the router connect" src="https://gitlab.com/-/project/7617705/uploads/1f1ccf12b0261b861ae6652d427b79ea/CleanShot_2025-10-01_at_15.36.18.png"/></a>
</details>

| Server  | Leaves        | VLAN 1001      | Routed VLAN         | Gateway     |
| ------- | ------------- | -------------- | ------------------- | ----------- |
| server1 | leaf1, leaf2  | 10.10.10.1/24  | 201: 10.20.1.1/24   | 10.20.1.254 |
| server2 | leaf1, leaf2  | 10.10.10.2/24  | 202: 10.20.2.2/24   | 10.20.2.254 |
| server3 | leaf3, leaf4  | 10.10.10.3/24  | 201: 10.20.1.3/24   | 10.20.1.254 |
| server4 | leaf3, leaf4  | 10.10.10.4/24  | 202: 10.20.2.4/24   | 10.20.2.254 |

## Telemetry stack

<p align="center">
  <img src="./docs/eda_telemetry_lab-tooling.drawio.svg" alt="EDA exports metrics to Prometheus, and alarms and deviations over Kafka, Alloy and Loki; Grafana shows both">
</p>

EDA is the only telemetry source of the lab. It streams the state of the switches over gNMI for its own work, and keeps the status of its resources, its alarms and the deviations it finds. Two EDA apps export all of this:

| Role                         | Software                                                       |
| ---------------------------- | -------------------------------------------------------------- |
| Metrics export               | EDA Prometheus exporter app                                    |
| Alarm and deviation export   | EDA Kafka exporter app, [Kafka](https://kafka.apache.org)      |
| Time-series DB               | [Prometheus](https://prometheus.io)                            |
| Visualization                | [Grafana](https://grafana.com)                                 |

### EDA Prometheus exporter

An `Export` resource names a table of the EDA state database and tells the exporter how to serve it as metrics. [manifests/common/0020_prom_exporters.yaml](manifests/common/0020_prom_exporters.yaml) holds the exports of the lab, with comments on each of them:

* **State of the switches**, `node_srl_...`: ports and LAGs with their traffic rate, counters and LLDP neighbors, the VLAN subinterfaces, BGP sessions and their routes, network instances, route and MAC tables, EVPN instances, ethernet segments, VXLAN traffic per remote VTEP, CPU, memory, release and uptime.
* **Status of EDA resources**, `eda_...`: the health of the fabric and of every inter-switch link, the state of the BGP peers, of the virtual networks, bridge domains and routers, and whether EDA is in sync with each switch.
* **Alarms and deviations**, `eda_alarm_severity` and `eda_deviation_spec_operation`: one series per active alarm and per deviation.

The file shows a few practices worth copying:

* **Numbers from states.** Prometheus only stores numbers, so `mappings` turn `up` into 1, the BGP session state into a number, an alarm severity into its rank.
* **Text as labels.** `labels.dynamic` attaches the description of a subinterface, a router ID or a software version to a metric.
* **Counters end in `_total`.** A `metricName` rule renames the counters to what Prometheus expects of a metric that `rate()` is applied to.
* **Scoped exports.** A `where` clause keeps an export to the namespace of the lab and to the rows that are needed, such as the ports that EDA manages. The exporter reads a table on every scrape, and large tables come through incomplete.

Try a path with `edactl` before exporting it:

```bash
edactl query '.namespace.node.srl.interface where (.namespace.name = "eda-telemetry")'
```

### Prometheus

[Prometheus](https://prometheus.io) scrapes the exporter through the EDA API every 5 seconds, see [prometheus.yml](charts/telemetry-stack/files/prometheus/prometheus.yml).

[rules.yml](charts/telemetry-stack/files/prometheus/rules.yml) holds the rules:

* Recording rules for what the dashboard and the alerts share: `fabric:port:peer` tells what each port and LAG connects to, `fabric:bgp:session_established` lists the BGP sessions that the fabric needs, `fabric:node:problems` counts ports down, sessions down, deviations and lost sync per switch, `eda:alarm:active` tells the alarms of the network from those of the simulated hardware.
* Alert rules: `FabricHealthDegraded`, `VirtualNetworkDown`, `VirtualNetworkDegraded`, `BGPSessionDown`, `PortDown`, `NodeNotInSync`, `ConfigurationDeviation`, `PortErrors` and `HighCPU`. They show in the Prometheus UI, in Grafana under **Alerting > Alert rules** and on the dashboard. There is no Alertmanager, so nobody is notified.

### EDA Kafka exporter

A `Producer` resource, [manifests/common/0021_kafka_exporter.yaml](manifests/common/0021_kafka_exporter.yaml), makes EDA publish every alarm and every deviation to Kafka the moment it changes. Alloy consumes both topics and writes them to Loki, see [Logging stack](#logging-stack).

### Grafana

[Grafana](https://grafana.com) visualizes the telemetry and the logs. The Helm chart provisions its datasources, the dashboard and the plugins it needs.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/dashboard-fabric-dark.webp">
  <img alt="Fabric tab of the dashboard" src="docs/dashboard-fabric-light.webp">
</picture>

The dashboard is organized in tabs:

| Tab      | Shows                                                                                                                                                                                  |
| -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Fabric   | Key figures (fabric health, BGP sessions, ports, server traffic, EDA alarms, deviations, alerts), a live topology map, the switch faceplates, fabric throughput and every BGP session |
| EDA      | What EDA knows of its intents: sync state and deviations per switch, health of the fabric and its links, virtual networks, bridge domains and routers, the active alarms and the alarm log, and every deviation with what the switch runs and what EDA intends |
| Switches | One row per selected switch with throughput, BGP, routes and MACs, network instances, ports, release, uptime, sync state, CPU and memory                                               |
| Ports    | Traffic, packet, error and discard rates of the selected ports and a table of all managed ports with what they connect to                                                              |
| EVPN     | The MAC table of the leaves with where each address points to, EVPN instances, ethernet segments, traffic per bridge domain and VXLAN traffic per remote VTEP                          |
| Logs     | Log volume per severity and the syslog messages of the selected switches and applications                                                                                              |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/dashboard-eda-dark.webp">
  <img alt="EDA tab of the dashboard" src="docs/dashboard-eda-light.webp">
</picture>

Switches, ports and applications are picked with the [Business Variable](https://grafana.com/grafana/plugins/volkovlabs-variable-panel/) panel. A red mark next to a switch tells that it has a problem: a port or BGP session down, a deviation, or EDA out of sync with it. The time series show markers where something happened in the fabric, taken from the logs: orange for a port going up or down, red for a BGP session changing state, blue for a configuration commit on a switch, purple for a deviation that EDA found.

The topology map and the front panel view are powered by the [flow panel](https://grafana.com/grafana/plugins/andrewbmchugh-flow-panel/) plugin, which overlays telemetry data over SVG graphics. Each half of a link is colored by the traffic rate leaving that end and labelled with it, and the port bubbles and faceplate ports are colored by their oper-state. The topology map is generated from the topology file with the Grafana bundle export of the [containerlab app](https://containerlab.app).

The dashboard is generated by [tools/dashboard](tools/dashboard); see its README to change and rebuild it.

## Logging stack

Three kinds of logs arrive in Loki, all through [Alloy](charts/telemetry-stack/files/alloy/config.alloy):

* **Syslog of the switches**, `job="syslog"`. EDA configures the switches to send it with the [syslog configlet](manifests/common/0026_syslog.yaml), to the address of Alloy that `init.sh` fills in. SR Linux writes two kinds of messages, and Alloy tells them apart. *Events* report what happened: a port went down, a BGP session changed state, a commit succeeded. They get the labels `kind="event"` and `event` with the name of the event, such as `portDown`. *Traces* are the debug output of the SR Linux applications and get `kind="trace"`. EDA logs in to every switch all the time; the events of these sessions would bury everything else and get `kind="session"`.
* **Alarms of EDA**, `job="eda-alarms"`: one line every time an alarm is raised or cleared, with its severity and type as labels.
* **Deviations**, `job="eda-deviations"`: one line when EDA finds configuration on a switch that differs from its intent, with what the switch runs instead, and one when the deviation is gone. The running and the intended values and the EDA resource that the configuration belongs to are structured metadata, which the Deviations table of the EDA tab shows as columns.

The Logs tab shows the events of the switches by default and can include the sessions and the traces. Alarms and deviations are on the EDA tab. A click on a log line opens its details at the side of the list, where they stay open while the dashboard refreshes.

## Traffic generation

A freshly deployed lab carries no traffic. `traffic.sh` starts and stops iperf3 traffic between the servers, in both variants of the lab:

| Command                       | What it does                                                                            |
| ----------------------------- | --------------------------------------------------------------------------------------- |
| `./traffic.sh start`          | Four flows of 1.6 Mbit/s each: two bridged in `macvrf1001`, two routed by `ipvrf2001`   |
| `./traffic.sh start l2`       | Only the bridged flows: server3 to server1, server4 to server2                          |
| `./traffic.sh start l3`       | Only the routed flows: server3 to server2, server4 to server1                           |
| `./traffic.sh start l2 2M`    | 8 streams of 2 Mbit/s per flow instead of the default 200 Kbit/s                        |
| `./traffic.sh stop`           | Stops all traffic                                                                       |
| `./traffic.sh status`         | Shows which servers send traffic                                                        |

The rates show on the topology map and the throughput panels of the dashboard. The [control panel](#control-panel) starts, stops and sets the same flows with buttons and sliders.

## Scenarios

`scenario.sh` changes the fabric, so you can see it in the telemetry: through EDA, as an operator would, and on a switch behind the back of EDA. Start the traffic first, open the dashboard, then try:

| Command | What happens | Where to look |
| --- | --- | --- |
| `./scenario.sh port-down` | EDA disables the uplink of leaf1 to spine1 | The port turns red on the topology and the faceplate, the fabric health drops, EDA raises alarms, the `PortDown` and `BGPSessionDown` alerts fire, the traffic moves to spine2 |
| `./scenario.sh port-up` | EDA enables it again | Everything turns green again, the alarms clear |
| `./scenario.sh drift` | A port of leaf2 to server1 is shut on the switch itself | EDA reports a deviation: the **Deviations** figure, the EDA tab with what the switch runs instead of the intent, the virtual networks turn degraded |
| `./scenario.sh reject` | EDA undoes all deviations | The deviation shows as resolved, the port comes back |
| `./scenario.sh bgp-flap` | The BGP sessions of leaf1 are reset | Red markers on the graphs, the alarms that EDA raises and clears in the alarm log |
| `./scenario.sh service-add` | EDA creates the virtual network `macvrf300` on VLAN 300 of all leaves; the servers get the VLAN and send traffic over it | The new virtual network and bridge domain on the EDA tab, its traffic and MAC addresses on the EVPN tab, blue markers for the commits |
| `./scenario.sh congest` | The bridged flows send 16 Mbit/s each | The links that carry them turn red on the topology |
| `./scenario.sh status` | Lists what EDA reports: switches, fabric, virtual networks, deviations and alarms | |
| `./scenario.sh reset` | Undoes all of the above | Everything turns green again |

`port-down`, `port-up` and `drift` take a switch and a port, such as `./scenario.sh port-down spine2 ethernet-1/3`.

## Control panel

The control panel is a web page for what `traffic.sh` and the `drift` scenario do on the command line. EDA serves it at `${EDA_URL}/core/httpproxy/v1/control-panel/`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/control-panel-dark.webp">
  <img alt="The control panel: a port that is shut down with its JSON-RPC request, and the traffic flows with their rates" src="docs/control-panel-light.webp">
</picture>

**Port control** shuts or enables a port on a switch itself, with a JSON-RPC request behind the back of EDA, as `./scenario.sh drift` does. The dots show the state of the ports as the switches report it: of the port that you shut, and of the port at the other end, which loses its link. The JSON-RPC inspector shows the request and the answer of the switch. EDA reports the change as a deviation until the port is enabled again or `./scenario.sh reject` puts the intent back.

**Traffic** starts and stops the flows, one by one or all at once, and sets their rate with a slider, up to 20 Mbit/s per flow. Next to the rate that is set, it shows what the servers send. The page works on the same iperf3 clients as `traffic.sh`: it shows a flow that the script started with its rate, the script reports a rate that the page set, and where both change a flow the later change stays. A flow that is started again goes on at the rate that it had. `./scenario.sh reset` puts the bridged or the routed flows back to 1.6 Mbit/s when one of them runs at another rate.

The page is static: [configs/control-panel/page](configs/control-panel/page), with the switches and ports that it offers in `switches.json`. nginx serves it and passes its requests on, JSON-RPC to the switches and the requests for traffic to the servers. Each server runs a traffic agent for them, [configs/servers/traffic-agent.py](configs/servers/traffic-agent.py), a small HTTP service that starts and stops the iperf3 clients of the server.

## Smoke test

[tools/smoke-test.mjs](tools/smoke-test.mjs) checks a deployed lab: the fabric as EDA and the switches report it, traffic, the MAC tables, logs, alarms, deviations, alerts, every tab of the dashboard, the labels of the topology map and the control panel. It runs the `port-down` and `drift` scenarios and repairs them again, stops and starts a flow in the control panel, and works with both variants of the lab.

```bash
npm ci --prefix tools
npx --prefix tools playwright install chromium
EDA_URL=https://eda.example.com:9443 START_TRAFFIC=1 node tools/smoke-test.mjs
```

## EDA resources

All EDA resources of the lab are manifests, which `init.sh` applies in one transaction per directory:

| File | Description |
| --- | --- |
| [manifests/0000_apps.yaml](manifests/0000_apps.yaml) | Installs the Prometheus and Kafka exporter apps |
| [common/0020_prom_exporters.yaml](manifests/common/0020_prom_exporters.yaml) | `Export` resources: the metrics that the Prometheus exporter serves |
| [common/0021_kafka_exporter.yaml](manifests/common/0021_kafka_exporter.yaml) | `Producer` resource: alarms and deviations to Kafka |
| [common/0025_json-rpc.yaml](manifests/common/0025_json-rpc.yaml) | Configlet: the JSON-RPC server of the switches, for the control panel |
| [common/0026_syslog.yaml](manifests/common/0026_syslog.yaml) | Configlet: the switches send their syslog to Alloy |
| [common/0027_vxlan-statistics.yaml](manifests/common/0027_vxlan-statistics.yaml) | Configlet: the switches count the traffic per VXLAN tunnel |
| [common/0030_fabric.yaml](manifests/common/0030_fabric.yaml) | `Fabric`: underlay and overlay of the six switches |
| [common/0040_ipvrf2001.yaml](manifests/common/0040_ipvrf2001.yaml) | `VirtualNetwork`: the routed service with its two bridge domains |
| [common/0041_macvrf1001.yaml](manifests/common/0041_macvrf1001.yaml) | `VirtualNetwork`: the bridged service |
| [common/0050_http_proxy.yaml](manifests/common/0050_http_proxy.yaml) | `HttpProxy`: Grafana and Prometheus under the address of EDA |
| [manifests/clab](manifests/clab) | containerlab only: the LAGs and links to the servers and a route to the syslog collector |
| [manifests/control-panel.yaml](manifests/control-panel.yaml) | The control panel and its `HttpProxy` |
| [scenario/macvrf300.yaml](manifests/scenario/macvrf300.yaml) | The virtual network that `scenario.sh service-add` creates |

In the digital twin, [cx/topology/lab-topo.yaml](cx/topology/lab-topo.yaml) describes the switches, the servers and their links. It is a [network topology workflow](https://docs.eda.dev/26.8/user-guide/network-topology/) with the `Reconcile` operation, which creates what is missing and leaves the rest alone.

## Troubleshooting

<details>
<summary><b>init.sh: the node profile srlinux-ghcr-26.7.1 is missing</b></summary>

The digital twin starts the switches from a node profile, and `init.sh` lists the profiles that your EDA has. The profile of SR Linux 26.7.1 is a [package](https://github.com/nokia-eda/kpt/tree/v26.8.2/eda-kpt-playground/srlinux-ghcr-26.7.1) of the playground 26.8.2 and later.

</details>

<details>
<summary><b>Pods of the telemetry stack are not ready</b></summary>

The first deployment downloads the container images, and Grafana its plugins. See what the pods wait for:

```bash
kubectl -n eda-telemetry get pods
kubectl -n eda-telemetry describe pod <pod>
```

Behind a proxy, run `init.sh` with `https_proxy` set, so Grafana can download its plugins.

</details>

<details>
<summary><b>Grafana shows a proxy error</b></summary>

Grafana takes a minute or two to start; until then EDA has nothing to pass the request on to. If Grafana sends you to an address that does not answer, `EDA_URL` did not match the address in your browser: run `init.sh` again with the right one.

</details>

<details>
<summary><b>Panels show no data</b></summary>

Check that Prometheus scrapes EDA, under **Status > Target health** of the Prometheus UI, and that the exports are in place:

```bash
kubectl -n eda-system get exports.prom.eda.nokia.com
```

`./scenario.sh status` tells what EDA itself reports about the lab.

</details>

<details>
<summary><b>Control panel: a server or a switch does not answer</b></summary>

The control panel reaches the switches and the traffic agents of the servers at the addresses that `init.sh` found. In the digital twin they change when a switch or a server restarts: run `init.sh` again, which also starts the traffic agents.

In the containerlab variant the servers start their traffic agent when containerlab deploys them. In a lab that was deployed before the agent was part of it, start it by hand:

```bash
for server in server1 server2 server3 server4; do
    docker exec "clab-eda-st-${server}" python3 /configs/traffic-agent.py -D
done
```

`traffic.sh` works without the agents.

</details>

## Resources

* [EDA documentation](https://docs.eda.dev/)
* [EDA Discord community](https://eda.dev/discord)
* [SR Linux learning platform](https://learn.srlinux.dev/)
* [containerlab documentation](https://containerlab.dev/)
