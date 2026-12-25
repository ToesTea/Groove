#!/usr/bin/env bash
# Install an isolated copy from the OS package indexes when the system has no PortAudio.
set -euo pipefail
app="$HOME/.local/share/groove"
arch="$(dpkg-architecture -qDEB_HOST_MULTIARCH 2>/dev/null || echo aarch64-linux-gnu)"
export LD_LIBRARY_PATH="$app/lib/usr/lib/$arch"
if ! "$app/venv/bin/python" -c 'import sounddevice' 2>/dev/null; then
    work="$(mktemp -d)"
    cd "$work"
    apt-get download libportaudio2 libjack-jackd2-0
    for p in *.deb; do dpkg-deb --extract "$p" "$app/lib"; done
    ln -sf libportaudio.so.2 "$LD_LIBRARY_PATH/libportaudio.so"
    ldd "$LD_LIBRARY_PATH/libportaudio.so.2"
    rm -f -- ./*.deb
    rmdir "$work"
    cd "$app"
fi
"$app/venv/bin/python" -c 'import sounddevice; print(sounddevice.query_devices())'
