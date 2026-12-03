#!/bin/bash
# Network setup of server2. containerlab runs it when the lab starts, and
# cx/topology/configure-servers.sh in the CX variant.

# eth1 and eth2 form an LACP bond towards leaf1 and leaf2.
ip link add bond0 type bond mode 802.3ad xmit_hash_policy layer3+4
ip link set addr 00:c1:ab:01:01:02 dev bond0
ip link set eth1 down
ip link set eth2 down
ip link set eth1 master bond0
ip link set eth2 master bond0
ip link set eth1 up
ip link set eth2 up
ip link set bond0 up

# VLAN 1001: the bridged service macvrf1001, shared by all servers.
ip link add link bond0 name bond0.1001 type vlan id 1001
ip link set bond0.1001 up
ip addr add 10.10.10.2/24 dev bond0.1001

# VLAN 202: a subnet of the routed service ipvrf2001. The fabric routes to
# the other subnet at the anycast gateway 10.20.2.254.
ip link add link bond0 name bond0.202 type vlan id 202
ip link set bond0.202 up
ip addr add 10.20.2.2/24 dev bond0.202
ip route add 10.20.1.0/24 via 10.20.2.254

# iperf3 servers for traffic.sh: 5201 bridged traffic, 5202 routed traffic,
# 5203 the service that "scenario.sh service-add" creates.
iperf3 -s -p 5201 -D
iperf3 -s -p 5202 -D
iperf3 -s -p 5203 -D

# The traffic agent: the control panel starts and stops the iperf3 clients of
# the server through it.
python3 /configs/traffic-agent.py -D
