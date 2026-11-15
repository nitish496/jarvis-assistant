#!/bin/sh
# Train the local model on the Jarvis lessons. Run from the project folder:  sh scripts/train_local.sh
# 1) builds the lessons from scripts/train_data.py   2) trains a small adapter on top of Llama 3.1
# (about 20 to 40 minutes on an M-series Mac; the base model, 4.5 GB, is downloaded the first time).
# Jarvis picks the adapter up by itself the next time local mode is used.
set -e
cd "$(dirname "$0")/.."
PYTHONPATH=. .venv/bin/python scripts/make_trainset.py
ollama stop llama3.1 2>/dev/null || true          # free the memory the plain model holds
.venv/bin/python -m mlx_lm lora --train \
  --model "$(.venv/bin/python -c 'from jarvis import config; print(config.TUNED_BASE)')" \
  --data models/train --adapter-path models/jarvis-lora \
  --mask-prompt --batch-size 4 --iters "${ITERS:-600}" --num-layers 16 --learning-rate 1e-4 \
  --max-seq-length 2048 --steps-per-report 20 --steps-per-eval 100 --val-batches 10 --save-every 100 --seed 3
