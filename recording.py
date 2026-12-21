"""Acquisition and post-processing. No input synthesis, game hooks or network."""
import time,threading,json,wave,shutil,queue,traceback,uuid,math,re
from fractions import Fraction
from pathlib import Path
from contextlib import ExitStack
import av, numpy as np, cv2
from capture import read_log,KEYS
from analysis7 import report
from camera_feed import CameraFeed,cameras,camera_size

NS=1_000_000_000
clock=time.perf_counter_ns
DEFAULT_LANE=[0,0,.32,1]
DEFAULT_KEYS=[0,.65,.32,.2]
FULL=[0,0,1,1]
def save(path,d):
    temp=path.with_suffix('.writing')
    temp.write_text(json.dumps(d,ensure_ascii=False,indent=2),'utf-8')
    temp.replace(path)

def monitors():
    import dxcam
    return [tuple(map(int,m)) for m in re.findall(r'Device\[(\d+)\] Output\[(\d+)\]: Res:\((\d+), (\d+)\)',dxcam.output_info())]

def outputs():
    import pyaudiowpatch as pa
    with pa.PyAudio() as p:
        devices=[(int(d['index']),d['name']) for d in p.get_loopback_device_info_generator()]
        try:default=p.get_default_wasapi_loopback()['index']
        except Exception:default=-1
        return sorted(devices,key=lambda d:d[0]!=default)

def input_devices(p):
    import pyaudiowpatch as pa
    host=p.get_host_api_info_by_type(pa.paWASAPI)['index']
    for i in range(p.get_device_count()):
        d=p.get_device_info_by_index(i)
        if d['hostApi']==host and d['maxInputChannels']>0 and not d.get('isLoopbackDevice'):
            yield d

def microphones():
    import pyaudiowpatch as pa
    with pa.PyAudio() as p:
        return [(int(d['index']),d['name'],'mic') for d in input_devices(p)]

def is_mic(selected):
    return bool(selected and len(selected)==3 and selected[2]=='mic')

class AudioUnavailable(RuntimeError):
    """Only endpoint setup failures are eligible for silent capture."""

def open_audio_input(stack,selected,callback,*,start=True):
    import pyaudiowpatch as pa
    mic=is_mic(selected)
    try:
        p=stack.enter_context(pa.PyAudio())
        idx,name=selected[:2]
        devices=input_devices(p) if mic else p.get_loopback_device_info_generator()
        matches=[d for d in devices if bool(d.get('isLoopbackDevice'))!=mic and d['name']==name]
        d=next((d for d in matches if d['index']==idx),None)
        if d is None and len(matches)==1:d=matches[0]
        if d is None:raise AudioUnavailable('選択した機器を特定できません。音声を選び直してください。')
        rate,ch=int(d['defaultSampleRate']),int(d['maxInputChannels'])
        if not 1<=ch<=8:raise AudioUnavailable('音声チャンネル数が未対応です。')
        s=p.open(format=pa.paInt16,channels=ch,rate=rate,input=True,input_device_index=d['index'],
                 frames_per_buffer=round(rate/100),stream_callback=callback,start=start)
        stack.callback(s.close)
        return rate,ch
    except (OSError,ValueError) as ex:
        if mic:raise AudioUnavailable(f'マイク入力を開けません。接続とWindowsのマイク権限を確認してください。（{ex}）') from ex
        raise AudioUnavailable('再生音声を開けません。WASAPI排他使用中は「使用しない」を選ぶか、ゲームを共有モードにしてください。'
                               +f'（{ex}）') from ex

def check_audio(selected):
    # Open and close the same format without starting capture or saving any samples.
    import pyaudiowpatch as pa
    with ExitStack() as stack:
        return open_audio_input(stack,selected,lambda *a:(None,pa.paContinue),start=False)

def mic_level(selected,duration=1.0):
    """Explicit one-second test, retaining peak only. Never writes audio."""
    import pyaudiowpatch as pa
    if not is_mic(selected):raise AudioUnavailable('マイクを選択してください')
    peak=None
    def receive(buf,count,info,status):
        nonlocal peak
        if buf:peak=max(peak or 0,int(np.max(np.abs(np.frombuffer(buf,dtype='<i2').astype(np.int32)))))
        return None,pa.paContinue
    with ExitStack() as stack:
        open_audio_input(stack,selected,receive)
        time.sleep(duration)
    if peak is None:raise AudioUnavailable('入力データがありません。機器と権限を確認してください。')
    return 20*math.log10(max(peak,1)/32768)

def rect(box,w,h):
    x,y,a,b=box
    x1=max(0,round(x*w));y1=max(0,round(y*h))
    x2=min(w,round((x+a)*w));y2=min(h,round((y+b)*h))
    if x2-x1<4 or y2-y1<4:raise ValueError('切り抜き範囲が小さすぎます')
    return x1,y1,x2,y2

def crop(frame,box):
    x,y,r,b=rect(box,frame.shape[1],frame.shape[0])
    return frame[y:b,x:r]

def grabber(cfg,color='BGR'):
    import dxcam
    dev,out,w,h=cfg['monitor']
    if tuple(cfg['monitor']) not in monitors():raise ValueError('画面構成が変更されました。録画設定を開き直してください')
    region=rect(cfg['region'],w,h)
    return dxcam.create(device_idx=dev,output_idx=out,output_color=color,region=region)

def still(cfg):
    g=grabber(cfg)
    try:
        for _ in range(80):
            a=g.grab(new_frame_only=False)
            if a is not None:return a
            time.sleep(.02)
        raise RuntimeError('画面の取得に失敗しました。ボーダーレス表示を試してください')
    finally:g.release()

def size_for(w,h,limit=(1920,1080)):
    scale=min(1,limit[0]/w,limit[1]/h)
    return max(2,int(w*scale)//2*2),max(2,int(h*scale)//2*2)

def encoder(codec,w,h,fps):
    c=av.CodecContext.create(codec,'w')
    c.width=w;c.height=h;c.pix_fmt='yuv420p';c.time_base=Fraction(1,fps)
    c.open()

def choose_codec(force_cpu=False):
    if not force_cpu:
        try:
            encoder('h264_nvenc',1920,1080,60)
            return 'h264_nvenc'
        except Exception:pass
    encoder('libx264',1920,1080,60)
    return 'libx264'

def video_track(out,codec,w,h,fps):
    s=out.add_stream(codec,rate=fps)
    c=s.cctx;c.width=w;c.height=h;c.pix_fmt='yuv420p';c.gop_size=fps;c.max_b_frames=0
    c.bit_rate=int(min(24000000,max(2400000,w*h*fps*.135)))
    c.options=({'preset':'p3','tune':'ll','rc':'vbr','cq':'20'} if codec=='h264_nvenc'
               else {'preset':'ultrafast','tune':'zerolatency','crf':'19','threads':'4'})
    return s

def encode(out,stream,frame=None,index=0):
    f=None
    if frame is not None:
        f=av.VideoFrame.from_ndarray(np.ascontiguousarray(frame),format='bgr24')
        f.pts=index;f.time_base=Fraction(1,stream.average_rate)
    for p in stream.encode(f):out.mux(p)

class Recording:
    """One shared monotonic origin. Each producer writes its own seekable file."""
    def __init__(self,cfg,cap,notify=lambda *_:None,sources=None):
        from playlow import resolve
        self.cfg=resolve(cfg);self.cap=cap;self.notify=notify;self.sources=sources
        self.stop_event=threading.Event();self.go=threading.Event()
        self.finished=threading.Event();self.ready=queue.Queue();self.errors=queue.Queue()
        self.stats={};self.start_ns=0;self.end_ns=0;self.log=None;self.result=None
        self.session=Path(cfg['folder'])/(time.strftime('SR_%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:5])
        self.abort_mix=threading.Event()
        self.live_game=None;self.live_hand=None;self.audio_peak=0
        self.game_counts=(0,0,0)
        self.dry=cfg.get('diagnostic')=='A'
        self.probe=None
        if cfg.get('diagnostic') in ('A','B'):
            from latency import Probe
            self.probe=Probe()
            self.cfg['usb']=True
            if self.dry:self.cfg.update(audio=None,camera=None,show_monitor=False)
    def begin(self):
        if self.cap.file:raise RuntimeError('専コン単独の記録を先に停止してください')
        self.worker=threading.Thread(target=self.run,daemon=True)
        self.worker.start()
    def stop(self):
        if not self.stop_event.is_set():
            self.end_ns=clock();self.stop_event.set()
    def guarded(self,fn,*args):
        try:fn(*args)
        except Exception as ex:
            self.errors.put((str(ex),traceback.format_exc()))
            self.stop()
    def run(self):
        threads=[];load=None
        try:
            self.session.mkdir(parents=True,exist_ok=False)
            if not self.dry and shutil.disk_usage(self.session).free<600*1024**2:raise RuntimeError('空き容量が600 MB未満です')
            self.notify('state','機器を準備中')
            self.codec='計測のみ' if self.dry else choose_codec(self.cfg.get('cpu',False))
            if self.probe:
                from latency import Load
                load=Load()
            funcs=[(self.video,'game')]
            if self.cfg.get('camera'):funcs.append((self.video,'camera'))
            if self.cfg.get('audio'):funcs.append((self.optional_audio,))
            for f in funcs:
                th=threading.Thread(target=self.guarded,args=f,daemon=True)
                threads.append(th);th.start()
            limit=time.monotonic()+20
            while self.ready.qsize()<len(funcs) and not self.stop_event.wait(.02):
                if time.monotonic()>limit:raise RuntimeError('機器の初期化がタイムアウトしました')
            if not self.stop_event.is_set():
                if self.cfg.get('usb'):
                    self.log=(self.cap.start(self.session,async_write=True) if self.cfg.get('play_low') else self.cap.start(self.session))
                    self.start_ns=self.cap.start_ns
                else:self.start_ns=clock()
                self.go.set()
                self.notify('recording',self.codec)
                while not self.stop_event.wait(.4):
                    if self.log and getattr(self.cap,'write_error',None):raise self.cap.write_error
                    if load:self.probe.load.append([round((clock()-self.start_ns)/1e6,2),*load.sample()])
                    if not self.dry and shutil.disk_usage(self.session).free<300*1024**2:
                        raise RuntimeError('空き容量の低下で録画を中止しました。素材を確認してください')
        except Exception as e:self.errors.put((str(e),traceback.format_exc()))
        finally:
            self.stop();self.go.set()
            if load:load.close()
            if self.log:
                try:self.cap.stop()
                except Exception as e:self.errors.put((str(e),traceback.format_exc()))
            for th in threads:
                th.join(8)
                if th.is_alive():self.errors.put(('録画デバイスが応答しません','timeout'))
            self.live_game=None;self.live_hand=None
        try:
            if not self.errors.empty():
                msg,detail=self.errors.get()
                if self.session.is_dir():(self.session/'error.txt').write_text(detail,'utf-8')
                raise RuntimeError(msg)
            if not self.start_ns or self.end_ns<=self.start_ns or not self.stats.get('game',{}).get('frames'):
                self.notify('cancel','録画を取り消しました');return
            meta=dict(schema='SevenReview2',settings=self.cfg,codec=self.codec,stats=self.stats,
                      duration_ns=self.end_ns-self.start_ns,log=self.log.name if self.log else None,
                      origin_ns=self.start_ns,simulation=bool(self.sources))
            meta['review_id']=uuid.uuid4().hex
            if not self.dry:save(self.session/'session.json',meta)
            if self.probe:
                try:
                    self.probe.save(self,meta)
                    self.notify('measured',str(self.session))
                except Exception as ex:
                    if self.dry:raise
                    (self.session/'diagnostic-error.txt').write_text(traceback.format_exc(),'utf8')
                    self.notify('measure_failed',str(ex))
                if self.dry:return
            if self.cfg.get('play_low'):
                self.result=self.session/'game.mp4'
                self.notify('materials',str(self.session))
                return
            self.notify('mixing',str(self.session))
            from mixdown import compose
            self.result=compose(self.session,meta,self.notify,self.abort_mix)
            self.notify('done',str(self.result))
        except Exception as e:
            self.notify('error',f'{e}\n保存先  {self.session}')
            if self.session.is_dir():(self.session/'processing-error.txt').write_text(traceback.format_exc(),'utf8')
        finally:self.finished.set()

    def camera_video(self):
        with ExitStack() as stack:
            feed=CameraFeed(self.cfg,self.sources['camera'] if self.sources else None)
            stack.callback(feed.close)
            self.camera_feed=feed
            while not self.stop_event.is_set():
                initial=feed.snapshot()
                if initial:break
                self.stop_event.wait(.01)
            if self.stop_event.is_set():return
            raw=initial[2];w,h=size_for(raw.shape[1],raw.shape[0],camera_size(self.cfg))
            out=stack.enter_context(av.open(str(self.session/'camera.mp4'),'w',
                  options={'movflags':'frag_keyframe+empty_moov+default_base_moof'}))
            s=video_track(out,self.codec,w,h,30);out.start_encoding()
            self.ready.put('camera');self.go.wait()
            if not self.start_ns:return
            n=dups=previous=0
            first_index=feed.count;last_received=None
            while True:
                ts=self.start_ns+n*NS//30
                if self.stop_event.is_set() and ts>=self.end_ns:break
                if ts-clock()>0:time.sleep(max(0,(ts-clock())/NS))
                if self.stop_event.is_set() and ts>=self.end_ns:break
                idx,received,frame=feed.at(ts,self.stop_event,previous)
                if self.probe and previous!=idx:
                    if last_received is not None:self.probe.camera.append((received-last_received)/1e6)
                    last_received=received
                if previous==idx:dups+=1
                previous=idx
                if frame.shape[:2]!=(h,w):frame=cv2.resize(frame,(w,h))
                self.live_hand=frame
                encode(out,s,frame,n);n+=1
            received_count=max(0,feed.count-first_index)
            feed.close(False)
            encode(out,s)
            self.stats['camera']=dict(frames=n,fps=30,reads=n-dups,duplicates=dups,width=w,height=h,
                received=received_count,source_fps=round(received_count*NS/max(1,self.end_ns-self.start_ns),2),
                capture_format=feed.mode,source_width=raw.shape[1],source_height=raw.shape[0])

    def video(self,kind):
        if self.cfg.get('play_low') and not self.dry:
            from playlow import screen,camera
            return camera(self) if kind=='camera' else screen(self)
        if kind=='camera':return self.camera_video()
        fps=self.cfg['fps']
        with ExitStack() as stack:
            if self.sources:grab=self.sources[kind]
            else:
                g=grabber(self.cfg);stack.callback(g.release)
                grab=lambda:g.grab(new_frame_only=False)
            first=None
            for _ in range(60):
                if self.stop_event.is_set():return
                first=grab()
                if first is not None:break
                time.sleep(.03)
            if first is None:raise RuntimeError('映像を取得できません')
            w,h=size_for(first.shape[1],first.shape[0])
            path=self.session/(kind+'.mp4')
            if not self.dry:
                out=stack.enter_context(av.open(str(path),'w',options={'movflags':'frag_keyframe+empty_moov+default_base_moof'}))
                s=video_track(out,self.codec,w,h,fps)
                out.start_encoding()
            self.ready.put(kind);self.go.wait()
            if not self.start_ns:return
            n=0;dups=0;reads=0;lost=0;last=None
            def prep(a):
                if a.shape[:2]!=(h,w):return cv2.resize(a,(w,h),interpolation=cv2.INTER_LINEAR)
                return a
            last=prep(first)
            while not self.stop_event.is_set():
                wait=(self.start_ns+round(n*NS/fps)-clock())/NS
                if wait>0:time.sleep(wait)
                if self.stop_event.is_set():break
                a=grab()
                now=clock()
                if self.stop_event.is_set():break
                index=max(n,int((now-self.start_ns)*fps/NS))
                if index-n>fps*3:raise RuntimeError('エンコードが追いつきません。30 fps または小さい領域を選択してください')
                if self.probe and a is not None:
                    self.probe.observe((now-self.start_ns)/1e6,crop(a,self.cfg['lane']))
                while n<index:
                    if not self.dry:encode(out,s,last,n)
                    dups+=1;n+=1
                if a is not None:last=prep(a);reads+=1;lost=0
                else:
                    dups+=1;lost+=1
                    if lost>fps*2:raise RuntimeError('2秒間画面を取得できません。表示モードを確認してください')
                self.live_game=last
                self.game_counts=(n+1,reads,dups)
                if not self.dry:
                    t0=clock()
                    encode(out,s,last,n)
                    if self.probe:self.probe.cost.append((clock()-t0)/1e6)
                n+=1
            goal=max(1,math.ceil((self.end_ns-self.start_ns)*fps/NS))
            while n<goal:
                if not self.dry:encode(out,s,last,n)
                dups+=1;n+=1
            if not self.dry:encode(out,s)
            self.stats[kind]=dict(frames=n,fps=fps,reads=reads,duplicates=dups,width=w,height=h)
    def optional_audio(self):
        try:self.audio()
        except AudioUnavailable as ex:
            if not self.cfg.get('allow_silent',True):raise
            self.stats['audio']={'unavailable':True,'requested':self.cfg['audio'][1],'reason':str(ex)}
            self.cfg['audio']=None
            self.ready.put('silent')

    def audio(self):
        import pyaudiowpatch as pa
        q=queue.Queue(maxsize=800)
        with ExitStack() as stack:
            if self.sources and 'audio' in self.sources:
                rate,ch=48000,2
            else:
                def callback(buf,count,info,status):
                    if self.start_ns and not self.stop_event.is_set():
                        try:q.put_nowait((clock(),buf))
                        except queue.Full:
                            self.errors.put(('音声処理の遅延','audio overflow'));self.stop()
                    return (None,pa.paContinue)
                rate,ch=open_audio_input(stack,self.cfg['audio'],callback)
            wav=stack.enter_context(wave.open(str(self.session/'sound.wav'),'wb'))
            wav.setparams((2,2,rate,0,'NONE','not compressed'))
            self.ready.put('audio');self.go.wait()
            if not self.start_ns:return
            n=0;chunks=0
            def pad(count):
                while count>0:
                    step=min(count,rate);wav.writeframesraw(bytes(step*4));count-=step
            while not self.stop_event.is_set() or not q.empty():
                if self.sources and 'audio' in self.sources:
                    time.sleep(.01)
                    if self.stop_event.is_set():break
                    now,buf=clock(),self.sources['audio'](n,rate)
                else:
                    try:now,buf=q.get(timeout=.05)
                    except queue.Empty:continue
                data=np.frombuffer(buf,dtype='<i2').reshape(-1,ch)
                if data.size and not self.cfg.get('play_low'):self.audio_peak=max(self.audio_peak*.86,float(np.max(np.abs(data.astype(np.int32))))/32768)
                if ch==1:data=np.repeat(data,2,axis=1)
                pos=round((now-self.start_ns)*rate/NS)-len(data)
                if pos>n+rate*.025:pad(pos-n);n=pos
                if pos<n-rate*.025 or (n==0 and pos<0):data=data[min(len(data),n-pos):]
                wav.writeframesraw(data[:,:2].tobytes());n+=len(data);chunks+=1
            target=round((self.end_ns-self.start_ns)*rate/NS)
            pad(target-n)
            self.stats['audio']=dict(rate=rate,packets=chunks,samples=max(n,target))
