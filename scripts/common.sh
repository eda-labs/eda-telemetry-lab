# shellcheck shell=bash
# Shared by traffic.sh and scenario.sh: finds out which variant of the lab is
# running and how to reach its nodes. Source it, do not run it.

LAB_NS=${LAB_NS:-eda-telemetry}  # EDA namespace of the lab
CORE_NS=${CORE_NS:-eda-system}   # namespace of EDA itself
CLAB_PREFIX=clab-eda-st          # containerlab names the containers clab-<lab>-<node>

# Use sudo only when the docker socket is not accessible to the user.
DOCKER="docker"
if command -v docker >/dev/null 2>&1 && ! docker info >/dev/null 2>&1; then
    DOCKER="sudo docker"
fi

# Prints the simulator pod of a node in the CX variant.
cx_pod() {
    local selector pod
    for selector in "cx-pod-name=$1" "eda.nokia.com/app=sim-$1"; do
        pod=$(kubectl -n "${CORE_NS}" get pods --request-timeout=10s -l "cx-node-namespace=${LAB_NS},${selector}" \
            -o jsonpath='{.items[0].metadata.name}' 2>/dev/null) || true
        if [ -n "${pod}" ]; then
            echo "${pod}"
            return
        fi
    done
}

# Sets LAB_VARIANT: "cx" when the nodes are simulator pods of EDA CX in the
# current Kubernetes context, "clab" when they are containers that containerlab
# started on this host. The cluster comes first: it is the EDA that the
# scenarios change. Set LAB_VARIANT yourself to skip the detection.
detect_variant() {
    if [ -n "${LAB_VARIANT:-}" ]; then
        return
    fi
    if [ -n "$(cx_pod leaf1)" ]; then
        LAB_VARIANT=cx
    elif command -v docker >/dev/null 2>&1 &&
        $DOCKER ps --format '{{.Names}}' 2>/dev/null | grep -qx "${CLAB_PREFIX}-leaf1"; then
        LAB_VARIANT=clab
    else
        echo "The lab is not running: there is no containerlab node ${CLAB_PREFIX}-leaf1 on this host" >&2
        echo "and no CX pod of leaf1 in the current Kubernetes context." >&2
        exit 1
    fi
}

# Runs a command on a switch or server of the lab, with stdin attached.
# usage: node_exec <node> <command>...
node_exec() {
    local node=$1
    shift
    if [ "${LAB_VARIANT}" = clab ]; then
        $DOCKER exec -i "${CLAB_PREFIX}-${node}" "$@"
    else
        kubectl -n "${CORE_NS}" exec -i -c "${node}" "$(cx_pod "${node}")" -- "$@"
    fi
}
