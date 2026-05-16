#!/usr/bin/env bash
# Run the Warsh/Fed-chair drawdown question through galaxy-selfevolve.
set -euo pipefail

WORKSPACE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GALAXY_REPO="${GALAXY_REPO:-/Users/weichy/Desktop/Doing-Right-Things/FutureX/papers/galaxy-selfevolve}"
DEFAULT_QUESTION_PATH="$WORKSPACE/data/questions/woshi-factor-card-prompts-v2.jsonl"
QUESTION_PATH="${QUESTION_PATH:-$DEFAULT_QUESTION_PATH}"
REFRESH_QUESTIONS="${REFRESH_QUESTIONS:-1}"
VALIDATE_FACTOR_CONTEXTS="${VALIDATE_FACTOR_CONTEXTS:-1}"
AS_OF="${AS_OF:-}"
RUN_DATE="${RUN_DATE:-$(TZ=Asia/Shanghai date +%F)}"
DEFAULT_RUN_CONFIG="woshi_prediction.yaml"
DEFAULT_AGENT_NAME="woshi_factor_card"
DEFAULT_AGENT_LLM="codex_sub2api"
DEFAULT_AGENT_TOOL="haoxiang"
DEFAULT_MAX_CONCURRENT="8"
DEFAULT_OUTPUT_DIR="$WORKSPACE/runs/galaxy/$RUN_DATE/woshi_factor_cards_v2_${DEFAULT_AGENT_LLM}_${DEFAULT_AGENT_TOOL}"

case "$(basename "$QUESTION_PATH")" in
  *source-scout*)
    DEFAULT_RUN_CONFIG="woshi_source_scout.yaml"
    DEFAULT_AGENT_NAME="woshi_source_scout"
    DEFAULT_MAX_CONCURRENT="4"
    DEFAULT_OUTPUT_DIR="$WORKSPACE/runs/galaxy/$RUN_DATE/woshi_source_scout_${DEFAULT_AGENT_LLM}_${DEFAULT_AGENT_TOOL}"
    ;;
esac

RUN_CONFIG="${RUN_CONFIG:-$DEFAULT_RUN_CONFIG}"
AGENT_NAME="${AGENT_NAME:-$DEFAULT_AGENT_NAME}"
AGENT_PROFILE="${AGENT_PROFILE:-forecast}"
AGENT_LLM="${AGENT_LLM:-$DEFAULT_AGENT_LLM}"
AGENT_TOOL="${AGENT_TOOL:-$DEFAULT_AGENT_TOOL}"
MAX_CONCURRENT="${MAX_CONCURRENT:-$DEFAULT_MAX_CONCURRENT}"
OUTPUT_DIR="${OUTPUT_DIR:-$DEFAULT_OUTPUT_DIR}"
TASK_ID="${TASK_ID:-}"
PYTHON_BIN="${GALAXY_PYTHON:-$GALAXY_REPO/.venv/bin/python}"
RUN_LOG="${RUN_LOG:-$OUTPUT_DIR/run.log}"
INPUT_SNAPSHOT_PATH="$OUTPUT_DIR/input_questions_snapshot.jsonl"
INPUT_MANIFEST_PATH="$OUTPUT_DIR/input_manifest.json"
EFFECTIVE_RUN_CONFIG_PATH="$OUTPUT_DIR/effective_run_config.json"

mkdir -p "$OUTPUT_DIR"

if [[ "$QUESTION_PATH" == "$DEFAULT_QUESTION_PATH" && "$REFRESH_QUESTIONS" != "0" ]]; then
  build_args=(scripts/build_woshi_factor_contexts.py)
  if [[ -n "$AS_OF" ]]; then
    build_args+=(--as-of "$AS_OF")
  fi
  (cd "$WORKSPACE" && "$PYTHON_BIN" "${build_args[@]}")
fi

if [[ "$(basename "$QUESTION_PATH")" == "woshi-capital-flow-source-scout-prompts.jsonl" && "$REFRESH_QUESTIONS" != "0" ]]; then
  build_args=(scripts/build_woshi_source_scout_prompts.py --output "$QUESTION_PATH")
  if [[ -n "$AS_OF" ]]; then
    build_args+=(--as-of "$AS_OF")
  fi
  (cd "$WORKSPACE" && "$PYTHON_BIN" "${build_args[@]}")
fi

if [[ "$VALIDATE_FACTOR_CONTEXTS" != "0" && "$(basename "$QUESTION_PATH")" == "woshi-factor-card-prompts-v2.jsonl" ]]; then
  (cd "$WORKSPACE" && "$PYTHON_BIN" scripts/validate_woshi_factor_contexts.py --prompt-path "$QUESTION_PATH")
fi

cp "$QUESTION_PATH" "$INPUT_SNAPSHOT_PATH"

QUESTION_SHA256="$(shasum -a 256 "$QUESTION_PATH" | awk '{print $1}')"
SNAPSHOT_SHA256="$(shasum -a 256 "$INPUT_SNAPSHOT_PATH" | awk '{print $1}')"
AGENT_INPUT_SHA256="$(
  find "$WORKSPACE/data/generated/agent_card_inputs" -maxdepth 1 -name 'F*.json' -type f -print0 \
    | sort -z \
    | xargs -0 shasum -a 256 \
    | shasum -a 256 \
    | awk '{print $1}'
)"
python3 - "$INPUT_MANIFEST_PATH" "$QUESTION_PATH" "$INPUT_SNAPSHOT_PATH" "$QUESTION_SHA256" "$SNAPSHOT_SHA256" "$AGENT_INPUT_SHA256" "$REFRESH_QUESTIONS" "$VALIDATE_FACTOR_CONTEXTS" <<'PY'
import json
import sys
from datetime import datetime, timezone

manifest = {
    "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    "question_path": sys.argv[2],
    "input_snapshot_path": sys.argv[3],
    "question_sha256": sys.argv[4],
    "snapshot_sha256": sys.argv[5],
    "agent_card_inputs_combined_sha256": sys.argv[6],
    "refresh_questions": sys.argv[7],
    "validate_factor_contexts": sys.argv[8],
}
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(manifest, handle, indent=2, ensure_ascii=False)
    handle.write("\n")
PY

# Allow the artifact reader to read from this workspace's output / data / docs.
# Without this the run-output tool_artifacts/ and the local context JSON files
# all fall outside the galaxy repo's default whitelist.
export GALAXY_ALLOWED_ARTIFACT_ROOTS="${GALAXY_ALLOWED_ARTIFACT_ROOTS:+$GALAXY_ALLOWED_ARTIFACT_ROOTS:}$OUTPUT_DIR:$WORKSPACE/data:$WORKSPACE/docs"

cd "$GALAXY_REPO"
args=(
  main.py
  --run-config "$RUN_CONFIG" \
  --input-data "$INPUT_SNAPSHOT_PATH" \
  --output-dir "$OUTPUT_DIR" \
  --max-concurrent "$MAX_CONCURRENT" \
  --agent-name "$AGENT_NAME" \
  --agent-profile "$AGENT_PROFILE" \
  --agent-llm "$AGENT_LLM" \
  --agent-tool "$AGENT_TOOL"
)

if [[ -n "$TASK_ID" ]]; then
  args+=(--task-id "$TASK_ID")
fi

python3 - "$EFFECTIVE_RUN_CONFIG_PATH" \
  "$WORKSPACE" "$GALAXY_REPO" "$QUESTION_PATH" "$INPUT_SNAPSHOT_PATH" "$INPUT_MANIFEST_PATH" \
  "$QUESTION_SHA256" "$SNAPSHOT_SHA256" "$AGENT_INPUT_SHA256" \
  "$REFRESH_QUESTIONS" "$VALIDATE_FACTOR_CONTEXTS" "$OUTPUT_DIR" "$RUN_CONFIG" \
  "$AGENT_NAME" "$AGENT_PROFILE" "$AGENT_LLM" "$AGENT_TOOL" "$MAX_CONCURRENT" "$TASK_ID" \
  "$PYTHON_BIN" "${args[@]}" <<'PY'
import json
import sys
from datetime import datetime, timezone

keys = [
    "workspace",
    "galaxy_repo",
    "question_path",
    "input_snapshot_path",
    "input_manifest_path",
    "question_sha256",
    "snapshot_sha256",
    "agent_card_inputs_combined_sha256",
    "refresh_questions",
    "validate_factor_contexts",
    "output_dir",
    "run_config",
    "agent_name",
    "agent_profile",
    "agent_llm",
    "agent_tool",
    "max_concurrent",
    "task_id",
    "python_bin",
]
payload = {
    "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
}
for key, value in zip(keys, sys.argv[2:21]):
    payload[key] = value
payload["command"] = sys.argv[21:]
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(payload, handle, indent=2, ensure_ascii=False)
    handle.write("\n")
PY

{
  printf '\n[%s] run_woshi_galaxy start\n' "$(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S %Z')"
  printf 'workspace=%s\n' "$WORKSPACE"
  printf 'galaxy_repo=%s\n' "$GALAXY_REPO"
  printf 'question_path=%s\n' "$QUESTION_PATH"
  printf 'input_snapshot_path=%s\n' "$INPUT_SNAPSHOT_PATH"
  printf 'input_manifest_path=%s\n' "$INPUT_MANIFEST_PATH"
  printf 'effective_run_config_path=%s\n' "$EFFECTIVE_RUN_CONFIG_PATH"
  printf 'question_sha256=%s\n' "$QUESTION_SHA256"
  printf 'snapshot_sha256=%s\n' "$SNAPSHOT_SHA256"
  printf 'agent_card_inputs_combined_sha256=%s\n' "$AGENT_INPUT_SHA256"
  printf 'refresh_questions=%s\n' "$REFRESH_QUESTIONS"
  printf 'validate_factor_contexts=%s\n' "$VALIDATE_FACTOR_CONTEXTS"
  printf 'output_dir=%s\n' "$OUTPUT_DIR"
  printf 'run_config=%s\n' "$RUN_CONFIG"
  printf 'agent_name=%s\n' "$AGENT_NAME"
  printf 'agent_llm=%s\n' "$AGENT_LLM"
  printf 'agent_tool=%s\n' "$AGENT_TOOL"
  printf 'max_concurrent=%s\n' "$MAX_CONCURRENT"
  if [[ -n "$TASK_ID" ]]; then
    printf 'task_id=%s\n' "$TASK_ID"
  fi
  printf 'command=%q' "$PYTHON_BIN"
  printf ' %q' "${args[@]}"
  printf '\n'
} | tee -a "$RUN_LOG"

set +e
"$PYTHON_BIN" "${args[@]}" 2>&1 | tee -a "$RUN_LOG"
status=${PIPESTATUS[0]}
set -e

printf '[%s] run_woshi_galaxy exit_status=%s\n' "$(TZ=Asia/Shanghai date '+%Y-%m-%d %H:%M:%S %Z')" "$status" | tee -a "$RUN_LOG"
exit "$status"
