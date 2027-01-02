"""Resolve project boundaries from build metadata before looking at source."""

import configparser
import fnmatch
from functools import cache
import json
import os
from pathlib import Path
import re
import tomllib

from messages import say
from storage import digest, git, local, read, require, source

PRUNE = {
    ".git",
    ".hg",
    ".svn",
    ".health-keeper",
    ".gradle",
    ".terraform",
    "obj",
    "bower_components",
    ".bundle",
    "DerivedData",
    "Pods",
    "assets",
    "logs",
    "coverage-reports",
    ".venv",
    "venv",
    ".idea",
    "node_modules",
    "vendor",
    "dist",
    "build",
    ".next",
    "target",
    "coverage",
    "out",
    "__pycache__",
    ".cache",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "generated",
    "generated-sources",
    "docs",
    "doc",
    "documentation",
    "site-packages",
}
CONFIG = {
    "go": ["go.mod", "go.work", "go.sum", "go.work.sum", ".golangci.*"],
    "py": [
        "pyproject.toml",
        "setup.cfg",
        "setup.py",
        "requirements*.txt",
        "Pipfile",
        "tox.ini",
        "pytest.ini",
        "ruff.toml",
        ".ruff.toml",
        "mypy.ini",
        ".mypy.ini",
        ".flake8",
        "pyrightconfig.json",
        ".pylintrc",
    ],
    "js": [
        "package.json",
        "tsconfig*.json",
        "jsconfig*.json",
        "pnpm-workspace.yaml",
        "eslint.config.*",
        ".eslintrc*",
        "vite.config.*",
        "jest.config.*",
        "vitest.config.*",
        "next.config.*",
        "biome.json*",
        "turbo.json",
        "nx.json",
    ],
    "jvm": [
        "build.gradle*",
        "settings.gradle*",
        "gradle.properties",
        "gradle/libs.versions.toml",
        "pom.xml",
        "detekt.y*ml",
        ".editorconfig",
    ],
}
PARSER_HINTS = {
    "py": {".py", ".pyi"},
    "go": {".go"},
    "js": {".js", ".jsx", ".ts", ".tsx", ".cjs", ".mjs", ".cts", ".mts", ".vue", ".svelte"},
    "jvm": {".kt", ".kts", ".java"},
}
LOCKS = {
    "poetry.lock",
    "uv.lock",
    "Pipfile.lock",
    "pnpm-lock.yaml",
    "package-lock.json",
    "yarn.lock",
    "gradle.lockfile",
    "bun.lock",
}
# Build files establish project boundaries even without a Git inventory.
BUILD = {
    "Makefile",
    "GNUmakefile",
    "CMakeLists.txt",
    "meson.build",
    "BUILD",
    "BUILD.bazel",
    "Justfile",
    "justfile",
    "Dockerfile",
    "Jenkinsfile",
    "Cargo.toml",
    "composer.json",
    "Gemfile",
    "Rakefile",
    "mix.exs",
    "Package.swift",
    "pubspec.yaml",
    "build.zig",
    "project.clj",
    "dune-project",
    "build.sbt",
    "Taskfile.yml",
    "Taskfile.yaml",
    "project.json",
    "deno.json",
    "rebar.config",
    "build.xml",
}
LOCKS.update({"Cargo.lock", "Gemfile.lock", "mix.lock", "composer.lock", "pubspec.lock"})
OTHER = {".gitattributes", ".pre-commit-config.yaml", ".dockerignore", "buildspec.yml"}
NON_CODE = re.compile(
    r"(?i)(?:readme|license|copying|changelog|authors|notice|contributing)(?:[. -].*)?$"
    r"|.*\.(?:mdx?|rst|adoc|txt|rtf|pdf|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|csv|tsv|log|zip|tar|gz|map|jar|class|pyc|o|so|dll|exe)$"
)
PRIVATE = re.compile(
    r"(?i)^(?:\.env(?:\..*)?|\.envrc|\.netrc|\.npmrc|\.pypirc|\.git-credentials|\.htpasswd|\.dockercfg"
    r"|id_(?:rsa|ed25519|ecdsa|dsa).*|(?:secrets?|credentials)(?:\.(?:ya?ml|json|toml|ini|env|txt|properties))?"
    r"|service-account.*\.json|(?:.*\.)?kubeconfig|.*\.tfvars(?:\.json)?|.*\.tfstate(?:\.backup)?"
    r"|.*\.(?:key|pem|p12|pfx|jks|keystore|ppk))$"
)


def attributes(names):
    flags = {}
    data = b"".join(os.fsencode(n) + b"\0" for n in names)
    result = git("check-attr", "-z", "--stdin", "--all", stdin=data)
    parts = iter(result.stdout.split(b"\0"))
    for path, key, value in zip(parts, parts, parts):
        if key in {
            b"linguist-generated",
            b"linguist-vendored",
            b"linguist-documentation",
            b"linguist-detectable",
            b"binary",
        } and value in (b"set", b"true"):
            flags.setdefault(os.fsdecode(path), set()).add(os.fsdecode(key))
    return flags


def project_hints():
    """Optional declarative metadata, never a shell command or a program."""
    data = read("project.json", {})
    require(data.keys() <= {"version", "roots", "entries", "edges"}, say("bad_hint_keys"))
    edges = data.get("edges", {})
    require(isinstance(edges, dict), say("bad_hint_edges"))
    for group in [data.get("roots", []), data.get("entries", []), list(edges), *edges.values()]:
        require(isinstance(group, list), say("hint_list_required"))
        for path in group:
            require(
                isinstance(path, str)
                and path
                and not Path(path).is_absolute()
                and ".." not in Path(path).parts
                and str(Path(path)) == path
                and not PRUNE.intersection(Path(path).parts),
                say("bad_hint_path", path=path),
            )
    return data


def paths():
    @cache
    def inside(folder):
        if folder == Path("."):
            return True
        return inside(folder.parent) and not folder.is_symlink() and not (folder / ".git").exists()

    items = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".").stdout
    names = {os.fsdecode(p) for p in items.split(b"\0") if p}
    # Left out without a trace: our own records must not change the snapshot.
    return sorted(name for name in names if ".the-factory" not in Path(name).parts and inside(Path(name).parent))


def untracked(files):
    """The paths among `files` that git does not track, sorted. Kept out of the map: committing a file as it is must
    not change the snapshot."""
    tracked = git("ls-files", "-z", "--cached", "--", ".").stdout.split(b"\0")
    return sorted(set(files) - {os.fsdecode(p) for p in tracked})


def config_type(p):
    if p.name in BUILD or p.suffix in {".csproj", ".fsproj", ".vbproj", ".sln", ".gemspec", ".cabal"}:
        return "generic"
    if p.name in OTHER or p.name in LOCKS or str(p).startswith(".github/workflows/"):
        return "config"
    for lang, patterns in CONFIG.items():
        if any(p.match(pattern) for pattern in patterns):
            return lang
    return None


def jsonc(raw):
    # Preserve strings (URLs and glob patterns in particular).
    token = r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/'
    clean = re.sub(token, lambda m: m[0] if m[0].startswith('"') else " ", raw, flags=re.DOTALL)
    return json.loads(re.sub(r",\s*([}\]])", r"\1", clean))


def matches(rel, pattern):
    pattern = str(pattern).removeprefix("./").rstrip("/")
    if pattern.endswith("/**/*"):
        pattern = pattern[:-5]
    return (
        rel == pattern
        or rel.startswith(pattern + "/")
        or fnmatch.fnmatchcase(rel, pattern)
        or ("**/" in pattern and matches(rel, pattern.replace("**/", "", 1)))
    )


def metadata(files, notes):
    projects = {}
    for path, lang in sorted(files.items()):
        p = Path(path)
        if lang == "config":
            continue
        root = str(p.parent)
        name = p.name
        primary = name in {
            "go.mod",
            "go.work",
            "pyproject.toml",
            "setup.cfg",
            "setup.py",
            "Pipfile",
            "package.json",
            "jsconfig.json",
            "tsconfig.json",
            "pom.xml",
            "build.gradle",
            "build.gradle.kts",
            "settings.gradle",
            "settings.gradle.kts",
        } or name.startswith("requirements")
        if not primary and lang != "generic":
            continue
        spec = projects.setdefault(root, {}).setdefault(
            lang, {"manifests": [], "roots": [], "entries": [], "exclude": [], "checks": []}
        )
        spec["manifests"].append(path)
        raw = source(path).decode("utf-8-sig", "replace")
        try:
            if lang == "generic":
                if name in {
                    "Makefile",
                    "GNUmakefile",
                    "Justfile",
                    "justfile",
                    "Rakefile",
                    "Taskfile.yaml",
                    "Taskfile.yml",
                }:
                    runner = {
                        "Justfile": "just",
                        "justfile": "just",
                        "Rakefile": "rake",
                        "Taskfile.yaml": "task",
                        "Taskfile.yml": "task",
                    }.get(name, "make")
                    targets = re.findall(r"(?m)^[ ]*(?:task +:)?(test|lint|typecheck|check)\s*(?=[: ,]|$)", raw)
                    spec["checks"].extend(f"{runner} {k}" for k in sorted(set(targets)))
                elif name == "Cargo.toml":
                    data = tomllib.loads(raw)
                    spec["workspace"] = data.get("workspace", {}).get("members", [])
                    spec["entries"].extend(b["path"] for b in data.get("bin", []) if "path" in b)
                    spec["checks"].append("cargo test --offline --locked")
                elif name == "composer.json":
                    data = json.loads(raw)
                    spec["checks"].extend(
                        "composer run-script " + k for k in ("test", "lint", "check") if k in data.get("scripts", {})
                    )
                elif name == "Dockerfile":
                    spec["entries"].extend(re.findall(r"(?im)^ENTRYPOINT\s+(.+)$", raw))
            elif name == "go.mod":
                module = re.search(r'(?m)^\s*module\s+"?([^"\s]+)', raw)
                require(module, say("missing_module"))
                spec["name"] = module[1]
                spec["checks"] = ["go vet ./...", "go test ./..."]
            elif name == "go.work":
                spec["workspace"] = re.findall(r"(?m)^\s*(?:use\s+)?(\.[^ \n]+)", raw)
            elif name == "package.json":
                data = jsonc(raw)
                spec["name"] = data.get("name", "")
                spec["workspace"] = data.get("workspaces", [])
                for key in ("main", "module", "bin", "exports", "browser"):
                    if key in data:
                        spec["entries"].extend(re.findall(r'"(\.?/?[^"]+\.[mc]?[jt]sx?)"', json.dumps(data[key])))
                spec["checks"] = [
                    "npm run " + k for k in ("lint", "typecheck", "type-check", "test") if k in data.get("scripts", {})
                ]
            elif name in {"jsconfig.json", "tsconfig.json"}:
                data = jsonc(raw)
                compiler = data.get("compilerOptions", {})
                spec.update(
                    include=data.get("include", []),
                    files=data.get("files", []),
                    base=compiler.get("baseUrl", ""),
                    aliases=compiler.get("paths", {}),
                    references=data.get("references", []),
                )
                spec["exclude"] += data.get("exclude", [])
                if compiler.get("outDir"):
                    spec["exclude"].append(compiler["outDir"])
                if data.get("extends"):
                    notes.append(f"{path} · {say('inherited_config')}")
            elif name == "pyproject.toml":
                data = tomllib.loads(raw)
                tool = data.get("tool", {})
                setup = tool.get("setuptools", {})
                packages = setup.get("packages", {})
                if isinstance(packages, dict):
                    spec["roots"] += packages.get("find", {}).get("where", [])
                spec["roots"] += list(setup.get("package-dir", {}).values())
                spec["roots"] += [item.get("from", ".") for item in tool.get("poetry", {}).get("packages", [])]
                spec["roots"] += (
                    tool.get("hatch", {}).get("build", {}).get("targets", {}).get("wheel", {}).get("packages", [])
                )
                spec["workspace"] = tool.get("uv", {}).get("workspace", {}).get("members", [])
                spec["entries"] += list(data.get("project", {}).get("scripts", {}).values())
                spec["entries"] += list(tool.get("poetry", {}).get("scripts", {}).values())
                spec["testpaths"] = tool.get("pytest", {}).get("ini_options", {}).get("testpaths", [])
                for key, cmd in [
                    ("pytest", "pytest"),
                    ("ruff", "ruff check ."),
                    ("mypy", "mypy ."),
                    ("pyright", "pyright"),
                ]:
                    if key in tool:
                        spec["checks"].append(cmd)
            elif name == "setup.cfg":
                cfg = configparser.ConfigParser(interpolation=None)
                cfg.read_string(raw)
                spec["roots"] += cfg.get("options.packages.find", "where", fallback="").split()
                if cfg.has_section("tool:pytest"):
                    spec["checks"].append("pytest")
            elif lang == "jvm":
                spec["roots"] += re.findall(r'(?:srcDirs?\s*(?:=|\()?\s*["\x27]|<sourceDirectory>)([\w./-]+)', raw)
                spec["entries"] += re.findall(r'mainClass\w*\s*=?\s*(?:\.set\()?["\x27]([\w.]+)', raw)
                if name.startswith("settings."):
                    spec["workspace"] = re.findall(r'["\x27](:[\w:-]+)["\x27]', raw)
                if name.startswith("build.") or name == "pom.xml":
                    spec["checks"] = ["mvn -o test" if name == "pom.xml" else "gradle --offline check"]
        except (ValueError, TypeError, AttributeError, configparser.Error) as exc:
            notes.append(f"{path} · {say('bad_config', error=type(exc).__name__)}")
    for path, lang in files.items():
        p = Path(path)
        spec = projects.get(str(p.parent), {}).get(lang)
        check = {
            "pytest.ini": "pytest",
            "ruff.toml": "ruff check .",
            ".ruff.toml": "ruff check .",
            "mypy.ini": "mypy .",
            ".mypy.ini": "mypy .",
            "pyrightconfig.json": "pyright",
            ".flake8": "flake8",
        }.get(p.name)
        if spec and check:
            spec["checks"].append(check)
        if (
            spec
            and path.endswith("requirements.txt")
            and re.search(r"(?im)^pytest\b", source(path).decode(errors="replace"))
        ):
            spec["checks"].append("pytest")
        if spec and lang == "go" and p.name.startswith(".golangci"):
            spec["checks"].append("golangci-lint run")
    return projects


def in_scope(lang, spec, rel):
    if lang == "go":
        return "testdata" not in Path(rel).parts[:-1] and not any(
            part.startswith((".", "_")) for part in Path(rel).parts
        )
    if lang == "py" and spec["roots"]:
        # Declared package roots, entry scripts and tests take precedence over discovery.
        roots = [*spec["roots"], *spec.get("testpaths", []), "tests", "test", "scripts", "tools"]
        return (
            "/" not in rel
            or any(d in (".", "") or matches(rel, d) for d in roots)
            or any(rel.startswith(str(e).split(":")[0].replace(".", "/") + ".") for e in spec["entries"])
        )
    if lang == "jvm":
        return bool(re.search(r"(^|/)src/[^/]+/(java|kotlin)/", rel) or any(matches(rel, d) for d in spec["roots"]))
    if lang == "js":
        if rel in spec.get("files", []):
            return True
        if any(matches(rel, pat) for pat in spec["exclude"]):
            return False
        include = spec.get("include", [])
        if include or spec.get("files"):
            return any(matches(rel, pattern) for pattern in include)
    return True


def discover():
    names, configs, notes, omitted = [], {}, [], {}
    hints = project_hints()
    inventory = paths()
    flags = attributes(inventory)
    for path in inventory:
        p = Path(path)
        excluded = next((d for d in p.parts[:-1] if d in PRUNE), None)
        attrs = flags.get(path, set()) - {"linguist-detectable"}
        if excluded:
            omitted[excluded] = say("excluded_folder")
        elif PRIVATE.match(p.name) or any(x in {".ssh", ".aws", ".secrets"} for x in p.parts):
            continue
        elif attrs:
            omitted[path] = say("git_attribute", names=", ".join(sorted(attrs)))
        elif p.is_symlink() or p.absolute() != p.resolve():
            notes.append(f"{path} · {say('symlink_excluded')}")
        elif not p.is_file():
            if p.is_dir():
                notes.append(f"{path} · {say('submodule')}")
        elif kind := config_type(p):
            configs[path] = kind
        elif p.name not in {".gitignore", ".DS_Store"}:
            names.append(path)

    projects = metadata(configs, notes)
    indexed = bool(git("ls-files", "--cached", "-z", "--", ".").stdout)
    roots = hints.get("roots", [])
    require(
        projects or indexed or roots,
        say("no_metadata", path=local("project.json")),
    )
    entries = list(hints.get("entries", []))
    checks = set()
    for root, langs in projects.items():
        for spec in langs.values():
            entries.extend(f"{root} · {entry}" for entry in spec["entries"])
            checks.update((root, cmd) for cmd in spec["checks"])

    files = {path: {"kind": "config", "root": str(Path(path).parent)} for path in configs}
    generic_roots = set()
    for path in names:
        p = Path(path)
        owner = next((str(parent) for parent in p.parents if str(parent) in projects), None)
        declared = any(root == "." or path == root or path.startswith(root + "/") for root in roots)
        if owner is None and not indexed and not declared:
            omitted[path] = say("outside_project")
            continue
        if "linguist-detectable" not in flags.get(path, ()) and NON_CODE.fullmatch(p.name):
            continue
        if re.search(r"(\.generated\.|\.gen\.|\.pb\.go$|\.min\.(?:css|js)$|_generated\.)", p.name):
            omitted[path] = say("generated")
            continue

        # Metadata owns selection. Suffixes only choose an optional, more precise parser.
        root = owner or "."
        kind = next((k for k, extensions in PARSER_HINTS.items() if p.suffix in extensions), "generic")
        spec = projects.get(root, {}).get(kind)
        if spec and not declared and not in_scope(kind, spec, str(p.relative_to(root))):
            omitted[path] = say("outside_roots")
            continue
        if not spec:
            generic_roots.add(root)
        files[path] = {"kind": kind, "root": root}

    for path in list(files):
        raw = source(path)
        if b"\0" in raw or raw.startswith(b"version https://git-lfs.github.com/spec/"):
            omitted[path] = say("binary")
            del files[path]
            continue
        if files[path]["kind"] != "config" and re.search(
            rb"(?im)^\s*(?://|#|/\*|\*)\s*(?:Code generated .*DO NOT EDIT|@generated\b|auto-generated\b)", raw[:1024]
        ):
            omitted[path] = say("generated_mark")
            del files[path]
            continue
        files[path]["hash"] = digest(raw)

    require(
        any(f["kind"] != "config" for f in files.values()), say("no_source")
    )
    edges = hints.get("edges", {})
    for path in [*hints.get("entries", []), *edges, *(d for group in edges.values() for d in group)]:
        require(path in files, say("unknown_hint_target", path=path))
    result = {
        "projects": projects,
        "files": files,
        "entries": sorted(set(entries)),
        "notes": sorted(set(notes)),
        "excluded": omitted,
        "checks": sorted([list(c) for c in checks]),
    }
    if generic_roots or hints:
        result["inventory"] = {"git": indexed, "roots": sorted(generic_roots), "metadata": hints}
    return result
