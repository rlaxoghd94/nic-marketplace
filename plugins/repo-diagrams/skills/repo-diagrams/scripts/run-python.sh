#!/bin/sh
if command -v uv >/dev/null 2>&1; then
    exec uv run --no-project --python 3.12 --with PyYAML --with Pillow python "$@"
fi
if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    exec python3 "$@"
fi
echo 'uv 또는 Python 3.10 이상의 python3가 필요합니다.' >&2
exit 1
