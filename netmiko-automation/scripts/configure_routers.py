#!/usr/bin/env python3
"""
configure_routers.py

Automates R-CORE-1, R-CORE-2, and R-EDGE configuration via Netmiko:
  - interface IP addressing (static, or DHCP on R-EDGE's ISP-facing link)
  - OSPF, configured per-interface ("ip ospf <id> area <n>") to match
    how the live devices are actually built, not via "network" statements
  - NAT overload (PAT) on R-EDGE, restricted to VLAN_DEIE / VLAN_DCEE,
    using a standard numbered ACL as the NAT source-list
  - management-plane ACL restricting SSH (vty) access to VLAN 99
  - static default route + "default-information originate" on R-EDGE,
    so the rest of the OSPF domain learns the internet default route

All device parameters come from inventory/devices.yaml and
inventory/router_config.yaml - nothing device-specific is hardcoded here.

Idempotency: before pushing each block of configuration, the script
reads the device's current running-config and skips commands that are
already present, so re-running the script does not create duplicate
entries (e.g. duplicate ACL lines or repeated "ip address" commands
that would otherwise just reapply harmlessly, but ACL/route-map style
commands are NOT naturally idempotent in IOS, hence the explicit checks).

Usage:
    export NET_USER=admin NET_PASS=cisco NET_SECRET=cisco
    python3 configure_routers.py
"""

import os   # path joins for the inventory directory
import sys  # sys.path patch below, sys.exit() on partial failure

sys.path.insert(0, os.path.dirname(__file__))  # so "import common" works run from any cwd
from common import connect, get_credentials, load_yaml, push_config, setup_logging  # noqa: E402

INVENTORY_DIR = os.path.join(os.path.dirname(__file__), "..", "inventory")  # ../inventory


def build_interface_commands(conn, iface: dict, logger, hostname: str, ospf_process_id) -> list:
    """Return the interface config commands needed to bring this
    interface to its desired IP addressing + OSPF state, skipping any
    piece that's already configured."""
    current = conn.send_command(f"show run interface {iface['name']}")  # this interface's config block only
    cmds = []            # commands to return (empty means "nothing to do")
    entered = False       # tracks whether we've already emitted "interface <name>"

    def enter_interface():
        """Emit the 'interface <name>' line exactly once, on first use."""
        nonlocal entered
        if not entered:
            cmds.append(f"interface {iface['name']}")
            entered = True

    # --- IP addressing: static address, or DHCP for R-EDGE's ISP link ---
    if iface.get("ip") == "dhcp":
        if "ip address dhcp" in current:
            logger.info("[%s] %s already has a DHCP address - skipping", hostname, iface["name"])
        else:
            enter_interface()
            cmds.append(f"description {iface.get('description', '')}")
            cmds.append("ip address dhcp")
    else:
        if iface["ip"] in current:  # cheap substring check: the IP already appears in "show run" output
            logger.info("[%s] %s already has IP %s - skipping", hostname, iface["name"], iface["ip"])
        else:
            enter_interface()
            cmds.append(f"description {iface.get('description', '')}")
            cmds.append(f"ip address {iface['ip']} {iface['mask']}")

    # --- Interface-level OSPF, matching the live "ip ospf <id> area <n>" style ---
    if iface.get("ospf_area") is not None and ospf_process_id is not None:
        ospf_line = f"ip ospf {ospf_process_id} area {iface['ospf_area']}"
        if ospf_line in current:
            logger.info("[%s] %s OSPF area already set - skipping", hostname, iface["name"])
        else:
            enter_interface()
            cmds.append(ospf_line)

    # only emit "no shutdown"/"exit" if we actually opened the interface context above
    if entered:
        if iface.get("no_shutdown", True):
            cmds.append("no shutdown")
        cmds.append("exit")
    return cmds


def build_ospf_commands(conn, ospf: dict, logger, hostname: str) -> list:
    """Instantiate the OSPF process (router-id) and, on R-EDGE, enable
    default-route redistribution. Per-interface area assignment happens
    in build_interface_commands, not here."""
    if not ospf:
        return []
    current = conn.send_command(f"show run | section router ospf {ospf['process_id']}")  # just this process's block
    cmds = []
    entered = False

    if f"router ospf {ospf['process_id']}" in current:
        logger.info("[%s] router ospf %s already exists - skipping router-id", hostname, ospf["process_id"])
    else:
        cmds.append(f"router ospf {ospf['process_id']}")
        cmds.append(f"router-id {ospf['router_id']}")
        entered = True

    if ospf.get("default_information_originate"):  # only set on R-EDGE
        line = "default-information originate"
        if line in current:
            logger.info("[%s] default-information originate already set - skipping", hostname)
        else:
            if not entered:
                cmds.append(f"router ospf {ospf['process_id']}")  # re-enter the context if not already open
                entered = True
            cmds.append(line)

    if entered:
        cmds.append("exit")
    return cmds


def build_nat_commands(conn, nat: dict, logger, hostname: str) -> list:
    """Return NAT overload commands (R-EDGE only): a standard numbered
    ACL as the source-list, ip nat inside/outside + virtual-reassembly
    on the relevant interfaces, and the overload statement itself."""
    if not nat:
        return []
    cmds = []

    # --- NAT source-list: standard numbered ACL, source-address match only ---
    acl_current = conn.send_command(f"show run | include access-list {nat['acl_number']}")
    for net in nat["permit_networks"]:
        line = f"access-list {nat['acl_number']} permit {net['network']} {net['wildcard']}"
        if line in acl_current:
            logger.info("[%s] NAT ACL line for %s already present - skipping", hostname, net["network"])
        else:
            cmds.append(line)  # numbered ACLs are configured directly at global level, no "ip access-list" wrapper

    # log the intentionally-excluded networks for traceability (no config pushed for these -
    # a standard ACL used as a NAT source-list implicitly denies anything not listed)
    for net in nat.get("deny_networks", []):
        logger.info("[%s] %s intentionally excluded from NAT egress (no config pushed)", hostname, net["network"])

    # --- ip nat inside + virtual-reassembly on each inside-facing interface ---
    for inside_if in nat["inside_interfaces"]:
        if_current = conn.send_command(f"show run interface {inside_if}")
        if_cmds = []
        if "ip nat inside" not in if_current:
            if_cmds.append("ip nat inside")
        if "ip virtual-reassembly" not in if_current:
            if_cmds.append("ip virtual-reassembly in")
        if if_cmds:
            cmds += [f"interface {inside_if}"] + if_cmds + ["exit"]
        else:
            logger.info("[%s] %s already configured as NAT inside - skipping", hostname, inside_if)

    # --- ip nat outside + virtual-reassembly on the ISP-facing interface ---
    outside_if = nat["outside_interface"]
    out_current = conn.send_command(f"show run interface {outside_if}")
    out_cmds = []
    if "ip nat outside" not in out_current:
        out_cmds.append("ip nat outside")
    if "ip virtual-reassembly" not in out_current:
        out_cmds.append("ip virtual-reassembly in")
    if out_cmds:
        cmds += [f"interface {outside_if}"] + out_cmds + ["exit"]
    else:
        logger.info("[%s] %s already configured as NAT outside - skipping", hostname, outside_if)

    # --- the overload (PAT) statement itself ---
    overload_current = conn.send_command("show run | include ip nat inside source")
    overload_line = f"ip nat inside source list {nat['acl_number']} interface {outside_if} overload"
    if overload_line in overload_current:
        logger.info("[%s] NAT overload statement already present - skipping", hostname)
    else:
        cmds.append(overload_line)

    return cmds


def build_vty_acl_commands(conn, vty_acl: dict, logger, hostname: str) -> list:
    """Restrict SSH (vty) management access to the mgmt subnets, using
    whatever ACL type (standard/extended) vty_acl['type'] specifies -
    the live ACL_MGMT_ACCESS is extended, matching all four mgmt
    subnets plus an SNMP permit, not a small single-subnet standard ACL."""
    if not vty_acl:
        return []
    acl_type = vty_acl.get("type", "standard")  # "standard" or "extended" - must match how it's stored live
    current = conn.send_command(f"show run | section ip access-list {acl_type} {vty_acl['name']}")
    cmds = []
    if vty_acl["name"] in current:
        logger.info("[%s] vty ACL %s already present - skipping", hostname, vty_acl["name"])
    else:
        cmds.append(f"ip access-list {acl_type} {vty_acl['name']}")
        for rule in vty_acl["rules"]:  # each rule is a full ACL statement body, e.g. "permit tcp ... eq 22"
            cmds.append(rule)
        cmds.append("exit")

    if vty_acl.get("apply_to_vty"):
        vty_current = conn.send_command("show run | section line vty")  # the vty line block
        if vty_acl["name"] in vty_current:
            logger.info("[%s] vty access-class already applied - skipping", hostname)
        else:
            cmds += [
                "line vty 0 4",
                f"access-class {vty_acl['name']} in",
                "transport input ssh",
                "exit",
            ]
    return cmds


def build_static_route_commands(conn, route: dict, logger, hostname: str) -> list:
    """Return the default-route command (R-EDGE only), skipped if already present."""
    if not route:
        return []
    current = conn.send_command("show run | include ip route 0.0.0.0")  # only the default-route lines
    line = f"ip route 0.0.0.0 0.0.0.0 {route['next_hop']}"
    if line in current:
        logger.info("[%s] default route already present - skipping", hostname)
        return []
    return [line]


def configure_device(device: dict, cfg: dict, creds: dict, logger) -> bool:
    """Connect to one device and push every configuration block for it."""
    hostname = device["hostname"]
    conn = connect(device, creds, logger)  # returns None on auth/timeout/unexpected failure
    if conn is None:
        return False  # already logged inside connect(); nothing more to do for this device

    try:
        ospf_process_id = (cfg.get("ospf") or {}).get("process_id")  # needed by build_interface_commands too
        all_cmds = []
        for iface in cfg.get("interfaces", []):
            all_cmds += build_interface_commands(conn, iface, logger, hostname, ospf_process_id)
        all_cmds += build_ospf_commands(conn, cfg.get("ospf"), logger, hostname)
        all_cmds += build_nat_commands(conn, cfg.get("nat"), logger, hostname)
        all_cmds += build_vty_acl_commands(conn, cfg.get("vty_acl"), logger, hostname)
        all_cmds += build_static_route_commands(conn, cfg.get("static_default_route"), logger, hostname)

        if not all_cmds:
            logger.info("[%s] Nothing to change - device already at desired state", hostname)
            return True

        return push_config(conn, all_cmds, hostname, logger)  # sends everything in one config-mode session
    finally:
        conn.disconnect()  # always close the SSH session, even if push_config raised


def main():
    logger = setup_logging("configure_routers")
    creds = get_credentials()  # raises EnvironmentError with a clear message if unset

    devices = load_yaml(os.path.join(INVENTORY_DIR, "devices.yaml"))["routers"]        # R-CORE-1/2 + R-EDGE only
    router_configs = load_yaml(os.path.join(INVENTORY_DIR, "router_config.yaml"))       # desired-state per hostname

    results = {}
    for device in devices:
        cfg = router_configs.get(device["hostname"], {})  # look up this device's desired-state block
        if not cfg:
            logger.warning("No config entry found for %s - skipping", device["hostname"])
            continue
        results[device["hostname"]] = configure_device(device, cfg, creds, logger)

    logger.info("=== Run summary ===")
    for hostname, ok in results.items():
        logger.info("%s: %s", hostname, "SUCCESS" if ok else "FAILED")

    if not all(results.values()):
        sys.exit(1)  # non-zero exit so CI/shell scripts can detect a partial failure


if __name__ == "__main__":
    main()
