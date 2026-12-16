#!/bin/zsh
set -eu
root="${0:A:h}/openDEO.app/Contents/Resources"
unset PYTHONHOME
export PYTHONPATH="$root/packages" PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 PYTHONNOUSERSITE=1 PYTHONSAFEPATH=1
export PATH="$root/tools:$PATH"
data="$HOME/Library/Application Support/openDEO"
if [[ ! -d "$data/projects" && ! -f "$data/.env" && -r "$root/previous-library.txt" ]]; then
  previous=$(<"$root/previous-library.txt")
  if [[ "$previous" =~ '^[A-Za-z0-9]+$' ]]; then
    old="$HOME/Library/Application Support/$previous"
    if [[ -d "$old/projects" || -f "$old/.env" ]]; then data="$old"; fi
  fi
fi
mkdir -p "$data"
cd "$data"
exec "$root/runtime/bin/python3" -u -m va.cli studio --port 0 --root projects
