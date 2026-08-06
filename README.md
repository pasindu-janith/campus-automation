# campus-automation
Network automation using Ansible and Netmiko library to EFAC-UoR Campus Network

## Layout

- `netmiko-automation/` — Python + Netmiko scripts that configure the routers (R-CORE-1, R-CORE-2, R-EDGE) and push SNMPv2c config to all 12 devices. See its own [README](netmiko-automation/README.md).
- `ansible-automation/` — Ansible playbooks/roles that configure the distribution and access switches (VLANs, trunking, access ports, STP). See its own [README](ansible-automation/README.md).

## On VM-AUTO-1

```bash
git clone https://github.com/pasindu-janith/campus-automation.git
```

Then follow the "Before you run this" section in each subdirectory's README for credentials and dependencies.
