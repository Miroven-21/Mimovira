#!/bin/bash
set -euo pipefail
# Run from the project root on a clean Debian 13 host.
root=$(pwd)
test -f "$root/identity.py"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cp -r packaging/src packaging/notices packaging/compile.sh "$stage/"
ln -s "$root" "$stage/project"
cd "$stage"
mkdir -p dist/Mimovira output
curl --retry 3 -fsSL 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz' -o win.tar.gz
echo '51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da  win.tar.gz' | sha256sum -c -
tar -xzf win.tar.gz
python3 -m pip download --only-binary=:all: --no-deps --require-hashes --platform any --abi none --implementation py --python-version 3.12 -r project/requirements.txt
bash compile.sh
python3 src/pack.py
makensis -NOCD -V3 src/setup.nsi
cd output
sha256sum *.exe *.zip > SHA256SUMS.txt
mkdir -p "$root/dist"
cp *.zip *.exe SHA256SUMS.txt "$root/dist/"
