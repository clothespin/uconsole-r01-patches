#!/bin/sh
# regen.sh - regenerate or check series/ from the manifest and the two trees.
#
#   ./regen.sh --pristine <linux-7.3.5.tar.xz|dir> --tree <lab kernel tree>
#   ./regen.sh --check  ...   regenerate elsewhere and diff against series/
#   ./regen.sh --audit  ...   report unassigned paths/hunks and debris, write nothing
#   ./regen.sh --verify ...   scratch clone: apply, git am, reproduction, build
#
# R01_PRISTINE and R01_TREE supply --pristine and --tree when they are omitted.
# The implementation is tools/series.py; this file only fixes the interpreter.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
exec python3 "$here/tools/series.py" --manifest "$here/series/manifest.tsv" \
     --out "$here/series" "$@"
