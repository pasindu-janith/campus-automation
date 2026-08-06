"""
common.py
Shared utilities for the Netmiko automation scripts:
  - timestamped logging setup
  - YAML inventory / config loading
  - credential loading from environment variables (never hardcoded)
  - a thin wrapper around Netmiko ConnectHandler with structured
    error handling, used by both configure_routers.py and configure_snmp.py
"""

import logging                     # stdlib logging: file + console handlers
import os                          # path joins, env var lookups, directory creation
import sys                         # stdout stream for the console log handler
from datetime import datetime      # timestamp for unique per-run log filenames

import yaml                        # PyYAML: parses the inventory/config .yaml files
from netmiko import ConnectHandler  # SSH driver that understands Cisco IOS prompts
from netmiko.exceptions import (
    NetmikoAuthenticationException,  # raised on bad username/password/secret
    NetmikoTimeoutException,         # raised when the device is unreachable
)

# logs/ lives one directory up from scripts/, alongside inventory/
LOG_DIR = os.path.join(os.path.dirname(__file__), "..", "logs")


def setup_logging(script_name: str) -> logging.Logger:
    """Create a timestamped log file for this run and return a logger
    that writes to both the log file and the console."""
    os.makedirs(LOG_DIR, exist_ok=True)  # create logs/ on first run, no-op after that
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")  # e.g. 20260806_143210
    log_path = os.path.join(LOG_DIR, f"{script_name}_{timestamp}.log")  # unique file per run

    logger = logging.getLogger(script_name)  # named logger, one per script
    logger.setLevel(logging.DEBUG)           # capture everything; handlers filter per-output
    logger.handlers.clear()                  # avoid duplicate handlers if this is called twice

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")  # shared line format

    file_handler = logging.FileHandler(log_path)  # writes every record to the log file
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.DEBUG)           # file gets full detail, including debug output

    console_handler = logging.StreamHandler(sys.stdout)  # mirrors records to the terminal
    console_handler.setFormatter(fmt)
    console_handler.setLevel(logging.INFO)               # console only gets info-and-above (less noisy)

    logger.addHandler(file_handler)     # attach both handlers to the logger
    logger.addHandler(console_handler)
    logger.info("Logging initialised -> %s", log_path)  # first line of every run, records the log path
    return logger


def load_yaml(path: str) -> dict:
    """Load a YAML inventory/config file, raising a clear error if missing."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Required config file not found: {path}")  # fail fast with a clear message
    with open(path, "r") as f:
        return yaml.safe_load(f)  # safe_load avoids executing arbitrary YAML tags


def get_credentials() -> dict:
    """Pull SSH credentials from environment variables so nothing
    sensitive is hardcoded in scripts or committed to version control."""
    username = os.environ.get("NET_USER")             # e.g. admin
    password = os.environ.get("NET_PASS")             # SSH login password
    secret = os.environ.get("NET_SECRET", password)   # default enable = login pw if not set separately

    if not username or not password:
        raise EnvironmentError(
            "NET_USER and NET_PASS environment variables must be set "
            "before running this script, e.g.\n"
            "  export NET_USER=admin\n"
            "  export NET_PASS=cisco\n"
            "  export NET_SECRET=cisco"
        )
    return {"username": username, "password": password, "secret": secret}  # bundled for ConnectHandler


def connect(device: dict, creds: dict, logger: logging.Logger):
    """Open a Netmiko SSH session to one device with structured error
    handling. Returns the connection object, or None on failure so the
    caller can skip that device and continue with the rest."""
    params = {
        "device_type": device["device_type"],  # "cisco_ios" for every device in this inventory
        "host": device["mgmt_ip"],              # VLAN 99 management address
        "username": creds["username"],
        "password": creds["password"],
        "secret": creds["secret"],              # enable-mode password
        "fast_cli": False,                      # disables Netmiko's fast-mode timing shortcuts,
                                                 # which are unreliable against dynamips/qemu CPU jitter
    }
    try:
        logger.info("Connecting to %s (%s)...", device["hostname"], device["mgmt_ip"])
        conn = ConnectHandler(**params)  # opens the SSH session and waits for a stable prompt
        conn.enable()                    # enter privileged EXEC (enable) mode
        logger.info("Connected to %s", device["hostname"])
        return conn
    except NetmikoAuthenticationException:
        # wrong username/password/secret - log and move on rather than crash the whole run
        logger.error("Authentication failed for %s (%s)", device["hostname"], device["mgmt_ip"])
    except NetmikoTimeoutException:
        # device unreachable (powered off, wrong IP, ACL blocking SSH, etc.)
        logger.error("Connection timed out for %s (%s) - unreachable?", device["hostname"], device["mgmt_ip"])
    except Exception as exc:  # noqa: BLE001 - log any other unexpected failure
        logger.error("Unexpected error connecting to %s: %s", device["hostname"], exc)
    return None  # signals failure to the caller; callers check for None before proceeding


def push_config(conn, commands: list, hostname: str, logger: logging.Logger) -> bool:
    """Send a config-mode command set with error handling, save the
    running config, and log the device's response."""
    if not commands:
        return True  # nothing to push (device already at desired state) counts as success
    try:
        output = conn.send_config_set(commands)  # enters config mode, sends each line, then exits
        logger.debug("[%s] config output:\n%s", hostname, output)  # full CLI output, file log only
        save_output = conn.save_config()  # "write memory" equivalent - persists across reloads
        logger.debug("[%s] save output:\n%s", hostname, save_output)
        logger.info("[%s] %d config line(s) applied and saved", hostname, len(commands))
        return True
    except Exception as exc:  # noqa: BLE001 - any failure here means the push did not complete cleanly
        logger.error("[%s] failed to push configuration: %s", hostname, exc)
        return False
