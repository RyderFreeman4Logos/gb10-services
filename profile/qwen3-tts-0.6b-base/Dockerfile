FROM python:3.11.14-bookworm@sha256:7489d7e0542e9e5548fb1b0a8689ae7dfefc10bae31c21aa11f1046a2e5bc37f

WORKDIR /opt/qwen-tts
COPY requirements.lock .
RUN python -m pip --isolated install --no-cache-dir -r requirements.lock && python -m pip check
COPY speech_service.py qwen_engine.py model.sha256 ./

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
    NUMBA_CACHE_DIR=/tmp/numba OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 \
    OPENBLAS_NUM_THREADS=4 TOKENIZERS_PARALLELISM=false

HEALTHCHECK --interval=15s --timeout=3s --start-period=300s \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/readyz', timeout=2).close()"]

ENTRYPOINT ["python", "-c", "from speech_service import main; main()"]
