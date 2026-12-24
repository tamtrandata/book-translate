"""booktrans' BabelDOC worker with the layout model's answer replayed from a file, so a test decides where the
model draws its regions. The file named by BOOKTRANS_LAYOUT_REPLAY holds {"names": {id: label}, "boxes":
[{"xyxy": [x0, y0, x1, y1], "conf": c, "cls": id}]} in the page's own coordinates (points, origin at the top
left), listed by falling confidence like the real model's answer; every page gets the same boxes."""
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path


def main() -> None:
    import numpy as np
    from babeldoc.docvision.base_doclayout import DocLayoutModel, YoloBox, YoloResult

    replay = json.loads(Path(os.environ["BOOKTRANS_LAYOUT_REPLAY"]).read_text())

    class Replay(DocLayoutModel):
        stride = 32

        def handle_document(self, pages, mupdf_doc, translate_config, save_debug_image):
            for page in pages:
                # The real model's boxes are numpy scalars, and BabelDOC calls .item() on them.
                boxes = [YoloBox(xyxy=np.array(b["xyxy"], dtype=np.float32), conf=np.float32(b["conf"]),
                                 cls=np.float32(b["cls"])) for b in replay["boxes"]]
                yield page, YoloResult({int(k): v for k, v in replay["names"].items()}, boxes=boxes)

    DocLayoutModel.load_onnx = staticmethod(lambda: Replay())
    from booktrans.engine import babeldoc_worker

    babeldoc_worker.main()


if __name__ == "__main__":
    mp.set_start_method("spawn")
    main()
