"""Provision local image and speech recognition models without running inference."""

from setup_runtime import RUNTIME, obtain


DEST = RUNTIME / "media"
VISION = ("https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/"
          "52d6c8ffea26cc873ac5ad116f8631268d7eb503/")
SPEECH = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/"
          "5359861c739e955e79d9a303bcbc70fb988958b1/")


def setup():
    DEST.mkdir(parents=True, exist_ok=True)
    obtain(SPEECH + "ggml-small-q8_0.bin", DEST / "ggml-small-q8_0.bin",
           "49c8fb02b65e6049d5fa6c04f81f53b867b5ec9540406812c643f177317f779f")
    obtain(VISION + "Qwen3VL-2B-Instruct-Q4_K_M.gguf", DEST / "Qwen3VL-2B-Instruct-Q4_K_M.gguf",
           "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae")
    obtain(VISION + "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf", DEST / "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf",
           "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82")


if __name__ == "__main__":
    setup()
