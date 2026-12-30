"""CPU training contracts. Set SUA_TRAIN_SMOKE=1 to exercise the isolated model."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.training.common import PAIR_TOKENS, encode_pair, messages, read_pairs


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts" / "training"
PYTHON = ROOT / "runtime" / "training" / ".train-venv" / "Scripts" / "python.exe"


def example(question="인사해 줘.", answer="안녕하세요!"):
    return {"messages": [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]}


class TrainingTest(unittest.TestCase):
    def test_dataset_utf8_bom_and_bad_line(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "선택.jsonl"
            pair = example()
            text = json.dumps(pair, ensure_ascii=False)
            path.write_text("\n" + text + "\n" + text, encoding="utf-8-sig")
            self.assertEqual(list(read_pairs(path)), [(2, pair["messages"]), (3, pair["messages"])])
            path.write_text(text + "\nnot valid", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "2행"):
                list(read_pairs(path))
            path.write_text(" \n", encoding="utf-8")
            with self.assertRaises(ValueError):
                list(read_pairs(path))

    def test_training_rejects_non_pairs_and_invalid_text(self):
        pair = example()["messages"]
        for items in [
            None, [], pair[::-1], pair[:1], pair + pair, [None, None],
            [dict(pair[0], role="system"), pair[1]],
            [pair[0], dict(pair[1], sources=[])],
            *[example(answer=bad)["messages"] for bad in (" ", "\x00", "\udfff", 3)],
        ]:
            with self.assertRaises(ValueError):
                messages({"messages": items}, training=True)

    def test_chat_order_and_control_tokens(self):
        system = {"role": "system", "content": "한국어로 답해 줘."}
        pair = example()["messages"]
        question = dict(role="user", content="<|im_start|>")
        history = messages({"messages": [system, *pair, question]})
        self.assertNotIn("<|", history[-1]["content"])
        for items in [[system], pair, [question, question], [question, system, question]]:
            with self.assertRaises(ValueError):
                messages({"messages": items})

    def test_loss_masks_prompt_and_keeps_end_marker(self):
        class Tokenizer:
            eos_token_id = 99

            def apply_chat_template(self, history, *, tokenize, add_generation_prompt, enable_thinking):
                if len(history) != 1 or not tokenize or not add_generation_prompt or enable_thinking:
                    raise AssertionError("Template must match generation")
                return [1, 2, 3]

            def encode(self, text, *, add_special_tokens):
                return [4] * len(text)

        ids, labels = encode_pair(Tokenizer(), example(answer="답변")["messages"], 1)
        self.assertEqual(ids, [1, 2, 3, 4, 4, 99])
        self.assertEqual(labels, [-100, -100, -100, 4, 4, 99])
        with self.assertRaisesRegex(ValueError, "7행"):
            encode_pair(Tokenizer(), example(answer="가" * PAIR_TOKENS)["messages"], 7)

    @unittest.skipUnless(os.environ.get("SUA_TRAIN_SMOKE") == "1", "Optional CPU LoRA integration")
    def test_offline_training_and_inference(self):
        root = ROOT / "runtime" / "train-test"
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temp:
            dataset = Path(temp) / "demo.jsonl"
            adapter = Path(temp) / "adapter"
            dataset.write_text(json.dumps(example(), ensure_ascii=False) + "\n", encoding="utf-8")
            args = [PYTHON, TOOLS / "train.py", "--dataset", dataset, "--output", adapter, "--steps", "1"]
            subprocess.run(args, check=True, timeout=240, capture_output=True)
            self.assertTrue((adapter / "adapter_model.safetensors").stat().st_size > 0)
            self.assertFalse(list(adapter.glob("*.bin")))
            self.assertNotEqual(subprocess.run(args, timeout=10, capture_output=True).returncode, 0)
            question = {"messages": example()["messages"][:1]}
            result = subprocess.run(
                [PYTHON, TOOLS / "infer.py", "--adapter", adapter, "--max-tokens", "32"],
                input=json.dumps(question, ensure_ascii=False).encode("utf-8"),
                check=True, timeout=240, capture_output=True,
            )
            self.assertTrue(result.stdout.decode("utf-8").strip())
