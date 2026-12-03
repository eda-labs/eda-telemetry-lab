#!/usr/bin/env python3
"""Build the Grafana dashboard of the lab.

Writes charts/telemetry-stack/files/grafana/dashboards/eda-telemetry.json.
Grafana converts the panels to its dashboard v2 format, so the lab must be
running and its Grafana reachable. See README.md next to this file.

usage: build-dashboard.py [--grafana http://localhost:3000]
"""
import argparse
import base64
import gzip
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--grafana", default=os.environ.get("GRAFANA", "http://localhost:3000"), help="Grafana of the running lab")
parser.add_argument("--bundle", default=os.path.join(HERE, "topology-bundle", "eda-st.grafana.json"), help="Grafana bundle exported from the topology")
args = parser.parse_args()

bundle_path = args.bundle
d2l_path = os.path.join(HERE, "faceplates", "d2l.webp")
d3l_path = os.path.join(HERE, "faceplates", "d3l.webp")
out_path = os.path.join(REPO, "charts", "telemetry-stack", "files", "grafana", "dashboards", "eda-telemetry.json")
GRAFANA = args.grafana.rstrip("/")

PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}

# EDA does not know the servers: their end of the access links is driven by
# what the leaf sees on its server-facing port.
SERVER_PORTS = {
    "server1:eth1": "leaf1:ethernet-1/1",
    "server1:eth2": "leaf2:ethernet-1/1",
    "server2:eth1": "leaf1:ethernet-1/2",
    "server2:eth2": "leaf2:ethernet-1/2",
    "server3:eth1": "leaf3:ethernet-1/1",
    "server3:eth2": "leaf4:ethernet-1/1",
    "server4:eth1": "leaf3:ethernet-1/2",
    "server4:eth2": "leaf4:ethernet-1/2",
}
SWITCHES = ("spine1", "spine2", "leaf1", "leaf2", "leaf3", "leaf4")
# Name pills left of the leaf icons move outwards to clear the icon.
NODE_LABEL_SHIFTS = {"leaf1": -6, "leaf2": -6, "leaf3": -6, "leaf4": -6}
# server: lines written to the right of the icon, see configs/servers
SERVER_LABELS = {
    "server1": ["10.10.10.1", "10.20.1.1"],
    "server2": ["10.10.10.2", "10.20.2.2"],
    "server3": ["10.10.10.3", "10.20.1.3"],
    "server4": ["10.10.10.4", "10.20.2.4"],
}
# Cabled ports per faceplate: node -> (chassis, ports)
FRONT_PANEL = {
    "spine1": ("d3l", (1, 2, 3, 4)),
    "spine2": ("d3l", (1, 2, 3, 4)),
    "leaf1": ("d2l", (1, 2, 49, 50)),
    "leaf2": ("d2l", (1, 2, 49, 50)),
    "leaf3": ("d2l", (1, 2, 49, 50)),
    "leaf4": ("d2l", (1, 2, 49, 50)),
}

MARKERS = (
    "Vertical markers show what happened: orange a port going up or down, red a BGP session "
    "changing state, blue a configuration commit on a switch, purple a deviation that EDA found. "
    "Hover a marker for the message."
)

# The metrics come from the Prometheus exporter of EDA, see
# manifests/common/0020_prom_exporters.yaml: node_srl_... is state of the
# switches, eda_... the status of EDA resources. fabric:... are the recording
# rules of charts/telemetry-stack/files/prometheus/rules.yml.
PORT_KEYS = "namespace_name, node_name, interface_name"
# Adds what a port connects to as the peer label, and keeps the ports that
# have a peer: the cabled ports and the LAGs. Put the left side in
# parentheses when it is more than a metric selector.
WITH_PEER = f"* on ({PORT_KEYS}) group_left (peer) fabric:port:peer"
HAS_PEER = f"and on ({PORT_KEYS}) fabric:port:peer"
PHYSICAL = 'interface_name=~"ethernet-.+"'
LAGS = 'interface_name=~"lag.+"'
# EDA reports alarms for the fans, power supplies and transceivers that the
# simulated switches lack. The eda:alarm:active rule sets them apart.
NETWORK_ALARMS = 'eda:alarm:active{origin="network"}'
SIMULATOR_ALARMS = "FanTrayFailure|PowerSupplyFailure|InterfaceTransceiverDown"


def target(ref, expr, legend, ds=PROM, **extra):
    return {
        "datasource": ds,
        "editorMode": "code",
        "expr": expr,
        "legendFormat": legend,
        "range": True,
        "refId": ref,
        **extra,
    }


def instant(ref, expr, legend, **extra):
    return target(ref, expr, legend, instant=True, range=False, **extra)


def table_query(ref, expr, ds=PROM):
    if ds == LOKI:
        return target(ref, expr, "", ds=LOKI, queryType="instant", range=False, instant=True)
    return instant(ref, expr, "", format="table")


def renamed(expr, new, old):
    """The expression with the label old copied to the label new."""
    return f'label_replace({expr}, "{new}", "$1", "{old}", "(.+)")'


def timeseries(panel_id, title, grid, targets, description="", unit="bps", legend="right", **custom):
    return {
        "datasource": PROM,
        "description": description,
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "palette-classic"},
                "custom": {
                    "axisBorderShow": False,
                    "axisPlacement": "auto",
                    "drawStyle": "line",
                    "fillOpacity": 12,
                    "gradientMode": "opacity",
                    "lineInterpolation": "smooth",
                    "lineWidth": 2,
                    "pointSize": 5,
                    "showPoints": "never",
                    "spanNulls": False,
                    "stacking": {"group": "A", "mode": "none"},
                    "thresholdsStyle": {"mode": "off"},
                    **custom,
                },
                "mappings": [],
                "min": 0,
                "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}]},
                "unit": unit,
            },
            "overrides": [],
        },
        "gridPos": grid,
        "id": panel_id,
        "options": {
            "legend": {
                "calcs": ["lastNotNull", "max"],
                "displayMode": "table",
                "placement": legend,
                "showLegend": True,
                "sortBy": "Name",
                "sortDesc": False,
            },
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
        "targets": targets,
        "title": title,
        "type": "timeseries",
    }


def stat(panel_id, title, grid, targets, defaults, description="", ds=PROM, **options):
    return {
        "datasource": ds,
        "description": description,
        "fieldConfig": {"defaults": defaults, "overrides": options.pop("overrides", [])},
        "gridPos": grid,
        "id": panel_id,
        "options": {
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "center",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "value_and_name",
            "wideLayout": True,
            **options,
        },
        "targets": targets,
        "title": title,
        "type": "stat",
    }


def gauge(panel_id, title, grid, expr):
    return {
        "datasource": PROM,
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "decimals": 0,
                "mappings": [],
                "max": 100,
                "min": 0,
                "thresholds": {
                    "mode": "absolute",
                    "steps": [
                        {"color": "green", "value": None},
                        {"color": "orange", "value": 70},
                        {"color": "red", "value": 90},
                    ],
                },
                "unit": "percent",
            },
            "overrides": [],
        },
        "gridPos": grid,
        "id": panel_id,
        "options": {
            "minVizHeight": 75,
            "minVizWidth": 75,
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showThresholdLabels": False,
            "showThresholdMarkers": True,
            "sizing": "auto",
        },
        "targets": [target("A", expr, "__auto")],
        "title": title,
        "type": "gauge",
    }


def override(name, properties):
    return {
        "matcher": {"id": "byName", "options": name},
        "properties": [{"id": key, "value": value} for key, value in properties.items()],
    }


def fixed(colour):
    return {"mode": "fixed", "fixedColor": colour}


def table(panel_id, title, description, key_columns, queries, overrides, sort_by, sort_desc=False, **extra):
    """A table with one line per combination of the key labels.

    key_columns: label -> column title, in display order
    queries: (expression, column title) per value column; None as title hides the value
    """
    refs = "ABCDEFGHIJKLMNOP"
    columns = list(key_columns)
    names = dict(key_columns)
    excluded = {"Time": True}
    for ref, (_, name) in zip(refs, queries):
        # A table of a single query calls its value column "Value".
        column = f"Value #{ref}" if len(queries) > 1 else "Value"
        if name is None:
            excluded[column] = True
        else:
            columns.append(column)
            names[column] = name
    transformations = [
        {
            "id": "organize",
            "options": {
                "excludeByName": excluded,
                "indexByName": {column: index for index, column in enumerate(columns)},
                "renameByName": names,
            },
        }
    ]
    if len(queries) > 1:
        transformations.insert(0, {"id": "merge", "options": {}})
    return {
        "datasource": PROM,
        "description": description,
        "fieldConfig": {
            "defaults": {"custom": {"align": "left", "cellOptions": {"type": "auto"}, "filterable": False}},
            "overrides": overrides,
        },
        "gridPos": G,
        "id": panel_id,
        "options": {"cellHeight": "sm", "showHeader": True, "sortBy": [{"desc": sort_desc, "displayName": sort_by}]},
        "targets": [table_query(ref, expr) for ref, (expr, _) in zip(refs, queries)],
        "title": title,
        "transformations": transformations + extra.pop("transformations", []),
        "type": "table",
        **extra,
    }


STATE_MAPPING = [
    {
        "options": {
            "0": {"color": "red", "index": 0, "text": "down"},
            "1": {"color": "green", "index": 1, "text": "up"},
        },
        "type": "value",
    }
]
STATE_THRESHOLDS = {
    "mode": "absolute",
    "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}],
}
PLAIN_THRESHOLDS = {"mode": "absolute", "steps": [{"color": "text", "value": None}]}
PLAIN = {"color": {"mode": "thresholds"}, "mappings": [], "noValue": "-", "thresholds": PLAIN_THRESHOLDS}
ALERT_IF_ANY = {
    "color": {"mode": "thresholds"},
    "mappings": [],
    "thresholds": {
        "mode": "absolute",
        "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}],
    },
}


def if_any(colour):
    """Thresholds of a count: green at zero, the colour from one."""
    return {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": colour, "value": 1}]}


WARN_IF_ANY = if_any("orange")
# operationalState of an EDA resource, as mapped in the exports
OPER_MAPPING = [
    {
        "options": {
            "0": {"color": "red", "index": 0, "text": "down"},
            "1": {"color": "green", "index": 1, "text": "up"},
            "2": {"color": "orange", "index": 2, "text": "degraded"},
            "3": {"color": "text", "index": 3, "text": "unknown"},
        },
        "type": "value",
    }
]
# node-state of a TopoNode, as mapped in the exports
NODE_STATE_MAPPING = [
    {
        "options": {
            "0": {"color": "red", "index": 0, "text": "not reachable"},
            "1": {"color": "green", "index": 1, "text": "in sync"},
            "2": {"color": "blue", "index": 2, "text": "committing"},
            "3": {"color": "orange", "index": 3, "text": "retrying commit"},
            "4": {"color": "orange", "index": 4, "text": "waiting for configuration"},
        },
        "type": "value",
    }
]
SEVERITY_MAPPING = [
    {
        "options": {
            # the line that the alarm table shows while there is no alarm
            "0": {"color": "green", "index": 4, "text": "none"},
            "1": {"color": "blue", "index": 0, "text": "warning"},
            "2": {"color": "yellow", "index": 1, "text": "minor"},
            "3": {"color": "orange", "index": 2, "text": "major"},
            "4": {"color": "red", "index": 3, "text": "critical"},
        },
        "type": "value",
    }
]
BGP_STATE_MAPPING = [
    {
        "options": {
            "0": {"color": "red", "index": 0, "text": "down"},
            "1": {"color": "green", "index": 1, "text": "established"},
        },
        "type": "value",
    }
]
COLOURED_TEXT = {"custom.cellOptions": {"type": "color-text"}, "color": fixed("text")}
HEALTH_BAR = {
    "custom.cellOptions": {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"},
    "unit": "percent",
    "min": 0,
    "max": 100,
    "color": {"mode": "thresholds"},
    "thresholds": {
        "mode": "absolute",
        "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 50}, {"color": "green", "value": 100}],
    },
}
RED_IF_ANY = {
    "custom.cellOptions": {"type": "color-text"},
    "color": {"mode": "thresholds"},
    "thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}, {"color": "red", "value": 1}]},
}


# --- topology flow panel generated from the topology file --------------------
flow = json.load(open(bundle_path))["panels"][0]
flow.update(
    {
        "datasource": PROM,
        "description": (
            "Live view of the fabric. Each half of a link is coloured by the traffic rate "
            "leaving that end, the port bubbles by oper-state. The AS numbers are the ones "
            "that EDA allocated. Generated with the Grafana bundle export of containerlab."
        ),
        "id": 2,
        "title": "Fabric topology",
    }
)
# The map only shows the newest values: instant queries return exactly those,
# where the last point of a range query can lag by a step.
flow["targets"] = [
    instant("A", "node_srl_interface_oper_state", "oper-state:{{node_name}}:{{interface_name}}"),
    instant("B", "node_srl_interface_traffic_rate_out_bps", "{{node_name}}:{{interface_name}}:out"),
    instant("C", "node_srl_interface_traffic_rate_in_bps", "{{node_name}}:{{interface_name}}:in"),
    instant("D", 'node_srl_network_instance_protocols_bgp_autonomous_system{network_instance_name="default"}', "as:{{node_name}}"),
]

panel_config = flow["options"]["panelConfig"]
# Without a label color the rate labels keep currentColor, the text color of
# the Grafana theme, light or dark.
panel_config, label_colours = re.subn(
    r"\n    labelColor:\n      thresholds: \*thresholds-rate-label", "", panel_config
)
assert label_colours == 32, label_colours
panel_config = panel_config.replace(
    '  thresholds-rate-label: &thresholds-rate-label\n    - { color: "white", level: 0 }\n', ""
)
assert "thresholds-rate-label" not in panel_config
for server_port, leaf_port in SERVER_PORTS.items():
    for old, new in (
        (f'dataRef: "{server_port}:out"', f'dataRef: "{leaf_port}:in"'),
        (f'dataRef: "oper-state:{server_port}"', f'dataRef: "oper-state:{leaf_port}"'),
    ):
        assert old in panel_config, old
        panel_config = panel_config.replace(old, new)
# The AS number that EDA allocated to a switch, next to its icon.
for node in SWITCHES:
    panel_config += f'  "as:{node}":\n    dataRef: "as:{node}"\n    label:\n      separator: "space"\n      units: "none"\n      decimalPoints: 0\n'
flow["options"]["panelConfig"] = panel_config

# The flow panel drops the dominant-baseline attribute when it sanitises the SVG,
# which leaves port numbers and node names sitting above their bubbles and pills.
# An explicit dy offset centres the text the same way and survives.
topology_svg = flow["options"]["svg"]
assert ' dy="' not in topology_svg.split('class="grafana-traffic-legend"')[0]
topology_svg = topology_svg.replace(' dominant-baseline="central"', ' dy="0.35em"')
topology_svg = topology_svg.replace(' dominant-baseline="middle"', ' dy="0.32em"')
assert "dominant-baseline" not in topology_svg

# Follow the light and the dark theme of Grafana. The export draws light text
# and outlines for a dark canvas; they take the text color of the theme
# (currentColor) instead, the rate labels the "text" color of the theme.
for old, new in (
    ('stroke="#ddf8ff"', 'stroke="currentColor"'),  # outline of the node icons
    (' style="color: rgb(255, 255, 255); filter: drop-shadow(rgba(0, 0, 0, 0.95) 0px 0px 1px);"', ""),  # rate labels
):
    assert old in topology_svg, old
    topology_svg = topology_svg.replace(old, new)
topology_svg, legend_entries = re.subn(
    r'fill="#e7edf7" stroke="rgba\(0, 0, 0, 0\.65\)" stroke-width="[\d.]+" paint-order="stroke"',
    'fill="currentColor"',
    topology_svg,
)
assert legend_entries == 5, legend_entries


def shift_node_label(svg, node_id, dx):
    """Move a node name pill sideways so it clears the node icon."""
    pattern = re.compile(
        r'(<g class="export-node topology-node" data-id="%s">.*?</svg></g><rect x=")([-\d.]+)'
        r'("[^>]*/><text x=")([-\d.]+)' % re.escape(node_id),
        re.S,
    )
    match = pattern.search(svg)
    assert match, node_id
    shifted = (
        match.group(1)
        + f"{float(match.group(2)) + dx:g}"
        + match.group(3)
        + f"{float(match.group(4)) + dx:g}"
    )
    return svg[: match.start()] + shifted + svg[match.end() :]


for node, dx in NODE_LABEL_SHIFTS.items():
    topology_svg = shift_node_label(topology_svg, node, dx)


# Where the rate label of a link half sits, as a fraction of the half counted
# from its port. The export uses the same distance for every label, which
# makes them run into each other where four links leave a spine, and where a
# straight and a diagonal link leave a leaf side by side.
RATE_LABEL_AT_SPINE = 0.6
RATE_LABEL_ON_VERTICAL = 0.8


def place_rate_labels(svg, gap=6):
    """Spread the rate labels of the links so that they do not overlap."""

    def fix(match):
        node = match.group(2)
        x1, y1, x2, y2, tx, ty = (float(match.group(i)) for i in range(3, 9))
        # The label belongs to the end of the half that it is closest to.
        if (tx - x1) ** 2 + (ty - y1) ** 2 > (tx - x2) ** 2 + (ty - y2) ** 2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        if abs(x1 - x2) < 1e-6:
            # beside the line, towards the middle of the link
            y = y1 + (y2 - y1) * RATE_LABEL_ON_VERTICAL
            attributes = match.group(9).replace('text-anchor="middle"', 'text-anchor="start"', 1)
            return f'{match.group(1)}<text x="{x1 + gap:g}" y="{y:g}"{attributes}>'
        if node.startswith("spine"):
            x = x1 + (x2 - x1) * RATE_LABEL_AT_SPINE
            y = y1 + (y2 - y1) * RATE_LABEL_AT_SPINE
            return f'{match.group(1)}<text x="{x:g}" y="{y:g}"{match.group(9)}>'
        return match.group(0)

    pattern = re.compile(
        r'(<g class="grafana-traffic-half" id="cell-link_id:(\w+):[^"]*"[^>]*>'
        r'<path d="M ([-\d.]+) ([-\d.]+) L ([-\d.]+) ([-\d.]+)"[^>]*/>)'
        r'<text x="([-\d.]+)" y="([-\d.]+)"([^>]*)>'
    )
    svg, halves = pattern.subn(fix, svg)
    assert halves == 32, halves
    return svg


topology_svg = place_rate_labels(topology_svg)

# The rate labels sit on their links. A halo in the background colour of the
# panel keeps them readable: Canvas is the system colour that follows the
# color-scheme of the page, which Grafana sets to its light or dark theme.
RATE_LABEL_HALO = 'stroke="Canvas" stroke-width="5" stroke-linejoin="round" paint-order="stroke"'
topology_svg, halos = re.subn(
    r'(<text [^>]*id="cell-link_id:[^"]*:label"[^>]*?) stroke="none"', rf"\1 {RATE_LABEL_HALO}", topology_svg
)
assert halos == 32, halos

# --- labels next to the icons ---------------------------------------------------
LABEL_FONT = "Helvetica, Arial, sans-serif"
NODE_LABEL_GAP = 7

icons = {
    m.group(1): tuple(float(m.group(i)) for i in range(2, 6))
    for m in re.finditer(
        r'data-id="(\w+)"><g transform="[^"]*"><svg class="export-node-icon" '
        r'x="([-\d.]+)" y="([-\d.]+)" width="([\d.]+)" height="([\d.]+)"',
        topology_svg,
    )
}
assert set(SERVER_LABELS) | set(SWITCHES) <= set(icons), icons.keys()


def label_text(x, y, text, size, anchor, cell=None):
    cell_id = f' id="cell-{cell}"' if cell else ""
    return (
        f'<text{cell_id} x="{x:.2f}" y="{y:.2f}" dy="0.35em" font-size="{size}" '
        # in the text color of the theme, a little lighter
        f'font-family="{LABEL_FONT}" fill="currentColor" fill-opacity="0.7" text-anchor="{anchor}">{text}</text>'
    )


labels = []
LABEL_SIZE = 8
for node, lines in SERVER_LABELS.items():
    icon_x, icon_y, icon_w, icon_h = icons[node]
    x = icon_x + icon_w + NODE_LABEL_GAP
    line_height = LABEL_SIZE * 1.45
    first_y = icon_y + icon_h / 2 - line_height * (len(lines) - 1) / 2
    for index, line in enumerate(lines):
        labels.append(label_text(x, first_y + index * line_height, line, LABEL_SIZE, "start"))
for node in SWITCHES:
    icon_x, icon_y, icon_w, icon_h = icons[node]
    # The flow panel appends the AS number to the text.
    labels.append(label_text(icon_x + icon_w + NODE_LABEL_GAP, icon_y + icon_h / 2, "AS", LABEL_SIZE, "start", cell=f"as:{node}"))

# The labels go at the end of the graph layer, which uses the icon coordinates.
graph_end = '</g><g class="grafana-traffic-legend"'
assert topology_svg.count(graph_end) == 1
topology_svg = topology_svg.replace(graph_end, "".join(labels) + graph_end)
# Room on the left for the name pills of the leaves, which moved outwards,
# and on the right for the addresses of the right-most server.
view_box = re.search(r'viewBox="([-\d.]+) ([-\d.]+) ([\d.]+) ([\d.]+)"', topology_svg)
vx, vy, vw, vh = (float(v) for v in view_box.groups())
topology_svg = topology_svg.replace(view_box.group(0), f'viewBox="{vx - 20:g} {vy:g} {vw + 130:g} {vh:g}"', 1)
assert "foreignObject" not in topology_svg
flow["options"]["svg"] = topology_svg

# --- front panel view ---------------------------------------------------------
# One faceplate per switch with the cabled ports overlaid and coloured by
# oper-state. Port centres are in faceplate pixels.
CHASSIS = {
    "d2l": {
        "model": "7220 IXR-D2L",
        "image": d2l_path,
        "height": 149,
        # 48 SFP28 cages in three rows, then QSFP28 cages 49 (top) and 50 (bottom).
        "port": lambda p: (
            (135 + ((p - 1) // 3 // 2) * 86 + ((p - 1) // 3 % 2) * 37, (38, 73, 109)[(p - 1) % 3], 32, 18)
            if p <= 48
            else (894.5, (78.5, 113.5)[(p - 49) % 2], 44, 20)
        ),
    },
    "d3l": {
        "model": "7220 IXR-D3L",
        "image": d3l_path,
        "height": 152,
        # 32 QSFP28 cages in two rows, odd ports on top.
        "port": lambda p: (220.5 + ((p - 1) // 2) * 49, (69.5, 102.5)[(p - 1) % 2], 44, 20),
    },
}
CHASSIS_W = 1280


def build_front_panel():
    images = {
        name: base64.b64encode(open(spec["image"], "rb").read()).decode() for name, spec in CHASSIS.items()
    }
    block_h, margin, title_h = 186, 20, 30
    width = CHASSIS_W + 2 * margin
    height = len(FRONT_PANEL) * block_h + 4
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%" '
        f'viewBox="0 0 {width} {height}" preserveAspectRatio="xMidYMid meet">',
    ]
    cells = [
        "---",
        "anchors:",
        "  thresholds-operstate: &thresholds-operstate",
        '    - { color: "red", level: 0 }',
        '    - { color: "green", level: 1 }',
        'cellIdPreamble: "cell-"',
        "cells:",
    ]
    for index, (node, (chassis, ports)) in enumerate(FRONT_PANEL.items()):
        spec = CHASSIS[chassis]
        top = 4 + index * block_h
        plate_y = top + title_h
        svg.append(
            f'<text x="{margin}" y="{top + 21}" font-size="20" font-weight="600" '
            f'font-family="Helvetica, Arial, sans-serif" fill="currentColor">{node}'
            f'<tspan font-weight="400" fill-opacity="0.65" dx="10">{spec["model"]}</tspan></text>'
        )
        # The flow panel drops <use>, so every switch carries its own image.
        svg.append(
            f'<image x="{margin}" y="{plate_y}" width="{CHASSIS_W}" height="{spec["height"]}" '
            f'href="data:image/webp;base64,{images[chassis]}"/>'
        )
        for port in ports:
            cx, cy, w, h = spec["port"](port)
            x, y = margin + cx, plate_y + cy
            cell = f"front:{node}:ethernet-1/{port}"
            svg.append(
                f'<rect id="cell-{cell}" x="{x - w / 2:g}" y="{y - h / 2:g}" '
                f'width="{w}" height="{h}" rx="3" fill="#bec8d2" '
                f'stroke="rgba(0, 0, 0, 0.6)" stroke-width="1"/>'
                f'<text x="{x:g}" y="{y:g}" dy="0.35em" font-size="13" font-weight="700" '
                f'font-family="Helvetica, Arial, sans-serif" fill="#101418" '
                f'text-anchor="middle" pointer-events="none">{port}</text>'
            )
            cells += [
                f'  "{cell}":',
                f'    dataRef: "oper-state:{node}:ethernet-1/{port}"',
                "    fillColor:",
                "      thresholds: *thresholds-operstate",
            ]
    svg.append("</svg>")
    return "".join(svg), "\n".join(cells) + "\n"


front_svg, front_config = build_front_panel()

# --- panels -------------------------------------------------------------------
# Positions are set by the tabbed layout further down; the gridPos of the
# panels only matters for the conversion to the v2 dashboard format.
G = {"h": 4, "w": 4, "x": 0, "y": 0}

flow["options"]["timeSliderEnabled"] = False

front_panel = {
    "datasource": PROM,
    "description": "Faceplates of the six switches. The cabled ports are coloured by oper-state.",
    "gridPos": G,
    "id": 3,
    "options": {
        **flow["options"],
        "animationControlEnabled": False,
        "highlighterEnabled": False,
        "panelConfig": front_config,
        "svg": front_svg,
        "timeSliderEnabled": False,
    },
    "targets": [instant("A", "node_srl_interface_oper_state", "oper-state:{{node_name}}:{{interface_name}}")],
    "title": "Front panel view",
    "type": flow["type"],
}

# Problems per switch (recording rule): cabled ports down, BGP sessions not
# established, deviations and a switch that EDA is not in sync with. 0 is
# healthy. Drives the status colour of the switch pickers.
HEALTH = "fabric:node:problems"
HEALTH_THRESHOLDS = {
    "mode": "absolute",
    "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}],
}
UNHEALTHY = "a switch with a port or a BGP session down, a deviation, or that EDA is not in sync with"


def switch_buttons(panel_id, description):
    """A row of buttons, one per switch, outlined by the switch health."""
    return {
        "datasource": PROM,
        "description": description,
        "fieldConfig": {
            "defaults": {"color": {"mode": "thresholds"}, "thresholds": HEALTH_THRESHOLDS},
            "overrides": [],
        },
        "gridPos": G,
        "id": panel_id,
        "options": {
            "displayMode": "button",
            "variable": "Node",
            "name": "Node",
            "status": "Value",
            "padding": 4,
            "showLabel": True,
            "labelWidth": 10,
            "emptyValue": False,
            "persistent": False,
            "showResetButton": False,
        },
        "targets": [table_query("A", renamed(HEALTH, "Node", "node_name"))],
        "title": "",
        "transparent": True,
        "type": "volkovlabs-variable-panel",
    }


def tree_options(groups, name, extra=None):
    return {
        "displayMode": "table",
        "groups": groups,
        "name": name,
        # The plugin matches the raw field name of the status query.
        "status": "Value #B",
        "header": True,
        "filter": True,
        "alwaysVisibleFilter": False,
        "favorites": {"enabled": False},
        "selectedValues": {"showSelected": False},
        "statusSort": False,
        "showTotal": False,
        "groupSelection": True,
        "showGroupTotal": True,
        "collapsedByDefault": False,
        "showName": False,
        "padding": 10,
        "tableViewPosition": "normal",
        "wordBreak": "normal",
        **(extra or {}),
    }


port_tree = {
    "datasource": PROM,
    "description": f"Pick switches and ports. A red dot marks {UNHEALTHY}.",
    "fieldConfig": {
        "defaults": {"color": {"mode": "thresholds"}, "thresholds": HEALTH_THRESHOLDS},
        "overrides": [],
    },
    "gridPos": G,
    "id": 61,
    "options": tree_options(
        [{"name": "Ports", "items": [{"name": "Node", "source": "A"}, {"name": "Interface", "source": "A"}]}],
        "switch",
    ),
    "targets": [
        table_query(
            "A",
            "max by (Node, Interface) ("
            + renamed(renamed(f"node_srl_interface_oper_state {HAS_PEER}", "Node", "node_name"), "Interface", "interface_name")
            + ")",
        ),
        table_query("B", renamed(HEALTH, "switch", "node_name")),
    ],
    "title": "Switches and ports",
    "transformations": [{"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "Node"}]}}],
    "type": "volkovlabs-variable-panel",
}

WARNING_LEVELS = 'level=~"warning|err|error|crit|alert|emerg"'
app_tree = {
    "datasource": LOKI,
    "description": "Pick SR Linux applications. An orange or red dot marks an application that logged warnings or errors.",
    "fieldConfig": {
        "defaults": {
            "color": {"mode": "thresholds"},
            "thresholds": {
                "mode": "absolute",
                "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 1}, {"color": "red", "value": 50}],
            },
        },
        "overrides": [],
    },
    "gridPos": G,
    "id": 62,
    "options": tree_options(
        [{"name": "Applications", "items": [{"name": "Application", "source": "A"}]}],
        "app",
    ),
    "targets": [
        table_query(
            "A",
            'sum by (Application) (count_over_time({job="syslog", source=~"$Node", kind=~"$Kind"} '
            '| label_format Application="{{.application}}" [$__range]))',
            ds=LOKI,
        ),
        table_query(
            "B",
            f'sum by (app) (count_over_time({{job="syslog", source=~"$Node", kind=~"$Kind", {WARNING_LEVELS}}} '
            '| label_format app="{{.application}}" [$__range]))',
            ds=LOKI,
        ),
    ],
    "title": "Applications",
    "type": "volkovlabs-variable-panel",
}

BGP_KEYS = "node_name, peer, interface_name"
# A switch lists a session of the underlay only while it is up, so the routes
# of a session come with its port in the peer address: fe80::...%ethernet-1/49.0
BGP_ROUTES = (
    "sum by (node_name, interface_name) (label_replace("
    'node_srl_network_instance_protocols_bgp_neighbor_afi_safi_{kind}_routes{{network_instance_name="default"}}, '
    '"interface_name", "$1", "neighbor_peer_address", ".+%(.+)\\\\.\\\\d+"))'
)
bgp_table = table(
    4,
    "BGP sessions",
    "BGP sessions of the fabric, as EDA expects them: one eBGP session per inter-switch link, over the "
    "IPv6 link-local addresses, which carries the IPv4 underlay routes and the EVPN routes. "
    "The routes count every address family.",
    {"node_name": "Node", "interface_name": "Port", "peer": "Neighbor"},
    [
        (f"max by ({BGP_KEYS}) (fabric:bgp:session_established)", "State"),
        (
            "max by (node_name, interface_name) (label_replace("
            'node_srl_network_instance_protocols_bgp_neighbor_peer_as{network_instance_name="default"}, '
            '"interface_name", "$1", "neighbor_peer_address", ".+%(.+)\\\\.\\\\d+"))',
            "Peer AS",
        ),
        (BGP_ROUTES.format(kind="received"), "Rx"),
        (BGP_ROUTES.format(kind="active"), "Active"),
        (BGP_ROUTES.format(kind="sent"), "Tx"),
    ],
    [
        override("Node", {"custom.width": 75}),
        override("Port", {"custom.width": 125}),
        override("Neighbor", {"custom.width": 85}),
        override("State", {"custom.width": 105, **COLOURED_TEXT, "mappings": BGP_STATE_MAPPING}),
        override("Peer AS", {"custom.width": 75}),
        override("Rx", {"custom.width": 60}),
        override("Active", {"custom.width": 70}),
    ],
    "Node",
)


def interface_table(panel_id):
    """One line per selected port with state, rates and error counters."""
    sel = '{node_name=~"$Node", interface_name=~"$Interface"}'
    by = "max by (node_name, interface_name)"
    return table(
        panel_id,
        "Ports",
        "The ports and LAGs of the selected switches that EDA manages. Neighbor port is what LLDP reports on the "
        "inter-switch links. The counters count since boot; flaps are the changes of the carrier.",
        {"node_name": "Node", "interface_name": "Port", "peer": "Connects to", "port_id": "Neighbor port"},
        [
            (f"max by (node_name, interface_name, peer) (node_srl_interface_oper_state{sel} {WITH_PEER})", "State"),
            (f"max by (node_name, interface_name, port_id) (node_srl_system_lldp_interface_neighbor_chassis_id_type{sel})", None),
            (f"{by} (node_srl_interface_admin_state{sel})", "Admin"),
            (f"{by} (node_srl_interface_mtu{sel})", "MTU"),
            (f"{by} (node_srl_interface_traffic_rate_in_bps{sel})", "In"),
            (f"{by} (node_srl_interface_traffic_rate_out_bps{sel})", "Out"),
            (f"{by} (node_srl_interface_statistics_in_error_packets_total{sel})", "In errors"),
            (f"{by} (node_srl_interface_statistics_out_error_packets_total{sel})", "Out errors"),
            (f"{by} (node_srl_interface_statistics_in_discarded_packets_total{sel})", "In discards"),
            (f"{by} (node_srl_interface_statistics_out_discarded_packets_total{sel})", "Out discards"),
            (f"{by} (node_srl_interface_statistics_carrier_transitions_total{sel})", "Flaps"),
        ],
        [
            # Fixed widths for all but the port name, so that the table fits its panel.
            override("Node", {"custom.width": 70}),
            override("Port", {"custom.minWidth": 110}),
            override("Connects to", {"custom.width": 105}),
            override("Neighbor port", {"custom.width": 120}),
            override("State", {"custom.width": 65, "custom.cellOptions": {"type": "color-background", "mode": "basic"},
                               "mappings": STATE_MAPPING, "color": {"mode": "thresholds"}, "thresholds": STATE_THRESHOLDS}),
            override("Admin", {"custom.width": 80, **COLOURED_TEXT, "mappings": [
                {"options": {"0": {"color": "orange", "index": 0, "text": "disabled"}, "1": {"color": "text", "index": 1, "text": "enabled"}}, "type": "value"}
            ]}),
            override("MTU", {"custom.width": 60}),
            override("In", {"custom.width": 95, "unit": "bps", "decimals": 1}),
            override("Out", {"custom.width": 95, "unit": "bps", "decimals": 1}),
            override("In errors", {"custom.width": 85, **RED_IF_ANY}),
            override("Out errors", {"custom.width": 95, **RED_IF_ANY}),
            override("In discards", {"custom.width": 100}),
            override("Out discards", {"custom.width": 110}),
            override("Flaps", {"custom.width": 60}),
        ],
        "Node",
        # Only the managed ports: the state query is limited to them.
        transformations=[
            {"id": "filterByValue", "options": {"filters": [{"config": {"id": "isNull", "options": {}}, "fieldName": "State"}], "match": "any", "type": "exclude"}},
        ],
    )


def two_values(first, second, bad="red"):
    """Overrides for a stat with a good and a bad count."""
    thresholds = ALERT_IF_ANY["thresholds"] if bad == "red" else WARN_IF_ANY
    return [
        {"matcher": {"id": "byName", "options": first}, "properties": [{"id": "color", "value": fixed("green")}]},
        {"matcher": {"id": "byName", "options": second}, "properties": [{"id": "thresholds", "value": thresholds}]},
    ]


kpis = [
    stat(
        40,
        "Fabric health",
        G,
        [target("A", "eda_fabric_status_health", "{{fabric_name}}")],
        {
            "color": {"mode": "thresholds"},
            "mappings": [],
            "unit": "percent",
            "min": 0,
            "max": 100,
            "thresholds": {
                "mode": "absolute",
                "steps": [{"color": "red", "value": None}, {"color": "orange", "value": 50}, {"color": "green", "value": 100}],
            },
        },
        "The health score that EDA computes for the fabric from its inter-switch links, their BGP sessions "
        "and the default routers of the switches. The EDA tab shows what it is made of.",
        graphMode="area",
        textMode="value",
    ),
    stat(
        41,
        "BGP sessions",
        G,
        [
            instant("A", "count(fabric:bgp:session_established == 1) or vector(0)", "Established"),
            instant("B", "sum(fabric:bgp:sessions_down) or vector(0)", "Down"),
        ],
        {**PLAIN, "noValue": "0"},
        "BGP sessions that the fabric needs, counted on both ends, according to the DefaultBGPPeer resources of EDA.",
        overrides=two_values("Established", "Down"),
    ),
    stat(
        42,
        "Fabric ports",
        G,
        [
            instant("A", f"count(node_srl_interface_oper_state{{{PHYSICAL}}} == 1) or vector(0)", "Up"),
            instant("B", "sum(fabric:port:down) or vector(0)", "Down"),
        ],
        {**PLAIN, "noValue": "0"},
        "Oper-state of the cabled ports of all switches.",
        overrides=two_values("Up", "Down"),
    ),
    stat(
        43,
        "Server traffic",
        G,
        [target("A", f"sum(node_srl_interface_traffic_rate_in_bps{{{LAGS}}})", "Into the fabric")],
        {"color": fixed("blue"), "mappings": [], "unit": "bps", "decimals": 1, "min": 0},
        "Traffic the servers send into the fabric, measured on the LAGs of the leaves. Start it with traffic.sh.",
        graphMode="area",
        textMode="value",
    ),
    stat(
        44,
        "EDA alarms",
        G,
        [
            instant("A", f"count({NETWORK_ALARMS} == 4) or vector(0)", "Critical"),
            instant("B", f"count({NETWORK_ALARMS} == 3) or vector(0)", "Major"),
            instant("C", f"count({NETWORK_ALARMS} < 3) or vector(0)", "Minor"),
        ],
        {**PLAIN, "noValue": "0"},
        "Active alarms of EDA about the fabric and its services, by severity. Minor includes the warnings. The "
        "alarms that EDA raises for the fans, power supplies and transceivers that the simulated switches lack "
        "are left out. See the EDA tab.",
        overrides=[
            {"matcher": {"id": "byName", "options": name}, "properties": [{"id": "thresholds", "value": if_any(colour)}]}
            for name, colour in (("Critical", "red"), ("Major", "orange"), ("Minor", "yellow"))
        ],
    ),
    stat(
        45,
        "Deviations",
        G,
        [instant("A", "count(eda_deviation_spec_operation) or vector(0)", "Deviations")],
        {"color": {"mode": "thresholds"}, "mappings": [], "noValue": "0", "thresholds": WARN_IF_ANY},
        "Configuration on a switch that differs from what EDA intends, for example after a change on the CLI of "
        "the switch. Try scenario.sh drift, then scenario.sh reject. See the EDA tab.",
        textMode="value",
    ),
]

alert_list = stat(
    46,
    "Alerts",
    G,
    [
        instant("A", 'count by (alertname) (ALERTS{alertstate="firing"})', "{{alertname}}"),
        instant("B", 'count by (alertname) (ALERTS{alertstate="pending"})', "{{alertname}} (pending)"),
    ],
    {
        # "None" in green, the number of firing alerts in red
        "color": {"mode": "thresholds"},
        "mappings": [],
        "noValue": "None",
        "thresholds": ALERT_IF_ANY["thresholds"],
    },
    "Alerts of the lab and how many switches, ports or services they fire for: FabricHealthDegraded, "
    "VirtualNetworkDown, VirtualNetworkDegraded, BGPSessionDown, PortDown, NodeNotInSync, ConfigurationDeviation, "
    "PortErrors and HighCPU. The rules are in charts/telemetry-stack/files/prometheus/rules.yml; "
    "Alerting > Alert rules lists them with their state.",
    overrides=[
        {"matcher": {"id": "byRegexp", "options": ".*pending.*"}, "properties": [{"id": "color", "value": fixed("orange")}]},
    ],
    orientation="horizontal",
    justifyMode="auto",
    text={"titleSize": 13, "valueSize": 18},
)

fabric_throughput = timeseries(
    1,
    "Fabric throughput",
    G,
    [
        target("A", f"node_srl_interface_traffic_rate_in_bps{{{PHYSICAL}}} {WITH_PEER}", "{{node_name}} {{interface_name}} in ({{peer}})"),
        target("B", f"node_srl_interface_traffic_rate_out_bps{{{PHYSICAL}}} {WITH_PEER}", "{{node_name}} {{interface_name}} out ({{peer}})"),
    ],
    "Traffic rate of the cabled ports of all switches, as measured by SR Linux. " + MARKERS,
)

# --- EDA ------------------------------------------------------------------------
ROUTER_HEALTH = 'label_replace(eda_defaultrouter_status_health, "node_name", "$1", "defaultrouter_name", "router-(.+)")'
switch_table = table(
    80,
    "Switches",
    "The switches as EDA sees them. EDA allocated the AS number and the system address from its pools. "
    "Underlay is the health score of the default router of the switch, with its interfaces and BGP sessions. "
    "Deviations counts configuration on the switch that differs from the intent.",
    {"node_name": "Switch", "type": "Platform", "version": "Release", "router_id": "System address"},
    [
        ("max by (node_name) (" + renamed("eda_toponode_status_node_state", "node_name", "toponode_name") + ")", "EDA"),
        ("max by (node_name) (fabric:node:deviations)", "Deviations"),
        (f"max by (node_name) ({ROUTER_HEALTH})", "Underlay"),
        ('max by (node_name) (node_srl_network_instance_protocols_bgp_autonomous_system{network_instance_name="default"})', "AS"),
        ('max by (node_name, router_id) (node_srl_network_instance_oper_state{network_instance_name="default"})', None),
        ("(time() - max by (node_name, type, version) (node_srl_system_information_up_time_counter) / 1e9) * 1000", "Booted"),
    ],
    [
        override("Switch", {"custom.width": 80}),
        override("Platform", {"custom.width": 115}),
        override("Release", {"custom.width": 80}),
        override("System address", {"custom.width": 125}),
        override("EDA", {"custom.width": 110, **COLOURED_TEXT, "mappings": NODE_STATE_MAPPING}),
        override("Deviations", {"custom.width": 95, **RED_IF_ANY}),
        override("Underlay", {"custom.width": 130, **HEALTH_BAR}),
        override("AS", {"custom.width": 60}),
        override("Booted", {"unit": "dateTimeFromNow"}),
    ],
    "Switch",
)
# The organize step orders the label columns first; put the EDA columns
# between the switch and its addressing.
switch_table["transformations"][-1]["options"]["indexByName"] = {
    "node_name": 0, "Value #A": 1, "Value #B": 2, "Value #C": 3, "type": 4, "version": 5, "Value #D": 6, "router_id": 7, "Value #F": 8,
}

fabric_health = timeseries(
    81,
    "Health scores",
    G,
    [
        target("A", "eda_fabric_status_health", "fabric {{fabric_name}}"),
        target("B", "eda_defaultrouter_status_health", "{{defaultrouter_name}}"),
        target("C", "eda_isl_status_health", "{{isl_name}}"),
    ],
    "Health scores that EDA computes: of the fabric, of the default router of every switch and of every "
    "inter-switch link. 100 is healthy. " + MARKERS,
    unit="percent",
    legend="right",
    lineInterpolation="stepAfter",
    fillOpacity=0,
)
fabric_health["fieldConfig"]["defaults"]["max"] = 100
fabric_health["fieldConfig"]["overrides"] = [
    {"matcher": {"id": "byRegexp", "options": "fabric .*"}, "properties": [{"id": "custom.lineWidth", "value": 4}, {"id": "color", "value": fixed("blue")}]},
]
fabric_health["options"]["legend"]["calcs"] = ["lastNotNull", "min"]

isl_table = table(
    82,
    "Inter-switch links",
    "The ISL resources that the fabric created, one per link between a leaf and a spine, with the health "
    "score and the state that EDA derives from the ports and the BGP session of the link.",
    {"isl_name": "Inter-switch link"},
    [
        ("max by (isl_name) (eda_isl_status_operationalState)", "State"),
        ("max by (isl_name) (eda_isl_status_health)", "Health"),
    ],
    [
        override("State", {"custom.width": 95, **COLOURED_TEXT, "mappings": OPER_MAPPING}),
        override("Health", {"custom.width": 130, **HEALTH_BAR}),
    ],
    "Inter-switch link",
)

vnet_table = table(
    83,
    "Virtual networks",
    "The VirtualNetwork resources of the lab: what an operator asks EDA for. EDA breaks them down into the "
    "bridge domains and routers below and configures them on the leaves. scenario.sh service-add creates one more.",
    {"virtualnetwork_name": "Virtual network"},
    [
        ("max by (virtualnetwork_name) (eda_virtualnetwork_status_operationalState)", "State"),
        ("max by (virtualnetwork_name) (eda_virtualnetwork_status_numNodes)", "Leaves"),
        ("max by (virtualnetwork_name) (eda_virtualnetwork_status_numSubinterfaces)", "Subinterfaces"),
        ("max by (virtualnetwork_name) (eda_virtualnetwork_status_numSubinterfacesOperDown)", "Subinterfaces down"),
        ("max by (virtualnetwork_name) (eda_virtualnetwork_status_numIRBInterfaces)", "IRB interfaces"),
        ("max by (virtualnetwork_name) (eda_virtualnetwork_status_numIRBInterfacesOperDown)", "IRB interfaces down"),
    ],
    [
        override("State", {"custom.width": 95, **COLOURED_TEXT, "mappings": OPER_MAPPING}),
        override("Leaves", {"custom.width": 80}),
        override("Subinterfaces", {"custom.width": 125}),
        override("Subinterfaces down", {"custom.width": 165, **RED_IF_ANY}),
        override("IRB interfaces", {"custom.width": 125}),
        override("IRB interfaces down", {"custom.width": 165, **RED_IF_ANY}),
    ],
    "Virtual network",
)


def service(metric, kind):
    """A status field of the bridge domains or routers, with the labels name and kind."""
    resource = "bridgedomain" if kind == "bridge domain" else "router"
    return f'label_replace({renamed(f"eda_{resource}_status_{metric}", "name", f"{resource}_name")}, "kind", "{kind}", "", "")'


def services(metric, routers=True):
    both = f'{service(metric, "bridge domain")} or {service(metric, "router")}' if routers else service(metric, "bridge domain")
    return f"max by (name, kind) ({both})"


service_table = table(
    84,
    "Bridge domains and routers",
    "What the virtual networks consist of: a bridge domain is a MAC-VRF, a router an IP-VRF. "
    "EDA allocated their EVPN instance (EVI) and VXLAN network identifier (VNI) from its pools.",
    {"name": "Name", "kind": "Kind"},
    [
        (services("operationalState"), "State"),
        (services("evi"), "EVI"),
        (services("vni"), "VNI"),
        (services("numNodes"), "Leaves"),
        (services("numSubinterfaces", routers=False), "Subinterfaces"),
        (services("numSubinterfacesOperDown", routers=False), "Subinterfaces down"),
    ],
    [
        override("Kind", {"custom.width": 125}),
        override("State", {"custom.width": 95, **COLOURED_TEXT, "mappings": OPER_MAPPING}),
        override("EVI", {"custom.width": 80}),
        override("VNI", {"custom.width": 80}),
        override("Leaves", {"custom.width": 80}),
        override("Subinterfaces", {"custom.width": 125}),
        override("Subinterfaces down", {"custom.width": 165, **RED_IF_ANY}),
    ],
    "Name",
)
service_table["fieldConfig"]["defaults"]["noValue"] = "-"

NO_ALARMS = "vector(0)"
for label, text in (("type", "No active alarms"), ("kind", "-"), ("resource", "-")):
    NO_ALARMS = f'label_replace({NO_ALARMS}, "{label}", "{text}", "", "")'
alarm_table = table(
    85,
    "Alarms",
    "Active alarms of EDA about the fabric and its services, the most severe first. "
    "Try scenario.sh port-down: EDA raises an alarm for every resource that the port takes down with it.",
    {"type": "Alarm", "kind": "About", "resource": "Resource"},
    [
        (
            f"max by (type, kind, resource) ({NETWORK_ALARMS}) "
            # one line that says so while there is no alarm
            f"or on () {NO_ALARMS}",
            "Severity",
        )
    ],
    [
        override("Severity", {"custom.width": 95, **COLOURED_TEXT, "mappings": SEVERITY_MAPPING}),
        override("Alarm", {"custom.width": 210}),
        override("About", {"custom.width": 150}),
    ],
    "Severity",
    sort_desc=True,
)
alarm_table["transformations"][-1]["options"]["indexByName"] = {"Value": 0, "type": 1, "kind": 2, "resource": 3}

alarm_history = timeseries(
    87,
    "Alarms over time",
    G,
    [
        target("A", f"count({NETWORK_ALARMS} == 4) or vector(0)", "critical"),
        target("B", f"count({NETWORK_ALARMS} == 3) or vector(0)", "major"),
        target("C", f"count({NETWORK_ALARMS} < 3) or vector(0)", "minor, warning"),
    ],
    "Active alarms of EDA about the fabric and its services, by severity. " + MARKERS,
    unit="none",
    legend="bottom",
    lineInterpolation="stepAfter",
    fillOpacity=40,
    stacking={"group": "A", "mode": "normal"},
    # a short axis while there are no alarms
    axisSoftMax=5,
)
alarm_history["fieldConfig"]["defaults"]["decimals"] = 0
alarm_history["fieldConfig"]["overrides"] = [
    {"matcher": {"id": "byName", "options": name}, "properties": [{"id": "color", "value": fixed(colour)}]}
    for name, colour in (("critical", "red"), ("major", "orange"), ("minor, warning", "yellow"))
]
alarm_history["options"]["legend"] = {"displayMode": "list", "placement": "bottom", "showLegend": True}

simulator_alarms = stat(
    86,
    "Simulated hardware",
    G,
    [instant("A", 'count by (type) (eda:alarm:active{origin="simulator"})', "{{type}}")],
    {**PLAIN, "noValue": "0"},
    "Alarms that are always active in this lab: the simulated switches have no fans, power supplies or "
    "transceivers, and EDA reports that as it would for hardware. The other panels leave these alarms out.",
    orientation="horizontal",
    justifyMode="auto",
    text={"titleSize": 12, "valueSize": 16},
)


def log_panel(panel_id, title, description, expr, wrap=False):
    return {
        "datasource": LOKI,
        "description": description,
        "gridPos": G,
        "id": panel_id,
        "options": {
            "dedupStrategy": "none",
            # The details of a line open at the side of the list. Below the
            # line, which is the default, they go blank on every refresh.
            "detailsMode": "sidebar",
            "enableInfiniteScrolling": True,
            "enableLogDetails": True,
            "prettifyLogMessage": False,
            "showCommonLabels": False,
            "showLabels": False,
            "showTime": True,
            "sortOrder": "Descending",
            "wrapLogMessage": wrap,
        },
        "targets": [target("A", expr, "", ds=LOKI, queryType="range")],
        "title": title,
        "type": "logs",
    }




def of_query(ref):
    """Limits a transformation to the result of one query."""
    return {"id": "byRefId", "options": ref}


# A deviation with all that EDA tells about it in one line of a table: the
# open ones, and the ones that EDA found in the time range of the dashboard and
# that are resolved since. Which deviations are open comes from the EDA
# exporter. What they are about comes from the messages that EDA publishes to
# Kafka, which stay in Loki when a deviation is resolved. The two are joined by
# the name of the deviation.
#
# An open deviation can be older than the time range, so Loki is asked for the
# details of a longer time and the table leaves out what is resolved and older.
DEVIATION_LOOKBACK = "30d"
DEVIATION_DETAILS = {"path": "Path", "running": "On the switch", "intended": "Intended by EDA", "resource": "Resource"}
# the time of the last message about each deviation, in milliseconds
DEVIATION_FOUND = (
    f"max by (deviation, {', '.join(DEVIATION_DETAILS)}) (max_over_time("
    '{job="eda-deviations", state="detected"} | label_format ts=`{{ unixEpoch __timestamp__ }}` | unwrap ts '
    f"[{DEVIATION_LOOKBACK}])) * 1000"
)
# 1 per open deviation. The line with 0 keeps the State column in the table
# while no deviation is open; the table leaves that line out.
DEVIATION_OPEN = (
    '(label_replace(eda_deviation_spec_operation, "deviation", "$1", "deviation_name", "(.+)") * 0 + 1) '
    'or on () label_replace(vector(0), "deviation", "-", "", "")'
)
DASH_IF_EMPTY = [
    {"type": "value", "options": {"{}": {"text": "-", "index": 0}}},
    {"type": "special", "options": {"match": "null", "result": {"text": "-", "index": 1}}},
    {"type": "special", "options": {"match": "empty", "result": {"text": "-", "index": 2}}},
]
deviation_table = {
    "datasource": {"type": "datasource", "uid": "-- Mixed --"},
    "description": "Configuration on a switch that differs from what EDA intends: where it is, what the switch runs, "
    "what EDA wants there and the resource that it belongs to. A dash says that there is nothing. The table lists "
    "the open deviations, and the ones that EDA found in the time range of the dashboard and that are resolved "
    "since. Try scenario.sh drift, and scenario.sh reject to let EDA put its intent back. In the EDA UI a deviation "
    "can also be accepted.",
    "fieldConfig": {
        "defaults": {
            "custom": {"align": "left", "cellOptions": {"type": "auto"}, "filterable": False},
            "mappings": DASH_IF_EMPTY,
            # shown below the header while the table is empty
            "noValue": "No deviation is open and none was found in this time range",
        },
        "overrides": [
            override(
                "State",
                {
                    "custom.width": 90,
                    **COLOURED_TEXT,
                    "mappings": [
                        {"type": "value", "options": {"1": {"color": "orange", "index": 0, "text": "open"}}},
                        {"type": "special", "options": {"match": "null", "result": {"color": "green", "index": 1, "text": "resolved"}}},
                    ],
                },
            ),
            # The name of a deviation starts with the switch: leaf1-67e9648acf8b...
            override(
                "Switch",
                {
                    "custom.width": 80,
                    "mappings": [{"type": "regex", "options": {"pattern": "^(.+)-[0-9a-f]+$", "result": {"index": 0, "text": "$1"}}}],
                },
            ),
            override("Detected", {"custom.width": 165}),
        ]
        + [override(title, {"custom.cellOptions": {"type": "auto", "wrapText": True}}) for title in DEVIATION_DETAILS.values()],
    },
    "gridPos": G,
    "id": 88,
    "options": {
        "cellHeight": "sm",
        "showHeader": True,
        "sortBy": [{"desc": True, "displayName": "State"}, {"desc": True, "displayName": "Detected"}],
    },
    "targets": [table_query("A", DEVIATION_FOUND, ds=LOKI), table_query("B", DEVIATION_OPEN)],
    "title": "Deviations",
    "transformations": [
        # Loki answers with a series per deviation and its details as labels:
        # one table with a column for each label.
        {"id": "labelsToFields", "filter": of_query("A"), "options": {"mode": "columns"}},
        {"id": "merge", "filter": of_query("A"), "options": {}},
        # One line per deviation, with what EDA told when it found it last.
        {"id": "sortBy", "filter": of_query("A"), "options": {"fields": {}, "sort": [{"desc": False, "field": "Value #A"}]}},
        {
            "id": "groupBy",
            "filter": of_query("A"),
            "options": {
                "fields": {
                    "deviation": {"aggregations": [], "operation": "groupby"},
                    "Value #A": {"aggregations": ["max"], "operation": "aggregate"},
                    **{label: {"aggregations": ["lastNotNull"], "operation": "aggregate"} for label in DEVIATION_DETAILS},
                }
            },
        },
        {
            "id": "organize",
            "filter": of_query("B"),
            "options": {
                "excludeByName": {"Time": True, "deviation_name": True, "instance": True, "job": True, "namespace_name": True},
                "renameByName": {"Value": "State"},
            },
        },
        {"id": "joinByField", "options": {"byField": "deviation", "mode": "outerTabular"}},
        # the open deviations, and the ones found in the time range of the dashboard
        {
            "id": "filterByValue",
            "options": {
                "type": "include",
                "match": "any",
                "filters": [
                    {"fieldName": "State", "config": {"id": "greater", "options": {"value": 0}}},
                    {"fieldName": "Value #A (max)", "config": {"id": "greaterOrEqual", "options": {"value": "$__from"}}},
                ],
            },
        },
        # without the line that only keeps the State column
        {
            "id": "filterByValue",
            "options": {
                "type": "exclude",
                "match": "any",
                "filters": [{"fieldName": "deviation", "config": {"id": "equal", "options": {"value": "-"}}}],
            },
        },
        {
            "id": "organize",
            "options": {
                "indexByName": {
                    column: index
                    for index, column in enumerate(["State", "deviation", *(f"{label} (lastNotNull)" for label in DEVIATION_DETAILS), "Value #A (max)"])
                },
                "renameByName": {
                    "deviation": "Switch",
                    "Value #A (max)": "Detected",
                    **{f"{label} (lastNotNull)": title for label, title in DEVIATION_DETAILS.items()},
                },
            },
        },
        {"id": "convertFieldType", "options": {"conversions": [{"destinationType": "time", "targetField": "Detected"}], "fields": {}}},
    ],
    "type": "table",
}

alarm_log = log_panel(
    89,
    "Alarm log",
    "Alarms that EDA raised and cleared, without the ones of the simulated hardware. EDA publishes alarms to "
    "Kafka, Alloy forwards them to Loki. Click a line for the description, the probable cause and the remedial "
    "action: they open at the side and stay open while the dashboard refreshes.",
    f'{{job="eda-alarms", type!~"{SIMULATOR_ALARMS}"}}',
    wrap=True,
)

# --- switches -------------------------------------------------------------------
NODE_SEL = 'node_name="$Node"'
node_panels = [
    timeseries(
        11,
        "Throughput",
        G,
        [
            target("A", f"node_srl_interface_traffic_rate_in_bps{{{NODE_SEL}, {PHYSICAL}}} {WITH_PEER}", "{{interface_name}} in ({{peer}})"),
            target("B", f"node_srl_interface_traffic_rate_out_bps{{{NODE_SEL}, {PHYSICAL}}} {WITH_PEER}", "{{interface_name}} out ({{peer}})"),
        ],
        "Traffic rate of the cabled ports, as measured by SR Linux. " + MARKERS,
        legend="bottom",
    ),
    stat(
        12,
        "BGP",
        G,
        [
            target("A", f'node_srl_network_instance_protocols_bgp_statistics_up_peers{{{NODE_SEL}, network_instance_name="default"}}', "Up peers"),
            target("B", f'node_srl_network_instance_protocols_bgp_statistics_total_peers{{{NODE_SEL}, network_instance_name="default"}}', "Total peers"),
            target("C", f'node_srl_network_instance_protocols_bgp_statistics_total_received_routes{{{NODE_SEL}, network_instance_name="default"}}', "Rx routes"),
            target("D", f'node_srl_network_instance_protocols_bgp_statistics_total_active_routes{{{NODE_SEL}, network_instance_name="default"}}', "Active routes"),
        ],
        PLAIN,
        "BGP statistics of the default network instance.",
        orientation="horizontal",
        justifyMode="auto",
        text={"titleSize": 13, "valueSize": 18},
    ),
    stat(
        13,
        "Routes and MACs",
        G,
        [
            target("A", f'node_srl_network_instance_route_table_ipv4_unicast_statistics_active_routes{{{NODE_SEL}, network_instance_name="default"}}', "IPv4 routes"),
            target("B", f'node_srl_network_instance_route_table_ipv4_unicast_statistics_active_routes_with_ecmp{{{NODE_SEL}, network_instance_name="default"}}', "ECMP routes"),
            target("C", f"sum(node_srl_network_instance_bridge_table_statistics_mac_type_active_entries{{{NODE_SEL}}}) or vector(0)", "MAC entries"),
        ],
        PLAIN,
        "Active routes of the default network instance, of which ECMP routes, and MAC addresses across all MAC-VRFs.",
        orientation="horizontal",
        justifyMode="auto",
        text={"titleSize": 13, "valueSize": 18},
    ),
    stat(
        14,
        "Net instances",
        G,
        [target("A", f'node_srl_network_instance_oper_state{{{NODE_SEL}, network_instance_name!="mgmt"}}', "{{network_instance_name}}")],
        {"color": {"mode": "thresholds"}, "mappings": STATE_MAPPING, "thresholds": STATE_THRESHOLDS},
        "Oper-state of the network instances: the default one for the underlay, and on the leaves the MAC-VRFs "
        "and the IP-VRF that EDA configured for the virtual networks.",
        colorMode="background",
        orientation="horizontal",
        text={"titleSize": 12, "valueSize": 14},
    ),
    stat(
        15,
        "Ports",
        G,
        [target("A", f"node_srl_interface_oper_state{{{NODE_SEL}, {PHYSICAL}}} {WITH_PEER}", "{{interface_name}} {{peer}}")],
        {"color": {"mode": "thresholds"}, "mappings": STATE_MAPPING, "thresholds": STATE_THRESHOLDS},
        "Oper-state of the cabled ports.",
        colorMode="background",
        orientation="horizontal",
        text={"titleSize": 12, "valueSize": 14},
    ),
    stat(
        16,
        "Release",
        G,
        [instant("A", f"node_srl_system_information_up_time_counter{{{NODE_SEL}}}", "{{version}}")],
        PLAIN,
        "",
        textMode="name",
    ),
    stat(
        17,
        "Booted",
        G,
        [target("A", f"(time() - node_srl_system_information_up_time_counter{{{NODE_SEL}}} / 1e9) * 1000", "__auto")],
        {**PLAIN, "unit": "dateTimeFromNow"},
        textMode="value",
    ),
    stat(
        18,
        "EDA",
        G,
        [
            target("A", 'eda_toponode_status_node_state{toponode_name="$Node"}', "State"),
            target("B", f"fabric:node:deviations{{{NODE_SEL}}}", "Deviations"),
        ],
        {**PLAIN, "noValue": "-"},
        "What EDA does with the switch: in sync, committing a change, retrying a commit, waiting for the first "
        "configuration or not reachable. Deviations counts configuration on the switch that differs from the intent.",
        orientation="horizontal",
        justifyMode="auto",
        text={"titleSize": 13, "valueSize": 18},
        overrides=[
            {"matcher": {"id": "byName", "options": "State"}, "properties": [{"id": "mappings", "value": NODE_STATE_MAPPING}]},
            {"matcher": {"id": "byName", "options": "Deviations"}, "properties": [{"id": "thresholds", "value": WARN_IF_ANY}]},
        ],
    ),
    gauge(19, "CPU", G, f"node_srl_platform_control_cpu_total_instant{{{NODE_SEL}}}"),
    gauge(20, "Memory", G, f"node_srl_platform_control_memory_utilization{{{NODE_SEL}}}"),
]

# --- ports ----------------------------------------------------------------------
PORT_SEL = 'node_name=~"$Node", interface_name=~"$Interface"'
interface_panels = [
    timeseries(
        50,
        "Traffic rate",
        G,
        [
            target("A", f"node_srl_interface_traffic_rate_in_bps{{{PORT_SEL}}} {WITH_PEER}", "{{node_name}} {{interface_name}} in ({{peer}})"),
            target("B", f"node_srl_interface_traffic_rate_out_bps{{{PORT_SEL}}} {WITH_PEER}", "{{node_name}} {{interface_name}} out ({{peer}})"),
        ],
        "Traffic rate of the selected ports, as measured by SR Linux. " + MARKERS,
    ),
    timeseries(
        51,
        "Packets",
        G,
        [
            # EDA samples the counters of the switches at moments of its
            # own, so the increase between two scrapes varies: the rate over
            # a minute evens it out.
            target("A", f"rate(node_srl_interface_statistics_in_packets_total{{{PORT_SEL}}}[1m]) {WITH_PEER}", "{{node_name}} {{interface_name}} in ({{peer}})", interval="10s"),
            target("B", f"rate(node_srl_interface_statistics_out_packets_total{{{PORT_SEL}}}[1m]) {WITH_PEER}", "{{node_name}} {{interface_name}} out ({{peer}})", interval="10s"),
        ],
        "Packets per second of the selected ports, averaged over a minute.",
        unit="pps",
        legend="bottom",
    ),
    timeseries(
        52,
        "Errors and discards",
        G,
        [
            target(ref, f"rate(node_srl_interface_statistics_{metric}_packets_total{{{PORT_SEL}}}[$__rate_interval]) {HAS_PEER}", f"{{{{node_name}}}} {{{{interface_name}}}} {label}")
            for ref, metric, label in (
                ("A", "in_error", "in errors"),
                ("B", "out_error", "out errors"),
                ("C", "in_discarded", "in discards"),
                ("D", "out_discarded", "out discards"),
            )
        ],
        "Error and discarded packets per second of the selected ports. A few discards now and then are normal; a steady rate is not.",
        unit="pps",
        legend="bottom",
    ),
    interface_table(53),
]

# --- logs -----------------------------------------------------------------------
LOG_SELECTOR = '{job="syslog", source=~"$Node", application=~"$Application", kind=~"$Kind"}'
SEVERITY_COLOURS = {
    "emerg": "dark-red",
    "alert": "dark-red",
    "crit": "red",
    "err": "red",
    "error": "red",
    "warning": "orange",
    "notice": "blue",
    "informational": "green",
    "info": "green",
    "debug": "purple",
}

log_volume = {
    "datasource": LOKI,
    "description": "Syslog messages per severity.",
    "fieldConfig": {
        "defaults": {
            "color": {"mode": "palette-classic"},
            "custom": {
                "drawStyle": "bars",
                "fillOpacity": 70,
                "lineWidth": 1,
                "showPoints": "never",
                "stacking": {"group": "A", "mode": "normal"},
                "axisBorderShow": False,
                "barAlignment": 0,
            },
            "min": 0,
            "unit": "short",
        },
        "overrides": [
            {
                "matcher": {"id": "byName", "options": level},
                "properties": [{"id": "color", "value": fixed(colour)}],
            }
            for level, colour in SEVERITY_COLOURS.items()
        ],
    },
    "gridPos": G,
    "id": 31,
    "interval": "30s",
    "options": {
        "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
        "tooltip": {"mode": "multi", "sort": "desc"},
    },
    "targets": [
        target("A", f"sum by (level) (count_over_time({LOG_SELECTOR} [$__interval]))", "{{level}}", ds=LOKI, queryType="range")
    ],
    "title": "Log volume",
    "type": "timeseries",
}
syslog = log_panel(
    33,
    "Logs",
    "Syslog messages of the selected switches and applications: the switch, the SR Linux event and its "
    "message. Click a line for its labels: the application, the subsystem and, for traces, the source location.",
    LOG_SELECTOR + ' | line_format "{{.source}}  {{if .event}}{{.event}}: {{end}}{{__line__}}"',
)


def kind_buttons(panel_id):
    """Switch between SR Linux events only, with the sessions of EDA, or with debug traces."""
    return {
        "description": (
            "Show the SR Linux events only, add the events of the management sessions that EDA opens "
            "all the time, or add the debug traces of the SR Linux applications too."
        ),
        "gridPos": G,
        "id": panel_id,
        "options": {
            "displayMode": "button",
            "variable": "Kind",
            "padding": 4,
            "showLabel": True,
            "labelWidth": 10,
            "emptyValue": False,
            "persistent": False,
            "showResetButton": False,
        },
        "targets": [],
        "title": "",
        "transparent": True,
        "type": "volkovlabs-variable-panel",
    }


# --- EVPN overlay ----------------------------------------------------------------
SEGMENT = "node_srl_system_network_instance_protocols_evpn_ethernet_segments_bgp_instance_ethernet_segment_oper_state"
MAC_TYPES = {
    "1": ("learnt", "green"),
    "2": ("evpn", "blue"),
    "3": ("evpn-static", "blue"),
    "4": ("static", "text"),
    "5": ("irb", "purple"),
    "6": ("anycast gateway", "purple"),
    "7": ("duplicate", "red"),
}


def mac(destination):
    """The MAC addresses of the selected leaves whose destination matches."""
    return f'node_srl_network_instance_bridge_table_mac_table_mac_type{{node_name=~"$Node", destination{destination}}}'


# SR Linux reports where a MAC address points to in one text, the destination
# label. Each of these turns one kind of destination into a readable
# points_to label, with names in place of identifiers.
MAC_DESTINATIONS = [
    # "lag1.1001", a VLAN of a local LAG: add the server behind the LAG
    "label_join("
    + 'label_replace(%s, "interface_name", "$1", "destination", "(.+)\\\\.[0-9]+") ' % mac('=~"[^: ]+\\\\.[0-9]+"')
    + WITH_PEER
    + ', "points_to", " on ", "peer", "destination")',
    # "vxlan-interface:vxlan0.500 esi:00:FE:...", the ethernet segment of a
    # server behind another pair of leaves: its name in place of the ESI
    "label_replace("
    + 'label_replace(%s, "esi", "$1", "destination", ".+ esi:(.+)") ' % mac('=~".+ esi:.+"')
    + f"* on (namespace_name, esi) group_left (ethernet_segment_name) group by (namespace_name, esi, ethernet_segment_name) ({SEGMENT})"
    + ', "points_to", "ethernet segment $1", "ethernet_segment_name", "(.+)")',
    # "vxlan-interface:vxlan0.501 vtep:11.0.0.1 vni:201", a single leaf: its name with the VTEP
    "label_join(label_replace("
    + 'label_replace(%s, "vtep_address", "$1", "destination", ".+ vtep:([^ ]+).*") ' % mac('=~".+ vtep:.+"')
    + "* on (namespace_name, vtep_address) group_left (remote) fabric:vtep:node"
    + ', "vtep", "VTEP $1", "vtep_address", "(.+)"), "points_to", ", ", "remote", "vtep")',
    # "irb-interface", the gateway of the subnet on the leaf itself
    'label_replace(%s, "points_to", "IRB interface of the leaf", "", "")' % mac('="irb-interface"'),
]

mac_table = table(
    70,
    "MAC table",
    "MAC addresses in the MAC-VRFs of the selected leaves. A learnt MAC sits behind a local LAG. An EVPN MAC "
    "was advertised by other leaves in an EVPN type 2 route: it sits behind the ethernet segment of a "
    "multihomed server, or behind the VTEP of one leaf, as the MAC of an IRB interface does.",
    {"node_name": "Leaf", "network_instance_name": "MAC-VRF", "mac_address": "MAC address"},
    [("max by (node_name, network_instance_name, mac_address, points_to) (" + " or ".join(MAC_DESTINATIONS) + ")", "Type")],
    [
        override("Leaf", {"custom.width": 70}),
        override("MAC-VRF", {"custom.width": 110}),
        override("MAC address", {"custom.width": 150}),
        override("Type", {"custom.width": 130, **COLOURED_TEXT, "mappings": [
            {"options": {value: {"color": colour, "index": index, "text": text} for index, (value, (text, colour)) in enumerate(MAC_TYPES.items())}, "type": "value"}
        ]}),
    ],
    "MAC address",
)
mac_table["transformations"][-1]["options"]["indexByName"] = {"node_name": 0, "network_instance_name": 1, "mac_address": 2, "Value": 3, "points_to": 4}
mac_table["transformations"][-1]["options"]["renameByName"]["points_to"] = "Points to"

EVPN_INSTANCE = "node_srl_network_instance_protocols_bgp_evpn_bgp_instance"
evpn_table = table(
    71,
    "EVPN instances",
    "The EVPN instances on the leaves, per network instance: the EVI that EDA allocated, on how many leaves "
    "the instance is up, and how many MAC addresses its MAC-VRF holds across the leaves.",
    {"network_instance_name": "Network instance", "type": "Type"},
    [
        # the VRFs of the virtual networks, not the default and the management one
        ('max by (network_instance_name, type) (node_srl_network_instance_oper_state{type=~"mac-vrf|ip-vrf", network_instance_name!="mgmt"})', None),
        (f"max by (network_instance_name) ({EVPN_INSTANCE}_evi)", "EVI"),
        (f"sum by (network_instance_name) ({EVPN_INSTANCE}_oper_state == bool 1)", "Leaves up"),
        (f"sum by (network_instance_name) ({EVPN_INSTANCE}_oper_state != bool 1)", "Leaves down"),
        ("sum by (network_instance_name) (node_srl_network_instance_bridge_table_statistics_mac_type_active_entries)", "MAC entries"),
    ],
    [
        override("Type", {"custom.width": 90}),
        override("EVI", {"custom.width": 80}),
        override("Leaves up", {"custom.width": 100}),
        override("Leaves down", {"custom.width": 110, **RED_IF_ANY}),
    ],
    "Network instance",
)
# An IP-VRF has no MAC table.
evpn_table["fieldConfig"]["defaults"]["noValue"] = "-"

segment_table = table(
    75,
    "Ethernet segments",
    "A server connects to two leaves with one LAG. The two leaves share an ethernet segment for it, so the "
    "other leaves can reach the server over either of them (EVPN multihoming, all-active). "
    "Shut one of the two ports with scenario.sh drift: the segment stays up on the other leaf.",
    {"ethernet_segment_name": "Ethernet segment", "esi": "ESI"},
    [
        (f"sum by (ethernet_segment_name, esi) ({SEGMENT} == bool 1)", "Leaves up"),
        (f"sum by (ethernet_segment_name, esi) ({SEGMENT} != bool 1)", "Leaves down"),
    ],
    [override("Leaves up", {"custom.width": 100}), override("Leaves down", {"custom.width": 110, **RED_IF_ANY})],
    "Ethernet segment",
)

MAC_COLOURS = {
    "learnt": "green",
    "evpn": "blue",
    "evpn-static": "light-blue",
    "irb-interface": "purple",
    "irb-interface-anycast": "light-purple",
    "static": "orange",
    "duplicate": "red",
}
mac_counts = {
    "datasource": PROM,
    "description": (
        "MAC addresses per leaf and type, across its MAC-VRFs: learnt on a local LAG, received over EVPN "
        "(evpn-static for the MAC of an IRB interface of another leaf), or of its own IRB interfaces."
    ),
    "fieldConfig": {
        "defaults": {
            "color": {"mode": "palette-classic"},
            "custom": {"axisBorderShow": False, "fillOpacity": 80, "gradientMode": "none", "lineWidth": 0},
            "decimals": 0,
            "min": 0,
            "unit": "none",
        },
        "overrides": [
            {"matcher": {"id": "byName", "options": name}, "properties": [{"id": "color", "value": fixed(colour)}]}
            for name, colour in MAC_COLOURS.items()
        ],
    },
    "gridPos": G,
    "id": 72,
    "options": {
        "barRadius": 0.1,
        "barWidth": 0.7,
        "groupWidth": 0.7,
        "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
        "orientation": "horizontal",
        "showValue": "auto",
        "stacking": "normal",
        "tooltip": {"mode": "multi", "sort": "none"},
        "xTickLabelRotation": 0,
    },
    "targets": [
        table_query(
            "A",
            'sum by (node_name, mac_type_type) (node_srl_network_instance_bridge_table_statistics_mac_type_active_entries{node_name=~"$Node"})',
        )
    ],
    "title": "MAC addresses",
    # one bar per leaf, one segment per type
    "transformations": [
        {"id": "groupingToMatrix", "options": {"columnField": "mac_type_type", "rowField": "node_name", "valueField": "Value", "emptyValue": "zero"}},
        {"id": "organize", "options": {"renameByName": {"node_name\\mac_type_type": "Leaf"}}},
    ],
    "type": "barchart",
}

# The subinterface of a LAG is one VLAN of a server; EDA sets its description
# to the bridge domain of the VLAN.
SUBINTERFACE_KEYS = "namespace_name, node_name, interface_name, subinterface_index"
service_traffic = timeseries(
    74,
    "Traffic per bridge domain",
    G,
    [
        target(
            "A",
            "sum by (description) ("
            f'rate(node_srl_interface_subinterface_statistics_in_octets_total{{node_name=~"$Node", {LAGS}}}[1m]) * 8 '
            f"* on ({SUBINTERFACE_KEYS}) group_left (description) node_srl_interface_subinterface_oper_state)",
            "{{description}}",
            interval="10s",
        )
    ],
    "Traffic that the servers send into each bridge domain, counted on the VLAN subinterfaces of the LAGs of "
    "the selected leaves and averaged over a minute. macvrf201 and macvrf202 are the two subnets that ipvrf2001 "
    "routes between. " + MARKERS,
    legend="bottom",
)


def vtep_rate(ref, direction):
    # SR Linux updates these counters every 10 s, every second scrape: the
    # rate over a minute evens out the steps.
    expr = (
        f'rate(node_srl_tunnel_vxlan_tunnel_vtep_statistics_{direction}_octets_total{{node_name=~"$Node"}}[1m]) * 8 '
        "* on (namespace_name, vtep_address) group_left (remote) fabric:vtep:node"
    )
    arrow = "from" if direction == "in" else "to"
    return target(ref, expr, f"{{{{node_name}}}} {arrow} {{{{remote}}}}", interval="10s")


vxlan_traffic = timeseries(
    73,
    "VXLAN traffic per remote VTEP",
    G,
    [vtep_rate("A", "in"), vtep_rate("B", "out")],
    "Traffic each leaf exchanges with the other leaves over VXLAN, counted per remote VTEP and averaged over a "
    "minute. SR Linux counts it because of the configlet in manifests/common/0027_vxlan-statistics.yaml. " + MARKERS,
)

panels = [
    *kpis,
    alert_list,
    fabric_throughput,
    front_panel,
    flow,
    bgp_table,
    switch_table,
    fabric_health,
    isl_table,
    vnet_table,
    service_table,
    alarm_table,
    simulator_alarms,
    alarm_history,
    deviation_table,
    alarm_log,
    *node_panels,
    *interface_panels,
    log_volume,
    syslog,
    switch_buttons(60, f"Pick the switches to show. A red outline marks {UNHEALTHY}."),
    port_tree,
    app_tree,
    switch_buttons(63, "Pick the switches whose logs to show."),
    kind_buttons(65),
    switch_buttons(64, "Pick the switches to show. Only the leaves run EVPN instances."),
    mac_table,
    evpn_table,
    segment_table,
    mac_counts,
    service_traffic,
    vxlan_traffic,
]

variables = [
    {
        "allValue": ".+",
        "current": {"text": ["All"], "value": ["$__all"]},
        "datasource": PROM,
        "definition": "label_values(node_srl_interface_oper_state,node_name)",
        "hide": 2,
        "includeAll": True,
        "label": "Switch",
        "multi": True,
        "name": "Node",
        "options": [],
        "query": {
            "qryType": 1,
            "query": "label_values(node_srl_interface_oper_state,node_name)",
            "refId": "PrometheusVariableQueryEditor-VariableQuery",
        },
        "refresh": 2,
        "regex": "",
        "sort": 1,
        "type": "query",
    },
    {
        "allValue": ".+",
        "current": {"text": ["All"], "value": ["$__all"]},
        "datasource": PROM,
        "definition": "label_values(node_srl_interface_oper_state,interface_name)",
        "hide": 2,
        "includeAll": True,
        "label": "Port",
        "multi": True,
        "name": "Interface",
        "options": [],
        "query": {
            "qryType": 1,
            "query": "label_values(node_srl_interface_oper_state,interface_name)",
            "refId": "PrometheusVariableQueryEditor-VariableQuery",
        },
        "refresh": 2,
        "regex": "",
        "sort": 3,
        "type": "query",
    },
    {
        "allValue": ".+",
        "current": {"text": ["All"], "value": ["$__all"]},
        "datasource": LOKI,
        "definition": "",
        "hide": 2,
        "includeAll": True,
        "label": "Application",
        "multi": True,
        "name": "Application",
        "options": [],
        "query": {"label": "application", "refId": "LokiVariableQueryEditor-VariableQuery", "stream": '{job="syslog"}', "type": 1},
        "refresh": 2,
        "regex": "",
        "sort": 1,
        "type": "query",
    },
    {
        "current": {"text": "Events", "value": "event"},
        "hide": 2,
        "includeAll": False,
        "label": "Messages",
        "multi": False,
        "name": "Kind",
        "options": [
            {"selected": True, "text": "Events", "value": "event"},
            {"selected": False, "text": "Events and EDA sessions", "value": "event|session"},
            {"selected": False, "text": "Everything", "value": ".*"},
        ],
        "query": "Events : event,Events and EDA sessions : event|session,Everything : .*",
        "type": "custom",
    },
]


def annotation(name, colour, expr, tags, title):
    return {
        "datasource": LOKI,
        "enable": True,
        "expr": expr,
        # Always on, without a switch in the dashboard controls: the panel
        # descriptions explain the markers.
        "hide": True,
        "iconColor": colour,
        "name": name,
        "tagKeys": tags,
        "target": {"expr": expr, "refId": "Anno"},
        "titleFormat": title,
    }


def log_annotation(name, colour, events, title):
    return annotation(name, colour, f'{{job="syslog", kind="event", source=~"$Node", event=~"{events}"}}', "source,event", title)


# Marks on the time series where something changed in the fabric, taken from
# the SR Linux events and the deviations of EDA in the logs. Hovering a marker
# shows the message.
annotations = [
    log_annotation("Port up/down", "orange", "portUp|portDown", "{{source}}: port {{event}}"),
    log_annotation("BGP", "red", "bgpNeighborEstablished|bgpNeighborBackwardTransition", "{{source}}: {{event}}"),
    log_annotation("Commits", "blue", "commitSucceeded", "{{source}}: configuration committed"),
    annotation("Deviations", "purple", '{job="eda-deviations", state="detected", source=~"$Node"}', "source,state", "{{source}}: deviation"),
]

UID = "eda-telemetry"
TITLE = "EDA Telemetry"
v1_dashboard = {
    "annotations": {"list": annotations},
    "description": (
        "Nokia EDA telemetry lab: state of the SR Linux switches and of the EDA resources, exported by EDA "
        "to Prometheus; syslog of the switches and alarms and deviations of EDA, collected by Alloy into Loki."
    ),
    "editable": True,
    "graphTooltip": 1,
    "links": [
        {
            "icon": "external link",
            "targetBlank": True,
            "title": "Lab on GitHub",
            "type": "link",
            "url": "https://github.com/eda-labs/eda-telemetry-lab",
        }
    ],
    "panels": panels,
    # Prometheus scrapes EDA every 5 s.
    "refresh": "5s",
    "schemaVersion": 41,
    "tags": ["eda", "srlinux", "telemetry"],
    "templating": {"list": variables},
    "time": {"from": "now-15m", "to": "now"},
    "timepicker": {"refresh_intervals": ["5s", "10s", "30s", "1m", "5m"]},
    "timezone": "",
    "title": TITLE,
    "version": 1,
}

# --- conversion to a v2 dashboard with tabs ------------------------------------
# Grafana converts the panels and variables; the layout is written here.
STAGING_UID = "eda-telemetry-build"


def api(method, path, body=None):
    request = urllib.request.Request(
        GRAFANA + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read() or b"{}")


api("POST", "/api/dashboards/db", {"dashboard": {**v1_dashboard, "uid": STAGING_UID, "title": "build staging"}, "overwrite": True})
converted = api("GET", f"/apis/dashboard.grafana.app/v2/namespaces/default/dashboards/{STAGING_UID}")
api("DELETE", f"/api/dashboards/uid/{STAGING_UID}")
assert not converted["status"]["conversion"]["failed"], converted["status"]
spec = converted["spec"]
elements = spec["elements"]


def item(panel_id, x, y, w, h):
    name = f"panel-{panel_id}"
    assert name in elements, name
    return {"kind": "GridLayoutItem", "spec": {"x": x, "y": y, "width": w, "height": h, "element": {"kind": "ElementReference", "name": name}}}


def grid(*items):
    return {"kind": "GridLayout", "spec": {"items": list(items)}}


def row(title, layout, **extra):
    return {"kind": "RowsLayoutRow", "spec": {"title": title, "collapse": False, "layout": layout, **extra}}


def tab(title, layout):
    return {"kind": "TabsLayoutTab", "spec": {"title": title, "layout": layout}}


fabric = grid(
    item(40, 0, 0, 3, 4),
    item(41, 3, 0, 4, 4),
    item(42, 7, 0, 3, 4),
    item(43, 10, 0, 3, 4),
    item(44, 13, 0, 4, 4),
    item(45, 17, 0, 3, 4),
    item(46, 20, 0, 4, 4),
    item(2, 0, 4, 12, 18),
    item(3, 12, 4, 12, 18),
    item(1, 0, 22, 13, 12),
    item(4, 13, 22, 11, 12),
)

eda = grid(
    item(80, 0, 0, 15, 8),
    item(81, 15, 0, 9, 8),
    item(82, 0, 8, 8, 12),
    item(83, 8, 8, 16, 5),
    item(84, 8, 13, 16, 7),
    item(85, 0, 20, 12, 9),
    item(87, 12, 20, 8, 9),
    item(86, 20, 20, 4, 9),
    item(88, 0, 29, 24, 7),
    item(89, 0, 36, 24, 11),
)

switches = {
    "kind": "RowsLayout",
    "spec": {
        "rows": [
            row("", grid(item(60, 0, 0, 24, 2)), hideHeader=True),
            row(
                "$Node",
                grid(
                    item(11, 0, 0, 10, 11),
                    item(12, 10, 0, 4, 6),
                    item(13, 14, 0, 4, 6),
                    item(14, 18, 0, 3, 6),
                    item(15, 21, 0, 3, 6),
                    item(16, 10, 6, 2, 5),
                    item(17, 12, 6, 3, 5),
                    item(18, 15, 6, 3, 5),
                    item(19, 18, 6, 3, 5),
                    item(20, 21, 6, 3, 5),
                ),
                repeat={"mode": "variable", "value": "Node"},
            ),
        ]
    },
}

interfaces = grid(
    item(61, 0, 0, 5, 28),
    item(50, 5, 0, 19, 9),
    item(51, 5, 9, 10, 9),
    item(52, 15, 9, 9, 9),
    item(53, 5, 18, 19, 10),
)

evpn = grid(
    item(64, 0, 0, 24, 2),
    item(70, 0, 2, 12, 21),
    item(71, 12, 2, 12, 8),
    item(75, 12, 10, 12, 7),
    item(72, 12, 17, 12, 6),
    item(74, 0, 23, 10, 10),
    item(73, 10, 23, 14, 10),
)

logs = grid(
    item(62, 0, 0, 5, 26),
    item(63, 5, 0, 11, 2),
    item(65, 16, 0, 8, 2),
    item(31, 5, 2, 19, 7),
    item(33, 5, 9, 19, 17),
)

layout = {
    "kind": "TabsLayout",
    "spec": {
        "tabs": [
            tab("Fabric", fabric),
            tab("EDA", eda),
            tab("Switches", switches),
            tab("Ports", interfaces),
            tab("EVPN", evpn),
            tab("Logs", logs),
        ]
    },
}

used = {i["spec"]["element"]["name"] for t in (fabric, eda, interfaces, evpn, logs) for i in t["spec"]["items"]}
used |= {i["spec"]["element"]["name"] for r in switches["spec"]["rows"] for i in r["spec"]["layout"]["spec"]["items"]}
assert used == set(elements), set(elements) ^ used

spec["layout"] = layout
spec["title"] = TITLE
# A fresh title for the browser tab, no stale "build staging" anywhere.
dashboard = {
    "apiVersion": "dashboard.grafana.app/v2",
    "kind": "Dashboard",
    "metadata": {"name": UID},
    "spec": spec,
}

text = json.dumps(dashboard, indent=2) + "\n"

# Helm keeps a release in a Secret, which holds 1 MiB at most: the chart with
# this file, and what the chart renders to, with this file once more. An
# estimate of that Secret, as Helm compresses and encodes it:
release = len(base64.b64encode(gzip.compress(base64.b64encode(text.encode()) + json.dumps(text).encode())))
if release > 950_000:
    sys.exit(
        f"The dashboard got too large for the Helm release of the telemetry stack: about {release} of 1048576 "
        "bytes. Most of it are the faceplate images of the front panel view."
    )

os.makedirs(os.path.dirname(out_path), exist_ok=True)
with open(out_path, "w") as out:
    out.write(text)
print(f"wrote {out_path} with {len(elements)} panels in {len(layout['spec']['tabs'])} tabs")
