"""Shorten the sandbox ownership claim in a disposable hosted operator template.

A lane that restarts the Gateway and then deletes a chat waits for the new
process to claim the old one's sandbox, which takes the claim's lifetime (120 s
as shipped) and then a maintenance scan. The case reads its wait budget from the
running Gateway, so it follows this value. ``type: redis`` is the store the
bundle already infers from its stream bridge; a section given without a type
would select the in-memory store instead.
"""

import argparse
from pathlib import Path

import yaml

# 20 s, renewed every 5 s: a live owner still has to miss three renewals to lose its claim.
CLAIM = {"type": "redis", "renewal_interval_seconds": 5, "ttl_multiplier": 4}


def shorten(path: Path) -> None:
    contents = yaml.safe_load(path.read_text(encoding="utf-8"))
    contents["sandbox"]["ownership"] = dict(CLAIM)
    path.write_text(yaml.safe_dump(contents, allow_unicode=True, sort_keys=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    shorten(parser.parse_args().config)
