#!/bin/bash
# Removes the lab from the EDA of the current Kubernetes context: the
# containerlab topology when it runs on this host, the resources of the lab in
# the namespace of EDA itself and the eda-telemetry namespace with all that is
# in it: the fabric, the virtual networks, the telemetry stack and, in the CX
# variant, the simulated switches and servers.
#
# The Prometheus and Kafka exporter apps of EDA stay installed.
#
# usage: ./destroy.sh

set -euo pipefail
cd "$(dirname "$0")"
. scripts/common.sh

CLAB_TOPOLOGY=eda-st.clab.yaml

GREEN="\033[0;32m"
RESET="\033[0m"
step() { echo -e "${GREEN}--> $*${RESET}"; }
indent_out() { sed 's/^/    /'; }

# An EDA with its digital twin (CX) simulates the fabric itself: a containerlab
# topology on this host then belongs to another EDA and stays.
simulate=$(kubectl -n "${CORE_NS}" get engineconfig engine-config -o jsonpath='{.spec.simulate}' 2>/dev/null || true)
if [ "${simulate}" != true ] && command -v containerlab >/dev/null 2>&1 &&
    $DOCKER ps -a --format '{{.Names}}' 2>/dev/null | grep -q "^${CLAB_PREFIX}-"; then
    step "Destroying the containerlab topology"
    containerlab destroy -t "${CLAB_TOPOLOGY}" --cleanup 2>&1 | indent_out
fi
if [ "${simulate}" != true ]; then
    rm -f .eda_api_address
fi

# Exports and proxies are read from the namespace of EDA itself and would
# stay behind there.
step "Removing the exports and proxies of the lab from the ${CORE_NS} namespace"
removed=$(kubectl delete --ignore-not-found -o name \
    -f manifests/common/0020_prom_exporters.yaml \
    -f manifests/common/0050_http_proxy.yaml \
    -f manifests/control-panel.yaml | grep -c "\.eda\.nokia\.com/" || true)
echo "${removed} removed" | indent_out

if kubectl get namespace "${LAB_NS}" >/dev/null 2>&1; then
    step "Removing the ${LAB_NS} namespace"
    toolbox=$(kubectl -n "${CORE_NS}" get pods -l eda.nokia.com/app=eda-toolbox -o jsonpath='{.items[0].metadata.name}')
    kubectl -n "${CORE_NS}" exec "${toolbox}" -- edactl delete namespace "${LAB_NS}" 2>&1 | indent_out
    kubectl wait --for=delete namespace "${LAB_NS}" --timeout=300s 2>&1 | indent_out
fi

step "The lab is removed"
