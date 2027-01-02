"""Train a local Qwen3-0.6B LoRA adapter from explicitly selected JSONL pairs."""

import argparse
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory

from common import MODEL_ID, configure, encode_pair, load_model, read_pairs


def train(dataset: Path, output: Path, steps: int):
    if steps < 1:
        raise ValueError("학습 횟수는 1 이상이어야 합니다.")
    if output.exists():
        raise ValueError("출력 경로가 이미 있습니다. 새 폴더 이름을 지정해 주세요.")
    tokenizer = configure()
    pairs = [encode_pair(tokenizer, pair, n) for n, pair in read_pairs(dataset)]
    import torch
    from peft import get_peft_model_state_dict
    from safetensors.torch import save_file

    model = load_model(training=True)
    model.config.use_cache = False
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=2e-4)
    rng = random.Random(42)
    print(f"CPU LoRA | {len(pairs)} pairs | {sum(p.numel() for p in params)} trainable parameters", flush=True)
    for step in range(steps):
        if step % len(pairs) == 0:
            rng.shuffle(pairs)
        ids, labels = pairs[step % len(pairs)]
        optimizer.zero_grad(set_to_none=True)
        loss = model(input_ids=torch.tensor([ids]), labels=torch.tensor([labels])).loss
        if not torch.isfinite(loss):
            raise RuntimeError("학습 손실을 계산할 수 없습니다.")
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
        optimizer.step()
        print(f"Step {step + 1}/{steps} | loss {loss.item():.5f}", flush=True)

    # Do not expose a partially written adapter if training or serialization fails.
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        adapter = Path(temp) / "adapter"
        adapter.mkdir()
        config = model.peft_config["default"]
        config.base_model_name_or_path = MODEL_ID
        config.inference_mode = True
        config.save_pretrained(adapter)
        weights = get_peft_model_state_dict(model, save_embedding_layers=False)
        save_file(weights, adapter / "adapter_model.safetensors", metadata={"format": "pt"})
        adapter.rename(output)
    print("Adapter saved.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--steps", required=True, type=int)
    args = parser.parse_args()
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        train(args.dataset, args.output, args.steps)
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
