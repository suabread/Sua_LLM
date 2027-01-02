from pathlib import Path
import tempfile
import unittest

import numpy as np

from local_ai.embedding import Embedder


MODEL = Path(__file__).resolve().parents[1] / "runtime" / "embedding"


class EmbeddingSetupTests(unittest.TestCase):
    def test_missing_model_requires_explicit_setup(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(FileNotFoundError, "setup_embedding"):
                Embedder(Path(root))
            self.assertEqual(list(Path(root).iterdir()), [])


@unittest.skipUnless((MODEL / "model_quantized.onnx").exists(), "Run scripts/setup_embedding.py")
class EmbeddingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = Embedder(MODEL)

    def test_korean_retrieval(self):
        documents = self.model.encode([
            "비 오는 날에는 우산을 꼭 챙겨야 합니다.",
            "도서관은 평일 아침 9시부터 오후 8시까지 문을 엽니다.",
            "김치찌개에는 돼지고기와 묵은지를 넣어요.",
        ])
        queries = self.model.encode([
            "책을 빌리려면 몇 시까지 가면 되나요?",
            "비가 내릴 때 무엇을 준비할까요?",
            "돼지고기로 무슨 요리를 할까요?",
        ], query=True)
        scores = queries @ documents.T
        np.testing.assert_array_equal(scores.argmax(axis=1), [1, 0, 2])

    def test_empty_and_multi_batch_with_truncation(self):
        self.assertEqual(self.model.encode([]).shape, (0, 384))
        batch = self.model.encode(["짧은 글"] * 8 + ["긴 문장 " * 600])
        self.assertEqual(batch.shape, (9, 384))
        self.assertEqual(batch.dtype, np.float32)
        np.testing.assert_allclose(np.linalg.norm(batch, axis=1), 1.0, atol=1e-5)
