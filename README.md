# 音響ビジュアライザー

Windowsの再生音声をWASAPIループバックで取得し、FFT解析したデータをLAN経由でMacのChromeへ送ります。

## Windows

Python 3.10以降で、リポジトリ内から実行:

```powershell
py -m pip install -r requirements.txt
py server.py
```

WindowsのIPアドレスは `ipconfig` で確認します。初回のファイアウォール確認ではプライベートネットワークの受信を許可してください。TCP 8765を使います。

## Mac

1. `index.html` をMacにコピーしてChromeで開く。
2. Windows PCのIPアドレスを入力して「接続」。
3. Chromeを選択した状態で **F11** を押して全画面表示。

両方のPCを同じLAN/Wi-Fiに接続してください。初期版はLAN内利用専用です。ポートをインターネットへ公開しないでください。

## 表示

FFTサイズ4096。円形スペクトラム25%、オーロラ波80%、スペクトラムバー60%。CanvasはrequestAnimationFrameで描画します。
