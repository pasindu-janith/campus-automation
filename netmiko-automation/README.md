# Netmiko Automation - R-CORE-1, R-CORE-2, R-EDGE, and SNMP

## Layout
```
netmiko-automation/
├── inventory/
│   ├── devices.yaml         # SSH connection details (hostnames/IPs)
│   ├── router_config.yaml   # Desired-state config for R-CORE-1 / R-CORE-2 / R-EDGE
│   └── snmp_config.yaml     # SNMPv2c settings pushed to all devices
├── scripts/
│   ├── common.py             # shared logging / connection / idempotency helpers
│   ├── configure_routers.py  # interfaces, OSPF, NAT, mgmt ACL on routers
│   └── configure_snmp.py     # SNMP push to routers + switches
├── logs/                     # timestamped run logs (auto-created)
└── requirements.txt
```

## Before you run this

1. **Edit `inventory/devices.yaml`** so the `mgmt_ip` values match the
   VLAN 99 addresses you actually assigned during baseline configuration.
   The values already in the file are the live addresses for this
   project's topology (verified against `config-files/*.md`), so you
   only need to change them if you re-address VLAN 99.
2. **Edit `inventory/router_config.yaml`** so the interface names
   (`GigabitEthernet1/0`, etc.) match how R-CORE-1, R-CORE-2 and R-EDGE are
   actually cabled in your GNS3 project. The IP addressing follows the
   plan in your design report - adjust if yours differs.
3. **Edit `inventory/snmp_config.yaml`** with your VM-ZABBIX management IP.
4. Install dependencies:
   ```bash
   python3 -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   ```
5. Set credentials as environment variables (never hardcode them):
   ```bash
   export NET_USER=admin
   export NET_PASS=cisco
   export NET_SECRET=cisco
   ```

## Running

```bash
cd netmiko-automation

# One-time setup
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Credentials (every session)
export NET_USER=admin
export NET_PASS=cisco
export NET_SECRET=cisco

# Run
python3 scripts/configure_routers.py     # interfaces, OSPF, NAT, mgmt ACL
python3 scripts/configure_snmp.py        # SNMPv2c on routers + switches

# Idempotency proof — run again, should log "already at desired state" for everything
python3 scripts/configure_routers.py
python3 scripts/configure_snmp.py

# Check the log
ls -la logs/
cat logs/configure_routers_*.log
```

Each run writes a timestamped log to `logs/`, e.g.
`logs/configure_routers_20260801_143210.log`.

## Idempotency

Before pushing any block of configuration, each script reads the
device's current running-config (`show run | section ...`) and skips
commands that are already present. Re-running either script against an
already-configured device should report "already at desired state" for
every item and push nothing new - take a screenshot of this for your
report/demo (Section 7.1 "Idempotency test").

## Rollback

Before running against real devices, take a GNS3 snapshot of the whole
project. If a script run goes wrong, restore that snapshot rather than
trying to manually undo commands (this matches the MOP rollback
procedure required in Section 9).
