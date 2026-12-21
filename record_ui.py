"""Recording configuration, explicit hotkey arming, and asynchronous session rendering."""
import json,threading,ctypes,time,copy
from ctypes import wintypes as W
from pathlib import Path
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt,Signal,QTimer,QObject,QStandardPaths,QEvent
from PySide6.QtGui import QImage,QDesktopServices,QIcon
from PySide6.QtCore import QUrl
from widgets import label,button,row,col,combo,spin,Region,Picture
import recording as rec
from shortcuts import selector,key_of,vk,caption
from mixdown import compose,input_events

def image_of(a):
    if not a.flags.c_contiguous:a=a.copy()
    return QImage(a.data,a.shape[1],a.shape[0],a.strides[0],QImage.Format_BGR888).copy()

def first_image(path):
    with rec.av.open(str(path)) as src:return next(src.decode(video=0)).to_ndarray(format='bgr24')

def metadata(path):
    fp=Path(path).with_suffix('.json')
    if not fp.is_file() or fp.stat().st_size>1_000_000:return None
    try:
        d=json.loads(fp.read_text('utf-8'))
        if d.get('schema')=='SevenReview2' and len(d.get('crops',[]))==3:return d
    except (OSError,ValueError,AttributeError,TypeError):pass
    return None

class LivePreview(QDialog):
    """A bounded, asynchronous camera view. No file is written by this dialog."""
    def __init__(self,parent,cfg,grab=None):
        super().__init__(parent)
        self.setWindowTitle('手元カメラ  /  ライブ確認');self.resize(950,640)
        self.seq=0;self.frozen=False;self.rect_norm=list(cfg.get('hand',rec.FULL))
        self.rotate=bool(cfg.get('rotate'))
        self.feed=rec.CameraFeed(cfg,grab)
        self.status=label('接続中…','section');self.rate=label('計測中','clock')
        self.pic=Picture();self.pic.selected.connect(self.set_box)
        self.freeze=button('静止',self.toggle);self.freeze.setEnabled(False)
        self.apply=button('適用',self.accept,'primary');self.apply.setEnabled(False)
        layout=col(self,14);layout.addLayout(row(label('手元カメラ','title'),self.status,None,self.rate))
        layout.addWidget(self.pic,1)
        self.help=label('映像をドラッグして保存範囲を指定  ・  '+('180°回転表示' if self.rotate else '回転なし')+'  ・  プレビュー中は録画しません')
        layout.addLayout(row(self.help,None,self.freeze,button('全範囲',lambda:self.set_box(rec.FULL)),button('戻る',self.reject),self.apply))
        self.timer=QTimer(self);self.timer.setInterval(16);self.timer.timeout.connect(self.update_frame);self.timer.start()
        self.finished.connect(self.shutdown)
    def transform(self,b):
        x,y,w,h=b
        return [1-x-w,1-y-h,w,h] if self.rotate else list(b)
    def set_box(self,b):
        self.rect_norm=self.transform(b)
        self.pic.boxes={'枠':b};self.pic.update()
    def toggle(self):
        self.frozen=not self.frozen;self.freeze.setText('再開' if self.frozen else '静止')
    def update_frame(self):
        try:item=self.feed.snapshot()
        except Exception as ex:
            self.timer.stop();self.status.setText('カメラを開けません。別の解像度を試してください。')
            self.status.setToolTip(str(ex));self.rate.clear();self.freeze.setEnabled(False);return
        if item is None:return
        seq,ts,a=item
        rate=self.feed.fps()
        self.rate.setText(f'{rate:.1f} fps' if seq>10 else '計測中')
        if self.frozen or self.seq==seq:return
        self.seq=seq;self.status.setText(f'{a.shape[1]} × {a.shape[0]}   {self.feed.mode}')
        if self.rotate:a=rec.cv2.rotate(a,rec.cv2.ROTATE_180)
        self.pic.showImage(image_of(a),{'枠':self.transform(self.rect_norm)})
        self.freeze.setEnabled(True);self.apply.setEnabled(True)
    def shutdown(self,*_):
        self.timer.stop();self.feed.close(False)
        self.pic.im=None

class Settings(QDialog):
    def __init__(self,manager,session=None):
        super().__init__(manager.main)
        self.manager=manager;self.main=manager.main;self.session=session
        self.setWindowTitle('SevenReview   /   '+('再合成' if session else '新規録画'))
        self.setMinimumWidth(706);self.resize(755,575)
        self.meta=json.loads((session/'session.json').read_text('utf8')) if session else None
        if self.meta and self.meta.get('schema')!='SevenReview2':raise ValueError('SevenReview の session.json を選択してください')
        self.cfg=copy.deepcopy(self.meta['settings'] if session else manager.defaults())
        self.monitor=combo([]);self.camera=combo([]);self.audio=combo([])
        self.kind=combo(['再生音','マイク・ライン','使用しない'])
        self.audio.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.audio.setMinimumContentsLength(24)
        self.fps=combo(['60 fps','30 fps']);self.fps.setCurrentIndex(0 if self.cfg.get('fps',60)==60 else 1)
        self.cpu=QCheckBox('CPU 固定');self.cpu.setChecked(self.cfg.get('cpu',False))
        self.rotate=QCheckBox('手元を180°回転');self.rotate.setChecked(self.cfg.get('rotate',True))
        self.delay=spin(self.cfg.get('cam_ms',0),-3000,3000)
        self.usb=QCheckBox('専コンを同時記録')
        c=self.main.cap
        self.usb.setChecked(bool(c.uid in c.devices) and self.cfg.get('usb',True))
        self.usb.setEnabled(c.uid in c.devices)
        self.folder=QLineEdit(self.cfg['folder'])
        lay=col(self,18)
        lay.addLayout(row(label('素材を再合成' if session else 'プレイを録画','title'),None,label('SevenReview   /   LOCAL')))
        if session:
            lay.addWidget(label('元のMP4を残して、新しい合成動画を書き出します。'))
            lay.addWidget(label(str(session),'section'))
        else:
            self.profile=combo(['PlayLow  •  レーンと鍵盤の幅だけ','PlayLow  •  指定範囲全体','通常  •  停止後に自動合成'])
            self.profile.setCurrentIndex((0 if self.cfg.get('lane_only',True) else 1) if self.cfg.get('play_low') else 2)
            lay.addLayout(row(label('録画方式'),self.profile,None))
            self.fillDevices()
            self.monitor.currentIndexChanged.connect(self.reset_screen)
            self.camera.currentIndexChanged.connect(self.reset_hand)
        source=QFrame();source.setObjectName('card');l=col(source,14);lay.addWidget(source)
        l.addWidget(label('01    ゲーム画面','section'))
        if not session:l.addLayout(row(self.monitor,self.fps,self.cpu))
        self.boxstatus=label('');l.addLayout(row(*([] if session else [button('録画範囲を指定',self.screen)]),button('レーン・鍵盤を指定',self.lane),self.boxstatus,None))
        if not session:
            self.hint=label('')
            l.addWidget(self.hint)
        l.addSpacing(4);l.addWidget(label('02    手元カメラ','section'))
        self.handbutton=button('切り抜き' if session else 'ライブ確認・切り抜き',self.hand)
        self.camSize=combo(['720p  /  30 fps','1080p  /  30 fps','480p  /  30 fps'])
        self.camSize.setCurrentIndex([720,1080,480].index(self.cfg.get('cam_height',720)))
        self.camSize.currentIndexChanged.connect(self.reset_hand)
        if not session:l.addLayout(row(self.camera,self.camSize,self.handbutton))
        else:l.addLayout(row(self.handbutton,None))
        l.addLayout(row(self.rotate,label('参照位置  ms  （＋は後の映像）'),self.delay,None))
        if not session:
            l.addSpacing(4);l.addWidget(label('03    音声と入力ログ','section'))
            self.allowSilent=QCheckBox('音声を開けないときも映像と入力の記録を続ける')
            self.allowSilent.setChecked(self.cfg.get('allow_silent',True))
            self.soundTest=button('音声チェック',self.checkAudio)
            self.audioInfo=label('','note')
            l.addLayout(row(self.kind,self.audio,self.soundTest))
            l.addWidget(self.allowSilent);l.addWidget(self.audioInfo)
            self.kind.currentIndexChanged.connect(self.changeKind)
            self.audio.currentIndexChanged.connect(self.audioChanged);self.audioChanged()
            msg=c.devices.get(c.uid,'未接続')+f'   /   {len(c.mapping)} 鍵割当済み'
            l.addLayout(row(self.usb,label(msg,'section'),None))
            if c.uid in c.devices and len(c.mapping)<7:
                l.addWidget(label('未割り当ての入力もCSVに残ります。分析には先に「専コン」で鍵を登録してください。','note'))
            lay.addLayout(row(label('保存先'),self.folder,button('変更',self.pick)))
            self.showMonitor=QCheckBox('録画モニターを表示（別画面を優先）')
            self.showMonitor.setChecked(self.cfg.get('show_monitor',True))
            self.profile.currentIndexChanged.connect(self.update_status)
            self.toggleKey=selector(self.cfg)
            lay.addLayout(row(self.showMonitor,None,label('開始・停止'),self.toggleKey))
        self.update_status()
        if session:lay.addLayout(row(button('戻る',self.reject),None,button('再合成する',lambda:self.submit('mix'),'primary')))
        else:
            lay.addLayout(row(button('戻る',self.reject),button('保存だけ',lambda:self.submit('save')),None,
                              button('開始待機',lambda:self.submit('arm')),button('●  録画開始',lambda:self.submit('start'),'primary')))
        self.mode=None
    def fillDevices(self):
        def fill(box,key,devices):
            if key!='monitor':box.addItem('使用しない',None)
            for d in devices:
                if key=='monitor':
                    title=f'画面 {d[1]+1}    {d[2]} × {d[3]}   /   GPU {d[0]}'
                else:title=d[1]
                box.addItem(title,list(d))
            previous=self.cfg.get(key,'new')
            if previous=='new':box.setCurrentIndex(0)
            else:
                for i in range(box.count()):
                    if box.itemData(i)==previous:box.setCurrentIndex(i);break
                else:
                    if key=='monitor':self.reset_screen()
                    elif key=='audio' and previous and sum(d[1]==previous[1] for d in devices)==1:
                        box.setCurrentIndex(next(i+1 for i,d in enumerate(devices) if d[1]==previous[1]))
                    else:box.setCurrentIndex(0)
        fill(self.monitor,'monitor',rec.monitors())
        for box,key,get in [(self.camera,'camera',rec.cameras)]:
            try:devices=get()
            except Exception:devices=[]
            fill(box,key,devices)
        self.choices=[]
        for get in (rec.outputs,rec.microphones):
            try:self.choices.append([list(d) for d in get()])
            except Exception:self.choices.append([])
        previous=self.cfg.get('audio')
        self.kind.setCurrentIndex(2 if previous is None else 1 if rec.is_mic(previous) else 0)
        self.changeKind(previous=previous)
    def changeKind(self,*args,previous='new'):
        self.audio.blockSignals(True);self.audio.clear()
        i=self.kind.currentIndex()
        if i<2:
            choices=self.choices[i]
            for d in choices:self.audio.addItem(d[1],d)
            if not choices:self.audio.addItem('利用可能な機器なし',None)
            elif previous!='new' and previous:
                matches=[j for j,d in enumerate(choices) if d[1]==previous[1]]
                if previous in choices:self.audio.setCurrentIndex(choices.index(previous))
                elif len(matches)==1:self.audio.setCurrentIndex(matches[0])
                else:
                    self.audio.insertItem(0,'前回の機器なし・選択してください',None)
                    self.audio.setCurrentIndex(0)
        self.audio.setEnabled(i<2);self.audio.blockSignals(False)
        if hasattr(self,'soundTest'):self.audioChanged()
    def audioChanged(self):
        active=bool(self.audio.currentData())
        mic=self.kind.currentIndex()==1
        self.soundTest.setText('1秒入力テスト' if mic else '音声チェック')
        self.soundTest.setEnabled(active);self.allowSilent.setEnabled(active)
        self.audioInfo.setToolTip('')
        if active and mic:msg='選択したマイクで周囲の声や打鍵音も録音します。1秒テストは保存しません。'
        elif active:msg='選択した出力先の全再生音を収録します。排他時はマイクまたは音声なしを選べます。'
        elif self.kind.currentIndex()==2:msg='音声なしで録画します。ゲームの排他モードはそのまま使えます。'
        else:msg='使用する音声機器を選択するか「使用しない」を選んでください。'
        self.audioInfo.setText(msg)
    def checkAudio(self):
        mic=rec.is_mic(self.audio.currentData())
        try:
            if mic:
                self.audioInfo.setText('マイク入力を1秒間確認中…');self.audioInfo.repaint()
                peak=rec.mic_level(self.audio.currentData())
                note='入力が小さいか無音です' if peak < -60 else '音割れに注意' if peak>-1 else '音声を検出しました'
                self.audioInfo.setText(f'ピーク {peak:.1f} dBFS　{note}　／　保存なし')
                return
            hz,ch=rec.check_audio(self.audio.currentData())
            self.audioInfo.setText(f'音声の初期化に成功  {hz} Hz  /  {ch} ch  ・  録音は開始していません。')
        except rec.AudioUnavailable as ex:
            self.audioInfo.setText('マイクを開けません。接続とWindowsのマイク権限を確認してください。' if mic else
                                   '再生音声を開けません。排他時は「マイク・ライン」または「使用しない」を選択してください。')
            self.audioInfo.setToolTip(str(ex))
    def reset_screen(self):
        self.cfg.update(region=rec.FULL,lane=rec.DEFAULT_LANE,keys=rec.DEFAULT_KEYS)
        if hasattr(self,'boxstatus'):self.update_status()
    def reset_hand(self):
        self.cfg.update(hand=rec.FULL);self.update_status()
    def update_status(self,*_):
        b=self.cfg['region'];mon=self.cfg.get('monitor') if self.session else self.monitor.currentData()
        if not self.session:
            from playlow import resolve
            low=self.profile.currentIndex()!=2
            self.showMonitor.setEnabled(not low)
            if low:self.showMonitor.setChecked(False)
            narrow=self.profile.currentIndex()==0
            self.hint.setText(('左右を自動で切り抜きます。' if narrow else '')+'PlayLow はモニターを停止。保存後は素材を開き、必要な時に「再合成」。' if low else '指定範囲を録画して、停止時に合成動画を書き出します。')
            if mon:b=resolve(dict(self.cfg,monitor=mon,play_low=low,lane_only=narrow))['region']
        self.boxstatus.setText(f'範囲 {round(b[2]*mon[2])} × {round(b[3]*mon[3])}' if mon else '画面なし')
        has_cam=bool(self.cfg.get('camera') if self.session else self.camera.currentData())
        for w in (self.rotate,self.delay,self.handbutton,self.camSize):w.setEnabled(has_cam)
    def pick(self):
        path=QFileDialog.getExistingDirectory(self,'保存先',self.folder.text())
        if path:self.folder.setText(path)
    def values(self):
        if not self.session:
            if not self.monitor.currentData():raise ValueError('利用できる画面がありません')
            if not self.folder.text().strip():raise ValueError('保存先を指定してください')
            self.cfg.update(play_low=self.profile.currentIndex()!=2,lane_only=self.profile.currentIndex()==0,monitor=self.monitor.currentData(),camera=self.camera.currentData(),audio=self.audio.currentData(),
                            folder=self.folder.text().strip(),fps=[60,30][self.fps.currentIndex()],cpu=self.cpu.isChecked(),usb=self.usb.isChecked(),
                            allow_silent=self.allowSilent.isChecked(),show_monitor=self.showMonitor.isChecked(),toggle_key=self.toggleKey.currentData(),
                            cam_height=[720,1080,480][self.camSize.currentIndex()])
        self.cfg.update(rotate=self.rotate.isChecked(),cam_ms=self.delay.value())
        return self.cfg
    def preview(self,kind):
        cfg=self.values().copy()
        if self.session:return first_image(self.session/('camera.mp4' if kind=='hand' else 'game.mp4'))
        if kind=='region':cfg['region']=rec.FULL
        # hide() would terminate QDialog.exec() and discard the user's edits.
        self.setWindowOpacity(0);self.main.setWindowOpacity(0)
        try:
            QApplication.processEvents();time.sleep(.55)
            return rec.still(cfg)
        finally:
            self.main.setWindowOpacity(1);self.setWindowOpacity(1)
            self.raise_();self.activateWindow()
    def edit(self,kind,names,keys):
        a=self.preview(kind);boxes={label:self.cfg[k] for label,k in zip(names,keys)}
        d=Region(self,image_of(a),boxes,names)
        if d.exec():
            if len(d.boxes)!=len(names):raise ValueError('すべての枠を指定してください')
            for name,key in zip(names,keys):
                b=d.boxes[name];rec.rect(b,a.shape[1],a.shape[0])
                if kind=='region' and b!=self.cfg['region']:self.cfg.update(lane=rec.DEFAULT_LANE,keys=rec.DEFAULT_KEYS)
                self.cfg[key]=b
            self.update_status()
    def screen(self):
        previous=self.cfg['region']
        self.edit('region',['録画範囲'],['region'])
        if self.cfg['region']!=previous and self.profile.currentIndex()==0:self.profile.setCurrentIndex(1)
    def lane(self):self.edit('lane',['レーン','鍵盤表示'],['lane','keys'])
    def hand(self):
        if self.session:return self.edit('hand',['手元（回転前）'],['hand'])
        dlg=LivePreview(self,self.values())
        if dlg.exec():self.cfg['hand']=dlg.rect_norm
        dlg.deleteLater()
    def submit(self,mode):
        if not self.session and self.kind.currentIndex()!=2 and not self.audio.currentData():
            raise ValueError('機器を選び直すか「使用しない」を選んでください')
        self.values()
        if mode in ('arm','start') and self.cfg['usb'] and not self.main.cap.mapping:
            text='専コンの鍵が未登録です。物理番号はCSVに残りますが、自動分析には割り当てが必要です。'
            choice=QMessageBox(self);choice.setWindowTitle('専コンの設定');choice.setText(text)
            setkeys=choice.addButton('先に割り当てる',QMessageBox.AcceptRole)
            record=choice.addButton('このまま録画',QMessageBox.ActionRole)
            choice.addButton('戻る',QMessageBox.RejectRole);choice.exec()
            if choice.clickedButton()==setkeys:mode='map'
            elif choice.clickedButton()!=record:return
        self.mode=mode;self.accept()

class Manager(QObject):
    message=Signal(str,object)
    hotkey=Signal()
    def __init__(self,main):
        super().__init__(main)
        self.main=main;self.stage='idle';self.job=None;self.shortcut=None
        self.cfgfile=main.root/'recorder-playlow.json';self.config=None;self.wasmax=True
        self.message.connect(self.handle);self.hotkey.connect(self.toggle)
        self.timer=QTimer(self);self.timer.timeout.connect(self.update);self.timer.start(250)
        self.tray=QSystemTrayIcon(main.windowIcon(),main)
        self.tray.activated.connect(lambda why:self.restore() if why==QSystemTrayIcon.Trigger else None)
        self.tray.setToolTip('SevenReview')
        self.monitor=None;self.quick=None
        self.trial='';self.measure_error=''
        self.menu=QMenu(main)
        self.trayStart=self.menu.addAction('開始',self.toggle)
        self.trayMonitor=self.menu.addAction('録画モニターを表示',self.show_monitor)
        self.menu.addAction('SevenReview を表示',self.restore)
        self.trayStop=self.menu.addAction('停止・待機解除',self.cancel);self.tray.setContextMenu(self.menu)
        self.tick=0
    def show_monitor(self):
        if self.stage not in ('armed','count','starting','recording'):return
        if self.config.get('diagnostic')=='A':return
        if self.monitor is None:
            from record_monitor import RecordMonitor
            self.monitor=RecordMonitor(self)
        if not self.monitor.present(self.config):
            self.tray.showMessage('録画モニター','映り込みを防ぐため表示できません。通知領域から停止できます。')
    def hide_monitor(self):
        if self.monitor:self.monitor.hide()
    def defaults(self):
        cfg=dict(folder=str(Path(QStandardPaths.writableLocation(QStandardPaths.MoviesLocation))/'SevenReviewPreview'),
                 camera=None,audio=None,show_monitor=False,cam_height=480,region=rec.FULL,lane=rec.DEFAULT_LANE,keys=rec.DEFAULT_KEYS,hand=rec.FULL)
        if self.cfgfile.is_file():cfg.update(json.loads(self.cfgfile.read_text('utf8')))
        else:
            previous=self.main.root/'recorder.json'
            if previous.is_file():cfg.update(json.loads(previous.read_text('utf8')))
            if cfg.get('cam_height',720)!=480:cfg['hand']=rec.FULL
            cfg.update(play_low=True,lane_only=True,cam_height=480,fps=60,show_monitor=False,cpu=False)
        return cfg
    @property
    def shortcut_name(self):return caption(key_of(self.config))
    def register(self):
        if self.shortcut:return True
        code=vk(key_of(self.config))
        if code is None:return False
        ready=threading.Event();res=[]
        def loop():
            u=ctypes.WinDLL('user32');msg=W.MSG()
            u.PeekMessageW(ctypes.byref(msg),None,0,0,0)
            ok=u.RegisterHotKey(None,0x7321,0x4006,code)
            if ok:res.append(ctypes.windll.kernel32.GetCurrentThreadId())
            ready.set()
            if not ok:return
            try:
                while u.GetMessageW(ctypes.byref(msg),None,0,0)>0:
                    if msg.message==0x312 and msg.wParam==0x7321:self.hotkey.emit()
            finally:u.UnregisterHotKey(None,0x7321)
        self.keythread=threading.Thread(target=loop,daemon=True)
        self.keythread.start();ready.wait(2)
        self.shortcut=res[0] if res else None
        return bool(self.shortcut)
    def unregister(self):
        if self.shortcut:
            ctypes.windll.user32.PostThreadMessageW(self.shortcut,0x12,0,0)
            self.keythread.join(.5)
        self.shortcut=None
    def restore(self):
        if self.wasmax:self.main.showMaximized()
        else:self.main.showNormal()
        self.main.raise_();self.main.activateWindow()
    def debug(self):
        from latency_ui import Debug
        if self.stage not in ('idle','mixing'):return
        self.main.pause()
        if self.main.cap.file:raise ValueError('先に専コンの記録を停止してください')
        self.main.control.hide()
        dlg=Debug(self)
        if not dlg.exec() or self.stage!='idle':return
        if dlg.choice=='settings':
            self.openDialog()
            if self.stage=='idle':QTimer.singleShot(0,self.debug)
            return
        mode,armed=dlg.choice
        if key_of(dlg.cfg)!=key_of(self.defaults()):rec.save(self.cfgfile,dlg.cfg)
        self.config=copy.deepcopy(dlg.cfg)
        self.config.update(diagnostic=mode,trial=self.trial,usb=True)
        if mode=='A':self.config.update(camera=None,audio=None,show_monitor=False)
        self.start_config('arm' if armed else 'start')
    def openDialog(self):
        if self.stage!='idle':self.cancel();return
        self.main.pause()
        if self.main.cap.file:raise ValueError('先に「専コン」で記録を停止してください')
        self.main.control.hide()
        dlg=Settings(self)
        if not dlg.exec():return
        self.config=dlg.cfg;rec.save(self.cfgfile,self.config)
        if dlg.mode=='save':return
        if dlg.mode=='map':self.main.deviceDialog();return
        self.start_config(dlg.mode)
    def start_config(self,mode):
        self.main.timing.cancel_auto()
        self.measure_error=''
        if self.config.get('play_low'):self.config['show_monitor']=False
        registered=self.register()
        if not registered and key_of(self.config):
            QMessageBox.information(self.main,'キーを登録できません',self.shortcut_name+' は利用できません。今回は通知領域のSevenReviewを右クリックして操作できます。')
        self.wasmax=self.main.isMaximized();self.stage='armed';self.tray.show()
        self.main.showMinimized()
        if self.config.get('show_monitor',True):self.show_monitor()
        if mode=='start':self.toggle()
        else:
            msg='待機中   '+(self.shortcut_name if registered else '通知領域の右クリック')+' で開始'
            self.status(msg)
            if not registered:self.tray.showMessage('SevenReview',msg)
    def status(self,text):
        mode=(self.config or {}).get('diagnostic') if self.stage!='idle' else None
        action='計測' if mode=='A' else '録画'
        self.trayStart.setVisible(self.stage=='armed')
        self.trayStart.setText(action+'開始')
        self.trayMonitor.setVisible(not (self.config or {}).get('play_low') and mode!='A' and self.stage in ('armed','count','starting','recording'))
        self.trayStop.setText({'armed':'待機解除','count':'開始取り消し','starting':'準備中止','mixing':'合成中止'}.get(self.stage,action+'停止'))
        self.trayStop.setEnabled(self.stage not in ('idle','stopping'))
        if mode=='A':text='A  '+text.replace('録画','計測').replace('素材','数値')
        elif mode=='B':text='B  '+text
        self.main.recStatus.setText(text);self.main.recStatus.setToolTip(text);self.tray.setToolTip('SevenReview  '+text)
        self.main.device.setEnabled(self.stage=='idle')
        self.main.remix.setEnabled(self.stage=='idle')
        self.main.debugButton.setEnabled(self.stage in ('idle','mixing'))
        self.main.recordButton.setText(dict(idle='●  録画',armed='待機解除',count='取消',starting='準備中止',recording='■  録画停止',stopping='保存中',mixing='合成中止')[self.stage])
        self.main.recordButton.setEnabled(self.stage!='stopping')
        if mode=='A' and self.stage=='recording':self.main.recordButton.setText('■  計測停止')
    def toggle(self):
        if self.stage=='armed':
            self.main.pause();self.main.showMinimized()
            self.stage='count';self.tick=time.monotonic()+3
            self.status('録画まで 3 秒')
        elif self.stage in ('count','starting','recording'):self.cancel()
    def cancel(self):
        if self.stage in ('armed','count'):self.finish('録画を取り消しました')
        elif self.stage in ('starting','recording'):
            self.stage='stopping';self.status('素材を保存中');self.job.stop()
        elif self.stage=='mixing' and self.abort:self.abort.set()
    def update(self):
        if self.stage=='count':
            seconds=self.tick-time.monotonic()
            if seconds>0:self.status(f'録画まで {int(seconds)+1} 秒')
            else:
                self.stage='starting';self.status('録画準備中')
                try:
                    self.job=rec.Recording(self.config,self.main.cap,self.message.emit)
                    self.abort=self.job.abort_mix;self.job.begin()
                except Exception as e:self.handle('error',str(e))
        if self.stage=='recording':
            t=int((rec.clock()-self.job.start_ns)/rec.NS)
            mode='マイク入力' if rec.is_mic(self.job.cfg.get('audio')) else self.job.codec if self.job.cfg.get('audio') else '音声なし'
            feed=getattr(self.job,'camera_feed',None)
            camera=f'手元 {feed.fps():.1f} fps' if feed else ''
            if self.job.probe:
                ok=self.job.probe.samples and self.job.probe.samples[-1][1] is not None
                mode='鍵盤検出' if ok else '鍵盤を探索中'
            self.status(f'● {t//60:02}:{t%60:02}  {mode}  '+camera)
    def finish(self,msg):
        quiet=self.quick is not None
        self.quick=None;self.hide_monitor()
        self.stage='idle';self.unregister();self.tray.hide()
        if not quiet:self.restore()
        self.status(msg);self.main.control.paintState()
    def handle(self,kind,value):
        if kind=='state':self.status(value)
        if kind=='recording' and self.stage=='starting':
            self.stage='recording';self.update()
            msg='録画を開始しました。' if self.job.cfg.get('audio') else '音声なしで録画を開始しました。'
            if rec.is_mic(self.job.cfg.get('audio')):msg='マイク音声付きで録画を開始しました。'
            if self.job.dry:msg='A 計測中。映像・音声は保存しません。'
            elif self.job.probe:msg='B 遅延計測中。'+msg
            self.tray.showMessage('SevenReview',msg+(' '+self.shortcut_name+' で停止' if self.shortcut else ' 通知領域の右クリックで停止'),QSystemTrayIcon.Information,1800)
        if kind=='measured':
            if self.job.dry:
                self.finish('A 計測完了  /  映像保存なし')
                if not self.main.testAttribute(Qt.WA_DontShowOnScreen):QTimer.singleShot(0,self.debug)
            else:self.main.debugButton.setText('遅延結果')
        if kind=='measure_failed':
            self.measure_error=value
            self.tray.showMessage('遅延デバッグ','計測の保存に失敗しました。録画の合成は継続します。')
        if kind=='materials':
            self.finish('素材保存完了')
            folder=Path(value)
            try:
                self.main.open(folder,json.loads((folder/'session.json').read_text('utf8')))
                self.main.tabs.setCurrentWidget(self.main.timing)
            except Exception as ex:
                self.status('素材保存済み  /  '+str(folder))
                if self.main.testAttribute(Qt.WA_DontShowOnScreen):raise
                QMessageBox.warning(self.main,'素材を開けません',str(ex)+'\n'+str(folder))
            return
        if kind=='mixing':
            self.hide_monitor();self.unregister();self.stage='mixing';self.restore()
            folder=Path(value).resolve()
            try:
                meta=json.loads((folder/'session.json').read_text('utf8'))
                self.main.open(folder,meta)
                self.main.tabs.setCurrentIndex(1)
                self.quick=folder
            except Exception as ex:
                self.quick=None
                (self.main.root/'direct-error.log').write_text(str(ex),encoding='utf8')
            self.status('素材再生可  /  合成中  0%' if self.quick else '合成中  0%')
            if self.job and self.job.probe:self.main.debugButton.setText('遅延結果' if not self.measure_error else '計測失敗')
        if kind=='progress':self.status(('素材再生可  /  ' if self.quick else '')+f'合成中  {value}%')
        if kind=='done':
            w=self.main;quick=self.quick
            self.main.debugButton.setText('遅延デバッグ')
            self.finish('合成完了')
            if quick and w.movie and getattr(w.movie,'game',None) and w.movie.path.parent==quick:
                from movie import Movie
                old=w.movie
                merged=Movie(value)
                if merged.times==old.times:
                    w.movie=merged;old.close()
                    w.name.setText(merged.path.parent.name+' / '+merged.path.name)
                    w.name.setToolTip(str(merged.path))
                    notes=(metadata(merged.path) or {}).get('auto_notes',[])
                    if notes and 'auto_notes' not in w.data:
                        w.data['auto_notes']=notes
                        if not w.playing and w.tabs.currentIndex()==1:w.tabs.setCurrentWidget(w.timing)
                    w.refresh()
                    self.status('合成完了  /  '+(merged.path.name if merged.c.streams.audio else '音声なし'))
                else:
                    merged.close();w.open(value)
            elif not quick:
                w.open(value)
                w.tabs.setCurrentIndex(3 if w.data.get('auto_notes') else 1)
        if kind=='cancel':self.finish(value)
        if kind=='error':
            self.main.debugButton.setText('遅延デバッグ')
            self.finish('録画・合成を終了')
            if self.main.testAttribute(Qt.WA_DontShowOnScreen):raise RuntimeError(value)
            QMessageBox.warning(self.main,'録画・合成',value)
    def remix(self):
        self.main.pause()
        m=self.main.movie
        start=m.path.parent if m and (m.path.parent/'session.json').exists() else self.defaults()['folder']
        file=QFileDialog.getOpenFileName(self.main,'録画素材の session.json を選択',str(start),'録画素材 (session.json)')[0]
        if not file:return
        session=Path(file).parent;dlg=Settings(self,session)
        if not dlg.exec():return
        self.main.timing.cancel_auto()
        self.wasmax=self.main.isMaximized()
        self.abort=threading.Event();self.stage='mixing';self.status('再合成中')
        dlg.meta['settings']=dlg.cfg
        dlg.meta.pop('review_id',None)
        def worker():
            try:
                result=compose(session,dlg.meta,self.message.emit,self.abort)
                self.message.emit('done',str(result))
            except Exception as e:self.message.emit('error',str(e))
        threading.Thread(target=worker,daemon=True).start()
