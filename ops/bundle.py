"""Create deployment bundles from explicit source allowlists. No local secrets or DB."""

import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PI = [
    "agent/*.py",
    "agent/requirements.txt",
    "ops/inspect-pi.sh",
    "ops/install-pi.sh",
    "ops/groove.service",
    "docs/pi.md",
]
CLOUD = [
    "backend/*.py",
    "backend/*.txt",
    "frontend/package*.json",
    "frontend/index.html",
    "frontend/tsconfig.json",
    "frontend/src/*.ts",
    "frontend/src/*.tsx",
    "frontend/src/*.css",
    "frontend/public/*.svg",
    "frontend/public/*.png",
    "migrations/*.py",
    "migrations/versions/*.py",
    "alembic.ini",
    "Dockerfile",
    ".dockerignore",
    "compose.yaml",
    "ops/deploy.sh",
    "ops/Caddyfile",
    "docs/deploy.md",
    "docs/operations.md",
]


def pack(name, patterns):
    dest = ROOT / "dist" / ("groove-" + name + ".tar.gz")
    dest.parent.mkdir(exist_ok=True)
    with tarfile.open(dest, "w:gz") as archive:
        for pattern in patterns:
            files = sorted(ROOT.glob(pattern))
            if not files:
                raise FileNotFoundError(pattern)
            for path in files:
                if path.is_symlink() or not path.is_file() or path.name.startswith(".env"):
                    raise ValueError(path)
                archive.add(path, arcname=path.relative_to(ROOT).as_posix(), recursive=False)
    print(dest)


def source():
    extra = [
        "README.md",
        ".gitignore",
        ".gitattributes",
        ".env.example",
        "docs/*.md",
        "docs/preview.png",
        "tests/*.py",
        "requirements.txt",
        "ops/*.py",
        "ops/*.ps1",
        "pyproject.toml",
        "frontend/e2e/*.ts",
        "frontend/playwright.config.ts",
    ]
    dest = ROOT / "dist" / "groove-source.zip"
    files = {path for pattern in PI + CLOUD + extra for path in ROOT.glob(pattern)}
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(files):
            if not path.is_file() or path.is_symlink():
                raise ValueError(path)
            bundle.write(path, "groove/" + path.relative_to(ROOT).as_posix())
    print(dest)


if __name__ == "__main__":
    pack("pi", PI)
    pack("cloud", CLOUD)
    source()
