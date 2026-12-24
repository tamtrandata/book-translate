"""BabelDocEngine whose worker takes the layout model's answer from a file, so a test decides where the model draws
its regions on a synthetic page (see layout_replay_worker.py for the file's shape)."""
import os
import subprocess
import sys
from pathlib import Path

from booktrans.engine.babeldoc_engine import BabelDocEngine


class ReplayEngine(BabelDocEngine):
    layout: Path

    def _run_worker(self, job_file, errors, progress):
        script = Path(__file__).with_name("layout_replay_worker.py")
        env = {**os.environ, "BOOKTRANS_LAYOUT_REPLAY": str(self.layout)}
        with errors.open("wb") as err:
            return subprocess.run([sys.executable, str(script), str(job_file)], env=env,
                                  stdout=subprocess.DEVNULL, stderr=err).returncode
