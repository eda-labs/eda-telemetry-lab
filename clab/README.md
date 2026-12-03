# The lab with containerlab

Where EDA has no digital twin, the fabric of the lab runs in [containerlab](https://containerlab.dev): the switches and servers are containers on your host, and EDA manages the switches as it would manage hardware. Everything else is as in the [README](../README.md): the telemetry stack runs in the Kubernetes cluster of EDA, and the dashboard, `traffic.sh` and `scenario.sh` are the same.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/topology-view-dark.webp">
  <img alt="The lab in the containerlab app" src="../docs/topology-view-light.webp">
</picture>

## Requirements

* **Nokia EDA 26.8.2 or later**, installed with `Simulate=False` ([how](https://docs.eda.dev/26.8/user-guide/containerlab-integration/#installing-eda)) and with a license. The digital twin needs no license, hardware and containerlab nodes do.
* [containerlab](https://containerlab.dev/install/) on a host that the cluster of EDA can reach, with `kubectl` and `helm` for that cluster.
* A load balancer in the cluster, such as MetalLB: the switches send their syslog to an address outside of the cluster network.

## Deploying the lab

1. Deploy the EDA side of the lab. Without a digital twin in EDA, `init.sh` leaves the fabric to containerlab. It installs [clab-connector](https://github.com/eda-labs/clab-connector), and [uv](https://docs.astral.sh/uv/) to run it:

    ```bash
    EDA_URL=https://eda.example.com:9443 ./init.sh
    ```

2. Deploy the switches and servers:

    ```bash
    containerlab deploy -t eda-st.clab.yaml
    ```

3. Hand the topology to EDA. clab-connector creates the switches and the links between them in the `eda-telemetry` namespace, and EDA takes over their configuration. `init.sh` prints this command with the address filled in:

    ```bash
    clab-connector integrate \
        --topology-data clab-eda-st/topology-data.json \
        --eda-url "https://$(cat .eda_api_address)" \
        --namespace eda-telemetry \
        --skip-edge-intfs
    ```

    `--skip-edge-intfs` is needed: the links to the servers are LAGs, which [manifests/clab](../manifests/clab) defines.

The fabric is up a few minutes later: `./scenario.sh status` shows the switches as `Synced` and the fabric as `Up`. Start the traffic with `./traffic.sh start` and open the dashboard, at the address that `init.sh` printed.

`./destroy.sh` removes the lab, the containerlab topology included.

## Accessing the lab

The switches have addresses in the management network of the lab, 10.58.2.0/24:

```bash
ssh admin@clab-eda-st-leaf1          # admin / NokiaSrl1!
docker exec -it clab-eda-st-server1 bash
```

Open [eda-st.clab.yaml](../eda-st.clab.yaml) in the [containerlab app](https://containerlab.app) to see the lab as in the picture above, with live link rates and buttons for the traffic and the scenarios.

## What differs from the digital twin

* The switches run outside of the cluster. `init.sh` points their syslog at the load balancer address of Alloy and adds a [static route](../manifests/clab/0008_mgmt_route_to_k8s.yaml) to it through the containerlab host. Set `K8S_LB_PREFIX` to route a whole prefix instead, such as the address pool of the load balancer.
* The LAGs and links to the servers are EDA resources in [manifests/clab](../manifests/clab). In the digital twin the topology creates them.
* containerlab configures the servers with the scripts in [configs/servers](../configs/servers) when it starts them. The scripts also start the traffic agent that the control panel talks to.
