import asyncio
import json
import threading
import time

import numpy as np
import soundcard as sc
from websockets.asyncio.server import serve

HOST, PORT = "0.0.0.0", 8765
HTTP_PORT = 30330
HTML_FILE = "hyouzi.html"
SAMPLE_RATE, FFT_SIZE, HOP_SIZE, BAND_COUNT = 48000, 4096, 2048, 64
RECORD_BLOCKSIZE = 8192
CLIENTS = set()
CLIENTS_LOCK = threading.Lock()
STOP = threading.Event()


async def broadcast(payload):
    with CLIENTS_LOCK:
        clients = list(CLIENTS)
    if not clients:
        return
    results = await asyncio.gather(*(ws.send(payload) for ws in clients), return_exceptions=True)
    for ws, result in zip(clients, results):
        if isinstance(result, Exception):
            with CLIENTS_LOCK:
                CLIENTS.discard(ws)


def capture_audio(loop):
    speakers = sc.all_speakers()
    speaker = sc.default_speaker() or (speakers[0] if speakers else None)
    if speaker is None:
        raise RuntimeError("Windowsの再生デバイスが見つかりません。")
    print("[audio] Loopback:", speaker.name)
    print(f"[audio] Recorder buffer: {RECORD_BLOCKSIZE} frames")

    mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
    window = np.hanning(FFT_SIZE).astype(np.float32)
    buffer = np.zeros(FFT_SIZE, dtype=np.float32)
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / SAMPLE_RATE)
    edges = np.searchsorted(frequencies, np.geomspace(30, 16000, BAND_COUNT + 1))
    edges[0], edges[-1] = max(1, edges[0]), min(len(frequencies), edges[-1])
    last_send = 0.0

    with mic.recorder(samplerate=SAMPLE_RATE, channels=2, blocksize=RECORD_BLOCKSIZE) as recorder:
        while not STOP.is_set():
            chunk = recorder.record(numframes=HOP_SIZE)
            if chunk.ndim == 2:
                chunk = chunk.mean(axis=1)
            chunk = np.asarray(chunk, dtype=np.float32)
            if len(chunk) != HOP_SIZE:
                continue
            buffer[:-HOP_SIZE] = buffer[HOP_SIZE:]
            buffer[-HOP_SIZE:] = chunk

            now = time.monotonic()
            if now - last_send < 0.025:
                continue
            last_send = now
            rms = float(np.sqrt(np.mean(buffer[-HOP_SIZE:] ** 2) + 1e-12))
            spectrum = np.abs(np.fft.rfft(buffer * window)) / (FFT_SIZE / 2)
            db = 20 * np.log10(spectrum + 1e-8)
            normalized = np.clip((db + 75) / 55, 0, 1)

            bands = []
            for i in range(BAND_COUNT):
                start, end = int(edges[i]), int(edges[i + 1])
                bands.append(round(float(np.max(normalized[start:max(start + 1, end)])), 4))

            def level(low, high):
                mask = (frequencies >= low) & (frequencies < high)
                return round(float(np.max(normalized[mask])) if np.any(mask) else 0.0, 4)

            payload = json.dumps({
                "type": "audio", "bands": bands,
                "bass": level(30, 250), "mid": level(250, 4000),
                "treble": level(4000, 16000),
                "rms": round(min(1.0, rms * 5), 4)
            }, separators=(",", ":"))
            asyncio.run_coroutine_threadsafe(broadcast(payload), loop)


async def handler(websocket):
    with CLIENTS_LOCK:
        CLIENTS.add(websocket)
    print("[web] connected:", websocket.remote_address)
    try:
        await websocket.send(json.dumps({"type": "status", "message": "Windows音声解析サーバーに接続しました"}))
        await websocket.wait_closed()
    finally:
        with CLIENTS_LOCK:
            CLIENTS.discard(websocket)
        print("[web] disconnected:", websocket.remote_address)


async def http_handler(reader, writer):
    try:
        request = await asyncio.wait_for(reader.read(4096), timeout=5)
        first_line = request.split(b"\r\n", 1)[0].decode("ascii", "replace")
        parts = first_line.split()
        if len(parts) < 2 or parts[0] != "GET":
            body = b"Method Not Allowed"
            status = b"405 Method Not Allowed"
        elif parts[1].split("?", 1)[0] not in ("/hyouzi.html", "/"):
            body = b"Not Found"
            status = b"404 Not Found"
        else:
            try:
                with open(HTML_FILE, "rb") as f:
                    body = f.read()
                status = b"200 OK"
            except OSError:
                body = "hyouzi.html が見つかりません。server.py と同じフォルダに置いてください。".encode("utf-8")
                status = b"500 Internal Server Error"
        header = (
            b"HTTP/1.1 " + status + b"\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n"
            b"Cache-Control: no-store\r\n"
            b"Connection: close\r\n"
            b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n"
        )
        writer.write(header + body)
        await writer.drain()
    except Exception as exc:
        print("[http] error:", exc)
    finally:
        writer.close()
        await writer.wait_closed()


async def main():
    loop = asyncio.get_running_loop()
    threading.Thread(target=capture_audio, args=(loop,), daemon=True).start()
    http_server = await asyncio.start_server(http_handler, HOST, HTTP_PORT)
    print("Onkyo Visualizer")
    print(f"Mac Chrome: http://<WindowsのIP>:{HTTP_PORT}/hyouzi.html")
    print(f"WebSocket: ws://<WindowsのIP>:{PORT}")
    try:
        async with serve(handler, HOST, PORT, max_size=2**20):
            async with http_server:
                await asyncio.Future()
    finally:
        STOP.set()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("停止しました。")
