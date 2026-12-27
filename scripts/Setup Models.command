#!/bin/bash
set -euo pipefail
share_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
app_path="${WHISPERPUNK_APP:-$share_dir/Selflayer.app}"
if [[ ! -d "$app_path" ]]; then app_path="/Applications/Selflayer.app"; fi
setup_dir="$app_path/Contents/Resources/setup"
[[ -f "$setup_dir/setup_studio.py" ]] || { echo 'Place Selflayer.app in Applications or next to this script.'; exit 1; }
case "${1:-}" in
  --hardware) exec /usr/bin/python3 -B "$setup_dir/model-hardware.py" ;;
  --plan) echo 'Selflayer runs the UI, search and harness. Unsloth Studio serves the models on localhost.' ;;
  --search|3) exec /usr/bin/python3 -B "$setup_dir/setup-launcher.py" ;;
  ""|1|2|--full|--voice|--cactus) exec /usr/bin/python3 -B "$setup_dir/setup_studio.py" --autoload-installed ;;
  *) echo 'Choose --voice, --search or --hardware.'; exit 1 ;;
esac
