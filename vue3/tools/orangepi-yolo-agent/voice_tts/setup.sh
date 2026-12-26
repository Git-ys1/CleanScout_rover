#!/bin/sh
# Prepare Ubuntu's Mandarin synthesizer inside Agent without changing OS packages.
set -eu
cd "$(dirname "$0")"
mkdir -p packages runtime
(
    cd packages
    apt-get download espeak-ng libespeak-ng1 espeak-ng-data libpcaudio0 libsonic0
    for archive in ./*.deb; do
        dpkg-deb --extract "$archive" ../runtime
    done
)
sh ./speak.sh --voices=cmn
