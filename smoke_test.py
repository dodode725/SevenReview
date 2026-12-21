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
            assert defaults['cam_height']==480 and defaults['play_low']
            assert Path(defaults['folder']).name=='SevenReviewPreview'
            dialog.close()
        import time
        from recording import save
        check_notes(w,app,save,time)
        run_check(w,app)
        app.processEvents()
        print((Path(temp)/"latency-check.json").read_text("utf8"))

def check_notes(w,app,save,time):
    from test_timing import generate
    import av
    from recording import video_track,encode,FULL
    folder=w.root/'notes-fixture';folder.mkdir(exist_ok=True)
    path=folder/'game.mp4'
    with av.open(str(path),'w') as out:
        s=video_track(out,'libx264',540,760,30)
        for i in range(45):encode(out,s,generate(i*1000/30),i)
        encode(out,s)
    cfg=dict(fps=30,lane=FULL,keys=[0,.7,1,.3],cpu=True,camera=None,audio=None,play_low=True)
    meta=dict(schema='SevenReview2',settings=cfg,stats={'game':dict(frames=45,duplicates=0)},duration_ns=1500000000)
    save(folder/'session.json',meta)
    w.open(path)
    token=w.timing.pending
    assert token is not None
    w.timing.cancel_auto()
    w.timing.auto_complete(token,([{'key':'7'}],None))
    assert 'auto_notes' not in w.data
    w.timing.begin_auto()
    w.goto(300000)
    deadline=time.monotonic()+15
    while w.timing.pending is not None and time.monotonic()<deadline:
        app.processEvents();time.sleep(.01)
    assert ''.join(e['key'] for e in w.data['auto_notes'])=='4321'
    assert w.t==300000 and len(w.line.results)==4
    w.open(path)
    assert w.timing.pending is None and len(w.data['auto_notes'])==4
    w.timing.clear();w.open(path)
    assert w.timing.pending is None and not w.data['auto_notes']
    w.data.pop('auto_notes')
    w.data['events']=[dict(key='5',source='期待',t=100000)]
    w.timing.begin_auto()
    assert w.timing.pending is None

if __name__=="__main__":main()
