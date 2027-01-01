#!/bin/sh
# Installs a version of Blood in ~/.blood, checked against its SHA256SUMS: install-blood.sh 0.0.30
set -eu
version=$1
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) system=linux-x86_64 ;;
  Linux-aarch64) system=linux-arm64 ;;
  Darwin-arm64) system=macos-arm64 ;;
  *) echo "Blood has no archive for $(uname -s) $(uname -m)" >&2; exit 1 ;;
esac
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
cd "$folder"
archive=blood-$version-$system.tar.gz
release=https://github.com/anomalyco/blood/releases/download/v$version
curl -fsSLO --retry 5 "https://raw.githubusercontent.com/anomalyco/blood/v$version/tools/install/install.sh"
curl -fsSLO --retry 5 "$release/SHA256SUMS.txt"
curl -fsSLO --retry 5 "$release/$archive"
shasum -a 256 -c --ignore-missing SHA256SUMS.txt
sh install.sh --version "$version" --archive "$archive" --checksums SHA256SUMS.txt
