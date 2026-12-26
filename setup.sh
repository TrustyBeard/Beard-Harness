#!/bin/sh
# setup.sh - beard-harness first-run bootstrap (T68, ARCHITECTURE.md §0/§18).
#
# Interactive, idempotent, POSIX sh. No machine facts live in this script:
# everything resolves relative to the script's own directory, GPU detection
# only echoes an engine-preset recommendation and never hard-fails, and the
# run finishes with the built-in `--doctor` diagnostics.
set -u

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
cd "$HERE" || exit 1

echo "== beard-harness setup =="

# 1. Python >= 3.10 ---------------------------------------------------------
PY=""
for candidate in python3 python3.12 python3.11 python3.10; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "ERROR: no python3 found - install Python 3.10 or newer first." >&2
    exit 1
fi
if ! "$PY" - <<'PYCHECK'
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
PYCHECK
then
    echo "ERROR: Python 3.10+ required (found: $("$PY" --version 2>&1))." >&2
    exit 1
fi
echo "ok: $("$PY" --version 2>&1)"

# 2. Virtualenv + pytest ------------------------------------------------------
if [ ! -x .venv/bin/python ]; then
    "$PY" -m venv .venv || { echo "ERROR: venv creation failed." >&2; exit 1; }
fi
if ! .venv/bin/python -m pytest --version >/dev/null 2>&1; then
    .venv/bin/python -m pip install --quiet pytest || {
        echo "ERROR: pytest install failed (first run needs network)." >&2
        exit 1
    }
fi
echo "ok: .venv with pytest ready"

# 3. Config seed --------------------------------------------------------------
if [ -f harness_config.json ]; then
    echo "ok: harness_config.json present (kept as-is)"
elif [ -f harness_config.example.json ]; then
    cp harness_config.example.json harness_config.json
    echo "ok: harness_config.json seeded from the example (tune it or apply"
    echo "    an engine preset with: .venv/bin/python -c \"import config;"
    echo "    print(sorted(config.ENGINE_PRESETS))\")"
else
    echo "warn: harness_config.example.json missing - create the config by hand" >&2
fi

# 4. GPU detection -> engine preset recommendation (advisory only) ------------
if command -v nvidia-smi >/dev/null 2>&1; then
    GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -n 1)
    if [ -n "$GPU_NAME" ]; then
        echo "hint: NVIDIA GPU detected ($GPU_NAME) - the 'basalt_dual' or"
        echo "      'ollama' engine preset fits; 'single_model_quickstart'"
        echo "      also works with any one local model."
    fi
elif command -v lspci >/dev/null 2>&1 && lspci 2>/dev/null | grep -qi 'advanced micro devices'; then
    echo "hint: AMD GPU detected - the 'strata_rocm' engine preset fits (ROCm)."
else
    echo "hint: no local GPU tooling detected - 'ollama' or 'llama_cpp'"
    echo "      single-model presets are the safest start."
fi

# 5. Diagnostics ---------------------------------------------------------------
echo
exec .venv/bin/python harness.py --doctor