# 시도 2: checkout-retry

scale: M

| repo | branch | base | head | tree |
| --- | --- | --- | --- | --- |
| api | factory/checkout-retry | main | c81f4a9 | a3f91c2e6b0d |

## 요약

실패한 카드 결제를 최대 세 번까지 간격을 늘려 재시도합니다. 기준 세 개 중 두 개가 통과했고, webhook 재전송 기준은 샌드박스 자격 증명이 없어 실행하지 못했습니다.

## 인수 기준

| AC | repo | verdict | 근거 |
| --- | --- | --- | --- |
| R1-AC1 | api | PASS | `pnpm test retry` 11개 통과 |
| R1-AC2 | api | PASS | 로그에 1초, 2초, 4초 간격 |
| R2-AC3 | api | UNVERIFIED | 샌드박스 자격 증명 필요 |

## 검증하지 못한 항목

- R2-AC3 — webhook 재전송은 샌드박스 자격 증명이 필요함; `PAY_SANDBOX_KEY`를 두고 `pnpm test:webhooks` 실행

## 위험

- 중간 api/src/payments/retry.ts:42 — 타임아웃 뒤 재시도가 늦게 온 성공 응답과 겹칠 수 있음 (확신도: 중간)

사람만 할 수 있는 확인:
- 샌드박스에서 한 번 거절되는 카드로 결제하고 청구가 한 건인지 확인
- 키 유효 기간 24시간이 맞는지 확인

## 먼저 보실 곳

1. api/src/payments/retry.ts:42 — 타임아웃 경로가 재시도 여부를 정함

## 가정과 spec과의 차이

- t2 — 멱등 키는 24시간 유지; spec에 정해진 바 없음

## 간결화

실행 안 함.

## 결정

decision: pending
approved-trees: -
feedback:
