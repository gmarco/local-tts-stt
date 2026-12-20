FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY server/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
RUN mkdir /models && python -c "import urllib.request,zipfile,os; p='/tmp/vosk.zip'; urllib.request.urlretrieve('https://alphacephei.com/vosk/models/vosk-model-small-de-0.15.zip',p); zipfile.ZipFile(p).extractall('/models'); os.remove(p)" \
 && python -m piper.download_voices --data-dir /models de_DE-thorsten-low
COPY server/server.py /app/server.py
USER 10001:10001
EXPOSE 8080
CMD ["python", "/app/server.py"]
