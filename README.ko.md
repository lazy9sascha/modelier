# modelier

[English](README.md)

남은 사용 한도에서 작업에 알맞은 모델을 골라요.

![Orca의 modelier 패널: 작업별로 고른 모델과 남은 사용량](plugins/orca/media/screenshot-ko.png)

[Orca](#orca에서-사용량과-모델-보기) 안의 패널이에요. 예시 데이터로 찍었어요. Orca 없이 명령줄에서도 쓸 수 있어요.

## 무엇을 하나요

- 시간 한도, 요청 횟수, 월간 예산, 선불 잔액, 한도가 없는 풀을 가진 구독을 지원해요.
- 각 AI 구독의 사용 한도 창마다 `GREEN`, `AMBER`, `RED`, `UNKNOWN` 중 하나의 등급을 매겨요.
- 작업 유형에 맞는 배정을 하나 고르고, 대안은 최대 두 개까지 골라요.
- 다른 배정이 왜 탈락했는지 설명해요.
- 사용 한도를 Orca, JSON 파일, 표준 입력, 직접 고른 프로그램에서 읽어요.
- 모델, 순위, 한도 기준을 담은 정책 파일을 읽어요.

## 무엇을 하지 않나요

- 에이전트나 워커를 실행하지 않아요. 돌아오는 것은 실행 중인 작업이 아니라 답이에요.
- 직접 잔액을 묻는 곳은 OpenRouter와 DeepSeek뿐이에요. 그것도 정책에 적었을 때만 물어요. 나머지는 Orca, 파일, 직접 만든 프로그램에서 읽어요.
- 리더를 마음대로 바꾸지 않아요. `modelier handoff`는 계획만 보여주고, `--apply`를 줘야 바꿔요.
- 서비스가 내 데이터를 보호하는지, 모델이 그 일을 할 수 있는지는 확인하지 않아요. 모델을 허용하기 전에 직접 정하세요.

## 필요한 것

- Python 3.9 이상.
- 다른 패키지는 필요 없어요. Modelier는 Python 표준 라이브러리만 사용해요.
- `scan`에는 Orca가 필요해요. `route`는 Orca 없이 JSON 사용량 파일로도 쓸 수 있어요.

## 설치

```sh
git clone https://github.com/lazy9sascha/modelier
cd modelier
pip install .
```

예시 파일이 이 폴더에 있으니, 아래 명령도 이 폴더에서 실행하세요. 예시가 필요 없으면 `pip install git+https://github.com/lazy9sascha/modelier`만 실행해도 돼요.

## 어떤 서비스를 지원하나요

[Orca](https://orca.dev)는 내 구독으로 코딩 에이전트를 돌리고 구독마다 사용량을 보여주는 앱이에요. 사용량은 Orca, 파일, 직접 만든 프로그램에서 읽어요. Orca 없이 Claude나 Codex 같은 구독을 쓰려면 사용량을 알려주는 파일이나 프로그램이 필요해요.

| 서비스 | 사용량을 읽는 방법 |
|---|---|
| Claude, Codex, Antigravity, Grok, OpenCode Go, MiniMax, Copilot | Orca에서 읽어요. 실제 계정으로 확인했어요 |
| Gemini CLI, Kimi, Cursor처럼 Orca에 나오는 다른 서비스 | Orca에 값이 있으면 읽어요. 아직 확인하지 못했어요 |
| OpenRouter, DeepSeek API 키 | Modelier가 잔액을 직접 읽을 수 있어요 |
| 선불 잔액이나 월간 예산으로 쓰는 다른 API 키 | 파일이나 [직접 만든 프로그램](#orca-없이-직접-만든-프로그램-쓰기)으로 읽어요 |
| 내 컴퓨터에서 돌리는 모델 | 사용량이 필요 없어요 |

종류별 설명은 [사용 한도 종류 문서](docs/QUOTA_TYPES.md)에 있어요.

## 첫 실행

예시에는 가상의 모델이 들어 있어요. `examples/policy.json`에는 쓸 모델이, `examples/usage.json`에는 구독마다 쓴 양이 적혀 있어요.

```sh
modelier route --policy examples/policy.json --tier standard --domain coding \
  --usage examples/usage.json --now 2030-01-01T12:00:00+09:00
```

```
primary: gardener: garden-cli garden-sprout, vendor garden, pool garden GREEN, score 8.0 (unmetered)
alternative: cook: bistro-cli bistro-petit, effort high, vendor bistro, pool bistro GREEN, score 13.0 (weekly 20%)
alternative: sommelier: cellar-cli cellar-reserve, effort medium, vendor cellar, pool cellar AMBER, score 131.5 (weekly 70%)
```

`primary`가 지금 쓸 모델이고 `alternative`는 다음 후보예요. 점수는 낮을수록 좋아요. `--now`는 시계를 고정해서 항상 같은 결과가 나오게 해요. 실제 사용량을 볼 때는 쓰지 마세요.

| 말 | 뜻 |
|---|---|
| 배정(route) | 써도 된다고 정한 에이전트와 모델 한 쌍이에요. 예: `cook` |
| 풀(pool) | 한도 하나예요. 같은 구독의 모델들은 한도를 같이 쓰기도 해요 |
| 창(window) | 한도가 적용되는 기간이에요. 예: 5시간, 일주일 |
| `tier` | 작업 난이도예요. 쉬운 것부터 `trivial`, `fast`, `standard`, `frontier`. 패널에는 `아주 간단한 일`, `빠른 일`, `보통 일`, `어려운 일`로 나와요 |
| `domain` | 작업 종류예요. 예: `coding`, `review` |
| `GREEN`, `AMBER`, `RED` | 여유 있음, 아껴 쓰기, 꽉 참. 패널에는 `여유`, `아껴 쓰기`, `멈춤`으로 나와요 |
| `UNKNOWN` | 믿을 만한 사용량 값이 없어서 쓰지 않아요 |
| unmetered | 한도가 없는 풀이에요 |

## 내 설정 만들기

Orca에서 Claude와 Codex를 쓰는 사람의 예시예요. 써도 되는 모델을 `my-models.json`에 적으세요.

```json
{"schema": 1, "models": [
  {"agent": "claude", "model": "claude-opus-5-6", "vendor": "anthropic", "pool": "claude", "tier": "leader"},
  {"agent": "claude", "model": "claude-sonnet-5-6", "vendor": "anthropic", "pool": "claude", "tier": "middle"},
  {"agent": "codex", "model": "gpt-6.3-astra", "vendor": "openai", "pool": "codex", "tier": "leader"}
]}
```

정확한 모델 이름은 `modelier scan --agent claude`로 볼 수 있어요. 가장 좋은 모델은 `leader`, 일반 코딩용은 `middle`, 작은 일은 `lower`로 적으면 돼요. 그다음 이 명령을 실행하세요.

```sh
mkdir -p ~/.config/modelier
modelier scan --out my-scan.json
modelier score --models my-models.json --scan my-scan.json --out my-scores.json
modelier plan --models my-models.json --scores my-scores.json --out ~/.config/modelier/policy.json
echo '{"schema": 1, "policy": "policy.json"}' > ~/.config/modelier/config.json
modelier route --tier standard --domain coding
```

이제 `route`가 실제 남은 사용량을 보고 골라요. `--policy`도 안 써도 돼요. `config.json`에 적는 경로는 그 파일이 있는 폴더가 기준이에요. `score`는 공개된 벤치마크 점수를 내려받아요. 이때 `missing from the scan`이 나오면 모델 이름이 틀린 거예요. `plan`을 실행하기 전에 고치세요. `plan`이 `high-risk changes do not have two reviewers`라고 경고해도 그냥 써도 돼요. 없애려면 다른 회사의 모델을 하나 더 적으세요. `plan`은 있는 파일을 덮어쓰지 않으니, 다시 만들 때는 예전 정책 파일을 지우거나 이름을 바꾸세요.

`pool`은 그 모델이 쓰는 한도예요. Orca에서 읽을 때는 이 이름을 쓰세요.

| 구독 | `pool` | 창 |
|---|---|---|
| Claude | `claude` | `5h`, `weekly` |
| Codex | `codex` | `5h`, `weekly` |
| Antigravity | `antigravity_gemini`, `antigravity_3p` | `5h`, `weekly` |
| Grok | `grok` | `weekly` |
| OpenCode Go | `opencode_go` | `5h`, `weekly`, `monthly` |
| MiniMax | `minimax` | `5h`, `weekly` |
| Copilot | `copilot` | `chat`, `completions` |

직접 정책을 작성하려면 [구독 하나](examples/one-subscription.json), [구독 두 개](examples/two-subscriptions.json), [구독 여러 개](examples/many-subscriptions.json)에서 시작하세요. 각 필드의 설명은 [정책 페이지](docs/POLICY.md)에 있어요. 오류가 나오거나 배정이 없으면 [문제 해결 페이지](docs/TROUBLESHOOTING.md)를 읽어 보세요.

## 설치된 에이전트 살펴보기

`modelier scan`을 실행하면 Orca에 설치된 에이전트마다 모델이 몇 개인지 보여줘요. 에이전트 ID를 지정하면 모델 이름과 고를 수 있는 effort까지 나와요. 아래는 Claude를 살펴보고 결과를 JSON으로 저장하는 예시예요.

```sh
modelier scan --agent claude --out claude-scan.json
```

목록에 있다고 해서 무료이거나 써도 되는 모델은 아니에요. 쓰기 전에 제공 업체의 약관과 가격을 확인하세요.

## 벤치마크 점수 찾아보기

[가상의 모델 파일](examples/models.json)을 `models.json`으로 복사하고, 써도 된다고 정한 에이전트와 모델 조합만 적으세요. Orca가 있으면 먼저 스캔 결과를 저장하세요.

```sh
modelier scan --out scan.json
modelier score --models models.json --scan scan.json --out scores.json
```

이름은 내 컴퓨터에서 맞춰요. Arena 점수, Epoch 종합 지수(Epoch Capabilities Index), CursorBench 결과와 Artificial Analysis 지수 세 가지(코딩 에이전트, 지능, 전략·운영)를 보여줘요. Arena와 CursorBench 점수는 effort마다 따로 나오고, CursorBench에는 작업당 비용(달러)도 있으면 함께 나와요.

Artificial Analysis 지수는 [Artificial Analysis](https://artificialanalysis.ai)가 만들고, OpenRouter의 공개 모델 목록에서 키 없이 받아요. 여러 에이전트와 effort 중에서 가장 좋은 결과라서, 특정 effort의 점수가 아니에요.

`--scan`을 함께 쓰면 버전도 확인해요. 버전이 다르면 그 출처의 점수만 빼요. 버전을 직접 확인한 뒤에는 `models.json`에 정확한 이름을 적을 수 있어요. 예시 파일의 두 번째 모델은 이렇게 적혀 있어요.

```json
{"agent": "orchard-cli", "model": "press/sprout-free",
 "names": {"arena": "Sprout-20300101", "epoch": "Sprout 0101", "openrouter": "sprout-0101"}}
```

Orca가 없으면 스캔 단계와 `--scan`을 빼세요. 받은 점수는 24시간 동안 다시 써요. 그 전에 새로 받으려면 `--refresh`를 쓰세요. 내려받기에 실패하면 경고를 보여주고, 전에 받아 둔 점수가 있으면 그걸 써요.

## 모델을 3단계로 나누기

`modelier plan`은 허용한 모델을 세 단계로 나누고, `route`가 쓸 정책 파일을 만들어요.

| 단계 | 맡는 일 |
|---|---|
| 리더 | 계획, 위험한 코드, 검토 |
| 중간 | 일반 코드 |
| 하위 | 작은 수정, 분류, 짧은 글 |

먼저 `models.json`의 모델마다 `vendor`(만든 회사)와 `pool`(함께 쓰는 사용량)을 적고 실행하세요.

```sh
modelier plan --models models.json --scores scores.json
modelier plan --models models.json --scores scores.json --out policy.json
```

첫 번째 명령은 결과만 보여줘요. 읽어 보고 괜찮으면 `--out`에 새 이름을 적어 저장하세요. 이미 있는 파일은 절대 덮어쓰지 않아요. 네트워크를 쓰거나 남은 사용량을 읽지도 않아요.

점수는 단계를 추천만 해요. 직접 정하려면 모델에 `"tier": "leader"`, `"middle"`, `"lower"` 중 하나를 적으세요. `effort`도 직접 적을 수 있어요. 리더는 하나 이상 있어야 하니, 점수로 뽑힌 리더가 없으면 한 모델을 `leader`로 정하세요. `--scan scan.json`을 함께 쓰면 에이전트 목록에 있는 effort만 골라요.

`xhigh`와 `max`는 훨씬 비싸서 자동으로 고르지 않아요. 점수가 그 effort에서 나왔으면 그렇게 표시하고, 스캔 목록에 `high`가 있으면 `high`를 쓰고 없으면 비워 둬요. `xhigh`나 `max`를 쓰려면 모델의 `effort`에 직접 적으세요. 자세한 규칙은 [계약 문서](docs/CONTRACT.md#plan)에 있어요.

## 리더나 작업자의 한도가 찼을 때

리더는 일을 나눠주는 에이전트예요. 정책의 [`leaders`](docs/POLICY.md)에 리더 후보를 적어 두면, 지금 리더가 일을 넘겨야 하는지 물어볼 수 있어요.

```sh
modelier leader --policy examples/policy.json --current chef --usage examples/usage.json \
  --now 2030-01-01T12:00:00+09:00
```

작업자가 한도에 걸려 멈추면, 그 한도를 쓰지 않는 다른 배정을 물어보세요.

```sh
modelier failover --policy examples/policy.json --tier standard --domain coding \
  --failed cook --limit-reached --usage examples/usage.json --now 2030-01-01T12:00:00+09:00
```

두 명령은 추천만 해요. 에이전트를 시작하거나 멈추지 않아요.

## 내 선택을 파일로 저장하기

우선해서 쓸 모델, 쓰지 않을 모델, 한도, 메모를 `~/.config/modelier/choices.json`에 저장해요. 정책을 새로 만들어도 지워지지 않아요.

```sh
modelier choices pin codex/gpt-6.3-astra --tier standard --domain coding
modelier choices avoid --vendor openai --tier trivial --note "느림"
modelier choices limit claude --window weekly --stop-at 80
modelier choices priority saving
modelier choices
```

`priority`는 `performance`(좋은 모델 먼저), `balance`(기본값), `saving`(무료 모델 먼저) 중 하나예요.

먼저 [내 설정](#내-설정-만들기)을 만들어야 해요. `--stop-at 80`은 그 한도를 80%까지만 쓴다는 뜻이에요. 자세한 내용은 [선택 문서](docs/CHOICES.md)에 있어요.

## Orca에서 사용량과 모델 보기

Orca 플러그인을 켜면 사이드 패널에 남은 사용량과 작업별로 고른 모델이 보여요. 하단 상태 표시줄에는 일반 코딩에 쓸 모델이 나와요. Orca가 띄운 에이전트에는 `route`, `status`, `leader`, `failover` 도구도 붙어서, 리더가 작업자를 시작하기 전에 어떤 모델을 쓸지 물어볼 수 있어요. 시작을 막지는 않아요.

1. Orca와 에이전트가 `PATH`에서 찾을 수 있게 `modelier` 명령을 설치하세요.
2. [내 설정](#내-설정-만들기)을 만드세요.
3. `orca plugin install lazy9sascha.modelier`를 실행하거나, Orca 플러그인 설정에서 modelier를 검색하세요. 플러그인에 필요한 권한과 승인 명령을 Orca가 보여줘요.

자세한 내용은 [플러그인 안내](plugins/orca/README.md)에 있어요.

## Claude Code에서 작업자 시작을 검사하기

이 플러그인은 Claude Code가 `orca orchestration worker-start`를 실행하기 전에 정책과 남은 사용량에 맞는지 검사해요. 다른 명령은 검사 없이 지나가요.

1. Claude Code가 `PATH`에서 찾을 수 있게 `modelier` 명령을 설치하세요.
2. `~/.config/modelier/config.json`에 정책 파일의 경로를 저장하세요.

   ```json
   {"schema": 1, "policy": "policy.json", "mode": "warn"}
   ```

3. 이 저장소의 로컬 사본에서 다음을 실행하세요.

   ```sh
   claude plugin marketplace add .
   claude plugin install modelier@modelier
   ```

`warn`이면 리더에게 경고만 하고 명령은 실행돼요. `block`이면 한도가 찬 모델처럼 정책에 맞지 않는 시작을 막아요. 명령을 확실히 읽지 못하면 `not checked`라고 알리고 막지 않아요.

플러그인에는 리더가 먼저 `modelier route`를 실행하고 작업의 종류를 적게 하는 스킬도 들어 있어요.

```sh
MODELIER_TASK=standard/coding orca orchestration worker-start --agent bistro-cli --model bistro-petit --effort high --spec-file task.md
```

이 훅은 `modelier route`와 같은 곳에서 사용량을 읽어요. 규칙을 따르는 리더를 돕는 도구이고, 보안 장치는 아니에요. 자세한 내용은 [계약 문서](docs/CONTRACT.md#hook)에 있어요.

## Orca 없이 직접 만든 프로그램 쓰기

이 예시를 `usage.py`로 저장하세요. 가상의 서비스 URL을 바꾸고, 응답 필드는 서비스에 맞게 고치세요. 환경에 `BISTRO_KEY`를 설정하세요. 그 값은 정책과 명령줄에 넣지 마세요.

```python
import json
import os
from urllib.request import Request, urlopen

request = Request("https://bistro.invalid/usage",
                  headers={"Authorization": "Bearer " + os.environ["BISTRO_KEY"]})
with urlopen(request, timeout=10) as response:
    data = json.load(response)
print(json.dumps([{"pool": "bistro", "window": "weekly",
                   "used_pct": data["percent"], "observed_ts": data["updated_seconds"]}]))
```

```sh
modelier route --policy examples/policy.json --tier standard --domain coding \
  --usage-command 'python3 usage.py'
```

명령, 훅, 패널에서 늘 이 프로그램을 쓰려면 `~/.config/modelier/config.json`에 한 번만 적으세요.

```json
{"schema": 1, "policy": "policy.json", "usage_commands": [["~/bin/usage.py"]]}
```

파일에 실행 권한을 주고 첫 줄에 `#!`를 적어야 해요.

믿을 수 있는 프로그램만 실행하세요. 사용량 프로그램은 백그라운드에 프로세스를 남겨 두면 안 돼요. Modelier는 프로그램이 끝날 때 프로세스 그룹을 종료해요. 이 옵션은 POSIX 프로세스 그룹이 필요하고, macOS와 Linux에서 쓸 수 있어요. 각 프로그램은 셸 없이 실행되고, 30초 안에 최대 1 MiB의 사용량 JSON을 출력해요. 실패한 프로그램은 번호가 붙은 `command_failed` 문제를 만들고, 이번 실행에서 `blind` 선택을 비활성화해요.

옵션을 반복해서 주면 여러 출처를 합칠 수 있어요. 각 풀은 한 파일이나 한 프로그램에서만 주세요. 남은 풀을 Orca에서 읽으려면 `--usage orca`를 추가하세요.

## 어떻게 정하나요

- 각 사용 한도 창은 사용률로 등급을 받아요. 한도 기준은 정책 파일이 정해요.
- `red`(기본값 85)를 넘으면 `RED`예요. `amber`(60)부터 `red`까지는 `AMBER`예요. `amber` 미만이면 `GREEN`이에요.
- 가장 나쁜 창이 그 풀의 등급을 정해요.
- `RED` 풀은 쓸 수 없어요. 이 규칙은 `--allow-overflow`만 바꿀 수 있고, 유료 추가 사용을 허용한 풀에서만 바꿀 수 있어요.
- 측정값이 없거나 알 수 없는 풀은 쓸 수 없어요. 기본값으로 `GREEN`이 되는 일은 없어요.
- 일일 한도: 하루 예산은 14.3%이고, 활동 시간만 계산에 들어가요. 이 예산보다 앞서 쓴 풀에는 벌점이 붙어요.
- 진행 속도가 `GREEN`을 `AMBER`로 바꿀 수 있어요. 진행 속도가 `RED`를 만들지는 않아요.
- 곧 초기화되는 사용 한도: 남은 활동 시간이 16시간 이하인 주간 창은 사용량이 최대값(기본값 98%)을 넘지 않으면 만료 예정이에요. 이 창은 `GREEN`이고, 주간 사용량에 벌점이 붙지 않아요.

## 옵션

`modelier route`가 받는 옵션은 다음과 같아요.

| 옵션 | 의미 |
|---|---|
| `--policy <file>` | 정책 파일이에요. 없으면 `~/.config/modelier/config.json`을 써요. |
| `--tier <tier>` | `trivial`, `fast`, `standard`, `frontier` 중 하나예요. 필수예요. |
| `--domain <domain>` | 작업의 종류예요. 예를 들어 `coding`이에요. 필수예요. |
| `--author <route>` | 검토할 작업을 쓴 모델의 route ID예요. 그 모델과 같은 벤더를 모두 제외해요. 여러 번 줄 수 있고 `--exclude-vendor`와 함께 쓸 수 있어요. |
| `--exclude-vendor <name>` | 제외할 벤더예요. 여러 번 줄 수 있어요. |
| `--allow-overflow <pool>` | 한 풀에 유료 추가 사용을 허용해요. 여러 번 줄 수 있어요. |
| `--usage <source>` | `orca`, 파일, 또는 표준 입력은 `-`예요. 여러 번 줄 수 있어요. 출처 옵션을 하나도 주지 않으면 Orca가 기본값이에요. |
| `--usage-command <text>` | 사용량 JSON을 공급하는 프로그램과 인자예요. 여러 번 줄 수 있어요. |
| `--max-age <seconds>` | 측정값의 최대 나이예요. 기본값은 1800이에요. |
| `--now <time>` | 테스트용 시계예요. 출처가 파일이나 표준 입력일 때만 쓸 수 있어요. |
| `--json` | JSON 객체 하나를 출력해요. 이 옵션이 없으면 사람이 읽는 텍스트로 출력해요. |

## route 종료 코드

| 코드 | 의미 |
|---|---|
| 0 | 배정을 쓸 수 있어요. |
| 3 | 쓸 수 있는 배정이 없어요. |
| 2 | 옵션, 정책, 사용량 파일 중 하나가 올바르지 않아요. |

## 프라이버시

- `orca account list --json`에서 `result.rateLimits`만 읽어요.
- 사용률, 창 길이, 초기화 시각, 갱신 시각만 복사해요.
- 이메일, 계정 ID, 요금제, 오류 문구, 설명은 복사하지 않아요.
- Orca의 원본 출력을 파일, 로그, 오류 메시지에 쓰지 않아요.
- 오류에는 명령 문구와 프로그램 출력이 들어가지 않아요. 풀 중복 오류에는 정책에 있는 풀 이름만 들어가요.

## 상태와 로드맵

아직 초기 버전이라 명령이 바뀔 수 있어요. 지금은 `route`, `status`, `leader`, `failover`, `scan`, `score`, `plan`, `choices`, `handoff`, `reservations`, `release`, `hook`, `mcp` 명령이 있어요. 다음 계획은 [로드맵](docs/ROADMAP.md)에 있어요.

## 라이선스

[MIT](LICENSE)
