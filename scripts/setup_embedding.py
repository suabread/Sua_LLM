"""Download the pinned E5 tokenizer and quantized ONNX graph for offline use."""

import hashlib
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen


DEST = Path(__file__).resolve().parents[1] / "runtime" / "embedding"
REPO = "https://huggingface.co/Xenova/multilingual-e5-small"
REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
# SHA-256 digests from the two Hugging Face LFS objects at this revision.
FILES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "onnx/model_quantized.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
}


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def setup() -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    for remote, digest in FILES.items():
        target = DEST / Path(remote).name
        if not target.is_file() or checksum(target) != digest:
            print(f"Downloading {remote}", flush=True)
            with tempfile.TemporaryDirectory(dir=DEST) as folder:
                partial = Path(folder) / target.name
                with urlopen(f"{REPO}/resolve/{REVISION}/{remote}", timeout=120) as response:
                    with partial.open("wb") as out:
                        shutil.copyfileobj(response, out, length=1024 * 1024)
                if checksum(partial) != digest:
                    raise RuntimeError(f"SHA-256 mismatch for {remote}")
                partial.replace(target)
        print(f"Verified {target.name}")


if __name__ == "__main__":
    setup()
