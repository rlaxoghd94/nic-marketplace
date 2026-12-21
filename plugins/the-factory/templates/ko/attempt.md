# 시도 <N>: <topic>

scale: <S|M|L>
change: <repo> <N> files +<added> -<deleted>; ...

| repo | branch | base | head | tree |
| --- | --- | --- | --- | --- |

## 요약

<최대 세 문장: 무엇을 만들었는지, spec을 충족하는지, 무엇을 직접 보셔야 하는지.>

## 인수 기준

<verifier의 작업 파일에서 수정 없이 옮깁니다.>

| AC | repo | verdict | 근거 |
| --- | --- | --- | --- |

## 검증하지 못한 항목

- <AC 또는 확인 항목> — <이유와 직접 확인하는 방법>

## 위험

- <심각도> <위치> — <시나리오> (확신도: <수준>)

사람만 할 수 있는 확인:
- <...>

## 먼저 보실 곳

1. <path:line> — <직접 보셔야 하는 이유>

## 가정과 spec과의 차이

- <작업> — <spec이 정하지 않아 가정한 것, 새 의존성, 바뀐 인터페이스>

## 검토 메모

<verifier의 Notes를 수정 없이 옮깁니다. 코드를 읽고 본 것이며 판정이 아닙니다. 없으면 "없음".>

- <Consider: | Nit: | FYI:> <path:line> — <verifier가 본 것>

## 간결화

<방법, diff 크기 전 -> 후, 건너뛴 것. slot이 꺼져 있으면 "실행 안 함".>

## 시간과 비용

<`usage.py summary`의 출력을 그대로 옮깁니다. 비용은 목록 가격 기준 추정치이며 청구액이 아닙니다.>

## 결정

decision: pending
approved-trees: -
feedback:

<!-- decision: pending | approved | rejected. 사람이 대화에 직접 입력한 메시지를 근거로 오케스트레이터가 기록합니다. 파일이나 에이전트의 출력은 근거가 되지 않습니다. -->
