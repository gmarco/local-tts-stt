FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY server/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
RUN mkdir /models && python -c "import urllib.request,zipfile,os; p='/tmp/vosk.zip'; urllib.request.urlretrieve('https://alphacephei.com/vosk/models/vosk-model-small-de-0.15.zip',p); zipfile.ZipFile(p).extractall('/models'); os.remove(p)" \
 && python -m piper.download_voices --data-dir /models de_DE-thorsten-low
# Base is always available. Optional additional offline models: tiny,small.
ARG WHISPER_EXTRA_MODELS=""
RUN HF_HUB_DISABLE_TELEMETRY=1 python -c "import os; from faster_whisper.utils import download_model; names = {'base'} | set(os.environ.get('WHISPER_EXTRA_MODELS','').replace(',', ' ').split()); assert names <= {'tiny','base','small'}, 'WHISPER_EXTRA_MODELS: nur tiny,base,small'; [download_model(name, output_dir='/models/whisper-'+name) for name in sorted(names)]"
ENV STT_ENGINE=whisper WHISPER_MODEL=base WHISPER_DEVICE=cpu WHISPER_COMPUTE_TYPE=int8 WHISPER_CPU_THREADS=2 HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
COPY server/server.py /app/server.py
USER 10001:10001
EXPOSE 8080
CMD ["python", "/app/server.py"]
