@echo off
setlocal
set "PROJECT_ROOT=%~dp0.."
cd /d "%PROJECT_ROOT%"
echo ============================================
echo Local RAG Service
echo Project root: %CD%
echo Config: %LOCAL_RAG_CONFIG%
echo URL: http://127.0.0.1:8765
echo Health: http://127.0.0.1:8765/health
echo ============================================
python -m uvicorn local_rag.app.main:app --host 127.0.0.1 --port 8765
endlocal
