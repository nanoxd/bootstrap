"""Keep desktop Macs available while their displays sleep."""

import json
import subprocess
import sys

DESKTOPS = {"Mac mini", "Mac Studio", "Mac Pro", "iMac", "iMac Pro"}
SETTINGS = {"sleep": "0", "displaysleep": "10", "autorestart": "1", "womp": "1"}


def read(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise ValueError(f"{args[0]} exited {result.returncode}")
    return result.stdout


def differences():
    values = {}
    ac = False
    for line in read("pmset", "-g", "custom").splitlines():
        if line.endswith(":"):
            ac = line.strip() == "AC Power:"
        elif ac and line.split():
            key, value = line.rsplit(None, 1)
            values[key.strip()] = value
    if not SETTINGS.keys() <= values.keys():
        raise ValueError("Incomplete AC power settings")
    return [f"{k}={values[k]} (expected {v})" for k, v in SETTINGS.items() if values[k] != v]


def check(apply=False):
    hardware = json.loads(read("system_profiler", "SPHardwareDataType", "-json"))
    model = hardware["SPHardwareDataType"][0]["machine_name"]
    if model not in DESKTOPS:
        print(f"Desktop power: skipped ({model})")
        return
    drift = differences()
    if apply and drift:
        args = [item for pair in SETTINGS.items() for item in pair]
        subprocess.run(["sudo", "/usr/bin/pmset", "-c", *args], check=True)
        drift = differences()
        if drift:
            raise ValueError("Desktop power settings did not persist: " + ", ".join(drift))
    print("Desktop power: " + (", ".join(drift) or "settings match"))


if __name__ == "__main__":
    check(apply=sys.argv[1:] == ["install"])
