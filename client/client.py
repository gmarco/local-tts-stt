import argparse
import io
import json
import time
import urllib.request
from urllib.parse import urlencode
import wave
import sounddevice as sd
from websockets.sync.client import connect

RATE = 16000
BLOCK = 1600

def speak(base, text, output_device):
    req = urllib.request.Request(
        base.rstrip("/") + "/tts",
        json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        data = response.read()
    with wave.open(io.BytesIO(data), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError("Erwartet PCM16")
        with sd.RawOutputStream(samplerate=wav.getframerate(), channels=wav.getnchannels(),
                                dtype="int16", device=output_device) as out:
            while audio := wav.readframes(2048):
                out.write(audio)

def recognize(base, seconds, device, device_id):
    url = base.rstrip("/").replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    with connect(url + "/stt?" + urlencode({"device": device_id}), open_timeout=10) as ws:
        with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                               blocksize=BLOCK, device=device) as mic:
            print("Jetzt sprechen ...", flush=True)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                data, overflow = mic.read(BLOCK)
                if overflow:
                    print("Hinweis: Mikrofonpuffer übergelaufen")
                ws.send(bytes(data))
                reply = json.loads(ws.recv(timeout=10))
                if reply.get("error"):
                    raise RuntimeError(reply["error"])
                partial = reply.get("partial") or reply.get("segment")
                if partial:
                    print(partial, flush=True)
        ws.send('{"eof":1}')
        reply = json.loads(ws.recv(timeout=60))
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return reply

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--device-id", default="test-pc")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--input", type=int)
    parser.add_argument("--output", type=int)
    parser.add_argument("--seconds", type=float, default=5)
    parser.add_argument("--say", help="Nur Sprachausgabe testen")
    args = parser.parse_args()
    if args.list:
        print(sd.query_devices())
        return
    if args.say:
        speak(args.url, args.say, args.output)
        return
    if not 1 <= args.seconds <= 25:
        parser.error("--seconds muss zwischen 1 und 25 liegen")
    while True:
        try:
            input("Enter zum Sprechen (Strg+C zum Beenden): ")
            result = recognize(args.url, args.seconds, args.input, args.device_id)
            text = result.get("text", "")
            print("Erkannt:", text or "(nichts)")
            reply = result.get("reply") or ("Ich habe verstanden: " + text if text else "Ich habe nichts verstanden.")
            print("Antwort:", reply)
            speak(args.url, reply, args.output)
        except (EOFError, KeyboardInterrupt):
            break

if __name__ == "__main__":
    main()
