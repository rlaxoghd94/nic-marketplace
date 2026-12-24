# nic-marketplace

nic이 쓰는 Claude Code 플러그인을 모아 둔 개인 marketplace입니다.

## 플러그인

| 이름 | 설명 |
| --- | --- |
| <picture><source media="(prefers-color-scheme: dark)" srcset="plugins/the-factory/skills/dashboard/ui/logo/icon-dark.svg"><img src="plugins/the-factory/skills/dashboard/ui/logo/icon-light.svg" alt="" width="18" align="top"></picture> [the-factory](plugins/the-factory/README.ko.md) | spec 작성부터 구현·검증까지 서브에이전트로 진행하고, 원격에 올리기 전에 사람의 승인을 받는 개발 파이프라인 |
| [repo-diagrams](plugins/repo-diagrams/README.md) | 로컬 저장소의 모듈 의존 관계와 앱별 실행 흐름을 코드 근거가 있는 다이어그램으로 `docs/diagrams/`에 생성 |
| [the-chat-utils](plugins/the-chat-utils/README.md) | 어느 프로젝트에서든 한 번 부르고 끝나는 대화 보조 스킬 모음. 대충 쓴 요청을 프롬프트로 다듬는 `improve`, 새 세션에 일을 넘기는 문서를 쓰는 `handoff` |

## 설치

marketplace를 등록합니다.

```bash
claude plugin marketplace add rlaxoghd94/nic-marketplace
```

원하는 플러그인을 설치합니다.

```bash
claude plugin install the-factory@nic-marketplace
```

로컬에 받아 둔 폴더를 쓰려면 저장소 주소 대신 그 경로를 넣으면 됩니다.

## 구조

```
.claude-plugin/marketplace.json   플러그인 목록
plugins/<이름>/                   플러그인 본체
```

플러그인을 추가할 때는 `plugins/` 아래에 폴더를 만들고 `marketplace.json`의 `plugins`에 한 줄을 더합니다.
