#!/usr/bin/env bash
# Run the app's tests on a throwaway site with a company, then delete the site. KEEP=1 keeps it.
. "$(dirname "$0")/common.sh"
PYTHONPATH=.. python3 -B -m unittest runner.test_runner
python3 -B ../deploy/test_scripts.py
make_test_site
bench --site $SITE run-tests --app desk_dictation "$@"
