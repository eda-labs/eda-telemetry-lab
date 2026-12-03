#!/bin/bash
# Configures the simulated servers of the CX variant: runs the scripts of
# configs/servers in them, which containerlab does by itself in its variant.
# init.sh calls this script once the topology is deployed.

set -eu
cd "$(dirname "$0")/../.."
. scripts/common.sh
LAB_VARIANT=cx

SERVERS="server1 server2 server3 server4"

echo "Waiting for the links to the servers"
for link in l1-l2-e1-1-lag-1 l1-l2-e1-2-lag-2 l3-l4-e1-1-lag-1 l3-l4-e1-2-lag-2; do
    kubectl -n "${LAB_NS}" wait --for=create simlink "${link}" --timeout=120s
done

echo "Waiting for the server pods"
for server in ${SERVERS}; do
    kubectl -n "${CORE_NS}" wait --for=condition=ready pod \
        -l "eda.nokia.com/app=sim-${server},cx-node-namespace=${LAB_NS}" --timeout=300s
done

for server in ${SERVERS}; do
    echo "Waiting for eth1 and eth2 of ${server}"
    node_exec "${server}" bash -c "$(cat configs/servers/wait-for-ifaces.sh)" </dev/null
done

for server in ${SERVERS}; do
    # containerlab mounts configs/servers at /configs. The scripts start the
    # traffic agent from there.
    node_exec "${server}" sh -c 'mkdir -p /configs && cat >/configs/traffic-agent.py' <configs/servers/traffic-agent.py
    # A second run of init.sh leaves a server that has its bond alone and
    # starts its traffic agent again, which may have changed.
    if node_exec "${server}" ip link show bond0 </dev/null >/dev/null 2>&1; then
        echo "${server} is configured already"
        node_exec "${server}" python3 /configs/traffic-agent.py -D </dev/null
        continue
    fi
    echo "Configuring ${server}"
    node_exec "${server}" bash -c "$(cat "configs/servers/${server}.sh")" </dev/null
done
