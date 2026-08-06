# Ansible Automation - Distribution & Access Switches

## Layout
```
ansible-automation/
├── ansible.cfg
├── requirements.yml            # collections: cisco.ios, ansible.netcommon
├── inventory/
│   ├── hosts.yml                # distribution + access groups
│   ├── group_vars/
│   │   ├── all.yml               # connection vars, shared VLAN scheme
│   │   ├── distribution.yml
│   │   └── access.yml
│   └── host_vars/                # per-switch VLAN/port/STP overrides
├── roles/
│   ├── vlans/tasks/main.yml
│   ├── trunking/tasks/main.yml
│   ├── access_ports/tasks/main.yml
│   └── stp/tasks/main.yml
├── site.yml                      # orchestrates all 4 roles in order
├── backup_baseline.yml           # snapshot configs before first change
├── backups/                      # golden baseline configs (per host)
└── playbooks/rollback/rollback.yml
```

## Before you run this

1. Install collections:
   ```bash
   ansible-galaxy collection install -r requirements.yml
   ```
2. Edit `inventory/hosts.yml` with your actual VLAN 99 management IPs.
3. Edit `inventory/host_vars/*.yml` so `trunk_interfaces` and
   `access_ports` match how each switch is actually cabled in GNS3, and
   adjust VPC-facing port numbers as needed.
4. Set credentials as environment variables:
   ```bash
   export ANSIBLE_NET_USER=admin
   export ANSIBLE_NET_PASS=cisco
   ```

## Running

```bash
# 1. Verify connectivity
ansible all -m ping

# 2. Capture a golden baseline BEFORE the first configuration change
ansible-playbook backup_baseline.yml

# 3. Apply the full configuration
ansible-playbook site.yml

# 4. Prove idempotency - this must report changed=0 for every host
ansible-playbook site.yml --check --diff
```

## Rollback (must complete within 5 minutes)

```bash
ansible-playbook playbooks/rollback/rollback.yml
# or restore a single device:
ansible-playbook playbooks/rollback/rollback.yml --limit SW-A-DEIE
```

This replaces the device's running-config with the golden baseline
captured earlier and saves it to startup-config.

## Git history

Commit as you go through each role, not as one final dump, e.g.:
```bash
git init
git add inventory/ ansible.cfg requirements.yml
git commit -m "Add inventory and connection variables"
git add roles/vlans
git commit -m "Add VLAN role"
git add roles/trunking
git commit -m "Add trunking role"
git add roles/access_ports
git commit -m "Add access port role"
git add roles/stp
git commit -m "Add STP role"
git add site.yml backup_baseline.yml playbooks/
git commit -m "Add orchestration and rollback playbooks"
```
The assessment rubric explicitly checks for commit history spanning the
project timeline (Section 7.1) - a single large final commit is flagged
as a red flag, so commit incrementally as you build and test each role.
