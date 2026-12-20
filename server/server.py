import asyncio
import io
import json
import os
import time
from pathlib import Path
import wave
from aiohttp import web, WSMsgType, ClientSession, ClientTimeout, ClientError
from vosk import Model, KaldiRecognizer, SetLogLevel
from piper import PiperVoice

RATE = 16000
MAX_BYTES = 30 * RATE * 2
SetLogLevel(-1)

async def dispatch_command(text, device):
    url = os.environ.get("NODE_RED_URL", "").strip()
    if not url or not text:
        return None

    debug = os.environ.get("NODE_RED_DEBUG", "1").lower() in ("1", "true", "yes")
    body = None
    try:
        if debug:
            print("[NODE-RED] Sende Sprachbefehl", flush=True)
        async with ClientSession(timeout=ClientTimeout(total=8)) as session:
            async with session.post(url, json={"text": text, "device": device}) as response:
                body = await response.text(errors="replace")
                if debug:
                    print(f"[NODE-RED] HTTP {response.status}, Content-Type: "
                          f"{response.headers.get('Content-Type', '<fehlt>')}", flush=True)
                    print(f"[NODE-RED] Response: {body[:500]!r}", flush=True)
                response.raise_for_status()
                # Manche Endpunkte liefern gültiges JSON mit text/plain.
                result = json.loads(body)
                if not isinstance(result, dict):
                    raise ValueError("Node-RED-Antwort ist kein JSON-Objekt")
                reply = result.get("reply")
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError("Feld reply fehlt oder ist leer")
                return reply
    except (ClientError, asyncio.TimeoutError, ValueError, AttributeError) as exc:
        print(f"[NODE-RED] ERROR: {type(exc).__name__}: {exc}", flush=True)
        return "Ich konnte den Sprachbefehl nicht bestätigen. Bitte überprüfe Node-RED."

def load_stt():
    engine = os.environ.get("STT_ENGINE", "whisper").strip().lower()
    if engine == "vosk":
        return engine, Model("/models/vosk-model-small-de-0.15"), "small-de-0.15"
    if engine != "whisper":
        raise ValueError("STT_ENGINE muss whisper oder vosk sein")
    from faster_whisper import WhisperModel

    name = os.environ.get("WHISPER_MODEL", "base").strip().lower()
    if name not in {"tiny", "base", "small"}:
        raise ValueError("WHISPER_MODEL muss tiny, base oder small sein")
    path = Path("/models") / ("whisper-" + name)
    if not (path / "model.bin").is_file() or not (path / "tokenizer.json").is_file():
        raise RuntimeError(f"Modell {name} fehlt im Image. WHISPER_EXTRA_MODELS beim Build setzen.")
    threads = int(os.environ.get("WHISPER_CPU_THREADS", "2"))
    if not 1 <= threads <= 8:
        raise ValueError("WHISPER_CPU_THREADS muss zwischen 1 und 8 liegen")
    device = os.environ.get("WHISPER_DEVICE", "cpu")
    if device != "cpu":
        raise ValueError("Dieses Image unterstützt Whisper nur auf der CPU")
    compute_type = os.environ.get("WHISPER_COMPUTE_TYPE", "int8")
    model = WhisperModel(str(path), device=device, compute_type=compute_type,
                         cpu_threads=threads, num_workers=1, local_files_only=True)
    return engine, model, name


def transcribe_whisper(model, pcm):
    import numpy as np
    if not pcm:
        return ""
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if not np.any(audio):
        return ""
    segments, _ = model.transcribe(
        audio, language="de", task="transcribe", beam_size=3,
        temperature=0.0, condition_on_previous_text=False,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
    )
    # Faster Whisper is lazy; consume the generator in the worker thread.
    return " ".join(segment.text.strip() for segment in segments if segment.text.strip())


def create_app(model, voice, engine="vosk", model_name="small-de-0.15"):
    app = web.Application(client_max_size=16 * 1024)
    tts_lock = asyncio.Lock()
    stt_lock = asyncio.Lock()

    async def health(request):
        return web.json_response({"status": "ok", "stt_engine": engine, "stt_model": model_name})

    async def stt(request):
        ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=20)
        await ws.prepare(request)
        rec = KaldiRecognizer(model, RATE) if engine == "vosk" else None
        pcm = bytearray()
        results = []
        size = 0

        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                size += len(msg.data)
                if size > MAX_BYTES or len(msg.data) % 2:
                    await ws.send_json({"error": "PCM-Limit oder ungültige Blockgröße"})
                    break
                if engine == "whisper":
                    pcm.extend(msg.data)
                    # Preserve the existing client protocol: one response per binary frame.
                    await ws.send_json({"partial": ""})
                    continue
                accepted = await asyncio.to_thread(rec.AcceptWaveform, msg.data)
                if accepted:
                    result = json.loads(rec.Result())
                    if result.get("text"):
                        results.append(result["text"])
                    await ws.send_json({"segment": result.get("text", "")})
                else:
                    await ws.send_str(rec.PartialResult())
            elif msg.type == WSMsgType.TEXT:
                try:
                    event = json.loads(msg.data)
                except (ValueError, TypeError):
                    event = None
                if isinstance(event, dict) and event.get("eof") == 1:
                    start = time.monotonic()
                    try:
                        if engine == "whisper":
                            async with stt_lock:
                                text = await asyncio.to_thread(transcribe_whisper, model, pcm)
                        else:
                            tail = json.loads(await asyncio.to_thread(rec.FinalResult)).get("text", "")
                            text = " ".join(results + ([tail] if tail else []))
                    except Exception as exc:
                        print(f"[STT] ERROR {type(exc).__name__}: {exc}", flush=True)
                        await ws.send_json({"error": "Spracherkennung fehlgeschlagen"})
                        break
                    print(f"[STT] {engine}/{model_name} audio={size / (RATE * 2):.2f}s "
                          f"finalize={time.monotonic() - start:.2f}s", flush=True)
                    device = request.query.get("device", "unknown")[:80]
                    reply = await dispatch_command(text, device)
                    response = {"text": text}
                    if reply is not None:
                        response["reply"] = reply
                    await ws.send_json(response)
                    break
                else:
                    await ws.send_json({"error": "Erwarte PCM16 mono 16 kHz oder EOF"})
                    break
        await ws.close()
        return ws

    async def tts(request):
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(text="JSON erwartet")
        text = body.get("text") if isinstance(body, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise web.HTTPBadRequest(text="text muss 1 bis 500 Zeichen enthalten")

        def synthesize():
            data = io.BytesIO()
            with wave.open(data, "wb") as wav:
                voice.synthesize_wav(text, wav)
            return data.getvalue()

        async with tts_lock:
            data = await asyncio.to_thread(synthesize)
        return web.Response(body=data, content_type="audio/wav")

    app.router.add_get("/health", health)
    app.router.add_get("/stt", stt)
    app.router.add_post("/tts", tts)
    return app

if __name__ == "__main__":
    engine, model, model_name = load_stt()
    print(f"[STT] {engine}/{model_name} bereit", flush=True)
    voice = PiperVoice.load("/models/de_DE-thorsten-low.onnx")
    web.run_app(create_app(model, voice, engine, model_name), host="0.0.0.0", port=8080, access_log=None)
