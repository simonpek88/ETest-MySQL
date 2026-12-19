@echo off
set "MODEL_PATH=D:\Local_LLM\models\Qwen3.5-4B-Q4_K_M.gguf"
set "PORT=8766"
set "NGL=0"

if not exist "%MODEL_PATH%" (
  echo GGUF model not found: %MODEL_PATH%
  exit /b 1
)

echo Starting local LLM: %MODEL_PATH%
llama-server -m "%MODEL_PATH%" -a qwen3.5-4b-local -c 8192 -n 1536 -np 1 --host 127.0.0.1 --port %PORT% --n-gpu-layers %NGL%
