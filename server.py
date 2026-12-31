import asyncio
import json
import threading
import time

import numpy as np
import pyaudiowpatch as pyaudio
from websockets.asyncio.server import serve

HOST, PORT = "0.0.0.0", 8765
HTTP_PORT = 30330
HTML_FILE = "hyouzi.html"
FFT_SIZE, HOP_SIZE, BAND_COUNT = 4096, 2048, 64
CLIENTS = set()
CLIENTS_LOCK = threading.Lock()
STOP = threading.Event()


async def broadcast(payload):
    with CLIENTS_LOCK:
        clients = list(CLIENTS)
    if not clients:
        return
    results = await asyncio.gather(
        *(ws.send(payload) for ws in clients), return_exceptions=True
    )
    for ws, result in zip(clients, results):
        if isinstance(result, Exception):
            with CLIENTS_LOCK:
                CLIENTS.discard(ws)


def find_loopback_device(pa):
    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    except OSError as exc:
        raise RuntimeError("このPCでWASAPIが利用できません。") from exc

    speaker = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
    if speaker.get("isLoopbackDevice"):
        return speaker

    for device in pa.get_loopback_device_info_generator():
        if speaker["name"] in device["name"]:
            return device

    raise RuntimeError(
        "既定の再生デバイスに対応するLoopbackが見つかりません。"
        " py -m pyaudiowpatch でデバイス一覧を確認してください。"
    )


def capture_audio(loop):
    window = np.hanning(FFT_SIZE).astype(np.float32)
    buffer = np.zeros(FFT_SIZE, dtype=np.float32)

    try:
        with pyaudio.PyAudio() as pa:
            device = find_loopback_device(pa)
            sample_rate = int(device["defaultSampleRate"])
            channels = max(1, min(2, int(device["maxInputChannels"])))
            device_index = int(device["index"])
            print(f"[audio] WASAPI Loopback: {device['name']}")
            print(f"[audio] {sample_rate} Hz / {channels} ch")

            frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / sample_rate)
            edges = np.searchsorted(
                frequencies, np.geomspace(30, min(16000, sample_rate / 2), BAND_COUNT + 1)
            )
            edges[0] = max(1, edges[0])
            edges[-1] = min(len(frequencies), edges[-1])

            with pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=sample_rate,
                input=True,
                input_device_index=device_index,
                frames_per_buffer=HOP_SIZE,
            ) as stream:
                print("[audio] Loopback capture started (playback is not routed through Python)")
                while not STOP.is_set():
                    raw = stream.read(HOP_SIZE, exception_on_overflow=False)
                    chunk = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                    if channels > 1:
                        chunk = chunk.reshape(-1, channels).mean(axis=1)

                    buffer[:-HOP_SIZE] = buffer[HOP_SIZE:]
                    buffer[-HOP_SIZE:] = chunk[:HOP_SIZE]

                    spectrum = np.abs(np.fft.rfft(buffer * window)) / (FFT_SIZE / 2)
                    db = 20 * np.log10(spectrum + 1e-8)
                    normalized = np.clip((db + 86.0) / 52.0, 0.0, 1.0)

                    bands = []
                    for i in range(BAND_COUNT):
                        start, end = int(edges[i]), int(edges[i + 1])
                        segment = normalized[start:max(start + 1, end)]
                        bands.append(round(float(np.mean(segment)), 4))

                    def level(low, high):
                        mask = (frequencies >= low) & (frequencies < high)
                        if not np.any(mask):
                            return 0.0
                        return round(float(np.mean(normalized[mask])), 4)

                    rms = float(np.sqrt(np.mean(chunk * chunk) + 1e-12))
                    payload = json.dumps({
                        "type": "audio",
                        "bands": bands,
                        "bass": level(30, 250),
                        "mid": level(250, 4000),
                        "treble": level(4000, min(16000, sample_rate / 2)),
                        "rms": round(min(1.0, rms * 3.0), 4),
                    }, separators=(",", ":"))
                    asyncio.run_coroutine_threadsafe(broadcast(payload), loop)

    except Exception as exc:
        print("[audio] Capture error:", repr(exc))


async def handler(websocket):
    with CLIENTS_LOCK:
        CLIENTS.add(websocket)
    print("[web] connected:", websocket.remote_address)
    try:
        await websocket.send(json.dumps({
            "type": "status",
            "message": "Windows音声解析サーバーに接続しました"
        }))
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
            body, status = b"Method Not Allowed", b"405 Method Not Allowed"
        elif parts[1].split("?", 1)[0] not in ("/hyouzi.html", "/"):
            body, status = b"Not Found", b"404 Not Found"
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
    except (ConnectionResetError, BrokenPipeError):
        # ブラウザが読み込み途中で再読み込み・切断した場合は正常扱い
        pass
    except asyncio.TimeoutError:
        print("[http] request timeout")
    except Exception as exc:
        print(f"[http] error: {type(exc).__name__}: {exc!r}")
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionResetError, BrokenPipeError):
            pass
        except Exception as exc:
            print(f"[http] close error: {type(exc).__name__}: {exc!r}")


async def main():
    loop = asyncio.get_running_loop()
    capture_thread = threading.Thread(target=capture_audio, args=(loop,), daemon=True)
    capture_thread.start()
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
        http_server.close()
        await http_server.wait_closed()
        capture_thread.join(timeout=2)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("停止しました。")
