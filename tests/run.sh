#!/bin/sh
# Everything: generator logic, real server + WAV checks, then the browser. ~2 minutes.
set -e
cd "$(dirname "$0")"
python3 -W error::ResourceWarning -m unittest test_gen test_render test_server test_samples test_mpc
node --test test_ui.mjs
