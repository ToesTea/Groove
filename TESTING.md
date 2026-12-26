# Verification
Use the full checkout and its documented environment. Check git status first. Locate test configuration before choosing a runner. For pytest projects run python -m pytest -q path/to/test.py with the real focused path. Use mock providers, fake clocks and disposable storage. Run the broader suite before release.
In the directory containing the frontend package.json use npm ci if a matching lockfile exists, then npm run build (TypeScript + Vite).
Physical Pi: note idle duration, start music, record seconds to first match, switch tracks, replay, restart and compare stored fields. Check reconnect after temporary network loss. Record provider call count and redact logs. Mark hardware checks pending until performed.
