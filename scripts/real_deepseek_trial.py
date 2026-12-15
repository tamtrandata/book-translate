"""Real DeepSeek check: translate three Alice paragraphs with both models and write a transcript.
Reads the key from DEEPSEEK_API_KEY (injected by the host); prints no key."""
import json
import sys
from pathlib import Path

sys.path.insert(0, "tests")
from alice_text import P1, P2, NUMBERS  # noqa: E402
from booktrans.languages import parse_pair  # noqa: E402
from booktrans.providers import DeepSeekProvider  # noqa: E402
from booktrans.trial import run_trial, write_report  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
paras = [P1, P2, NUMBERS]
cols = run_trial(paras, [DeepSeekProvider("deepseek-flash"), DeepSeekProvider("deepseek-v4-pro")],
                 parse_pair("en-vi"), out, genre="children")
write_report(paras, cols, out / "trial.html")
for c in cols:
    print(c.model, f"${c.cost_usd:.5f}", "flagged", c.flagged, "error", c.error)
    for t in c.translations:
        print("  ", t[:140])
