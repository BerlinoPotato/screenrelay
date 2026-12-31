"""Use a packaged controller and real RTMP clients to verify single-sender access."""
import os
from pathlib import Path
import subprocess
import sys
import time

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_MEDIA_BACKEND="ffmpeg")
from PySide6.QtMultimedia import QAudioBufferOutput
from PySide6.QtWidgets import QApplication
from screenrelay import Interface, ReceiverWindow


def run(ffmpeg, sample):
    app = QApplication([])
    win = ReceiverWindow(interface_provider=lambda:[Interface("Local test", "127.0.0.1", 8)],
                         audio_output_factory=lambda:None, port=0)
    win.show()
    children = []
    def until(predicate, limit=12):
        end = time.monotonic()+limit
        while time.monotonic()<end:
            app.processEvents()
            if predicate():
                return
            time.sleep(.006)
        raise AssertionError("Timed out in controller phase " + win.phase)
    def publish(key, finite=False, base=None):
        args=[ffmpeg,"-nostdin","-loglevel","error","-re","-stream_loop","-1","-i",sample]
        if finite:
            args.extend(("-t","4"))
        proc=subprocess.Popen([*args,"-c","copy","-f","flv",(base or win.session.server_url)+"/"+key],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        children.append(proc)
        return proc
    def deny(key, base=None):
        challenger=publish(key,True,base)
        until(lambda:challenger.poll() is not None)
        assert challenger.returncode != 0, "Unexpected publisher acceptance"
    try:
        win.power.click()
        until(lambda:win.phase=="waiting")
        original=win.session.key
        old_path = win.session.server_url.rsplit("/", 1)[1]
        deny(f"{(int(original)+1)%10000:04d}")
        assert win.player is None and win.phase=="waiting"
        active=publish(original)
        until(lambda:win.player is not None)
        player=win.player
        counter={"frames":0,"audio":0}
        audio=QAudioBufferOutput(player)
        def heard(buffer):
            if buffer.isValid() and any(bytes(buffer.constData())):
                counter["audio"]+=1
        def seen(frame):
            if frame.isValid():
                counter["frames"]+=1
        win.sink.videoFrameChanged.connect(seen)
        audio.audioBufferReceived.connect(heard)
        player.setAudioBufferOutput(audio)
        until(lambda:win.phase=="receiving" and counter["frames"]>=5 and counter["audio"]>=1)
        deny(original)
        at_rejection=counter.copy()
        until(lambda:counter["frames"]>=at_rejection["frames"]+10 and counter["audio"]>at_rejection["audio"])
        assert active.poll() is None and win.player is player and win.phase=="receiving"
        active.terminate();active.wait(5)
        until(lambda:win.phase=="waiting" and not win.playback.isVisible())
        win.power.click();win.power.click()
        until(lambda:win.phase=="waiting")
        base, current_path = win.session.server_url.rsplit("/", 1)
        assert current_path != old_path
        deny(original, base + "/" + old_path)
        assert win.phase=="waiting" and win.player is None
        restarted=publish(win.session.key)
        until(lambda:win.phase=="receiving")
        assert restarted.poll() is None
        print("PASS wrong key, occupied publisher and stale key rejected; incumbent A/V continued; fresh key accepted")
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
                child.wait(5)
        win.close()
        app.processEvents()

if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True))
