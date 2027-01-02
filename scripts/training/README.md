# 수아의 선택형 LoRA 학습

직접 고른 질문과 답변으로 [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B)를 조정합니다. CPU로 실행하며, 기본 8B 모델 파일은 그대로 유지됩니다. 두 모델의 어댑터는 서로 호환되지 않습니다.

## 1. 학습 환경 준비

Windows의 프로젝트 최상위 폴더에서 PowerShell을 열어 실행합니다. Python 3.11 기준입니다.

```powershell
.\setup-training.cmd
$python = '.\runtime\training\.train-venv\Scripts\python.exe'
```

처음에는 인터넷 연결이 필요합니다. 설치 도구는 별도 환경에 CPU용 PyTorch 등을 설치하고, 약 1.5GB의 모델 가중치와 토크나이저를 받아 SHA-256을 확인합니다. 모델과 라이선스는 `runtime/training/base`에 보관합니다. 이후 학습과 어댑터 추론은 로컬에서 실행됩니다.

## 2. 학습 자료 검토

앱에서 선택한 질문·답변은 `data/training.jsonl`에 추가됩니다. 저장과 학습은 별개입니다. 대화를 지워도 내보낸 자료와 이미 만든 어댑터에는 반영되지 않으므로 학습 전에 파일을 검토하세요. 답변에 인용된 문서 내용이나 개인정보가 남아 있을 수 있습니다.

직접 작성할 때는 UTF-8 JSONL 파일에 한 줄당 한 쌍을 넣습니다.

```jsonl
{"messages":[{"role":"user","content":"한 줄로 인사해 줘."},{"role":"assistant","content":"안녕하세요! 오늘도 즐거운 하루 보내세요."}]}
{"messages":[{"role":"user","content":"연습용 우주선은 어떤 색인가요?"},{"role":"assistant","content":"연습용 우주선은 연두색입니다."}]}
```

한 쌍의 길이는 모델의 대화 서식을 합쳐 1,024토큰 이내여야 합니다. 초과하면 학습을 시작하기 전에 해당 줄 번호를 표시합니다. 질문과 답변의 분량을 줄인 다음 다시 실행하세요.

## 3. 어댑터 학습

```powershell
& $python .\scripts\training\train.py --dataset .\data\training.jsonl --output .\data\adapters\first --steps 2
```

한 단계에 한 쌍씩 사용하고 전체 자료를 한 번 볼 때마다 순서를 섞습니다. 답변과 종료 토큰에만 손실을 계산합니다. 예시의 두 단계는 실행 확인용입니다. 품질은 학습에 쓰지 않은 질문으로 확인하세요. 각 실행은 원본 모델에서 시작하므로 이전 결과를 보존할 수 있도록 출력 폴더에 새 이름을 지정하세요.

## 4. 결과 사용

실행 중인 앱을 종료한 뒤 같은 PowerShell 창에서 어댑터 폴더를 지정합니다.

```powershell
$env:SUA_ADAPTER = (Resolve-Path .\data\adapters\first).Path
.\start.cmd
```

기본 모델로 돌아가려면 앱을 종료하고 `Remove-Item Env:SUA_ADAPTER`를 실행한 뒤 다시 시작하세요. CPU 모드는 질문마다 모델을 불러오고 답변이 완성되면 한 번에 표시합니다.

CLI에서 직접 응답을 확인할 수도 있습니다.

```powershell
$OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $OutputEncoding
'{"messages":[{"role":"user","content":"한 줄로 인사해 줘."}]}' | & $python .\scripts\training\infer.py --adapter .\data\adapters\first --max-tokens 128
```

표준 입력으로 UTF-8 JSON 한 개를 받습니다. 선택적인 `system` 지시 뒤에 `user`와 `assistant`가 번갈아 등장하고 마지막은 `user`여야 합니다. 입력은 최대 4,096토큰이며 표준 출력에는 생성한 답변만 씁니다.
