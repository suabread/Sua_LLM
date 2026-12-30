"""Media tests use in-memory fixtures and never access the camera or microphone."""

import base64
from io import BytesIO
from unittest.mock import patch
import unittest
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_ai import media


def encoded(data):
    return base64.b64encode(data).decode("ascii")


class MediaTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(media.media_router())
        self.client = self.enterContext(TestClient(app))
        self.status = self.client.get("/api/media").json()

    def test_missing_features(self):
        with patch.object(media, "find_spec", return_value=None), \
             patch.object(media.voice, "heami_installed", return_value=False):
            self.assertEqual(self.client.get("/api/media").json(),
                             {"vision": False, "stt": False, "tts": False})
            for route, payload in [
                ("vision", {"image": "abcd", "question": "설명"}),
                ("transcribe", {"audio": "abcd"}),
                ("speak", {"text": "테스트"}),
            ]:
                self.assertEqual(self.client.post("/api/" + route, json=payload).status_code, 503)

    def test_fields_and_payload_limit(self):
        for route, payload in [
            ("vision", {"image": "abcd", "question": "가" * 1001}),
            ("speak", {"text": "가" * 4001}),
            ("transcribe", {"audio": "abcd", "path": "example.wav"}),
        ]:
            self.assertEqual(self.client.post("/api/" + route, json=payload).status_code, 422)
        with patch.object(media, "LIMIT", 5):
            self.assertEqual(media._payload(encoded(b"12345")), b"12345")
            for data, expected in [(encoded(b"123456"), 413), ("bad:", 400)]:
                with self.assertRaises(media.HTTPException) as caught:
                    media._payload(data)
                self.assertEqual(caught.exception.status_code, expected)

    def test_image_rejects_url_and_recognizes_color(self):
        if not self.status["vision"]:
            self.skipTest("Local vision models not installed")
        from PIL import Image
        payload = {"question": "어떤 색인가요? 한국어로 색 이름만 답하세요.",
                   "image": "https://example.invalid/abc.jpg"}
        self.assertEqual(self.client.post("/api/vision", json=payload).status_code, 400)
        pixels = BytesIO()
        Image.new("RGB", (240, 240), "red").save(pixels, "PNG")
        payload["image"] = encoded(pixels.getvalue())
        response = self.client.post("/api/vision", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertRegex(response.json()["text"], "빨|붉|적색|빨강|레드")

    def test_silence_and_duration_limit(self):
        if not self.status["stt"]:
            self.skipTest("Local speech recognition not installed")
        for seconds, code in [(1, 400), (121, 413)]:
            stream = BytesIO()
            with wave.open(stream, "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", ""))
                out.writeframes(bytes(32000 * seconds))
            result = self.client.post("/api/transcribe", json={"audio": encoded(stream.getvalue())})
            self.assertEqual(result.status_code, code, result.text)

    def test_korean_webm_round_trip(self):
        if not (self.status["tts"] and self.status["stt"]):
            self.skipTest("Local speech models not installed")
        import av
        result = self.client.post("/api/speak", json={"text": "안녕하세요. 오늘 날씨가 참 좋습니다."})
        self.assertEqual(result.headers["content-type"], "audio/wav")
        stream = BytesIO()
        with av.open(BytesIO(result.content), format="wav") as audio, \
             av.open(stream, "w", format="webm") as muxer:
            encoder = muxer.add_stream("libopus", rate=48000)
            encoder.layout = "mono"
            for frame in audio.decode(audio=0):
                muxer.mux(encoder.encode(frame))
            muxer.mux(encoder.encode(None))
        response = self.client.post("/api/transcribe", json={"audio": encoded(stream.getvalue())})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("안녕하세요", response.json()["text"])
        self.assertIn("날씨", response.json()["text"])
