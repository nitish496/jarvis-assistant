#!/bin/sh
# Train the local model on the Jarvis lessons. Run from the project folder:  sh scripts/train_local.sh
# 1) builds the lessons from scripts/train_data.py   2) trains a small adapter on top of Llama 3.1.
# The work is done in chunks (CHUNK steps each, a checkpoint at the end of every chunk) with a
# REST-second pause between them so the laptop can cool. It carries on from the last checkpoint,
# so it is safe to stop and run again. Jarvis picks the adapter up the next time local mode is used.
#   TOTAL=1500 CHUNK=250 REST=300 sh scripts/train_local.sh
set -e
cd "$(dirname "$0")/.."
TOTAL="${TOTAL:-1500}"; CHUNK="${CHUNK:-250}"; REST="${REST:-300}"; OUT=models/jarvis-lora
[ -f models/train/train.jsonl ] && [ -z "$REBUILD" ] || PYTHONPATH=. .venv/bin/python scripts/make_trainset.py
MODEL="$(.venv/bin/python -c 'from jarvis import config; print(config.TUNED_BASE)')"
mkdir -p "$OUT"
done_steps=$(cat "$OUT/steps_done" 2>/dev/null || echo 0)
LR=$(cat "$OUT/lr" 2>/dev/null || echo "${LR:-4e-5}")      # 1e-4 made the weights blow up; this is safe
while [ "$done_steps" -lt "$TOTAL" ]; do
  ollama stop llama3.1 2>/dev/null || true          # free the memory the plain model holds
  resume=""; [ -f "$OUT/step_$done_steps.safetensors" ] && resume="--resume-adapter-file $OUT/step_$done_steps.safetensors"
  echo "== steps $done_steps to $((done_steps + CHUNK)) of $TOTAL  speed $LR  $(date +%H:%M)"
  .venv/bin/python -m mlx_lm lora --train --model "$MODEL" --data models/train --adapter-path "$OUT" $resume \
    --mask-prompt --batch-size 1 --grad-accumulation-steps 4 --grad-checkpoint --iters "$CHUNK" \
    --num-layers 8 --learning-rate "$LR" --max-seq-length 2048 --steps-per-report 50 --steps-per-eval "$CHUNK" \
    --val-batches 20 --save-every "$CHUNK" --seed "$((3 + done_steps))" 2>&1 | sed 's/\x1b\[[0-9;]*m//g' > "$OUT/chunk.log" || true
  grep -E "^ +[0-9]+ +val" "$OUT/chunk.log" | tail -1 || true
  if grep -qi "nan" "$OUT/chunk.log" || [ ! -f "$OUT/0000${CHUNK}_adapters.safetensors" ]; then
    # Bad numbers or a crash: throw this chunk away, go back to the last good checkpoint, learn more slowly.
    LR=$(.venv/bin/python -c "print($LR / 2)"); echo "$LR" > "$OUT/lr"; fails=$((${fails:-0} + 1))
    rm -f "$OUT/0000${CHUNK}_adapters.safetensors" "$OUT/adapters.safetensors"
    [ -f "$OUT/step_$done_steps.safetensors" ] && cp "$OUT/step_$done_steps.safetensors" "$OUT/adapters.safetensors"
    echo "== that chunk went bad; redoing it at speed $LR"
    [ "$fails" -ge 4 ] && { tail -5 "$OUT/chunk.log"; echo "training failed"; exit 1; }
  else
    done_steps=$((done_steps + CHUNK)); echo "$done_steps" > "$OUT/steps_done"
    mv "$OUT/0000${CHUNK}_adapters.safetensors" "$OUT/step_$done_steps.safetensors"
  fi
  [ "$done_steps" -lt "$TOTAL" ] && { echo "== cooling for $REST s"; sleep "$REST"; }
done
echo "== finished $done_steps steps  $(date +%H:%M)"
