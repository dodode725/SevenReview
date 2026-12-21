"""Synthetic A/B recording and GUI check in a temporary directory."""
from pathlib import Path
import tempfile
from unittest.mock import patch
from main import Main,QApplication,Qt,STYLE
from record_ui import Settings
from verify_latency import run_check

def main():
    app=QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    with tempfile.TemporaryDirectory() as temp:
        w=Main(Path(temp),listen=False)
        for widget in (w,w.control):
            widget.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        app.processEvents()
        assert w.movie is None
        with patch('recording.monitors',return_value=[(0,0,1920,1080)]), \
             patch('recording.cameras',return_value=[(0,'TEST')]), \
             patch('recording.outputs',return_value=[(1,'TEST')]), \
             patch('recording.microphones',return_value=[(2,'TEST','mic')]):
            dialog=Settings(w.recorder)
            defaults=dialog.values()
            assert not any(defaults[k] for k in ('camera','audio','show_monitor'))
            assert defaults['cam_height']==720
            assert Path(defaults['folder']).name=='SevenReviewPreview'
            dialog.close()
        run_check(w,app)
        app.processEvents()
        print((Path(temp)/"latency-check.json").read_text("utf8"))

if __name__=="__main__":main()
