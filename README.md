# 音響ビジュアライザー

Windowsの再生音声をWASAPIループバックでFFT解析し、MacのChromeへLAN配信します。

## Windows

```powershell
py -m pip install -r requirements.txt
py server.py
```

WindowsのIPv4アドレスを `ipconfig` で確認。Windowsファイアウォールではプライベートネットワークの受信を許可します。

## Mac

Chromeのアドレス欄で次を開きます（IPはWindowsのIPv4アドレスに置き換え）。

`http://<IP>:30330/hyouzi.html`

ページ内の接続欄にも同じIPを入力して「接続」。Chromeを選択してF11で全画面表示します。

HTTPは30330番、音声WebSocketは8765番を使用します。両PCを同じLANに接続し、ポートをインターネットへ公開しないでください。

FFTサイズ4096。円形スペクトラム25%、オーロラ波80%、スペクトラムバー60%。