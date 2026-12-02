#!/bin/bash
# Changes the fabric to see it in the telemetry: through EDA, as an operator
# would, and on a switch behind the back of EDA. Works with the containerlab
# and the CX variant.
#
# usage: scenario.sh <scenario> [arguments]
#
#   port-down [node] [port]  disable a port in EDA, default leaf1
#                            ethernet-1/49, its uplink to spine1
#   port-up [node] [port]    enable it again
#   drift [node] [port]      shut a port on the switch itself, default leaf2
#                            ethernet-1/1: EDA reports a deviation
#   reject                   let EDA undo all deviations
#   bgp-flap [node]          reset the BGP sessions of a switch, default leaf1
#   congest                  send 16 Mbit/s per bridged flow, the links that
#                            carry it turn red
#   service-add              create the virtual network macvrf300 in EDA, add
#                            VLAN 300 to the servers and send traffic over it
#   service-remove           remove it again
#   reset                    undo all of the above
#   status                   what EDA reports about the lab
#
# Each scenario prints what to look at in Grafana. init.sh prints its address.

set -eu
cd "$(dirname "$0")"
. scripts/common.sh

INTERFACES=interfaces.interfaces.eda.nokia.com
SERVICE=manifests/scenario/macvrf300.yaml
# EDA raises these alarms for the simulated hardware of every switch, which
# has no fans, power supplies or transceivers.
SIMULATOR_ALARMS="FanTrayFailure PowerSupplyFailure InterfaceTransceiverDown"

usage() {
    sed -n '6,23p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
}

# Runs a query on the state database of EDA.
# usage: edactl_query <query> [edactl option]...
edactl_query() {
    local toolbox query=$1
    shift
    toolbox=$(kubectl -n "${CORE_NS}" get pods -l eda.nokia.com/app=eda-toolbox -o jsonpath='{.items[0].metadata.name}')
    kubectl -n "${CORE_NS}" exec "${toolbox}" -- edactl query "${query}" "$@"
}

# Runs SR Linux CLI commands on a switch and commits them. sudo, as a shell in
# a simulator pod of CX is not one of root.
# usage: srl <node> <command>...
srl() {
    local node=$1
    shift
    printf '%s\n' "$@" "commit now" | node_exec "${node}" sudo sr_cli -e >/dev/null
}

# Prints the Interface resource of EDA that holds a switch port and the
# position of the port among its members: "lag1-l1-l2-eth-1-1 1" for leaf2
# ethernet-1/1, the second member of that LAG.
eda_interface() {
    local node=$1 port=${2//\//-} # EDA writes ethernet-1/1 as ethernet-1-1
    kubectl -n "${LAB_NS}" get "${INTERFACES}" \
        -o jsonpath='{range .items[*]}{.metadata.name}{range .spec.members[*]}{" "}{.node}:{.interface}{end}{"\n"}{end}' |
        awk -v member="${node}:${port}" '{for (i = 2; i <= NF; i++) if ($i == member) {print $1, i - 2; exit}}'
}

# Enables or disables a switch port in EDA and waits until EDA reports the
# new state. usage: set_port <node> <port> true|false
set_port() {
    local node=$1 port=$2 enabled=$3 name="" index="" state=Up word=up
    read -r name index < <(eda_interface "${node}" "${port}") || true
    if [ -z "${name}" ]; then
        echo "EDA has no Interface with the port ${port} of ${node}." >&2
        exit 1
    fi
    if [ "${enabled}" = false ]; then
        state=Down
        word=down
    fi
    kubectl -n "${LAB_NS}" patch "${INTERFACES}" "${name}" --type json \
        -p "[{\"op\": \"replace\", \"path\": \"/spec/members/${index}/enabled\", \"value\": ${enabled}}]" >/dev/null
    for _ in $(seq 30); do
        if kubectl -n "${LAB_NS}" get "${INTERFACES}" "${name}" \
            -o jsonpath='{range .status.members[*]}{.node}:{.interface} {.operationalState}{"\n"}{end}' |
            grep -qx "${node}:${port//\//-} ${state}"; then
            echo "${node} ${port} is ${word}: Interface ${name} in EDA."
            return
        fi
        sleep 1
    done
    echo "EDA does not report ${node} ${port} as ${word} yet, see 'scenario.sh status'." >&2
}

port_down() {
    set_port "${1:-leaf1}" "${2:-ethernet-1/49}" false
    echo "Grafana: the port turns red on the topology and the faceplate and the health of"
    echo "the fabric drops. EDA raises alarms, the PortDown and BGPSessionDown alerts fire,"
    echo "and the traffic moves to the other spine. A blue marker shows the commit of EDA."
}

port_up() {
    set_port "${1:-leaf1}" "${2:-ethernet-1/49}" true
}

drift() {
    local node=${1:-leaf2} port=${2:-ethernet-1/1}
    srl "${node}" "set / interface ${port} admin-state disable"
    echo "${node} ${port} is shut on the switch. EDA still wants it up."
    echo "Grafana: the Deviations figure counts the difference and the EDA tab shows what"
    echo "the switch runs instead of the intent. The port turns red; a server keeps its"
    echo "traffic on its link to the other leaf. Run 'scenario.sh reject' to let EDA repair it."
}

reject() {
    local node action actions=()
    for node in $(kubectl -n "${LAB_NS}" get toponodes -o jsonpath='{.items[*].metadata.name}'); do
        action=$(
            kubectl create -o name -f - <<EOF
apiVersion: core.eda.nokia.com/v1
kind: DeviationAction
metadata:
  generateName: scenario-reject-${node}-
  namespace: ${LAB_NS}
spec:
  nodeEndpoint: ${node}
  actions:
    - action: reject
      path: .
      recurse: true
EOF
        )
        actions+=("${action}")
    done
    kubectl -n "${LAB_NS}" wait --for=jsonpath='{.status.result}'=OK "${actions[@]}" --timeout=60s >/dev/null
    kubectl -n "${LAB_NS}" delete "${actions[@]}" >/dev/null
    echo "EDA rejected the deviations: the switches run the intended configuration again."
}

bgp_flap() {
    local node=${1:-leaf1}
    node_exec "${node}" sudo sr_cli -d "tools network-instance default protocols bgp reset-peer" </dev/null >/dev/null
    echo "The BGP sessions of ${node} are reset."
    echo "Grafana: red markers show the sessions going down and coming back. The alarm"
    echo "log of the EDA tab shows the alarms that EDA raises and clears for them."
}

congest() {
    bash traffic.sh start l2 2M
    echo "Grafana: the links that carry the traffic turn red on the topology, and the"
    echo "traffic of macvrf1001 rises to 32 Mbit/s. Run 'scenario.sh reset' to go back"
    echo "to the normal rate."
}

service_add() {
    local n
    kubectl apply -f "${SERVICE}" >/dev/null
    echo "Created the virtual network macvrf300 in EDA, waiting for it to come up."
    kubectl -n "${LAB_NS}" wait --for=jsonpath='{.status.operationalState}'=Up \
        virtualnetworks.services.eda.nokia.com/macvrf300 --timeout=120s >/dev/null
    for n in 1 2 3 4; do
        node_exec "server${n}" sh -c "ip link add link bond0 name bond0.300 type vlan id 300 2>/dev/null
            ip link set bond0.300 up && ip addr replace 10.30.0.${n}/24 dev bond0.300" </dev/null
    done
    bash traffic.sh start new
    echo "Grafana: the EDA tab lists the virtual network macvrf300 and its bridge domain."
    echo "The EVPN tab shows its 3.2 Mbit/s of traffic and the servers in the MAC table of"
    echo "the new MAC-VRF. A blue marker shows the commit of EDA on the leaves."
}

service_remove() {
    local n
    bash traffic.sh stop new
    for n in 1 2 3 4; do
        node_exec "server${n}" ip link del bond0.300 </dev/null 2>/dev/null || true
    done
    kubectl delete --ignore-not-found -f "${SERVICE}" >/dev/null
    echo "Removed the virtual network macvrf300."
}

reset() {
    local name members enabled index group
    # Enable the ports that are disabled in EDA.
    while read -r name members; do
        index=0
        for enabled in ${members}; do
            if [ "${enabled}" = false ]; then
                kubectl -n "${LAB_NS}" patch "${INTERFACES}" "${name}" --type json \
                    -p "[{\"op\": \"replace\", \"path\": \"/spec/members/${index}/enabled\", \"value\": true}]" >/dev/null
            fi
            index=$((index + 1))
        done
    done < <(kubectl -n "${LAB_NS}" get "${INTERFACES}" \
        -o jsonpath='{range .items[*]}{.metadata.name}{range .spec.members[*]}{" "}{.enabled}{end}{"\n"}{end}')
    echo "All ports are enabled in EDA."
    reject
    if kubectl -n "${LAB_NS}" get virtualnetworks.services.eda.nokia.com macvrf300 >/dev/null 2>&1; then
        service_remove
    fi
    # Back to the normal rate where a flow runs at another one, after "congest"
    # or a change in the control panel.
    for group in l2 l3; do
        if bash traffic.sh status | grep "^${group}:" | grep -qv -e '8 x 200Kbit/s' -e 'idle$'; then
            bash traffic.sh start "${group}"
        fi
    done
}

status() {
    local filter="" alarm list
    echo "Switches:"
    kubectl -n "${LAB_NS}" get toponodes \
        -o custom-columns='NAME:.metadata.name,PLATFORM:.status.platform,VERSION:.status.version,EDA:.status.node-state'
    echo
    echo "Fabric:"
    kubectl -n "${LAB_NS}" get fabrics.fabrics.eda.nokia.com \
        -o custom-columns='NAME:.metadata.name,HEALTH:.status.health,STATE:.status.operationalState'
    echo
    echo "Virtual networks:"
    kubectl -n "${LAB_NS}" get virtualnetworks.services.eda.nokia.com \
        -o custom-columns='NAME:.metadata.name,STATE:.status.operationalState'
    echo
    echo "Interfaces that are not up:"
    kubectl -n "${LAB_NS}" get "${INTERFACES}" \
        -o custom-columns='NAME:.metadata.name,STATE:.status.operationalState' |
        awk 'NR == 1 {header = $0; next} $2 != "Up" {if (header) print header; header = ""; found = 1; print} END {if (!found) print "none"}'
    echo
    echo "Deviations:"
    list=$(edactl_query ".namespace.resources.cr.core_eda_nokia_com.v1.deviation where (.namespace.name = \"${LAB_NS}\")" -o yaml |
        awk '$1 == "nodeEndpoint:" {node = $2} $1 == "path:" {$1 = ""; print node ":" $0}')
    echo "${list:-none}"
    echo
    echo "Alarms, without the ones of the simulated hardware:"
    for alarm in ${SIMULATOR_ALARMS}; do
        filter="${filter} and type != \"${alarm}\""
    done
    list=$(edactl_query ".namespace.alarms.v1.current-alarm fields [severity] where (.namespace.name = \"${LAB_NS}\"${filter})" -o yaml |
        awk '$1 == "name:" {name = $2} $1 == "severity:" {print name " (" $2 ")"}')
    echo "${list:-none}"
    echo
    echo "Traffic:"
    bash traffic.sh status
}

scenario=${1:-}
shift || true
case "${scenario}" in
    port-down | port-up | drift | reject | bgp-flap | congest | service-add | service-remove | reset | status) ;;
    *) usage ;;
esac
detect_variant
export LAB_VARIANT
case "${scenario}" in
    port-down) port_down "$@" ;;
    port-up) port_up "$@" ;;
    drift) drift "$@" ;;
    reject) reject ;;
    bgp-flap) bgp_flap "$@" ;;
    congest) congest ;;
    service-add) service_add ;;
    service-remove) service_remove ;;
    reset) reset ;;
    status) status ;;
esac
