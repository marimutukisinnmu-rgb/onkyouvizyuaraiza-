import asyncio
import json
import threading
import time

import numpy as np
import soundcard as sc
from websockets.asyncio.server import serve

HOST, PORT = "0.0.0.0", 8765
SAMPLE_RATE, FFT_SIZE, HOP_SIZE, BAND_COUNT = 48000, 4096, 2048, 64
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

    mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
    window = np.hanning(FFT_SIZE).astype(np.float32)
    buffer = np.zeros(FFT_SIZE, dtype=np.float32)
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / SAMPLE_RATE)
    edges = np.searchsorted(frequencies, np.geomspace(30, 16000, BAND_COUNT + 1))
    edges[0], edges[-1] = max(1, edges[0]), min(len(frequencies), edges[-1])
    last_send = 0.0

    with mic.recorder(samplerate=SAMPLE_RATE, channels=2, blocksize=HOP_SIZE) as recorder:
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


async def main():
    loop = asyncio.get_running_loop()
    threading.Thread(target=capture_audio, args=(loop,), daemon=True).start()
    print("Onkyo Visualizer - WebSocket port", PORT)
    print("Mac Chromeでindex.htmlを開き、WindowsのIPアドレスを入力してください。")
    try:
        async with serve(handler, HOST, PORT, max_size=2**20):
            await asyncio.Future()
    finally:
        STOP.set()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("停止しました。")
