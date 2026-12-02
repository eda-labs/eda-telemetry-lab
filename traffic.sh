#!/bin/bash
# Starts and stops iperf3 traffic between the servers of the lab. Works with
# the containerlab and the CX variant.
#
# usage: traffic.sh start|stop|status [all|l2|l3] [rate]
#
#   l2    bridged traffic in macvrf1001 (VLAN 1001):
#         server3 to server1, server4 to server2
#   l3    traffic that ipvrf2001 routes between VLAN 201 and VLAN 202:
#         server3 to server2, server4 to server1
#   rate  rate of each of the 8 TCP streams of a flow, default 200K
#         (8 x 200 Kbit/s = 1.6 Mbit/s per flow)
#
# examples:
#   ./traffic.sh start            start all four flows
#   ./traffic.sh start l2 2M      16 Mbit/s per bridged flow, links turn red
#   ./traffic.sh stop
#   ./traffic.sh status
#
# The control panel of the lab starts and stops the same flows, through the
# traffic agent of the servers: configs/servers/traffic-agent.py.

set -eu
cd "$(dirname "$0")"
. scripts/common.sh

usage() {
    sed -n '5,21p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
}

# The flows of a group, one per line: client, server, address and port of the
# server. "new" is the service that "scenario.sh service-add" creates.
flows() {
    case "$1" in
        l2)
            echo "server3 server1 10.10.10.1 5201"
            echo "server4 server2 10.10.10.2 5201"
            ;;
        l3)
            echo "server3 server2 10.20.2.2 5202"
            echo "server4 server1 10.20.1.1 5202"
            ;;
        new)
            echo "server3 server1 10.30.0.1 5203"
            echo "server4 server2 10.30.0.2 5203"
            ;;
        all)
            flows l2
            flows l3
            ;;
        *) usage ;;
    esac
}

# All flows for the control panel, which init.sh hands them to: group, virtual
# network, client, server, address and port of the server.
list() {
    local group
    for group in l2:macvrf1001 l3:ipvrf2001 new:macvrf300; do
        flows "${group%%:*}" | sed "s/^/${group%%:*} ${group##*:} /"
    done
}

start() {
    local group=$1 rate=$2 client server address port
    while read -r client server address port; do
        echo "starting traffic from ${client} to ${server} (${address}) at 8 x ${rate}bit/s"
        # iperf3 runs for a day at most (-t 86400). It sends one packet per
        # write (-l 1400), which gives an even rate. The control panel reads
        # the rate of the last second from the log.
        node_exec "${client}" bash -s -- "${address}" "${port}" "${rate}" <<'EOF' || echo "  ${server} does not accept the traffic" >&2
address=$1 port=$2 rate=$3
# Replace the flow when it is already running. The iperf3 server needs a
# moment before it accepts the next test.
if pkill -f "[i]perf3 -c ${address} "; then
    sleep 2
fi
for attempt in 1 2 3 4 5; do
    nohup iperf3 -c "${address}" -p "${port}" -t 86400 -i 1 -P 8 -b "${rate}" -l 1400 --forceflush >"/tmp/iperf3-${port}.log" 2>&1 &
    sleep 2
    if pgrep -f "[i]perf3 -c ${address} " >/dev/null; then
        exit 0
    fi
done
tail -1 "/tmp/iperf3-${port}.log" >&2
exit 1
EOF
    done < <(flows "${group}")
}

stop() {
    local group=$1 client server address port
    while read -r client server address port; do
        if node_exec "${client}" pkill -f "[i]perf3 -c ${address} " </dev/null; then
            echo "stopped traffic from ${client} to ${server} (${address})"
        fi
    done < <(flows "${group}")
}

status() {
    local group client server address port args
    for group in l2 l3 new; do
        while read -r client server address port; do
            if args=$(node_exec "${client}" pgrep -af "[i]perf3 -c ${address} " </dev/null 2>/dev/null); then
                echo "${group}: ${client} to ${server} (${address}): sending 8 x $(echo "${args}" | sed -E 's/.* -b ([^ ]+).*/\1/' | head -1)bit/s"
            elif [ "${group}" != new ]; then
                echo "${group}: ${client} to ${server} (${address}): idle"
            fi
        done < <(flows "${group}")
    done
}

action=${1:-}
case "${action}" in
    start | stop | status) ;;
    flows)
        list
        exit
        ;;
    *) usage ;;
esac
group=${2:-all}
case "${group}" in
    all | l2 | l3 | new) ;;
    *) usage ;;
esac
detect_variant
case "${action}" in
    start) start "${group}" "${3:-200K}" ;;
    stop)
        stop "${group}"
        if [ "${group}" = all ]; then
            stop new
        fi
        ;;
    status) status ;;
esac
