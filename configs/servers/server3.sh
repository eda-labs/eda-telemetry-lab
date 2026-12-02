#!/bin/bash
# Network setup of server3. containerlab runs it when the lab starts, and
# cx/topology/configure-servers.sh in the CX variant.

# eth1 and eth2 form an LACP bond towards leaf3 and leaf4.
ip link add bond0 type bond mode 802.3ad xmit_hash_policy layer3+4
ip link set addr 00:c1:ab:01:01:03 dev bond0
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
ip addr add 10.10.10.3/24 dev bond0.1001

# VLAN 201: a subnet of the routed service ipvrf2001. The fabric routes to
# the other subnet at the anycast gateway 10.20.1.254.
ip link add link bond0 name bond0.201 type vlan id 201
ip link set bond0.201 up
ip addr add 10.20.1.3/24 dev bond0.201
ip route add 10.20.2.0/24 via 10.20.1.254

# The traffic agent: the control panel starts and stops the iperf3 clients of
# the server through it.
python3 /configs/traffic-agent.py -D
