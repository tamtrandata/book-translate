"""Run the web app for a manual or browser-driven journey against the local stand-in provider.

usage: journey_ui.py <home-dir> [port]
The provider is the stand-in server of tests/standin.py (pseudo-Vietnamese output): this exercises
the pages, jobs, review and export through the real BabelDOC engine, not translation quality.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
from standin import StandIn  # noqa: E402

home = Path(sys.argv[1]).resolve()
port = int(sys.argv[2]) if len(sys.argv) > 2 else 8791
home.mkdir(parents=True, exist_ok=True)
os.environ["BOOKTRANS_HOME"] = str(home)

from booktrans.web.server import App, LocalServer  # noqa: E402

with StandIn() as s:
    s.keep_words = {"Alice", "ALICE", "Rabbit", "Duchess"}
    s.valid_key = "good-key"
    s.models = {"data": [
        {"id": "vendor/alpha", "name": "Alpha", "context_length": 32000, "pricing": {"prompt": "0.0000008", "completion": "0.0000016"}},
        {"id": "other/beta-thinking", "name": "Beta", "context_length": 64000, "pricing": {"prompt": "0.000004", "completion": "0.000012"},
         "supported_parameters": ["reasoning"]}]}
    s.models_fail = 1  # the first model-list read fails, to see its message in the page
    os.environ.update(BOOKTRANS_DEEPSEEK_URL=s.url, BOOKTRANS_OPENROUTER_URL=s.url)
    server = LocalServer(App(), port)
    print(f"serving {server.url} (provider stand-in at {s.url})", flush=True)
    server.serve_forever()
