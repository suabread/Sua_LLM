"""Provision verified binaries and model weights. Never run during inference."""
from pathlib import Path
import shutil
import subprocess
import zipfile

from setup_embedding import checksum, setup as setup_embedding


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"
LLAMA = "https://github.com/ggml-org/llama.cpp/releases/download/b13810/"
ARCHIVES = {
    "llama-b13810-bin-win-cuda-12.4-x64.zip":
        "a86ca76b4547d140fbd43d5410149126d15260302edc144d4f76548700269f32",
    "cudart-llama-bin-win-cuda-12.4-x64.zip":
        "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6",
}
MODEL = "Qwen3-8B-Q4_K_M.gguf"


def obtain(url: str, path: Path, digest: str):
    if path.is_file() and checksum(path) == digest:
        print(f"Verified {path.name}")
        return
    partial = path.with_suffix(path.suffix + ".part")
    print(f"Downloading {path.name}", flush=True)
    subprocess.run(["curl.exe", "-fSL", "--retry", "3", "--connect-timeout", "20",
                    "--continue-at", "-", "--output", str(partial), url], check=True)
    if checksum(partial) != digest:
        partial.unlink()
        raise RuntimeError(f"Invalid download: {path.name}. Re-run setup.")
    partial.replace(path)


def setup_engine():
    folder = RUNTIME / "llama"
    folder.mkdir(parents=True, exist_ok=True)
    for archive, digest in ARCHIVES.items():
        path = RUNTIME / archive
        obtain(LLAMA + archive, path, digest)
        with zipfile.ZipFile(path) as package:
            for item in package.infolist():
                name = Path(item.filename).name
                if name.endswith(".dll") or name == "llama-server.exe" or name.startswith("LICENSE"):
                    with package.open(item) as src, (folder / name).open("wb") as dst:
                        shutil.copyfileobj(src, dst)
    subprocess.run([folder / "llama-server.exe", "--version"], check=True)


if __name__ == "__main__":
    setup_engine()
    obtain("https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/"
           "7c41481f57cb95916b40956ab2f0b139b296d974/" + MODEL, RUNTIME / MODEL,
           "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785")
    obtain("https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/"
           "packages/pretendard/dist/web/variable/woff2/PretendardVariable.woff2",
           ROOT / "web" / "Pretendard.woff2",
           "9599f12fd42fc0bce1cd50b47a0c022e108d7aa64dd0d1bb0ed44f3282d900b4")
    setup_embedding()
