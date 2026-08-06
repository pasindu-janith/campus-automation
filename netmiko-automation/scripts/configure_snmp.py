#!/usr/bin/env python3
"""
configure_snmp.py

Pushes SNMPv2c community-string and trap-destination configuration to
every device (routers + switches) so VM-ZABBIX can monitor them,
per Section 5.1 of the project spec.

All parameters come from inventory/devices.yaml and
inventory/snmp_config.yaml.

Usage:
    export NET_USER=admin NET_PASS=cisco NET_SECRET=cisco
    python3 configure_snmp.py
"""

import os   # path joins for the inventory directory
import sys  # sys.path patch below, sys.exit() on partial failure

sys.path.insert(0, os.path.dirname(__file__))  # so "import common" works run from any cwd
from common import connect, get_credentials, load_yaml, push_config, setup_logging  # noqa: E402

INVENTORY_DIR = os.path.join(os.path.dirname(__file__), "..", "inventory")  # ../inventory


def build_snmp_commands(conn, snmp: dict, logger, hostname: str, is_router: bool) -> list:
    """Return the SNMP config commands for one device, skipping any
    piece that's already configured. The community's ACL binding
    differs by device role - see the ACL note in inventory/snmp_config.yaml."""
    current = conn.send_command("show run | include snmp-server")  # every snmp-server line on this device
    cmds = []

    if is_router:
        acl_name = snmp["router_acl_name"]
        # --- routers: dedicated standard ACL, created here if missing ---
        acl_check = conn.send_command(f"show run | section ip access-list standard {acl_name}")
        if acl_name in acl_check:
            logger.info("[%s] SNMP ACL already present - skipping", hostname)
        else:
            cmds += [
                f"ip access-list standard {acl_name}",
                f"permit {snmp['router_permit_source']}",  # bare host IP -> implicit /32 in a standard ACL
                "deny any log",                             # explicit, logged deny for anything else
                "exit",
            ]
    else:
        acl_name = snmp["switch_acl_name"]
        # --- switches: reuse the existing extended ACL_MGMT_ACCESS, never create it here -
        # its SSH-permit rules are the vty ACL's business, not SNMP's (see snmp_config.yaml) ---
        acl_check = conn.send_command(f"show run | section ip access-list extended {acl_name}")
        if acl_name in acl_check:
            logger.info("[%s] SNMP ACL (%s) already present - skipping", hostname, acl_name)
        else:
            logger.warning(
                "[%s] %s not found - not creating it here (out of scope for SNMP config); "
                "provision the management ACL first, then re-run", hostname, acl_name
            )

    # --- read-only community string, bound to the ACL above ---
    community_line = f"snmp-server community {snmp['community']} RO {acl_name}"
    if community_line in current:
        logger.info("[%s] SNMP RO community already configured - skipping", hostname)
    else:
        cmds.append(community_line)

    # --- trap destination: Zabbix host + trap community (Section 4.1 requirement) ---
    trap_line = f"snmp-server host {snmp['zabbix_server_ip']} version 2c {snmp['trap_community']}"
    if trap_line in current:
        logger.info("[%s] SNMP trap host already configured - skipping", hostname)
    else:
        cmds.append(trap_line)

    if "snmp-server enable traps" not in current:
        cmds.append("snmp-server enable traps")  # global switch that turns trap generation on

    # --- location / contact strings (cosmetic, but part of a complete SNMP profile) ---
    loc_line = f"snmp-server location {snmp['location']}"
    if loc_line not in current:
        cmds.append(loc_line)

    contact_line = f"snmp-server contact {snmp['contact']}"
    if contact_line not in current:
        cmds.append(contact_line)

    return cmds


def main():
    logger = setup_logging("configure_snmp")
    creds = get_credentials()  # raises EnvironmentError with a clear message if unset

    devices_cfg = load_yaml(os.path.join(INVENTORY_DIR, "devices.yaml"))
    devices = devices_cfg["all_devices"]  # all 12 devices, not just routers
    router_hostnames = {r["hostname"] for r in devices_cfg["routers"]}  # to pick the right ACL per device
    snmp_cfg = load_yaml(os.path.join(INVENTORY_DIR, "snmp_config.yaml"))  # single shared SNMP profile

    results = {}
    for device in devices:
        hostname = device["hostname"]
        conn = connect(device, creds, logger)  # returns None on auth/timeout/unexpected failure
        if conn is None:
            results[hostname] = False  # already logged inside connect()
            continue
        try:
            is_router = hostname in router_hostnames
            cmds = build_snmp_commands(conn, snmp_cfg, logger, hostname, is_router)
            if not cmds:
                logger.info("[%s] SNMP already at desired state", hostname)
                results[hostname] = True
            else:
                results[hostname] = push_config(conn, cmds, hostname, logger)
        finally:
            conn.disconnect()  # always close the SSH session, even if push_config raised

    logger.info("=== Run summary ===")
    for hostname, ok in results.items():
        logger.info("%s: %s", hostname, "SUCCESS" if ok else "FAILED")

    if not all(results.values()):
        sys.exit(1)  # non-zero exit so CI/shell scripts can detect a partial failure


if __name__ == "__main__":
    main()
