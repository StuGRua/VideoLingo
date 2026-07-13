import os
import subprocess


def ping_succeeds(domain):
    """Return only ping status; localized output is deliberately discarded."""
    if os.name == "nt":
        command = ["ping", "-n", "1", "-w", "3000", domain]
    else:
        command = ["ping", "-c", "1", "-W", "3", domain]
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0
