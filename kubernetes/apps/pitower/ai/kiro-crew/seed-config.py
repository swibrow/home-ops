import json
import os
import sys
from pathlib import Path


def fill_missing(current, defaults):
    for key, value in defaults.items():
        if isinstance(value, dict) and isinstance(current.get(key), dict):
            fill_missing(current[key], value)
        else:
            current.setdefault(key, value)


defaults, target = map(Path, sys.argv[1:])
config = json.loads(target.read_text()) if target.exists() else {}
fill_missing(config, json.loads(defaults.read_text()))
staged = target.with_suffix(".seed")
staged.write_text(json.dumps(config, indent=2) + "\n")
os.chmod(staged, 0o600)
staged.replace(target)
