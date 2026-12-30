import argparse
import logging
from pathlib import Path

import uvicorn

from . import Settings, app_for, load


def memory_mib() -> int:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--minimum-mib", type=int, required=True)
    parser.add_argument("--enabled", choices=("on", "off"), required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    settings = Settings(args.root, args.model, args.minimum_mib, args.enabled == "on")
    state, encode = load(settings, memory_mib())
    logging.info("Local embeddings state %s", state)
    uvicorn.run(app_for(settings, state, encode), host="0.0.0.0", port=8080, access_log=False, log_level="critical", proxy_headers=False, ws="none", limit_concurrency=32)


if __name__ == "__main__":
    main()
