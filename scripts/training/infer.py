"""Read one UTF-8 chat JSON from stdin and emit only the UTF-8 assistant answer."""

import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys

if __package__:
    from .common import PROMPT_TOKENS, configure, load_model, messages, prompt_ids
else:
    from common import PROMPT_TOKENS, configure, load_model, messages, prompt_ids


def apply_adapter(model, path):
    from peft import get_peft_model_state_dict, set_peft_model_state_dict
    from safetensors.torch import load_file
    import torch

    # Recreate the fixed LoRA architecture locally. Never load pickle, custom code
    # or a different base model from an adapter's config.
    if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("어댑터 파일을 확인해 주세요.")
    weights = load_file(path, device="cpu")
    expected = get_peft_model_state_dict(model, save_embedding_layers=False)
    if weights.keys() != expected.keys() or any(
        v.shape != expected[k].shape or v.dtype != expected[k].dtype or not torch.isfinite(v).all()
        for k, v in weights.items()
    ):
        raise ValueError("이 버전과 호환되는 Qwen3-0.6B 어댑터가 필요합니다.")
    set_peft_model_state_dict(model, weights)


def decode_answer(tokenizer, ids, max_tokens, eos_token_id):
    """Keep indentation and signal truncation just like the llama.cpp engine."""
    answer = tokenizer.decode(ids, skip_special_tokens=True)
    if not answer.strip():
        raise ValueError("빈 답변을 받았습니다.")
    if eos_token_id is None:
        eos_token_id = tokenizer.eos_token_id
    stops = (eos_token_id,) if isinstance(eos_token_id, int) else (eos_token_id or ())
    if len(ids) >= max_tokens and ids[-1] not in stops:
        answer += "\n\n[답변 길이 제한에 도달했습니다. 이어서 질문해 주세요.]"
    return answer


def infer(adapter: Path, history, max_tokens: int):
    if not 1 <= max_tokens <= 2048:
        raise ValueError("답변 길이는 1~2048토큰으로 설정해 주세요.")
    tokenizer = configure()
    ids = prompt_ids(tokenizer, history)
    if len(ids) > PROMPT_TOKENS:
        raise ValueError(f"대화 내용을 {PROMPT_TOKENS}토큰 이내로 줄여 주세요.")
    import torch
    model = load_model(training=False)
    apply_adapter(model, adapter / "adapter_model.safetensors")
    inputs = torch.tensor([ids])
    with torch.inference_mode():
        result = model.generate(input_ids=inputs, attention_mask=torch.ones_like(inputs),
                                max_new_tokens=max_tokens, do_sample=False,
                                temperature=None, top_p=None, top_k=None)
    generated = result[0, len(ids):].tolist()
    return decode_answer(tokenizer, generated, max_tokens, model.generation_config.eos_token_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", required=True, type=Path)
    parser.add_argument("--max-tokens", type=int, default=256)
    args = parser.parse_args()
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        with redirect_stdout(sys.stderr):
            history = messages(json.loads(sys.stdin.buffer.read().decode("utf-8-sig")))
            answer = infer(args.adapter, history, args.max_tokens)
        sys.stdout.buffer.write(answer.encode("utf-8"))
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
