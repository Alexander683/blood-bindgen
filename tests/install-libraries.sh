#!/bin/sh
# Installs clang and the libraries of libraries.txt and of the examples on Ubuntu 24.04. SDL3 is not packaged there.
set -eu
APT_OPTS="-o Acquire::Retries=3 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"
# A mirror can hang without an error. In the CI, where this takes a minute, it is stopped and tried again.
if [ -n "${CI:-}" ]; then LIMIT=180; else LIMIT=3600; fi
apt() {
  for try in 1 2 3; do
    sudo timeout -k 10 "$LIMIT" apt-get $APT_OPTS "$@" && return
    sudo dpkg --configure -a || true
  done
  return 1
}
apt update
apt install -y clang pkg-config \
  libarchive-dev libasound2-dev libbrotli-dev libbz2-dev libcairo2-dev libcap-dev libcurl4-openssl-dev libdrm-dev \
  libevent-dev libexpat1-dev libfftw3-dev libflac-dev libfuse3-dev libgif-dev libgit2-dev libglfw3-dev libglib2.0-dev \
  libgmp-dev libgnutls28-dev libhidapi-dev libjack-jackd2-dev libjansson-dev libjpeg-dev liblmdb-dev liblua5.4-dev \
  liblz4-dev liblzma-dev libmariadb-dev libmicrohttpd-dev libmpg123-dev libncurses-dev libnghttp2-dev libogg-dev \
  libopenal-dev libopus-dev libpcap-dev libpcre2-dev libpng-dev libreadline-dev libsdl2-dev libseccomp-dev \
  libsndfile1-dev libsodium-dev libsqlite3-dev libssl-dev libsystemd-dev libtiff-dev libudev-dev libusb-1.0-0-dev \
  libuv1-dev libvorbis-dev libvulkan-dev libwebp-dev libx11-dev libxcb1-dev libyaml-dev libzip-dev libzstd-dev \
  portaudio19-dev uuid-dev zlib1g-dev \
  libcjson-dev libfontconfig-dev libgbm-dev libharfbuzz-dev liblcms2-dev libinput-dev libmagic-dev libsamplerate0-dev \
  libssh-dev libssh2-1-dev liburing-dev libmpfr-dev libmpv-dev libturbojpeg0-dev libxkbcommon-dev
