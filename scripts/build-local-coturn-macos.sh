#!/bin/sh
# Build the pinned native test tool in a new local directory.
set -eu
archive=${1:?usage: build-local-coturn-macos.sh SOURCE.tar.gz NEW_BUILD_DIRECTORY}
build=${2:?missing new build directory}
expected=dc3a529fd9956dc8771752a7169c5ad4c18b9deef3ec96049de30fabf1637704
actual=$(shasum -a 256 "$archive" | cut -d ' ' -f 1)
[ "$actual" = "$expected" ] || { echo "unexpected coturn 4.6.3 source digest" >&2; exit 1; }
ssl=$(brew --prefix openssl@3)
event=$(brew --prefix libevent)
check_ssl() {
    libs=$(otool -L "$1" | awk '$1 ~ /\/lib(ssl|crypto)[.]/ {print $1}')
    [ "$(printf '%s\n' "$libs" | sort)" = "$(printf '%s\n' "$ssl/lib/libcrypto.3.dylib" "$ssl/lib/libssl.3.dylib" | sort)" ] ||
        { echo "expected Homebrew OpenSSL 3 in $1" >&2; exit 1; }
}
check_ssl "$event/lib/libevent_openssl.dylib"
mkdir "$build"
tar -xzf "$archive" -C "$build"
cd "$build/coturn-4.6.3"
export PKG_CONFIG_PATH="$ssl/lib/pkgconfig:$event/lib/pkgconfig"
export SSL_CFLAGS="-I$ssl/include" SSL_LIBS="-L$ssl/lib -lssl -lcrypto"
export TURN_NO_SQLITE=1 TURN_NO_MYSQL=1 TURN_NO_PQ=1 TURN_NO_HIREDIS=1 TURN_NO_MONGO=1
./configure --prefix="$PWD/private"
make -j4
check_ssl bin/turnserver
printf '%s\n' "$PWD/bin/turnserver"
