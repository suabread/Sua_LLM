"""Korean speech I/O. All recordings stay in memory."""

from io import BytesIO
from itertools import chain
import os
from pathlib import Path
import subprocess

import numpy as np


POWERSHELL = Path(os.getenv("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def heami_installed() -> bool:
    if not POWERSHELL.is_file():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_KO-KR_HEAMI_11.0"):
            return True
    except OSError:
        return False


# The command is fixed. Plain text is provided through stdin, never as code or SSML.
_SPEAK = """
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$text = [Console]::In.ReadToEnd()
Add-Type -AssemblyName System.Speech
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$wav = [IO.MemoryStream]::new()
try {
    $synth.SelectVoice('Microsoft Heami Desktop')
    $synth.SetOutputToWaveStream($wav)
    $synth.Speak($text)
    $synth.SetOutputToNull()
    $wav.WriteTo([Console]::OpenStandardOutput())
} finally {
    $synth.Dispose()
    $wav.Dispose()
}
"""


def speak(text: str) -> bytes:
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", _SPEAK],
        input=text.encode("utf-8"), capture_output=True, timeout=60, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if not result.stdout.startswith(b"RIFF") or result.stdout[8:12] != b"WAVE":
        raise RuntimeError("Invalid speech output")
    return result.stdout


def decode_audio(data: bytes) -> np.ndarray:
    import av

    if data.startswith(b"\x1aE\xdf\xa3"):
        fmt, codec = "webm", "opus"
    elif data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        fmt, codec = "wav", "pcm_s16le"
    else:
        raise ValueError("WebM(Opus) 또는 16비트 PCM WAV 파일을 사용해 주세요.")

    output = np.empty(120 * 16_000, dtype=np.float32)
    count = 0
    try:
        with av.open(BytesIO(data), format=fmt, options={"protocol_whitelist": "pipe"}) as source:
            if len(source.streams) != 1 or not source.streams.audio:
                raise ValueError
            info = source.streams.audio[0].codec_context
            if info.name != codec or info.channels > 2 or not 8000 <= info.sample_rate <= 96000:
                raise ValueError
            resample = av.AudioResampler(format="fltp", layout="mono", rate=16000)
            # A final None flushes the resampler's remaining buffered samples.
            for frame in chain(source.decode(audio=0), [None]):
                for block in resample.resample(frame):
                    end = count + block.samples
                    if end > len(output):
                        raise OverflowError("녹음은 2분 이내로 줄여 주세요.")
                    output[count:end] = block.to_ndarray()[0]
                    count = end
    except (av.FFmpegError, ValueError) as exc:
        raise ValueError("녹음을 읽을 수 없습니다. WebM(Opus) 또는 16비트 PCM WAV를 사용해 주세요.") from exc
    if count < 3200 or np.max(np.abs(output[:count])) < 0.003:
        raise ValueError("소리가 너무 작거나 짧습니다. 다시 녹음해 주세요.")
    return output[:count]


def transcribe(path: Path, audio: np.ndarray) -> str:
    from pywhispercpp.model import Model

    if not path.is_file():
        raise FileNotFoundError
    model = Model(
        str(path), language="ko", n_threads=6, no_context=True, print_progress=False,
        print_realtime=False, print_timestamps=False, context_params={"use_gpu": False},
    )
    return "".join(segment.text for segment in model.transcribe(audio)).strip()
