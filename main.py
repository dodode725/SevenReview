import os,sys,json,time,traceback,hashlib,csv
from pathlib import Path
from queue import Empty
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt,QTimer,QStandardPaths,QSize,QEvent
from PySide6.QtGui import QShortcut,QKeySequence,QIcon,QPixmap,QPainter,QColor,QFont
from widgets import *
from movie import Movie,stamp,parse
from capture import Capture,read_log,KEYS
from rawinput import Listener
from controller import Controller
from timing_ui import TimingPanel
from timing import relevant
from record_ui import Manager,metadata,input_events
from listen_audio import Player
from analysis7 import FINGERS,CHOICE,project,transform,import_expected,report

def write_json(path,obj):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=1),'utf-8')
    tmp.replace(path)

def icon():
    p=QPixmap(64,64);p.fill(Qt.transparent)
    a=QPainter(p);a.setRenderHint(QPainter.Antialiasing)
    a.setBrush(QColor('#68e1c3'));a.setPen(Qt.NoPen);a.drawRoundedRect(0,0,64,64,15,15)
    a.setFont(QFont('Segoe UI',33,QFont.Bold));a.setPen(QColor('#09271e'));a.drawText(p.rect(),Qt.AlignCenter,'7');a.end()
    return QIcon(p)

class Main(QMainWindow):
    def __init__(self,root=None,listen=True):
        super().__init__()
        self.root=Path(root or Path(os.environ['LOCALAPPDATA'])/'SevenReviewPreview')
        self.root.mkdir(parents=True,exist_ok=True)
        self.setWindowTitle('SevenReview 2.6.1 PlayLow preview  |  録画・分析  1P 7鍵 + 皿');self.setWindowIcon(icon())
        self.movie=None;self.i=0;self.t=0;self.data={};self.filtered=[];self.usb=[];self.playing=False
        self.cap=Capture();self.tracker=None;self.dots=[];self.last_hand=None
        self.timer=QTimer(self);self.timer.setTimerType(Qt.PreciseTimer);self.timer.setInterval(5);self.timer.timeout.connect(self.tick)
        self.audio=Player(lambda msg:self.cap.q.put(('audio_error',msg)))
        self.ui();self.control=Controller(self);self.recorder=Manager(self)
        self.listener=Listener(self.cap)
        if listen:self.listener.start()
        self.poll=QTimer(self);self.poll.timeout.connect(self.drain);self.poll.start(40)
        self.resize(1420,940)
        self.setAcceptDrops(True)
    def ui(self):
        base=QWidget();base.setObjectName('base');self.setCentralWidget(base);l=col(base,13)
        logo=QLabel();logo.setPixmap(icon().pixmap(34,34))
        self.name=label('映像未選択');self.name.setMinimumWidth(100);self.name.setMaximumWidth(360)
        self.device=button('専コン',self.deviceDialog)
        self.recordButton=button('●  録画',lambda:self.recorder.openDialog(),'primary')
        self.debugButton=button('遅延デバッグ',lambda:self.recorder.debug())
        self.remix=button('再合成',lambda:self.recorder.remix())
        self.recStatus=label('','note');self.recStatus.setMaximumWidth(250)
        self.recStatus.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Preferred)
        self.recStatus.setMinimumWidth(140)
        self.name.setMaximumWidth(245)
        l.addLayout(row(logo,label('SevenReview  2.6.1 PlayLow preview','title'),self.name,self.recStatus,None,
            self.device,button('切り抜き',self.crop),button('動画を開く',self.choose),self.remix,self.debugButton,self.recordButton))
        self.books=row();l.addLayout(self.books)
        mid=QHBoxLayout();mid.setSpacing(9);l.addLayout(mid,9)
        def panel(title,extra=None):
            f=QFrame();f.setObjectName('card');v=col(f,7)
            v.addLayout(row(label(title,'section'),None,*(extra or [])))
            pic=Picture();v.addWidget(pic,1);return f,pic
        f,self.lane=panel('01   譜面レーン');mid.addWidget(f,29)
        center=QVBoxLayout();mid.addLayout(center,56)
        self.rot=button('180° 回転',self.rotate);self.rot.setCheckable(True)
        self.track=button('指先追跡',self.trackToggle);self.track.setCheckable(True)
        f,self.hand=panel('02   手元',[button('鍵領域',self.boxes),self.track,self.rot])
        center.addWidget(f,7)
        self.handText=label('');self.handText.setMaximumWidth(600);self.handText.setMinimumWidth(1)
        self.handText.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        center.addWidget(self.handText)
        f,self.keys=panel('03   ゲーム内の鍵盤',[label('ゲーム映像基準')]);center.addWidget(f,4)
        self.tabs=QTabWidget();mid.addWidget(self.tabs,39);self.tabs.setMinimumWidth(365);self.tabs.setMaximumWidth(465)
        def tab(name):
            x=QWidget();self.tabs.addTab(x,name);return col(x,9)
        r=tab('打鍵記録')
        self.mode=combo(['手動','映像推定','期待']);self.finger=combo(CHOICE)
        r.addLayout(row(label('出所'),self.mode,None,label('実際の指'),self.finger))
        r.addLayout(row(*[button(k,lambda k=k:self.add(k),'key') for k in KEYS[:7]]))
        r.addLayout(row(*[button(k,lambda k=k:self.add(k)) for k in KEYS[7:]],button('担当指の設定',self.fingers)))
        self.hint=label('');self.hint.setWordWrap(True);r.addWidget(self.hint)
        self.table=QTreeWidget();self.table.setHeaderLabels(['映像時刻','鍵','出所','実際の指'])
        self.table.setRootIsDecorated(False);self.table.setAlternatingRowColors(False)
        for i,n in enumerate([102,48,75,73]):self.table.setColumnWidth(i,n)
        self.table.itemClicked.connect(self.gotoRow);r.addWidget(self.table,1)
        r.addLayout(row(button('指を反映',self.applyFinger),button('削除',self.delete),None,button('期待CSV',self.expected),button('書出',self.export)))
        self.note=label('未同期  ・  BAD 表示から原因や早遅は断定できません','note')
        self.note.setWordWrap(True);r.addWidget(self.note)
        r=tab('階段分析')
        self.tol=spin(50,1,500);self.chord=spin(12,0,80)
        r.addLayout(row(label('許容 ±ms'),self.tol,label('同時 ms'),self.chord))
        self.scope=combo(['A–B 区間','映像全体']);self.src=combo(['全出所','手動','映像推定','USB'])
        r.addLayout(row(self.scope,self.src))
        self.report=QPlainTextEdit();self.report.setReadOnly(True);r.addWidget(self.report,1)
        r.addWidget(label('練習用の独自判定です。ゲーム公式の判定とは異なります。','note'))
        for w in [self.scope,self.src]:w.currentIndexChanged.connect(self.analyze)
        for w in [self.tol,self.chord]:w.valueChanged.connect(self.analyze)
        r=tab('USB 同期')
        r.addLayout(row(button('USBログを開く',self.loadLog),button('同期解除',self.resetSync),button('ログを外す',self.unload)))
        self.logname=label('ログなし');self.logname.setWordWrap(True);r.addWidget(self.logname)
        helptext=label('録画前後の 1→3→7 からログの打鍵を選択し、対応する映像フレームで開始点・終了点を設定します。')
        helptext.setWordWrap(True);r.addWidget(helptext)
        self.marks=combo([]);r.addWidget(self.marks)
        r.addLayout(row(button('① 開始点を設定',lambda:self.setPoint(0)),button('② 終了点を設定',lambda:self.setPoint(1))))
        self.syncstate=label('未同期','note');self.syncstate.setWordWrap(True);r.addWidget(self.syncstate)
        self.cam=spin(0,-5000,5000);self.game=spin(0,-5000,5000)
        r.addLayout(row(label('手元の参照位置  ms'),None,self.cam))
        r.addLayout(row(label('USBをゲーム映像上で移動  ms'),None,self.game))
        self.cam.valueChanged.connect(self.delays);self.game.valueChanged.connect(self.delays)
        r.addWidget(label('＋値は後の時刻。未同期のUSBは照合対象外です。'))
        r.addStretch()
        self.timing=TimingPanel(self);self.tabs.addTab(self.timing,'差分')
        self.tabs.currentChanged.connect(self.analyze)
        self.slider=QSlider(Qt.Horizontal);self.slider.setTracking(False);self.slider.sliderPressed.connect(self.pause)
        self.slider.valueChanged.connect(self.seekIndex)
        self.total=label('00:00.000');l.addLayout(row(self.slider,self.total))
        self.play=button('▶  再生',self.toggle,'primary');self.play.setMinimumWidth(82)
        self.speed=combo(['0.25 ×','0.5 ×','1.0 ×']);self.speed.currentIndexChanged.connect(self.anchor)
        self.clock=label('00:00.000','clock');self.frame=label('F 0')
        self.jump=QLineEdit();self.jump.setPlaceholderText('1:53.2');self.jump.setMaximumWidth(95);self.jump.returnPressed.connect(self.jumpTo)
        self.jump.setFocusPolicy(Qt.ClickFocus)
        self.aa=button('A 設定',lambda:self.bound('a'));self.bb=button('B 設定',lambda:self.bound('b'))
        self.loop=button('↻  ループ',self.save);self.loop.setCheckable(True)
        self.sound=button('音声',self.soundChange);self.sound.setCheckable(True);self.sound.setEnabled(False)
        l.addLayout(row(button('◀ 1',lambda:self.step(-1)),self.play,button('1 ▶',lambda:self.step(1)),self.speed,self.sound,self.clock,self.frame,None,self.aa,self.bb,self.loop,None,self.jump,button('移動',self.jumpTo)))
        self.zoom=combo(['1 秒','3 秒','5 秒','10 秒','30 秒']);self.zoom.setCurrentIndex(1)
        self.zoom.currentIndexChanged.connect(self.zoomChange)
        self.overlay=button('重ね表示');self.overlay.setCheckable(True)
        self.showNotes=QCheckBox('ノーツ');self.showNotes.setChecked(True)
        self.overlay.toggled.connect(self.change_view);self.showNotes.toggled.connect(self.change_view)
        self.legend=QLabel()
        self.notesBtn=button('ノーツ比較',self.timing.compare)
        l.addLayout(row(label('タイムライン','section'),self.showNotes,self.overlay,self.legend,None,
            self.notesBtn,label('表示幅'),self.zoom))
        self.overview=Overview();l.addWidget(self.overview);self.overview.inspect.connect(self.timing.from_timeline)
        self.line=Timeline();self.line.seek.connect(self.goto);l.addWidget(self.line,3)
        self.line.inspect.connect(self.timing.from_timeline);self.change_view()
        QApplication.instance().installEventFilter(self)
    def change_view(self):
        self.line.show_notes=self.showNotes.isChecked()
        self.line.overlay=self.line.show_notes and self.overlay.isChecked()
        self.overlay.setEnabled(self.line.show_notes)
        self.legend.setText(('<font color="#b2b7ff">□ 期待</font>　● 実入力　<font color="#ff737d">× 抜け</font>　<font color="#ffac67">＋ 余分</font>　<font color="#f793e1">↔ 順序</font>　− 早 / ＋ 遅'
            if self.line.overlay else ('<font color="#9dacf9">上 期待</font>　下 ' if self.line.show_notes else '')+
            '<font color="#65e1c2">■ 手動</font>　<font color="#ffbf6d">■ 映像推定</font>　<font color="#64bafe">■ USB</font>'))
        self.line.update();self.overview.setVisible(self.line.overlay and bool(self.overview.rows))
        if self.movie:self.save()
    def eventFilter(self,obj,e):
        if (e.type()==QEvent.KeyPress and isinstance(obj,QWidget) and obj.window() is self
                and not isinstance(obj,(QLineEdit,QAbstractSpinBox)) and not e.modifiers()):
            k=e.key()
            if k in (Qt.Key_Left,Qt.Key_Right):
                self.step(1 if k==Qt.Key_Right else -1);return True
            if k==Qt.Key_Space:
                if not e.isAutoRepeat():self.toggle()
                return True
            if Qt.Key_1<=k<=Qt.Key_7:
                if not e.isAutoRepeat():self.add(chr(k))
                return True
        return super().eventFilter(obj,e)
    def zoomChange(self):
        self.line.span=[1,3,5,10,30][self.zoom.currentIndex()]*1000000;self.line.update()
    def drain(self):
        for _ in range(500):
            try:kind,data=self.cap.q.get_nowait()
            except Empty:break
            if kind=='devices':self.control.refresh()
            elif kind=='edge' and self.control.isVisible():self.control.edge(*data)
            elif kind=='audio_error':
                self.sound.setChecked(False);self.sound.setToolTip(data);self.recStatus.setText('再生音声エラー')
            elif kind=='error':
                self.cap.stop();self.control.paintState();QMessageBox.warning(self,'Raw Input',data)
    def deviceDialog(self):
        self.pause();self.control.show();self.control.raise_()
    def choose(self):
        self.pause();p=QFileDialog.getOpenFileName(self,'動画を開く',str(Path.home()/'Videos'),'動画 (*.mp4 *.mkv *.mov *.avi *.webm);;すべて (*)')[0]
        if p:self.open(p)
    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls():e.acceptProposedAction()
    def dropEvent(self,e):self.open(e.mimeData().urls()[0].toLocalFile())
    def open(self,path,direct=None):
        self.pause();self.save()
        p=Path(path)
        if direct is None and p.name.lower()=='game.mp4' and p.with_name('session.json').is_file():
            try:
                meta=json.loads(p.with_name('session.json').read_text('utf8'))
                if (meta.get('schema')=='SevenReview2' and meta.get('settings',{}).get('play_low')
                        and (not meta['settings'].get('camera') or p.with_name('camera.mp4').exists())
                        and (not meta.get('log') or Path(meta['log']).name==meta['log'])):
                    direct=meta;path=p.parent
            except (OSError,ValueError,AttributeError,TypeError):pass
        if direct:
            from direct_review import DirectMovie
            m=DirectMovie(path,direct)
            session=dict(direct,crops=m.crops())
        else:
            m=Movie(path)
            session=metadata(m.path)
        token=hashlib.sha256((str(m.path).casefold()+'|'+str(m.path.stat().st_size)+'|'+str(m.path.stat().st_mtime_ns)).encode()).hexdigest()[:24]
        if session and session.get('review_id'):
            token=hashlib.sha256((str(m.path.parent).casefold()+'|'+str(session['review_id'])).encode()).hexdigest()[:24]
        fp=self.root/(token+'.json')
        d=dict(events=[],usb=[],points=[],cam=0,game=0,crops=m.crops(),rotate=False,boxes={},fingers=FINGERS.copy(),a=0,b=m.end,i=0,loop=False)
        if session:
            crops=session['crops']
            if all(len(b)==4 and min(b)>=0 and b[2]*b[3]>0 and b[0]+b[2]<=m.w and b[1]+b[3]<=m.h for b in crops):
                d.update(crops=crops,rotate=False)
            try:events=input_events(m.path.parent,session)
            except (ValueError,KeyError,OSError):events=[]
            if events:d.update(usb=events,points=[[0,0]],logname=session['log'])
            if session.get('auto_notes'):d['auto_notes']=session['auto_notes']
        if fp.exists():d.update(json.loads(fp.read_text('utf-8')))
        cache=fp.with_suffix('.lane.json')
        if 'auto_notes' not in d and cache.exists():d['auto_notes']=json.loads(cache.read_text('utf8'))
        m.frame(d['i'])
        if self.movie:self.movie.close()
        self.movie=m;self.data=d;self.fp=fp;self.usb=d['usb'];self.track.setChecked(False)
        self.timing.reset()
        for b,k in [(self.overlay,'overlay'),(self.showNotes,'show_notes')]:
            b.blockSignals(True);b.setChecked(d.get(k,True));b.blockSignals(False)
        self.name.setText((m.path.parent.name+' / '+m.path.name) if session else m.path.name);self.name.setToolTip(str(m.path))
        has_audio=bool(m.audio_path) if direct else bool(m.c.streams.audio)
        self.sound.setEnabled(has_audio);self.sound.setChecked(has_audio and not self.testAttribute(Qt.WA_DontShowOnScreen))
        if session:
            st=session['stats']['game'];info=f"補完 {st['duplicates']}/{st['frames']} F"
            if 'queue_drops' in st:info=f"画面 {st['width']}×{st['height']}  欠落 {st['duplicates']} F"
            if session.get('simulation'):info='模擬入力  '+info
            if session['stats'].get('audio',{}).get('packets',1)==0:info='音声受信なし  '+info
            reason=session['stats'].get('audio',{}).get('reason','')
            if reason:info='音声なし（機器使用不可）'
            self.recStatus.setText(info);self.recStatus.setToolTip(info+'  /  '+str(m.path.parent)+'\n'+reason)
        elif self.recorder.stage=='idle':self.recStatus.clear()
        self.speed.setCurrentIndex(2)
        self.mode.setCurrentIndex(0);self.finger.setCurrentIndex(0)
        self.rot.setChecked(d['rotate']);self.loop.setChecked(d['loop'])
        self.slider.blockSignals(True);self.slider.setRange(0,m.last);self.slider.blockSignals(False)
        self.total.setText(stamp(m.end))
        for w,k in [(self.cam,'cam'),(self.game,'game')]:
            w.blockSignals(True);w.setValue(d[k]);w.blockSignals(False)
        while self.books.count():
            x=self.books.takeAt(0).widget()
            if x:x.deleteLater()
        self.books.addWidget(label(f'{m.w} × {m.h}   /   {m.rate:g} fps     '))
        if session:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            self.books.addWidget(button('保存先を開く',lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(m.path.parent)))))
            self.books.addWidget(label('共通時計  /  USB '+str(len(d['usb']))+' 打  ・  機器遅延は別途調整'))
            cam=session['stats'].get('camera')
            if cam:
                hz=cam.get('source_fps',cam['reads']*cam['fps']/max(1,cam['frames']))
                info=label(f"手元  {hz:.1f} fps   補完 {cam['duplicates']}/{cam['frames']}",'note' if hz<20 else 'section')
                info.setToolTip(cam.get('capture_format','旧版の取得数から概算'))
                if 'source_width' in cam:
                    info.setText(f"手元 {cam['source_width']}×{cam['source_height']}  {hz:.1f} fps")
                    info.setToolTip(info.toolTip()+f"  /  欠落相当 {cam['duplicates']} F")
                self.books.addWidget(info)
        self.books.addStretch();self.books.addWidget(button('最新の録画',self.latest))
        self.books.addWidget(label('← → コマ送り    Space 再生    1–7 記録'))
        self.marksList();self.showFrame(d['i']);self.refresh();self.change_view()
        if d.get('auto_notes'):self.tabs.setCurrentWidget(self.timing)
        if direct and direct['settings'].get('play_low'):self.timing.begin_auto()
    def latest(self):
        if self.recorder.quick and self.recorder.stage=='mixing':
            path=self.recorder.quick
            self.open(path,json.loads((path/'session.json').read_text('utf8')))
            return
        folder=Path(self.recorder.defaults()['folder'])
        paths=[p for p in folder.glob('SR_*/review*.mp4') if p.with_suffix('.json').exists() and '.partial.' not in p.name]
        paths.extend(p for p in folder.glob('SR_*/session.json') if (p.parent/'game.mp4').exists())
        if not paths:return self.choose()
        latest=max(paths,key=lambda p:p.stat().st_mtime_ns)
        if latest.name=='session.json':
            self.open(latest.parent,json.loads(latest.read_text('utf8')))
            return
        self.open(max(paths,key=lambda p:p.stat().st_mtime_ns))
        self.tabs.setCurrentWidget(self.timing)
    def store_estimates(self):
        write_json(self.fp.with_suffix('.lane.json'),self.data.get('auto_notes',[]))
    def save(self):
        if not self.movie:return
        self.data.update(i=self.i,loop=self.loop.isChecked(),overlay=self.overlay.isChecked(),show_notes=self.showNotes.isChecked())
        write_json(self.fp,self.data)
    def book(self,a,b):
        self.data.update(a=a*1000000,b=b*1000000);self.loop.setChecked(True);self.goto(a*1000000);self.refresh()
    def bound(self,k):
        if not self.movie:return
        if (k=='a' and self.t>=self.data['b']) or (k=='b' and self.t<=self.data['a']):raise ValueError('A は B より前に設定してください')
        self.data[k]=self.t;self.refresh()
    def showFrame(self,i):
        m=self.movie
        if not m:return
        i=max(0,min(i,m.last));d=self.data
        lane,hand,keys=m.parts(i,d['crops'],d['rotate'],d['cam']*1000)
        self.i=i;self.t=m.times[i];self.line.t=self.t;self.line.update()
        self.overview.t=self.t;self.overview.update()
        self.slider.blockSignals(True);self.slider.setValue(i);self.slider.blockSignals(False)
        self.clock.setText(stamp(self.t));self.frame.setText(f'F {i:,}')
        self.lane.showImage(lane);self.keys.showImage(keys);self.last_hand=hand
        self.drawHand(hand)
    def drawHand(self,hand):
        dots=[];text='1鍵と7鍵の向きを確認してください  ・  鍵領域で枠を指定'
        if self.track.isChecked() and self.tracker:
            dots,text=self.tracker.detect(hand,self.data['boxes'],self.i,self.t)
        self.hand.showImage(hand,self.data['boxes'],dots)
        self.handText.setText(text);self.handText.setToolTip(text)
    def trackToggle(self):
        if not self.movie:self.track.setChecked(False);return
        self.pause()
        if self.track.isChecked() and not self.tracker:
            try:
                from hands import Tracker
                self.tracker=Tracker()
            except Exception:
                self.track.setChecked(False);raise
        self.showFrame(self.i)
    def anchor(self):
        self.base=self.t;self.start=time.perf_counter_ns()
        if self.playing:self.soundChange()
    def soundChange(self):
        self.audio.stop()
        if self.movie and self.playing and self.sound.isChecked():
            m=self.movie
            audio,offset=(m.audio_path,0) if hasattr(m,'audio_path') else (m.path,round(m.pts[0]*m.s.time_base*1e6))
            self.audio.play(audio,self.t,[.25,.5,1][self.speed.currentIndex()],time.perf_counter_ns(),offset)
    def pause(self):
        self.audio.stop()
        self.playing=False;self.timer.stop();self.play.setText('▶  再生')
    def toggle(self):
        if not self.movie:return
        if self.playing:self.pause();return
        if self.loop.isChecked() and not self.data['a']<=self.t<self.data['b']:self.goto(self.data['a'])
        elif self.i==self.movie.last:self.goto(0)
        self.playing=True;self.anchor();self.play.setText('Ⅱ  停止');self.timer.start()
    def tick(self):
        if not self.playing:return
        t=self.base+(time.perf_counter_ns()-self.start)/1000*[.25,.5,1][self.speed.currentIndex()]
        if self.loop.isChecked() and (t>=self.data['b'] or self.movie.times[self.movie.nearest(t)]>=self.data['b']):
            self.showFrame(self.movie.nearest(self.data['a']));self.anchor();return
        if t>=self.movie.end:self.pause();self.showFrame(self.movie.last);return
        i=self.movie.nearest(t)
        if i!=self.i:self.showFrame(i)
    def goto(self,t):
        if self.movie:self.seekIndex(self.movie.nearest(t))
    def seekIndex(self,i):
        self.pause();self.showFrame(i)
    def step(self,n):self.seekIndex(self.i+n)
    def jumpTo(self):
        self.goto(parse(self.jump.text()));self.jump.clearFocus()
    def rotate(self):
        if not self.movie:return
        self.pause()
        self.data['rotate']=self.rot.isChecked()
        self.data['boxes']={k:[1-x-w,1-y-h,w,h] for k,(x,y,w,h) in self.data['boxes'].items()}
        self.showFrame(self.i);self.save()
    def crop(self):
        if not self.movie:return
        self.pause();m=self.movie;names=['レーン','手元','鍵盤表示']
        boxes={k:[x/m.w,y/m.h,w/m.w,h/m.h] for k,(x,y,w,h) in zip(names,self.data['crops'])}
        d=Region(self,m.frame(self.i),boxes,names)
        if d.exec():
            if len(d.boxes)!=3:raise ValueError('3か所すべてを指定してください')
            crops=[[round(a*b) for a,b in zip(d.boxes[k],[m.w,m.h,m.w,m.h])] for k in names]
            if crops[1]!=self.data['crops'][1]:self.data['boxes']={}
            changed=crops[0]!=self.data['crops'][0]
            self.data['crops']=crops;self.showFrame(self.i);self.save()
            if changed and self.timing.pending is not None:
                self.timing.cancel_auto();self.timing.begin_auto()
    def boxes(self):
        if not self.movie:return
        self.pause();d=Region(self,self.last_hand,self.data['boxes'],list('1234567'))
        if d.exec():self.data['boxes']=d.boxes;self.showFrame(self.i);self.save()

    def fingers(self):
        if not self.movie:return
        d=QDialog(self);d.setWindowTitle('練習用の担当指');l=QFormLayout(d)
        cs=[]
        for i,k in enumerate(self.data['fingers']):
            c=combo(CHOICE);c.setCurrentText(k);cs.append(c);l.addRow(str(i+1)+' 鍵',c)
        l.addRow(okcancel(d))
        if d.exec():self.data['fingers']=[c.currentText() for c in cs];self.refresh()
    def add(self,k):
        if not self.movie:return
        self.pause();src=self.mode.currentText()
        self.data['events'].append(dict(t=self.t,key=k,source=src,finger=self.finger.currentText() if src!='期待' else '—'))
        self.refresh()
        for j,e in enumerate(self.filtered):
            if e is self.data['events'][-1]:
                self.table.setCurrentItem(self.table.topLevelItem(j));break
        self.finger.setCurrentIndex(0)
    def selected(self):
        item=self.table.currentItem()
        if item is None:raise ValueError('記録の行を選択してください')
        return self.filtered[self.table.indexOfTopLevelItem(item)]
    def gotoRow(self,*args):
        e=self.selected();self.goto(e['t']);self.finger.setCurrentText(e.get('finger','不明') if e['source']!='期待' else '不明')
    def applyFinger(self):
        e=self.selected()
        if e['source']=='期待':return
        if e['source']=='USB':e=next(v for v in self.usb if v['seq']==e['seq'])
        e['finger']=self.finger.currentText();self.refresh()
    def delete(self):
        e=self.selected()
        if e['source']=='USB':raise ValueError('USB は元ログを保護しています。同期タブからログを外せます。')
        self.data['auto_notes' if e.get('auto') else 'events'].remove(e)
        if e.get('auto'):self.store_estimates()
        self.refresh()
    def expected(self):
        if not self.movie:return
        self.pause();p=QFileDialog.getOpenFileName(self,'期待譜面を追加  time_ms,key','','CSV (*.csv)')[0]
        if not p:return
        es=import_expected(p)
        if es[-1]['t']>=self.movie.end:raise ValueError('映像範囲外の時刻があります')
        self.data['events']+=es;self.refresh()
    def export(self):
        if not self.movie:return
        p=QFileDialog.getSaveFileName(self,'映像基準の記録を書き出す','review.csv','CSV (*.csv)')[0]
        if p:
            with open(p,'w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f);w.writerow(['time_ms','key','source','finger','end_ms'])
                for e in self.filtered:w.writerow([e['t']/1000,e['key'],e['source'],e.get('finger',''),e['end']/1000 if 'end' in e else ''])
    def refresh(self):
        if not self.movie:return
        d=self.data
        self.hint.setText('仮の担当   '+'   '.join(f'{i+1} {k}' for i,k in enumerate(d['fingers'])))
        self.aa.setText('A  '+stamp(d['a']));self.bb.setText('B  '+stamp(d['b']))
        self.line.a=d['a'];self.line.b=d['b']
        auto=[] if any(e['source']=='期待' for e in d['events']) else d.get('auto_notes',[])
        self.filtered=sorted(d['events']+auto+project(self.usb,d['points'],d['game']),key=lambda e:e['t'])
        self.line.events=self.filtered;self.line.update()
        self.table.setUpdatesEnabled(False);self.table.clear()
        for e in self.filtered:
            item=QTreeWidgetItem([stamp(e['t']),e['key'],'期待(推定)' if e.get('auto') else e['source'],e.get('finger','—')])
            item.setForeground(2,QColor(COLORS[e['source']]))
            self.table.addTopLevelItem(item)
        self.table.setUpdatesEnabled(True)
        self.note.setText(('USB 同期済み' if d['points'] else 'USB 未同期')+'  ・  BAD 表示だけで原因や早遅は断定できません')
        tr=transform(d['points'])
        if tr:
            self.syncstate.setText('  /  '.join(f'{x/1e6:.3f} → {y/1e6:.3f} 秒' for x,y in d['points'])+f'\n倍率 {tr[0]:.7f}   オフセット {tr[1]/1000:+.2f} ms')
        else:self.syncstate.setText('未同期  ・  対応点を指定してください')
        self.save();self.analyze();self.timing.update_rows()
    def analyze(self,*args):
        if not self.movie or self.tabs.currentIndex()!=1:return
        d=self.data
        a,b=(d['a'],d['b']) if not self.scope.currentIndex() else (0,self.movie.end)
        es=[e for e in self.filtered if a<=e['t']<b]
        E=[e for e in es if e['source']=='期待']
        A=[e for e in es if e['source']!='期待' and (not self.src.currentIndex() or e['source']==self.src.currentText())]
        A=relevant(E,A)
        txt=report(E,A,self.tol.value()*1000,self.chord.value()*1000)
        if not A and self.usb and not d['points']:txt='USB 未同期のためログとの比較は保留中です。'
        elif self.src.currentText()=='USB' and not d['points']:txt='USB 未同期のためログとの比較は保留中です。'
        elif not A and E:txt='この区間には期待譜面だけがあります。\n実入力を追加するか出所を確認してください。'
        elif len({e['source'] for e in A})>1:txt='複数の出所を合算中。重複にご注意ください。\n'+txt
        self.report.setPlainText(stamp(a)+' – '+stamp(b)+'\n'+txt)
    def loadLog(self):
        if not self.movie:return
        self.pause();p=QFileDialog.getOpenFileName(self,'Raw Input ログ',str(self.root),'CSV (*.csv)')[0]
        if p:
            self.usb=read_log(p);self.data.update(usb=self.usb,logname=Path(p).name,points=[])
            self.marksList();self.refresh()
    def marksList(self):
        self.marks.clear();self.logname.setText(self.data.get('logname','ログなし')+f'   /   {len(self.usb)} 打')
        for i,e in enumerate(self.usb):
            tag='  ★ 1→3→7' if [v['key'] for v in self.usb[i:i+3]]==list('137') else ''
            self.marks.addItem(f"#{e['seq']}    {e['t']/1e6:.6f} s    {e['key']}{tag}")
    def setPoint(self,i):
        if not self.usb:return
        self.pause();p=self.data['points'][:i]
        if len(p)!=i:raise ValueError('開始点を先に指定してください')
        p.append([self.usb[self.marks.currentIndex()]['t'],self.t]);transform(p)
        self.data['points']=p;self.refresh()
    def resetSync(self):
        if self.movie:self.data['points']=[];self.refresh()
    def unload(self):
        if self.movie:
            self.usb=[];self.data.update(usb=[],logname='ログなし',points=[]);self.marksList();self.refresh()
    def delays(self):
        if self.movie:
            self.data.update(cam=self.cam.value(),game=self.game.value());self.showFrame(self.i);self.refresh()
    def closeEvent(self,e):
        if self.recorder.stage in ('starting','recording','stopping','mixing'):
            e.ignore()
            if self.recorder.stage in ('starting','recording'):self.recorder.cancel()
            self.recorder.restore()
            return
        self.timing.cancel_auto()
        self.recorder.hide_monitor();self.recorder.unregister();self.recorder.tray.hide()
        self.pause();self.save();self.poll.stop()
        self.cap.stop();self.listener.stop()
        if self.listener.is_alive():self.listener.join(1)
        if self.tracker:self.tracker.close()
        if self.movie:
            self.movie.close()
            self.movie=None
        super().closeEvent(e)

def run():
    app=QApplication(sys.argv);app.setStyle('Fusion');app.setStyleSheet(STYLE)
    win=Main()
    def err(typ,val,tb):
        win.pause()
        with (win.root/'error.log').open('a',encoding='utf8') as f:
            traceback.print_exception(typ,val,tb,file=f)
        QMessageBox.warning(win,'SevenReview',str(val))
    sys.excepthook=err
    win.showMaximized()
    win.recStatus.setText('録画 または 動画を開く')
    if len(sys.argv)>1:
        path=Path(sys.argv[1])
        if path.is_file():
            QTimer.singleShot(30,lambda:win.open(path))
    return app.exec()

if __name__=='__main__':sys.exit(run())
