"""The Paplu model, run locally. Contract: load() once, read(image_bytes) -> str.
Weights are cached next to this file (HF_HOME=<service folder>/hf) so they stay inside the protected folder.
Override the model with PAPLU_MODEL=<hub id or local path>."""
import io
import os
from pathlib import Path

os.environ.setdefault("HF_HOME", str(Path(__file__).parent / "hf"))
MODEL = os.environ.get("PAPLU_MODEL", "shreyamm/ocr-v3")
_proc = _model = _dev = None


def load():
    global _proc, _model, _dev
    import torch
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel
    torch.set_num_threads(1)    # parallelism comes from the worker threads (the autoscaler tunes how many)
    _dev = "cuda" if torch.cuda.is_available() else "cpu"
    _proc = TrOCRProcessor.from_pretrained(MODEL)
    _model = VisionEncoderDecoderModel.from_pretrained(MODEL).to(_dev).eval()


def read(img: bytes) -> str:
    import torch
    from PIL import Image
    im = Image.open(io.BytesIO(img)).convert("RGBA")                 # flatten transparency onto white, as the model was trained
    im = Image.alpha_composite(Image.new("RGBA", im.size, (255, 255, 255, 255)), im).convert("RGB")
    px = _proc(images=im, return_tensors="pt").pixel_values.to(_dev)
    with torch.inference_mode():                                      # no shared mutable state: safe from many threads
        ids = _model.generate(px)
    return _proc.batch_decode(ids, skip_special_tokens=True)[0]
