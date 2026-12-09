# Repo Diagrams

Claude Code가 로컬 Git 저장소를 분석해 모듈 의존 관계와 앱별 실행 흐름을 `docs/diagrams/`에 생성합니다.

## 1. 플러그인 설치

```bash
claude plugin marketplace add rlaxoghd94/nic-marketplace
```

```bash
claude plugin install repo-diagrams@nic-marketplace
```

marketplace를 이미 등록했다면 첫 줄 대신 `claude plugin marketplace update nic-marketplace`로 목록을 갱신한 후 두 번째 줄을 실행합니다.

## 2. 실행 환경 준비

Git, D2 CLI와 `rsvg-convert`가 필요합니다. 플러그인은 **uv를 우선 사용**해 Python 3.12와 PyYAML·Pillow를 준비합니다. 첫 실행에는 다운로드가 필요할 수 있습니다. macOS에서는 Homebrew로 준비할 수 있습니다.

```bash
brew install git d2 librsvg uv
```

**uv가 없을 때만** PATH의 `python3`를 사용합니다. Python이 3.10 미만이거나 명령이 없으면 분석 전에 중단합니다. 이 경로를 사용하려면 Python 3.10 이상으로 가상환경을 만들고 같은 터미널에서 Claude Code를 시작합니다.

```sh
python3 -m venv ~/.venvs/repo-diagrams
source ~/.venvs/repo-diagrams/bin/activate
python -m pip install PyYAML Pillow
```

실행할 때마다 플러그인이 의존성을 검사하고, 빠진 항목이 있으면 설치 안내를 출력하고 중단합니다. 한글 폰트는 플러그인에 포함돼 있습니다. [번들 폰트와 OFL 라이선스](https://github.com/google/fonts/tree/main/ofl/nanumgothic)

## 3. 대상 저장소에서 호출

분석할 저장소의 루트에서 Claude Code를 시작합니다. 저장소에는 커밋이 하나 이상 있어야 합니다.

```sh
cd /path/to/your-repository
claude
```

대화창에 다음 요청을 입력합니다.

```text
/repo-diagrams:repo-diagrams 이 저장소의 구조와 앱별 실행 흐름을 문서화해 주세요.
```

Claude가 앱별 주 유형과 근거 파일을 먼저 보여줍니다. 단일 앱은 전체의 핵심 업무로, 모노리포는 독립적으로 실행되는 앱마다 유형을 판단합니다. 분류가 모호하면 Claude가 질문합니다. 분류 후에는 다이어그램을 검증하고 렌더링한 이미지를 확인한 뒤 변경 파일과 생략 사유를 보고합니다.

호출 순서는 시퀀스 그림에서, 구현체 선택 조건은 레이어 그림에서, 타입과 메서드 계약은 클래스 상세도에서 확인합니다. DB 스키마도 필요하면 대화창에서 “ERD도 포함해 주세요”라고 명시합니다. 기본 실행에서는 ERD를 생략합니다.

모든 언어에서 D2에 기록한 타입 바인딩을 앱별 상세도와 대조해 구현 노드와 UML 관계 누락을 검사합니다. 검증기는 Python 상세도에 인용한 팩터리의 정적 생성 분기와 클래스 메서드 인자를 소스와 대조합니다. 누락된 구현체나 인자가 있으면 이름을 출력하고 생성을 중단합니다. Python 이외의 언어와 동적 등록에서는 Claude가 조립 코드를 읽고 바인딩 목록을 작성합니다.

## 4. 결과 확인과 갱신

브라우저에서 대상 저장소의 `docs/diagrams/index.html`을 엽니다. macOS에서는 저장소 루트에서 `open docs/diagrams/index.html`을 실행해도 됩니다. 앱을 선택하고 카드 이미지를 클릭하면 휠로 확대·축소하고 드래그로 이동할 수 있습니다.

- `docs/diagrams/project.yml`에서 앱·공통 모듈의 분류와 의존 관계를 확인합니다.
- `docs/diagrams/facts.yml`에서 모듈 의존 관계를 어떤 명령으로 추출했는지 확인합니다. 추출된 관계가 그림에서 빠지면 생성이 중단되고, 다음 실행은 여기 기록된 방법을 다시 씁니다.
- 컴포넌트 그림은 노드를 Application, Presentation, Business, Domain, Infra 계층 띠로 묶어 보여줍니다. 계층마다 테두리 색과 아이콘이 다르고, 각 계층의 기준은 `skills/repo-diagrams/SKILL.md`에 있습니다.
- 개요 페이지의 카드는 축소 미리보기입니다. 카드를 누르면 확대 뷰어에서 원본 크기로 볼 수 있습니다.
- 각 그림 옆의 같은 이름의 `.md`에서 요소별 코드 근거를 확인합니다. 생략한 종류는 해당 폴더의 `.md`에 사유가 남습니다.
- 코드가 바뀌면 같은 저장소에서 `/repo-diagrams:repo-diagrams 변경된 코드를 반영해 기존 구조도를 갱신해 주세요.`라고 요청합니다. 같은 대상은 기존 파일명을 유지하고, 사라진 대상의 파일은 삭제 목록에 표시합니다.

## 참고

[실행 절차](skills/repo-diagrams/SKILL.md) · [고정 다이어그램 세트](skills/repo-diagrams/references/catalog.md) · [D2와 timing 입력 형식](skills/repo-diagrams/references/grammar.md)

플러그인을 수정했다면 플러그인 루트에서 `sh skills/repo-diagrams/scripts/run-python.sh -m unittest discover -s tests`와 `node --test tests/packing.test.cjs`로 검증합니다.
