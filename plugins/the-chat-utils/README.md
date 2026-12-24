# the-chat-utils

어느 프로젝트에서든 한 번 부르고 끝나는 작은 대화 보조 스킬 모음입니다. 여러 단계에 걸친 개발 흐름은 [the-factory](../the-factory/README.ko.md)가 맡습니다.

## 스킬

| 명령 | 인자 | 하는 일 |
| --- | --- | --- |
| `/the-chat-utils:improve` | `<대충 쓴 요청>` | 요청을 목표, 범위, 제약, 완료 조건, 건드리지 말 것으로 다듬어 보여 주고, 확인을 받은 뒤 그 일을 시작합니다. |
| `/the-chat-utils:handoff` | `[주제] [지시]` | 새 세션이 파일 하나만 읽고 이어 갈 수 있는 인계 문서를 씁니다. |

두 스킬 모두 사람이 직접 부를 때만 실행됩니다.

### improve

대화와 코드베이스에서 알 수 있는 것은 스스로 채우고, 채울 수 없는 곳만 최대 3개까지 묻습니다. 빈 곳이 없으면 질문 없이 바로 다듬습니다. 다듬는 틀은 `skills/improve/template.md`에 있고, 이 파일만 고치면 됩니다.

### handoff

초안을 먼저 보여 주고, 확인을 받은 뒤 파일로 씁니다. 사용자가 직접 말한 것은 `[사용자]`, Claude가 추론한 것은 `[추론]`으로 표시합니다.

- 기본 위치: 세션을 연 디렉토리
- 기본 이름: `handoff-YYYYMMDD-<주제>-NNN.md`. `NNN`은 `001`부터 시작하고, 같은 날짜와 주제의 파일이 있으면 다음 번호를 씁니다.
- 주제를 생략하면 대화에서 정합니다.
- 지시에는 저장 위치, 강조할 내용, 언어 등을 자유롭게 적습니다. 예: `/the-chat-utils:handoff 결제-재시도 ~/notes 아래에 저장하고 남은 일 위주로`

스킬은 파일을 커밋하거나 push하지 않습니다. 문서의 틀은 `skills/handoff/template.md`에 있습니다.

## 설치

```bash
claude plugin install the-chat-utils@nic-marketplace
```
