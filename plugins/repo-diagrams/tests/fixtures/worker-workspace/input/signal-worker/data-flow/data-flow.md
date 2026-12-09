# 경보 출력과 재시도

`workers/signal-worker/alert_worker.py#process`는 watch 레코드를 출력하고 ACK 파일을 확인합니다. 1초 안에 ACK를 확인하지 못하면 urgent 레코드를 한 번 더 출력합니다. 그 뒤 최대 2초를 기다리고 다음 입력으로 넘어갑니다.

이 경로에는 실패한 레코드를 보내는 DLQ와 처리 이력을 저장하는 중복 제거 장치가 없습니다. 같은 입력을 다시 받으면 watch 레코드가 다시 출력됩니다.
