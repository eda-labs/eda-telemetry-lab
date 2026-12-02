#!/bin/bash
# Deploys the lab into a running EDA: the eda-telemetry namespace, the
# telemetry stack and the EDA resources that build the fabric and export its
# telemetry.
#
# Where EDA runs its digital twin (CX), the switches and servers are created
# there. Otherwise the fabric is a containerlab topology that you deploy after
# this script, see clab/README.md.
#
# usage: EDA_URL=https://eda.example.com:9443 ./init.sh
#
# environment:
#   EDA_URL        address of the EDA UI in your browser. Grafana is reached
#                  through EDA and builds its links with it.
#   K8S_LB_PREFIX  containerlab variant: prefix that the switches route to the
#                  containerlab host to reach the syslog collector in
#                  Kubernetes. Default: the address of the Alloy load balancer.
#   https_proxy    proxy that Grafana uses to download its plugins
#
# The script can be run again, for example after a change to the manifests.

set -euo pipefail
cd "$(dirname "$0")"

LAB_NS=eda-telemetry  # EDA namespace of the lab, also holds the telemetry stack
CORE_NS=eda-system    # namespace of EDA itself
CLAB_TOPOLOGY=eda-st.clab.yaml
# Node profile of the simulated switches, as in cx/topology/lab-topo.yaml.
CX_NODE_PROFILE=srlinux-ghcr-26.7.1
SWITCHES="leaf1 leaf2 leaf3 leaf4 spine1 spine2"
SERVERS="server1 server2 server3 server4"

EDA_URL=${EDA_URL:-}
EDA_URL=${EDA_URL%/}

GREEN="\033[0;32m"
RED="\033[0;31m"
RESET="\033[0m"

step() { echo -e "${GREEN}--> $*${RESET}"; }
indent_out() { sed 's/^/    /'; }
fail() {
    echo -e "${RED}Error: $*${RESET}" >&2
    exit 1
}

# Rendered manifests and pages go here, the files of the repository stay as
# they are.
RENDERED=$(mktemp -d)
trap 'rm -rf "${RENDERED}"' EXIT

# --- requirements --------------------------------------------------------------

missing=()
for binary in kubectl helm; do
    command -v "${binary}" >/dev/null 2>&1 || missing+=("${binary}")
done
if [ ${#missing[@]} -gt 0 ]; then
    fail "${missing[*]} not found. See https://github.com/eda-labs/eda-telemetry-lab#requirements"
fi

run_status=$(kubectl -n "${CORE_NS}" get engineconfig engine-config -o jsonpath='{.status.run-status}' 2>/dev/null || true)
if [ "${run_status}" != Started ]; then
    fail "EDA is not running in the current Kubernetes context ($(kubectl config current-context 2>/dev/null || echo none)): the run status of its engine is '${run_status:-unknown}'."
fi

TOOLBOX_POD=$(kubectl -n "${CORE_NS}" get pods -l eda.nokia.com/app=eda-toolbox -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true)
if [ -z "${TOOLBOX_POD}" ]; then
    fail "the eda-toolbox pod was not found in the ${CORE_NS} namespace."
fi

edactl() {
    kubectl -n "${CORE_NS}" exec "${TOOLBOX_POD}" -- edactl "$@"
}

# Applies a directory of manifests in a single transaction of EDA. The app
# installer reports completion before the pods of the apps serve their
# admission webhooks, which makes the transaction fail. A failed transaction
# changes nothing, so it is safe to try again.
edactl_apply() {
    local message=$1 directory=$2 output reason attempt
    for attempt in $(seq 30); do
        if output=$(edactl apply --commit-message "${message}" -f "${directory}" 2>&1); then
            # one line per file instead of one per resource
            echo "${output}" | grep -v -- '- GVK: ' | sed "s|${directory}/||" | indent_out
            return 0
        fi
        reason=$(echo "${output}" | grep -E 'Caused by: .+' | tail -n1 | sed -E 's/.*Caused by: //' || true)
        echo "Attempt ${attempt} failed, trying again in 10s: ${reason:-$(echo "${output}" | tail -n1)}" | cut -c1-250 | indent_out
        sleep 10
    done
    echo "${output}" | indent_out
    return 1
}

# EDA is installed either with its digital twin (CX), which simulates the
# nodes of a topology, or for nodes that exist, such as the ones of containerlab.
if [ "$(kubectl -n "${CORE_NS}" get engineconfig engine-config -o jsonpath='{.spec.simulate}')" = true ]; then
    VARIANT=cx
else
    VARIANT=clab
fi

if [ -z "${EDA_URL}" ]; then
    echo "EDA_URL is not set: Grafana works under any address of EDA, but the links that it" | indent_out
    echo "shares have no address in them." | indent_out
fi

# --- namespace -----------------------------------------------------------------

step "Creating the ${LAB_NS} namespace"
if output=$(edactl namespace bootstrap create --from-namespace eda "${LAB_NS}" 2>&1); then
    echo "${output}" | indent_out
elif kubectl get namespace "${LAB_NS}" >/dev/null 2>&1; then
    echo "The namespace exists already." | indent_out
else
    echo "${output}" | indent_out
    fail "the namespace could not be created. The lab needs EDA 26.8.2 or later."
fi

# --- fabric --------------------------------------------------------------------

if [ "${VARIANT}" = cx ]; then
    step "Creating the fabric in the digital twin of EDA (CX)"
    profiles=nodeprofiles.core.eda.nokia.com
    if ! kubectl -n "${LAB_NS}" get "${profiles}" "${CX_NODE_PROFILE}" >/dev/null 2>&1; then
        echo "Node profiles of SR Linux in the ${LAB_NS} namespace:" | indent_out
        kubectl -n "${LAB_NS}" get "${profiles}" -o name | sed 's|.*/||' | grep '^srlinux' | indent_out | indent_out || true
        fail "the node profile ${CX_NODE_PROFILE} is missing. It comes with the EDA playground 26.8.2 and later:
       https://github.com/nokia-eda/kpt/tree/v26.8.2/eda-kpt-playground/${CX_NODE_PROFILE}"
    fi

    topology=$(kubectl create -o name -f cx/topology/lab-topo.yaml)
    echo "${topology} created" | indent_out
    if ! kubectl -n "${LAB_NS}" wait --for=jsonpath='{.status.result}'=Success "${topology}" --timeout=300s 2>&1 | indent_out; then
        result=$(kubectl -n "${LAB_NS}" get "${topology}" -o jsonpath='{.status.result}: {.status.message}' 2>/dev/null || true)
        fail "the topology was not deployed. ${result}"
    fi

    step "Waiting for EDA to be in sync with the switches"
    kubectl -n "${LAB_NS}" wait --for=jsonpath='{.status.node-state}'=Synced toponodes --all --timeout=300s | indent_out

    step "Configuring the servers"
    bash cx/topology/configure-servers.sh | indent_out
else
    step "No digital twin (CX) in this EDA: the fabric runs in containerlab"
    if ! command -v uv >/dev/null 2>&1; then
        echo "Installing uv" | indent_out
        curl -LsSf https://astral.sh/uv/install.sh | sh 2>&1 | indent_out
        export PATH="${HOME}/.local/bin:${PATH}"
    fi
    # clab-connector hands the containerlab topology to EDA, see clab/README.md.
    uv tool install git+https://github.com/eda-labs/clab-connector.git 2>&1 | indent_out
    uv tool upgrade clab-connector 2>&1 | indent_out
fi

# --- telemetry stack -----------------------------------------------------------

step "Installing the telemetry stack"
helm_args=(--set "eda_url=${EDA_URL}")
proxy=${https_proxy:-${HTTPS_PROXY:-}}
if [ -n "${proxy}" ]; then
    echo "Grafana downloads its plugins through the proxy ${proxy}" | indent_out
    helm_args+=(--set "https_proxy=${proxy}" --set 'no_proxy=localhost\,127.0.0.1\,.local\,.internal\,.svc')
fi
helm upgrade --install telemetry-stack charts/telemetry-stack -n "${LAB_NS}" "${helm_args[@]}" | indent_out

step "Waiting for Alloy, the syslog collector"
echo "The first deployment downloads the container images, which takes a few minutes." | indent_out
kubectl -n "${LAB_NS}" rollout status deployment/alloy --timeout=600s | indent_out

cp -r manifests "${RENDERED}/manifests"

# The switches send their syslog to an address of Alloy: their management
# network resolves no names of the cluster.
if [ "${VARIANT}" = cx ]; then
    # The simulated switches run in the cluster.
    alloy_ip=$(kubectl -n "${LAB_NS}" get service alloy -o jsonpath='{.spec.clusterIP}')
    sed -i "s|__ALLOY_ADDRESS__|${alloy_ip}|" "${RENDERED}/manifests/common/0026_syslog.yaml"
    echo "The switches send their syslog to ${alloy_ip}, the cluster address of Alloy." | indent_out
else
    # The switches run outside of the cluster and reach Alloy through its
    # load balancer.
    alloy_ip=""
    for _ in $(seq 60); do
        alloy_ip=$(kubectl -n "${LAB_NS}" get service alloy -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true)
        if [ -n "${alloy_ip}" ]; then
            break
        fi
        sleep 5
    done
    if [ -z "${alloy_ip}" ]; then
        fail "the alloy service got no address from the load balancer of the cluster, see 'kubectl -n ${LAB_NS} describe service alloy'."
    fi
    lb_prefix=${K8S_LB_PREFIX:-${alloy_ip}/32}
    if ! [[ "${lb_prefix}" =~ ^[0-9]+(\.[0-9]+){3}/[0-9]+$ ]]; then
        fail "K8S_LB_PREFIX is not an IPv4 prefix such as 172.18.255.0/24: ${lb_prefix}"
    fi
    sed -i "s|__ALLOY_ADDRESS__|${alloy_ip}|" "${RENDERED}/manifests/common/0026_syslog.yaml"
    sed -i "s|__K8S_LB_PREFIX__|${lb_prefix}|" "${RENDERED}/manifests/clab/0008_mgmt_route_to_k8s.yaml"
    echo "The switches send their syslog to ${alloy_ip} and route ${lb_prefix} to the containerlab host." | indent_out

    # Address of the EDA API for clab-connector, see clab/README.md.
    eda_api=$(uv run ./scripts/get_eda_api.py)
    if [ -z "${eda_api}" ]; then
        fail "the address of the EDA API was not found in the engine-config of EDA."
    fi
    echo "${eda_api}" >.eda_api_address
fi

# --- EDA apps and resources ------------------------------------------------------

step "Installing the Prometheus and Kafka exporter apps of EDA"
install=$(kubectl create -o name -f manifests/0000_apps.yaml)
echo "${install} created" | indent_out
kubectl -n "${CORE_NS}" wait --for=jsonpath='{.status.result}'=Completed "${install}" --timeout=300s | indent_out

step "Creating the EDA resources"
toolbox_dir=/tmp/eda-telemetry-lab
kubectl -n "${CORE_NS}" exec "${TOOLBOX_POD}" -- bash -c "rm -rf ${toolbox_dir} && mkdir -p ${toolbox_dir}"
kubectl -n "${CORE_NS}" cp "${RENDERED}/manifests" "${TOOLBOX_POD}:${toolbox_dir}/manifests"
if ! edactl_apply "eda-telemetry-lab: exports, fabric and virtual networks" "${toolbox_dir}/manifests/common"; then
    fail "EDA did not accept the resources of manifests/common."
fi
if [ "${VARIANT}" = clab ]; then
    if ! edactl_apply "eda-telemetry-lab: server links of the containerlab topology" "${toolbox_dir}/manifests/clab"; then
        fail "EDA did not accept the resources of manifests/clab."
    fi
fi

# --- control panel ---------------------------------------------------------------

step "Deploying the control panel"
# The web server of the page passes requests on to the switches and to the
# traffic agents of the servers, at their management addresses.
node_address() {
    local node=$1 address
    if [ "${VARIANT}" != cx ]; then
        # the mgmt-ipv4 of the node in the containerlab topology
        address=$(awk -v node="${node}:" '$1 == node {found = 1} found && $1 == "mgmt-ipv4:" {print $2; exit}' "${CLAB_TOPOLOGY}")
    elif [[ "${node}" == server* ]]; then
        address=$(kubectl -n "${CORE_NS}" get pods -l "cx-node-namespace=${LAB_NS},cx-pod-name=${node}" \
            -o jsonpath='{.items[0].status.podIP}' 2>/dev/null || true)
    else
        address=$(kubectl -n "${LAB_NS}" get targetnode "${node}" -o jsonpath='{.spec.address}')
    fi
    if [ -z "${address}" ]; then
        fail "no management address found for ${node}."
    fi
    echo "${address}"
}
mkdir "${RENDERED}/page" "${RENDERED}/nginx"
cp configs/control-panel/page/* "${RENDERED}/page"
cp configs/control-panel/nginx.conf "${RENDERED}/nginx/control-panel.conf"
{
    echo "# Written by init.sh: where the control panel finds the switches and the servers."
    echo "map \$switch \$switch_address {"
    for node in ${SWITCHES}; do
        address=$(node_address "${node}")
        echo "    ${node} ${address};"
    done
    echo "}"
    echo "map \$server \$server_address {"
    for node in ${SERVERS}; do
        address=$(node_address "${node}")
        echo "    ${node} ${address};"
    done
    echo "}"
} >"${RENDERED}/nginx/addresses.conf"
# The flows that the page lists are the ones of traffic.sh.
bash traffic.sh flows | awk '
    BEGIN { print "[" }
    {
        printf "%s  {\"group\": \"%s\", \"service\": \"%s\", \"client\": \"%s\", \"server\": \"%s\", \"address\": \"%s\", \"port\": %s}", \
            (NR > 1 ? ",\n" : ""), $1, $2, $3, $4, $5, $6
    }
    END { print "\n]" }' >"${RENDERED}/page/flows.json"
for configmap in control-panel:page control-panel-nginx:nginx; do
    kubectl -n "${LAB_NS}" create configmap "${configmap%%:*}" --dry-run=client -o yaml \
        --from-file="${RENDERED}/${configmap##*:}" |
        kubectl apply -f - | indent_out
done
# Earlier versions of the lab ran the control panel as a single pod.
kubectl -n "${LAB_NS}" delete --ignore-not-found \
    pod/control-panel configmap/control-panel-index-html configmap/control-panel-nginx-conf | indent_out
kubectl apply -f manifests/control-panel.yaml | indent_out
# Pick up a changed page.
kubectl -n "${LAB_NS}" rollout restart deployment/control-panel | indent_out

# --- done ------------------------------------------------------------------------

step "Waiting for Prometheus, Loki, Grafana and the control panel"
for deployment in prometheus loki grafana control-panel; do
    kubectl -n "${LAB_NS}" rollout status "deployment/${deployment}" --timeout=600s | indent_out
done

url=${EDA_URL:-https://<address of EDA>}
echo
step "The lab is deployed"
cat <<EOF
    Grafana        ${url}/core/httpproxy/v1/grafana/d/eda-telemetry
    Prometheus     ${url}/core/httpproxy/v1/prometheus/query
    Control panel  ${url}/core/httpproxy/v1/control-panel/
EOF
if [ "${VARIANT}" = clab ]; then
    echo
    step "Next: deploy the fabric with containerlab and hand it to EDA"
    cat <<EOF
    containerlab deploy -t ${CLAB_TOPOLOGY}
    clab-connector integrate \\
        --topology-data clab-eda-st/topology-data.json \\
        --eda-url https://${eda_api} \\
        --namespace ${LAB_NS} \\
        --skip-edge-intfs
EOF
fi
cat <<EOF

    Start the traffic with ./traffic.sh start, then try the scenarios of
    ./scenario.sh. Remove the lab with ./destroy.sh.
EOF
