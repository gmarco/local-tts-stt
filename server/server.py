import asyncio
import io
import json
import os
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

    try:
        async with ClientSession(timeout=ClientTimeout(total=8)) as session:
            async with session.post(url, json={"text": text, "device": device}) as response:
                response.raise_for_status()
                result = await response.json()
                reply = result.get("reply")
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError("Keine gültige Node-RED-Antwort")
                return reply
    except (ClientError, asyncio.TimeoutError, ValueError, AttributeError):
        return "Ich konnte den Sprachbefehl nicht bestätigen. Bitte überprüfe Node-RED."

def create_app(model, voice):
    app = web.Application(client_max_size=16 * 1024)
    tts_lock = asyncio.Lock()

    async def health(request):
        return web.json_response({"status": "ok"})

    async def stt(request):
        ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=20)
        await ws.prepare(request)
        rec = KaldiRecognizer(model, RATE)
        results = []
        size = 0

        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                size += len(msg.data)
                if size > MAX_BYTES or len(msg.data) % 2:
                    await ws.send_json({"error": "PCM-Limit oder ungültige Blockgröße"})
                    break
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
                    tail = json.loads(await asyncio.to_thread(rec.FinalResult)).get("text", "")
                    text = " ".join(results + ([tail] if tail else []))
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
    model = Model("/models/vosk-model-small-de-0.15")
    voice = PiperVoice.load("/models/de_DE-thorsten-low.onnx")
    web.run_app(create_app(model, voice), host="0.0.0.0", port=8080, access_log=None)
