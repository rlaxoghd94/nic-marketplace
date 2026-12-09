"""Check the actual tools used by this Python interpreter before analyzing a repo."""

import argparse
import hashlib
from importlib import import_module
import json
import shutil
import subprocess
import sys
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FONT_SHA256 = "76f45ef4a6bcff344c837c95a7dcc26e017e38b5846d5ae0cdcb5b86be2e2d31"


def git(repo, *args):
    result = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Git 저장소와 첫 커밋이 필요합니다.")
    return result.stdout.strip()


def check(repo, stage):
    errors = []
    if sys.version_info < (3, 10):
        errors.append("Python 3.10 이상을 설치하세요.")
    if not shutil.which("git"):
        errors.append("Git을 설치하세요.")
    if not shutil.which("d2"):
        errors.append("D2 설치: https://d2lang.com/tour/install/ (예: brew install d2)")
    else:
        probe = subprocess.run(
            ["d2", "validate", "--allow-local-files=false", "-"],
            input="a -> b\n",
            text=True,
            capture_output=True,
        )
        if probe.returncode:
            errors.append(
                "D2 validate --allow-local-files=false를 지원하는 D2가 필요합니다 (검증 버전 0.10.1)."
            )
    if not shutil.which("rsvg-convert"):
        errors.append(
            "rsvg-convert 설치: brew install librsvg 또는 apt install librsvg2-bin"
        )
    try:
        from PIL import ImageFont

        import_module("yaml")
        font = ASSETS / "font.ttf"
        face = ImageFont.truetype(str(font), 14, layout_engine=ImageFont.Layout.BASIC)
        face.getlength("한글 Aa")
        if (
            hashlib.sha256(font.read_bytes()).hexdigest() != FONT_SHA256
            or not (ASSETS / "OFL.txt").is_file()
            or face.getname()[0] != "NanumGothic"
        ):
            errors.append("번들 폰트와 OFL을 포함한 플러그인을 다시 설치하세요.")
    except (ImportError, AttributeError):
        errors.append(
            "같은 Python 가상환경에서 python -m pip install --upgrade PyYAML Pillow 를 실행하세요."
        )
    except OSError as exc:
        errors.append(f"번들 폰트를 읽지 못했습니다. 플러그인을 다시 설치하세요. {exc}")
    if errors:
        raise ValueError("\n".join(errors))
    repo = repo.resolve()
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("대상 Git 리포지토리 루트를 지정하세요.")
    stage = stage.resolve()
    if stage.is_relative_to(repo) or repo.is_relative_to(stage):
        raise ValueError("임시 작업 디렉터리는 리포지토리 밖에 두세요.")
    stage.mkdir(parents=True, exist_ok=True)
    if any(stage.iterdir()):
        raise ValueError("빈 임시 작업 디렉터리를 지정하세요.")
    dirty = bool(git(repo, "status", "--porcelain", "--untracked-files=normal"))
    head = git(repo, "rev-parse", "HEAD")
    version = head[:7] + ("-dirty" if dirty else "")
    (stage / ".run.json").write_text(
        json.dumps({"repo": str(repo), "head": head, "version": version})
    )
    if dirty:
        print("경고: 시작 시 Git 작업 트리에 미커밋 변경이 있습니다.", file=sys.stderr)
    print(version)
    return version


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", type=Path)
    cli.add_argument("stage", type=Path)
    args = cli.parse_args()
    try:
        check(args.repo, args.stage)
    except (OSError, ValueError) as exc:
        cli.exit(1, f"{exc}\n")
