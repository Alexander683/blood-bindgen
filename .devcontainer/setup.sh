#!/bin/sh
# Everything that the tests need, in the container.
set -eu
sh tests/install-libraries.sh
sudo apt-get install -y python3-venv libdigest-sha-perl
python3 -m venv ~/.venv
~/.venv/bin/pip install -e '.[test]' ruff
# Last, because it fails on an old processor. The tests that do not need Blood still run there.
sh tests/install-blood.sh 0.0.30
