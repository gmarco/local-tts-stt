"""Smoke test inside the running container (no Internet or microphone needed)."""
import asyncio
import io
import wave
from aiohttp import ClientSession, ClientError, ClientTimeout

async def main():
    async with ClientSession(timeout=ClientTimeout(total=60)) as client:
        for attempt in range(90):
            try:
                async with client.get("http://127.0.0.1:8080/health") as response:
                    response.raise_for_status()
                    assert (await response.json())["status"] == "ok"
                break
            except (ClientError, asyncio.TimeoutError):
                if attempt == 89:
                    raise
                await asyncio.sleep(2)

        async with client.post("http://127.0.0.1:8080/tts",
                               json={"text": "Hallo, der Sprachassistent ist bereit."}) as response:
            response.raise_for_status()
            assert response.content_type == "audio/wav"
            audio = await response.read()
        with wave.open(io.BytesIO(audio), "rb") as wav:
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2
            assert wav.getnframes() > 0
            assert any(wav.readframes(wav.getnframes()))

        async with client.ws_connect("http://127.0.0.1:8080/stt") as ws:
            await ws.send_bytes(bytes(3200))
            partial = await ws.receive_json()
            assert "partial" in partial or "segment" in partial
            await ws.send_json({"eof": 1})
            final = await ws.receive_json()
            assert isinstance(final["text"], str)

        print("OK: Vosk-WebSocket, Piper-WAV und Health-Endpunkt")

if __name__ == "__main__":
    asyncio.run(main())
