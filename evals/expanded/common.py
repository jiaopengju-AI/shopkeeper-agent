import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
RESULTS = REPO / "evals" / "results" / "expanded"
sys.path.insert(0, str(REPO))
os.environ.update(
    HF_HUB_OFFLINE="1",
    TRANSFORMERS_OFFLINE="1",
    LANGCHAIN_TRACING_V2="false",
    LANGSMITH_TRACING="false",
)
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex


def local_only(connect):
    def checked(sock, address):
        # Windows asyncio uses a loopback socket pair.
        if isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}:
            return connect(sock, address)
        raise OSError("External connections are disabled during the offline evaluation")

    return checked


socket.socket.connect = local_only(_connect)
socket.socket.connect_ex = local_only(_connect_ex)


def read(name):
    path = ROOT / name
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def save(name, rows):
    RESULTS.mkdir(parents=True, exist_ok=True)
    with (RESULTS / name).open("w", encoding="utf8", newline="\n") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
