"""Exercise the packaged controller with an offscreen picture and muted audio."""
import array
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import time

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_MEDIA_BACKEND="ffmpeg")
from PySide6.QtMultimedia import QAudioBufferOutput, QAudioFormat, QAudioOutput
from PySide6.QtWidgets import QApplication
from screenrelay import Interface, ReceiverWindow

def run(ffmpeg, seconds):
    app = QApplication([])
    def muted_output():
        output = QAudioOutput()
        output.setMuted(True)
        return output
    interface = Interface("Loopback bench", "127.0.0.1", 8)
    win = ReceiverWindow(interface_provider=lambda: [interface], audio_output_factory=muted_output, port=0)
    win.show()
    sender = None
    def until(check, limit=12):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            app.processEvents()
            if check():
                return
            time.sleep(.004)
        raise AssertionError("Timed out in " + win.phase)
    try:
        assert win.phase == "off" and win.session is None
        win.power.click()
        until(lambda: win.phase == "waiting")
        port = win.session.port
        stream = win.session.server_url + "/" + win.session.key
        # Each second begins with a white flash and a six-millisecond audio click.
        picture = "nullsrc=s=144x256:r=30,geq=lum='if(lt(mod(N,30),3),235,16)':cb=128:cr=128"
        audio = "aevalsrc=if(lt(mod(t\\,1)\\,0.006)\\,0.45*cos(2*PI*800*t)\\,0):s=48000"
        sender = subprocess.Popen([ffmpeg,"-nostdin","-loglevel","error","-re","-f","lavfi","-i",picture,
            "-f","lavfi","-i",audio,"-t",str(seconds),"-c:v","libx264","-preset","ultrafast","-tune","zerolatency",
            "-g","15","-pix_fmt","yuv420p","-c:a","aac","-f","flv",stream],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        until(lambda: win.player is not None)
        fmt=QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        measure=QAudioBufferOutput(fmt,win.player)
        win.player.setAudioBufferOutput(measure)
        flashes, clicks = [], []
        counts = [0,0]
        last_white=False
        def observe_video(frame):
            nonlocal last_white
            if not frame.isValid():
                return
            counts[0]+=1
            white=frame.toImage().pixelColor(25,25).red()>150
            if white and not last_white:
                flashes.append(time.monotonic())
            last_white=white
        def observe_audio(buf):
            if not buf.isValid():
                return
            pcm=array.array("h",bytes(buf.constData()))
            counts[1]+=len(pcm)
            now=time.monotonic()
            if max(map(abs,pcm),default=0)>2500 and (not clicks or now-clicks[-1]>.35):
                clicks.append(now)
        win.sink.videoFrameChanged.connect(observe_video)
        measure.audioBufferReceived.connect(observe_audio)
        until(lambda: win.phase=="receiving" and len(clicks)>1 and len(flashes)>1)
        assert win.audio_output.isMuted()
        assert abs(win.playback.width()/win.playback.height()-144/256)<.005
        assert win.playback.screen().availableGeometry().contains(win.playback.frameGeometry())
        print("PASS packaged receiver displays the full portrait frame and decodes clicks",flush=True)
        until(lambda: sender.poll() is not None,seconds+10)
        assert sender.returncode==0
        until(lambda: win.phase=="waiting" and not win.playback.isVisible())
        assert len(flashes)>seconds*.85 and len(clicks)>seconds*.85, (len(flashes),len(clicks))
        pairs=[(min(clicks,key=lambda c:abs(f-c))-f)*1000 for f in flashes[1:-1]]
        result=dict(publisherSeconds=seconds,frames=counts[0],pcmSamples=counts[1],
                    flashes=len(flashes),clicks=len(clicks),
                    decoderCallbackOffsetMsFirst=round(statistics.median(pairs[:5]),1),
                    decoderCallbackOffsetMsLast=round(statistics.median(pairs[-5:]),1))
        print(json.dumps(result),flush=True)
        win.power.click()
        assert win.phase=="off" and win.session is None and not win.key_field.text()
        with socket.socket() as sock:
            assert sock.connect_ex(("127.0.0.1",port))!=0
        print("PASS sender ended, playback cleared, receiver stopped and listener closed",flush=True)
    finally:
        if sender and sender.poll() is None:
            sender.terminate()
            sender.wait(5)
        win.close()
        app.processEvents()

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(strict=True), int(sys.argv[2]))
