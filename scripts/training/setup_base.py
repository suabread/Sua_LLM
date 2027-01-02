"""Fetch and verify the Qwen3-0.6B files needed for offline CPU training."""

import hashlib
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from common import BASE, MODEL_ID


REVISION = "c1899de289a04d12100db370d81485cdf75e47ca"
FILES = {
    "LICENSE": "832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e",
    "config.json": "660db3b73d788119c04535e48cf9be5f55bc3100841a718637ae695b442f27dd",
    "generation_config.json": "2325da0f15bb848e018c5ae071b7943332e9f871d6b60e2ed22ca97d4cb993d2",
    "tokenizer_config.json": "d5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101",
    "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
    "model.safetensors": "f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b",
}


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def setup():
    BASE.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = BASE / name
        if not target.is_file() or checksum(target) != digest:
            print(f"Downloading {name}", flush=True)
            url = f"https://huggingface.co/{MODEL_ID}/resolve/{REVISION}/{name}"
            with TemporaryDirectory(dir=BASE) as temp:
                partial = Path(temp) / name
                with urlopen(url, timeout=120) as response, partial.open("wb") as stream:
                    shutil.copyfileobj(response, stream, length=1024 * 1024)
                if checksum(partial) != digest:
                    raise RuntimeError(f"SHA-256 mismatch for {name}")
                partial.replace(target)
        print(f"Verified {name}")


if __name__ == "__main__":
    setup()
