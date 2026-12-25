"""Create the device's publish credential once. Only print its SHA-256 verifier."""

import hashlib
import secrets
from pathlib import Path

directory = Path.home() / ".config/groove"
directory.mkdir(mode=0o700, parents=True, exist_ok=True)
path = directory / "publisher.env"
if not path.exists():
    with path.open("x") as f:
        path.chmod(0o600)
        f.write("PUBLISH_TOKEN=" + secrets.token_urlsafe(48) + "\n")
token = path.read_text().strip().removeprefix("PUBLISH_TOKEN=")
assert len(token) == 64 and "\n" not in token
print("Publish verifier", hashlib.sha256(token.encode()).hexdigest())
