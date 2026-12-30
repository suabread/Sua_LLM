"""Input contracts and local model setup shared by the optional training tools."""

import json
import os
from pathlib import Path
import sys


BASE = Path(__file__).resolve().parents[2] / "runtime" / "training" / "base"
MODEL_ID = "Qwen/Qwen3-0.6B"
PAIR_TOKENS = 1024
PROMPT_TOKENS = 4096


def messages(payload, *, training=False):
    """Allow exactly one user/answer pair for training, or a chat ending in a question."""
    items = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("messages 배열을 확인해 주세요.")
    parsed = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"role", "content"}:
            raise ValueError("각 메시지에는 role과 content만 입력해 주세요.")
        content = item["content"]
        if not isinstance(content, str) or not content.strip() or "\x00" in content:
            raise ValueError("메시지에 비어 있거나 잘못된 내용이 있습니다.")
        try:
            content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("메시지 인코딩을 확인해 주세요.") from exc
        parsed.append({"role": item["role"], "content": content.strip().replace("<|", "< |").replace("|>", "| >")})
    roles = [m["role"] for m in parsed]
    if training:
        if roles != ["user", "assistant"]:
            raise ValueError("한 줄에 사용자 질문과 비서 답변을 한 쌍씩 넣어 주세요.")
    else:
        if roles[0] == "system":
            roles = roles[1:]
        if roles != ["user", "assistant"] * (len(roles) // 2) + ["user"]:
            raise ValueError("선택적 시스템 지시 후 사용자와 비서 순서로 입력하고 질문으로 끝내 주세요.")
    return parsed


def read_pairs(path: Path):
    count = 0
    with path.open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                pair = messages(json.loads(line), training=True)
            except ValueError as exc:
                raise ValueError(f"JSONL {line_number}행의 형식을 확인해 주세요.") from exc
            count += 1
            yield line_number, pair
    if not count:
        raise ValueError("학습할 대화가 없습니다.")


def prompt_ids(tokenizer, history):
    return tokenizer.apply_chat_template(
        history, tokenize=True, add_generation_prompt=True, enable_thinking=False
    )


def encode_pair(tokenizer, pair, line_number):
    prompt = prompt_ids(tokenizer, pair[:1])
    answer = tokenizer.encode(pair[1]["content"], add_special_tokens=False) + [tokenizer.eos_token_id]
    if len(prompt) + len(answer) > PAIR_TOKENS:
        raise ValueError(f"JSONL {line_number}행의 질문과 답변을 {PAIR_TOKENS}토큰 이내로 줄여 주세요.")
    # Cross entropy should teach only assistant tokens, including the end marker.
    return prompt + answer, [-100] * len(prompt) + answer


def configure():
    os.environ.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
    sys.stderr.reconfigure(encoding="utf-8")
    if not (BASE / "model.safetensors").is_file():
        raise ValueError("setup-training.cmd를 먼저 실행해 주세요.")
    import torch
    torch.set_num_threads(min(8, os.cpu_count() or 1))
    torch.manual_seed(42)
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(BASE, local_files_only=True, trust_remote_code=False)


def load_model(*, training):
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM

    base = AutoModelForCausalLM.from_pretrained(
        BASE, local_files_only=True, trust_remote_code=False, use_safetensors=True, dtype=torch.float32
    )
    config = LoraConfig(
        task_type="CAUSAL_LM", r=8, lora_alpha=16, lora_dropout=0.05,
        target_modules=["q_proj", "v_proj"], inference_mode=not training,
    )
    return get_peft_model(base, config).train(training)
