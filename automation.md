# Automation — Manual Test Guide

How to manually run and verify `netmiko-automation/` and `ansible-automation/`
against the live GNS3 topology. Covers Section 4.1/4.2 of the project spec:
routers + SNMP (Netmiko), switches (Ansible), and the rollback playbook.

Both projects live inside the **VM-AUTO-1** node, at `/root/netmiko-automation`
and `/root/ansible-automation`. They're pulled from
<https://github.com/pasindu-janith/campus-automation> (see that repo's own
README for the clone/update procedure).

---

## 1. Prerequisites

- GNS3 project open and all nodes started (allow ~2-3 minutes after opening
  for IOS boot).
- A shell on VM-AUTO-1. Simplest: right-click the **VM-AUTO-1** node in the
  GNS3 topology → **Console** — this opens a terminal directly inside the
  container, no extra steps needed.
  (Alternative, useful for remote/scripted access: `ssh gns3@<gns3-vm-host>`
  then `docker exec -it GNS3.VM-AUTO-1.<uuid> bash` — find the exact
  container name with `docker ps --filter name=VM-AUTO-1`.)
- Credentials: device login is `admin` / `cisco` (enable secret also `cisco`)
  for every router and switch.

Quick reachability check before testing anything:

```bash
ansible -i /root/ansible-automation/inventory/hosts.yml switches -m ping
```

All 7 switches should return `SUCCESS`. If any don't, the topology probably
hasn't finished booting yet — wait and retry before running the scripts.

---

## 2. Netmiko — routers + SNMP

```bash
cd /root/netmiko-automation
export NET_USER=admin NET_PASS=cisco NET_SECRET=cisco

python3 scripts/configure_snmp.py       # all 12 devices
python3 scripts/configure_routers.py    # R-CORE-1, R-CORE-2, R-EDGE only
```

**Expect:** every line ends `SUCCESS`, and most/all per-item log lines say
`already configured/present - skipping` (this is idempotency working, not a
sign nothing happened — it means the device already matches desired state).
Full output is also written to `netmiko-automation/logs/<script>_<timestamp>.log`.

**If a device fails:** this platform's dynamips/IOSv routers occasionally hit
a Netmiko read-timeout under load (`Pattern not detected ... in output`).
Just re-run the same script — it's idempotent, so anything that already
succeeded is skipped and only the failed device gets retried.

**Idempotency check:** run the same script a second time immediately after.
Every device should now report `Nothing to change` (routers) or `SNMP
already at desired state` (all devices) — zero commands pushed.

---

## 3. Ansible — switches

```bash
cd /root/ansible-automation
export ANSIBLE_NET_USER=admin ANSIBLE_NET_PASS=cisco
```

**Note the different env var names** — Ansible reads `ANSIBLE_NET_USER`/
`ANSIBLE_NET_PASS` (from `inventory/group_vars/all.yml`), not `NET_USER`/
`NET_PASS` like the Netmiko scripts. Using the wrong pair fails every host
with `Failed to authenticate`.

```bash
ansible-playbook site.yml --check --diff   # preview only, no changes made
ansible-playbook site.yml                  # apply
```

`site.yml` runs `vlans` → `trunking` → `access_ports` → `stp` in that order,
then saves running-config to startup-config on every switch (so config
survives a GNS3 node restart).

**Idempotency check:** run `--check --diff` again right after applying.
Every VLAN/trunk/access-port/STP line should report `False`/`changed: false`.
The one exception is the final "Save running-config" task, which always
shows `changed` under `--check` by design (`save_when: always`) — that's
expected, not a bug.

---

## 4. Rollback playbook

Located at `playbooks/rollback/rollback.yml`, per the spec's required path.
It does a true two-way reconcile (adds missing config **and** removes
unexpected drift) using IOS's native `configure replace`, plus a separate
VLAN-database reconcile step (VLANs don't live in `show running-config` text
on this platform, so `configure replace` alone can't touch them).

```bash
# One-time / whenever you want a new known-good snapshot:
ansible-playbook backup_baseline.yml

# To test rollback, introduce a deliberate change first, e.g.:
#   (on the device) vlan 999 / name TEST
# then:
ansible-playbook playbooks/rollback/rollback.yml --limit SW-A-DEIE
```

**Expect:** completes in well under the spec's 5-minute SLA (typically
20-35 seconds per switch), and the deliberate change is gone afterward.

**Important — don't chain this with other heavy runs.** `configure replace`
is heavy enough on this platform's emulated switches that running it
back-to-back with other automation (or against multiple switches in quick
succession) has crashed a node during testing (CPU halts pre-boot; recovers
via a qemu `system_reset`, or reload the node from the GNS3 GUI). Test
rollback on its own, one switch at a time, with the topology otherwise idle.

To roll back every switch at once (only do this deliberately, not as a
routine check): `ansible-playbook playbooks/rollback/rollback.yml`.

---

## 5. Cleanup after testing

If you pushed any ad-hoc test config to a device (like the VLAN 999 example
above) and don't want it lingering:

```bash
# on the device
configure terminal
no vlan 999
end
write memory
```

Keep `netmiko-automation/logs/*.log` and `ansible-automation/backups/*.cfg`
— the logs are real execution evidence for the report appendix, and the
backups are required for the rollback playbook to work at all.
