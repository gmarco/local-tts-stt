"""Smoke test inside the running container (no Internet or microphone needed)."""
import asyncio
import os
import re
import numpy as np
import io
import wave
from aiohttp import ClientSession, ClientError, ClientTimeout

async def main():
    async with ClientSession(timeout=ClientTimeout(total=60)) as client:
        for attempt in range(90):
            try:
                async with client.get("http://127.0.0.1:8080/health") as response:
                    response.raise_for_status()
                    health = await response.json()
                    assert health["status"] == "ok"
                    assert health["stt_engine"] == os.environ.get("STT_ENGINE", "whisper")
                break
            except (ClientError, asyncio.TimeoutError):
                if attempt == 89:
                    raise
                await asyncio.sleep(2)

        async with client.post("http://127.0.0.1:8080/tts",
                               json={"text": "Guten Morgen, das Licht ist eingeschaltet."}) as response:
            response.raise_for_status()
            assert response.content_type == "audio/wav"
            audio = await response.read()
        with wave.open(io.BytesIO(audio), "rb") as wav:
            assert wav.getnchannels() == 1
            assert wav.getsampwidth() == 2
            assert wav.getnframes() > 0
            rate = wav.getframerate()
            samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
            assert np.any(samples)
            # Convert Piper's mono PCM to the STT protocol's 16 kHz.
            indices = np.arange(round(len(samples) * 16000 / rate)) * rate / 16000
            pcm = np.interp(indices, np.arange(len(samples)), samples).astype("<i2").tobytes()

        async with client.ws_connect("http://127.0.0.1:8080/stt") as ws:
            await ws.send_bytes(bytes(3200))
            partial = await ws.receive_json()
            assert "partial" in partial or "segment" in partial
            await ws.send_json({"eof": 1})
            final = await ws.receive_json()
            assert isinstance(final["text"], str)

        assert final["text"] == "", f"Stille erkannt als: {final['text']!r}"

        async with client.ws_connect("http://127.0.0.1:8080/stt") as ws:
            for start in range(0, len(pcm), 3200):
                await ws.send_bytes(pcm[start:start + 3200])
                ack = await ws.receive_json()
                assert "partial" in ack or "segment" in ack
            await ws.send_json({"eof": 1})
            final = await ws.receive_json()
            assert isinstance(final["text"], str)
            words = re.findall(r"\w+", final["text"].lower())
            assert "morgen" in words or "licht" in words, final
        print(f"OK: {health['stt_engine']}, Piper-WAV, Stille und Sprachtest: {final['text']}")

if __name__ == "__main__":
    asyncio.run(main())
