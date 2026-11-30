#!/bin/bash
# Rebuild the whole development chain: opening/menu/chip stages, menu descriptions,
# full chip descriptions, story; then the story, text-slot and description gates.
# Any stage that fails stops the chain with "BUILD FAILED".
set -e
set -o pipefail
cd "$(dirname "$0")/.."
F="/d/Games/Kor Patch/CLude/폰트/Galmuri-v2.24.29"
R="$(cd ../.. && pwd)"
B=(--rom-dir "$R" --font "$F/Galmuri11.bdf" --menu-font "$F/Galmuri7.bdf")
L="${TMPDIR:-/tmp}"
export PYTHONIOENCODING=utf-8
for flags in "--chip-folder" "--chip-folder --library-chips" "--chip-folder --library-chips --battle-caption" "--chip-folder --library-chips --battle-caption --battle-active" "--chip-folder --library-chips --battle-caption --battle-active --chip-descriptions"; do
  echo "== build $flags"; python tools/build_opening_poc.py "${B[@]}" $flags > "$L/build_stage.log" 2>&1 || { tail -4 "$L/build_stage.log"; echo "BUILD FAILED: $flags"; exit 1; }; tail -2 "$L/build_stage.log" | cut -c1-100
done
echo "== verify"
python tools/verify_extended.py --rom-dir "$R" --font "$F/Galmuri11.bdf" --menu-font "$F/Galmuri7.bdf" --chip-folder 2>&1 | tail -2
python tools/verify_battle_caption.py --rom-dir "$R" 2>&1 | tail -1
python tools/verify_battle_active.py --rom-dir "$R" 2>&1 | tail -1
python tools/verify_descriptions.py --rom-dir "$R" 2>&1 | tail -1
python - <<'PY'
import json, hashlib
from pathlib import Path
name='tools/specs/exe4_menu_descriptions_v2.json'
s=json.loads(Path(name).read_text(encoding='utf-8'))
for k in ('blue_moon','red_sun'):
    f=Path(f'poc/output/{k}_opening_menu_chip_folder_library_battle_descriptions_korean_development.gba')
    s['profiles'][k]['baseline_sha256']=hashlib.sha256(f.read_bytes()).hexdigest()
Path(name).write_text(json.dumps(s,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
PY
python tools/build_menu_descriptions.py > "$L/build_md.log" 2>&1 || { tail -4 "$L/build_md.log"; echo "BUILD FAILED: menu descriptions"; exit 1; }; tail -2 "$L/build_md.log"
python tools/verify_menu_descriptions.py --rom-dir "$R" 2>&1 | tail -1
python tools/build_full_descriptions.py > "$L/build_fd.log" 2>&1 || { tail -4 "$L/build_fd.log"; echo "BUILD FAILED: full descriptions"; exit 1; }; tail -2 "$L/build_fd.log"
python tools/build_story_batch.py > "$L/build_story.log" 2>&1 || { tail -4 "$L/build_story.log"; echo "BUILD FAILED: story"; exit 1; }; grep -o "^[a-z_]* [0-9a-f]\{64\} entries [0-9]*\|grew [0-9]* bytes" "$L/build_story.log"
python tools/verify_story_batch.py 2>&1 | tail -2
python tools/verify_text_slots.py --rom-dir "$R" 2>&1 | tail -2
