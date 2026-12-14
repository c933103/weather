#!/usr/bin/env bash
set -Eeuo pipefail
b=$(realpath "$1")
src=$(realpath "$2")
orig=$(realpath "$3")
export GIT_ALLOW_PROTOCOL=file GIT_TERMINAL_PROMPT=0
old=$(git -C "$b/public" rev-parse refs/heads/data)
test "$old" = 2a1173700d6bb8263f359141f62f7c2fc135ef48
git clone -q --bare --no-hardlinks -b data "$b/public" "$b/offline.git"
git clone -q --no-hardlinks -b data "$b/offline.git" "$b/runner"
test "$(git -C "$b/runner" remote get-url origin)" = "$b/offline.git"
cp -a "$orig" "$b/corrupt"
printf '\000' >> "$b/corrupt/latest/chart.png"
cd "$b/runner"
if python3 -B "$src/scripts/publish_data.py" --output "$b/corrupt" >"$b/reject.log" 2>&1; then
  echo 'Corruption falsely accepted' >&2; exit 1
fi
grep -q DATASET_CHECKSUM_MISMATCH "$b/reject.log"
test "$(git -C "$b/offline.git" rev-parse refs/heads/data)" = "$old"
python3 -B "$src/scripts/publish_data.py" --output "$orig" >"$b/publish.log"
new=$(git -C "$b/offline.git" rev-parse refs/heads/data)
test "$(git -C "$b/offline.git" rev-parse "$new^")" = "$old"
for tree in recovery wnp-watch; do
  test "$(git -C "$b/offline.git" rev-parse "$old:$tree")" = "$(git -C "$b/offline.git" rev-parse "$new:$tree")"
done
git clone -q --no-hardlinks --branch data "$b/offline.git" "$b/readback"
test "$(git -C "$b/readback" rev-parse HEAD)" = "$new"
PYTHONPATH="$src/scripts" python3 -B "$b/readback.py" "$b" "$orig" "$old" "$new" | tee "$b/result.json"
