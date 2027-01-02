"""Offline Korean and multilingual retrieval via CPU-only E5 inference."""

from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Padding, Tokenizer, Truncation


class Embedder:
    name = "multilingual-e5-small-int8-761b726"

    def __init__(self, path: Path):
        tokenizer = path / "tokenizer.json"
        graph = path / "model_quantized.onnx"
        if not (tokenizer.is_file() and graph.is_file()):
            raise FileNotFoundError("문서 검색 모델이 없습니다. scripts/setup_embedding.py를 실행하세요.")

        config = Tokenizer.from_file(str(tokenizer))
        config.truncation = Truncation(max_length=512)
        config.padding = Padding(pad_id=1, pad_token="<pad>")
        self._tokenizer = config.compile()
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(
            str(graph), sess_options=options, providers=["CPUExecutionProvider"]
        )

    def encode(self, texts: list[str], *, query: bool = False) -> np.ndarray:
        """Return one unit vector per input. E5 uses English prefixes in all languages."""
        prefix = "query: " if query else "passage: "
        vectors = np.empty((len(texts), 384), dtype=np.float32)
        for offset in range(0, len(texts), 8):
            batch = self._tokenizer.encode_batch([prefix + t for t in texts[offset:offset + 8]])
            ids = np.asarray([row.ids for row in batch], dtype=np.int64)
            mask = np.asarray([row.attention_mask for row in batch], dtype=np.int64)
            (hidden,) = self._session.run(None, {
                "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)
            })
            # Mean-pool the actual tokens, excluding all batch padding.
            hidden *= mask[..., None]
            pooled = hidden.sum(axis=1) / mask.sum(axis=1, keepdims=True, dtype=np.float32)
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            vectors[offset:offset + len(batch)] = pooled / np.maximum(norms, 1e-12)
        return vectors
