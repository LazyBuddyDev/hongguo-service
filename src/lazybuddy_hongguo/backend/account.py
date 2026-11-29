"""Product account bridge. Only private pipes carry commands; no credentials leave here."""
import copy, hashlib, json, math, os, pathlib, secrets, threading, time
from . import credentials
from lazybuddy_hongguo.jobs import run as run_helper
from lazybuddy_hongguo.diagnostics import ValidationError
from . import passport
from .lease import acquire

HISTORY_LIMIT=1024*1024
PROGRESS_REFRESH_SECONDS=300
PROGRESS_OFFER_SECONDS=120

def username(client):
    return client.name if client and isinstance(getattr(client,'name',None),str) and client.name else '红果用户'

def history_path(uid):
    root = os.environ.get('LAZYBUDDY_DATA_DIR') or str(pathlib.Path(os.environ['LOCALAPPDATA']) / 'LazyBuddy')
    key = hashlib.sha256(('LazyBuddy/history/' + uid).encode()).hexdigest()
    return pathlib.Path(root) / ('hongguo-history-' + key + '.json')

def load_history(uid):
    path = history_path(uid)
    if not path.exists(): return {}
    with path.open('rb') as source:raw=source.read(HISTORY_LIMIT+1)
    if len(raw)>HISTORY_LIMIT:raise ValueError('history_invalid')
    data=json.loads(raw)
    if not isinstance(data, dict) or any(not k.isascii() or not k.isdecimal() or len(k)>32 or not valid_progress(v) for k,v in data.items()): raise ValueError('history_invalid')
    return data

def valid_progress(v):
    return (isinstance(v, dict) and type(v.get('episode')) is int and 1<=v['episode']<=9999
        and type(v.get('time')) in (float,int) and math.isfinite(v['time']) and 0<=v['time']<=86400
        and type(v.get('updated')) in (int,float) and math.isfinite(v['updated']) and v['updated']>=0)

def parse_favorites(raw):
    if not isinstance(raw,dict) or raw.get('code')!=0: raise ValidationError('favorites_rejected')
    data=raw.get('data')
    if not isinstance(data,dict) or 'video_shelf_info' not in data: raise ValidationError('favorites_invalid')
    rows=data['video_shelf_info']
    if rows is None: rows=[]
    if not isinstance(rows,list) or len(rows)>5000: raise ValidationError('favorites_invalid')
    for envelope in (raw,data):
        for key in ('has_more','hasMore'):
            if key in envelope and envelope[key] not in (False,0):raise ValidationError('favorites_incomplete')
        for key in ('next_cursor','nextCursor','next_offset','nextOffset'):
            if key in envelope and envelope[key] not in (None,'',0,'0'):raise ValidationError('favorites_incomplete')
        if 'total' in envelope and (type(envelope['total']) is not int or envelope['total']>len(rows) or envelope['total']<0):
            raise ValidationError('favorites_incomplete')
    result=[]; seen=set()
    for row in rows:
        if not isinstance(row,dict): raise ValidationError('favorites_invalid')
        video=row.get('video_data') or row
        ident=str(video.get('series_id') or row.get('series_id') or row.get('book_id') or '')
        if not ident.isascii() or not ident.isdecimal() or not 1<=len(ident)<=32 or int(ident)==0: raise ValidationError('favorites_invalid')
        if ident in seen:continue
        seen.add(ident)
        title=row.get('series_title') or video.get('title') or row.get('book_name') or '未命名短剧'
        cover=row.get('series_cover_url') or video.get('cover') or video.get('cover_url') or video.get('thumb_url') or row.get('thumb_url')
        count=video.get('episode_cnt') or video.get('episode_count') or row.get('episode_cnt')
        count=int(count) if str(count or '').isdecimal() else None
        if not isinstance(title,str) or len(title)>256:raise ValidationError('favorites_invalid')
        result.append(dict(id=ident,title=title,introduction='',episodes=count,url='https://hongguoduanju.com/detail?series_id='+ident,cover=cover if isinstance(cover,str) and len(cover)<=2048 else None))
    return result

def progress_rows(raw):
    if not isinstance(raw,dict) or raw.get('code')!=0:raise ValidationError('progress_rejected')
    rows=raw.get('video_data')
    if rows is None and isinstance(raw.get('data'),dict):rows=raw['data'].get('video_data')
    if not isinstance(rows,list):raise ValidationError('progress_invalid')
    if len(rows)>=500:raise ValidationError('progress_incomplete')
    result={}
    for row in rows:
        if not isinstance(row,dict):raise ValidationError('progress_invalid')
        series=str(row.get('series_id') or row.get('book_id') or '')
        item=str(row.get('vid') or '')
        if not all(v.isascii() and v.isdecimal() and 1<=len(v)<=32 and int(v)>0 for v in (series,item)):raise ValidationError('progress_invalid')
        stamp=row.get('last_watch_time')
        watched=row.get('current_play_time');duration=row.get('current_total_time',0)
        if any(type(value) not in (int,float) for value in (stamp,watched,duration)):
            raise ValidationError('progress_invalid')
        try:
            value=dict(episode=row.get('vid_index'),time=watched/1000.,
                duration=duration/1000.,updated=stamp/1000. if stamp>100000000000 else stamp,
                item=item,count=row.get('episode_count'),synced=True)
        except OverflowError as error:
            raise ValidationError('progress_invalid') from error
        if not valid_progress(value) or type(value['count']) is not int or value['count']<value['episode']:raise ValidationError('progress_invalid')
        if series not in result or value['updated']>result[series]['updated']:result[series]=value
    return result

def uploadable(value):
    return (valid_progress(value) and isinstance(value.get('item'),str) and value['item'].isascii() and value['item'].isdecimal()
        and 1<=len(value['item'])<=32 and int(value['item'])>0 and type(value.get('count')) is int
        and value['episode']<=value['count']<=9999 and type(value.get('duration')) in (float,int)
        and math.isfinite(value['duration']) and 0<value['duration']<=86400 and value['time']<=value['duration'])

def confirmed_checkpoint(remote,local):
    return (remote is not None and remote['item']==local.get('item') and remote['episode']==local['episode']
            and round(remote['time']*1000)==round(local['time']*1000)
            and remote['updated']>=(math.floor(local['updated']) if type(remote['updated']) is int else round(local['updated']*1000)/1000))

def encode_history(history):
    rows={series:json.dumps(series)+':'+json.dumps(value,separators=(',',':'),allow_nan=False) for series,value in history.items()}
    size=2+sum(len(row)+1 for row in rows.values())-bool(rows)
    if size>HISTORY_LIMIT:
        for series in sorted((s for s,v in history.items() if v.get('synced') is not False),key=lambda s:history[s]['updated']):
            row=rows.pop(series)
            size-=len(row)+bool(rows)
            del history[series]
            if size<=HISTORY_LIMIT:break
    if size>HISTORY_LIMIT:raise ValueError('history_limit')
    return '{'+','.join(rows.values())+'}'

class Account:
    def __init__(self):
        self.history_guard=threading.RLock();self.request_guard=threading.Lock();self.sync_guard=threading.Lock()
        self.lifecycle_guard=threading.Lock()
        self.stopping=False;self.lifecycle_epoch=0;self.write_epoch=None;self.write_pending=False
        self.progress_refresh=None
        self.progress_offer=None
        self.probe=passport.Probe(persist=True); self.name=''; self.history={}; self.owner=None; self.profile=None; self.favorites=[]; self.favorites_error=None;self.favorites_diagnostic=None; self.history_invalid=False; self.history_error=None;self.history_diagnostic=None; self.sync_state='idle'; self.sync_error=None;self.sync_diagnostic=None; self.cloud_count=0
    def snapshot(self):
        p=self.probe
        with p.lock:
            signed=p.state=='signed_in' and p.saved
            if signed and self.owner!=p.uid:
                self.favorites=[]; self.profile=None; self.favorites_error=None;self.favorites_diagnostic=None
                self.name=username(p.client)
                self.history_error=None;self.history_diagnostic=None;self.sync_error=None;self.sync_diagnostic=None;self.sync_state='idle'
                try:self.history=load_history(p.uid);self.history_invalid=False
                except (ValueError,OSError,json.JSONDecodeError) as failure:
                    from lazybuddy_hongguo.diagnostics import describe
                    self.history={};self.history_invalid=True;self.history_diagnostic=describe('history_invalid',stage='history_read',exception=failure)
                self.owner=p.uid
            error=p.error if not signed else ('history_invalid' if self.history_invalid else self.history_error or p.error)
            return dict(state='signed_in' if signed else ('failed' if p.state=='signed_in' else p.state), name=self.name if signed else '',
                 favorites_diagnostic=self.favorites_diagnostic,error_diagnostic=self.history_diagnostic if self.history_invalid or self.history_error else getattr(p,'diagnostic',None),sync_state=self.sync_state,sync_error=self.sync_error,sync_diagnostic=self.sync_diagnostic,cloud_count=self.cloud_count,qr=p.image if p.state in ('pending','scanned') else b'', history=self.history_copy() if signed else {}, error=error, favorites=self.favorites if signed else [],favorites_error=self.favorites_error)
    def history_copy(self):
        with self.history_guard:return copy.deepcopy(self.history)
    def save_history(self, proposed=None):
        with self.history_guard:return self._save_history(proposed)
    def _save_history(self, proposed=None):
        if self.history_invalid:return False
        path=history_path(self.probe.uid)
        try:
            with acquire(path.with_suffix('.lock'),wait=.2) as locked:
                if not locked:raise OSError('history_busy')
                merged=self.history_copy() if proposed is None else proposed.copy()
                for series,value in load_history(self.probe.uid).items():
                    local=merged.get(series)
                    if local is None or value['updated']>local['updated']:merged[series]=value
                    elif value['updated']==local['updated'] and value.get('synced') is True and value.get('item')==local.get('item') and value['episode']==local['episode'] and value['time']==local['time']:merged[series]=value
                temp=path.with_suffix('.tmp')
                try:temp.write_text(encode_history(merged),encoding='utf-8');os.replace(temp,path)
                finally:temp.unlink(missing_ok=True)
                self.history=merged
            self.history_error=None;self.history_diagnostic=None
            return True
        except (OSError,ValueError) as failure:
            from lazybuddy_hongguo.diagnostics import describe
            self.history_error='history_save_failed';self.history_diagnostic=describe('history_save_failed',stage='history_save',exception=failure);return False
    def request(self, mode, **payload):
        with self.request_guard:return self._request(mode,**payload)
    def _request(self, mode, **payload):
        record=credentials.read()
        if record is None or record['uid']!=self.probe.uid or self.probe.client.confirm('')!=self.probe.uid:raise ValueError('identity_changed')
        if self.profile is None:self.profile=credentials.read_device(record['uid'])
        helper=pathlib.Path(os.environ.get('LAZYBUDDY_HONGGUO_HELPER') or str(pathlib.Path(__file__).resolve().parents[1]/'runtime/hongguo-app-resolver.exe'))
        request=dict(mode=mode,cookies=record['cookies'],profile=self.profile,**payload)
        if mode in ('favorite_set','progress_upload') and (self.stopping or self.write_epoch!=self.lifecycle_epoch):
            raise ValueError('account_suspended')
        from lazybuddy_hongguo.signer import local
        result=run_helper([str(helper)],input=json.dumps(request).encode(),timeout=25,memory_limit=512*1024*1024,env=local.environment())
        invalid=ValidationError('account_response_invalid',{'stage':mode,'helper_exit_code':result.returncode})
        if len(result.stdout)>2*1024*1024:raise invalid
        try:
            response=json.loads(result.stdout)
        except (ValueError,RecursionError) as error:
            raise invalid from error
        if not isinstance(response,dict):raise invalid
        if result.returncode or not response.get('ok'):
            from lazybuddy_hongguo.diagnostics import failure
            raise failure('account_request_failed',stage='account_helper',helper_exit_code=result.returncode,upstream_code=response.get('error'),upstream_diagnostic=response.get('diagnostic'))
        if self.probe.client.confirm('')!=self.probe.uid:raise ValueError('identity_changed')
        self.profile=response.get('profile')
        if self.profile is not None:credentials.remember_device(record['uid'],self.profile)
        return response
    def cloud(self, mode, progress=None):
        response=self.request(mode,**({'progress':progress} if progress is not None else {}))
        raw=response.get('progress')
        self.require_success(raw,response.get('diagnostic'))
        return raw
    @staticmethod
    def require_success(raw,diagnostic=None):
        if not isinstance(raw,dict):raise ValidationError('account_response_invalid',diagnostic)
        data=raw.get('data')
        codes=(raw.get('code'),raw.get('error_code',0),data.get('error_code',0) if isinstance(data,dict) else 0)
        if any(code!=0 for code in codes):
            number=next((code for code in codes if type(code) is int and code!=0),None)
            raise ValidationError('account_rejected',diagnostic,number)
    def read_favorites(self):
        response=self.request('favorites')
        raw=response.get('shelf')
        self.require_success(raw,response.get('diagnostic'))
        self.favorites=parse_favorites(raw)
    def pause_writes(self):
        with self.lifecycle_guard:
            self.stopping=True
            self.lifecycle_epoch+=1
    def resume_writes(self):
        with self.lifecycle_guard:self.stopping=False
    def quiesce(self):
        self.pause_writes()
        if not self.probe.saved or self.probe.state!='signed_in':self.probe.cancel()
    def begin_write(self,epoch):
        with self.lifecycle_guard:
            if self.stopping or epoch!=self.lifecycle_epoch or self.write_pending:return False
            self.write_epoch=epoch
            self.write_pending=True
            return True
    def end_write(self):
        with self.lifecycle_guard:self.write_pending=False
    def set_favorite(self, series, add):
        if not isinstance(series,str) or not series.isascii() or not series.isdecimal() or not 1<=len(series)<=32 or int(series)==0 or type(add) is not bool:raise ValueError('invalid_favorite')
        if os.environ.get('LAZYBUDDY_INSTANCE','default')!='default' and os.environ.get('LAZYBUDDY_FAVORITES_REAL')!='1':raise ValueError('favorites_write_disabled')
        epoch=self.lifecycle_epoch
        if add:
            self.read_favorites()
            if any(row['id']==series for row in self.favorites):return
        if not self.begin_write(epoch):raise ValueError('account_suspended')
        try:
            response=self.request('favorite_set',series=series,favorite=add)
            self.require_success(response.get('shelf'),response.get('diagnostic'))
            if add:
                self.read_favorites()
                if not any(row['id']==series for row in self.favorites):raise ValidationError('favorites_not_confirmed')
            else:
                self.favorites=[row for row in self.favorites if row['id']!=series]
        finally:self.end_write()
    def sync_progress(self, epoch=None, *, automatic=False, handoff=False, read_only=False, flush=False, retry=False, series=None):
        if epoch is None:epoch=self.lifecycle_epoch
        with self.sync_guard:
            if (self.stopping and not read_only) or epoch!=self.lifecycle_epoch or self.probe.state!='signed_in' or not self.probe.saved:return
            if automatic and self.progress_refresh:
                owner, completed, failed=self.progress_refresh
                if owner==self.probe.uid and (failed or not handoff) and time.monotonic()-completed<PROGRESS_REFRESH_SECONDS:return
            if flush and (self.sync_error or not self.pending_progress()):return
            if retry and not self.history_invalid:self.sync_error=None;self.sync_diagnostic=None
            try:
                with acquire(history_path(self.probe.uid).with_suffix('.sync-lock')) as locked:
                    if locked:return self._sync_progress(epoch,read_only=read_only,series=series)
                    self.sync_state='pending'
            except OSError as error:
                from lazybuddy_hongguo.diagnostics import describe
                self.sync_error='progress_sync_failed';self.sync_state='failed';self.sync_diagnostic=describe(self.sync_error,stage='progress_lock',exception=error)
                self.progress_refresh=(self.probe.uid,time.monotonic(),True)
    def _sync_progress(self,epoch,*,read_only=False,series=None):
        if self.history_invalid or self.sync_error or self.probe.state!='signed_in' or not self.probe.saved:return
        owner=self.probe.uid
        initial={series:value for series,value in self.history_copy().items() if value.get('synced') is False}
        stage='progress_read'
        try:
            remote=progress_rows(self.cloud('progress_read'))
            stage='progress_merge'
            with self.history_guard:
                if epoch!=self.lifecycle_epoch or self.probe.uid!=owner or self.probe.state!='signed_in':return
                self.cloud_count=len(remote)
                proposed=self.history_copy()
                original=proposed.get(series)
                for key,value in remote.items():
                    local=proposed.get(key)
                    if local is None or value['updated']>local['updated'] or (local.get('synced') is not False and value['updated']>=local['updated']):proposed[key]=value
                    elif local.get('synced') is False and confirmed_checkpoint(value,local):local['synced']=True
                if not self.save_history(proposed):return
                cloud=remote.get(series)
                if (original and cloud and cloud['updated']>original['updated'] and self.history.get(series)==cloud
                    and (original['episode'],original['time'])!=(cloud['episode'],cloud['time']) and uploadable(original)):
                    self.progress_offer=(secrets.token_hex(16),owner,epoch,time.monotonic()+PROGRESS_OFFER_SECONDS,series,original,cloud)
                pending=[(series,value.copy()) for series,value in self.history.items() if initial.get(series)==value and uploadable(value)]
                self.progress_refresh=(owner,time.monotonic(),False)
            if read_only:
                self.sync_state='pending' if self.pending_progress() else 'synced'
                return
            if pending and not self.progress_writable():self.sync_state='read_only';return
            for series,value in pending:
                if self.stopping or self.probe.uid!=owner or self.probe.state!='signed_in':break
                with self.history_guard:
                    if self.history.get(series)!=value:continue
                if not self.begin_write(epoch):break
                try:
                    stage='progress_upload'
                    self.upload_progress(series,value)
                    stage='progress_confirm'
                    confirmed=progress_rows(self.cloud('progress_read')).get(series)
                    if not confirmed_checkpoint(confirmed,value):raise ValidationError('progress_not_confirmed')
                    with self.history_guard:
                        if self.probe.uid!=owner:return
                        if self.history.get(series)==value:
                            proposed=dict(self.history,**{series:dict(value,synced=True)})
                            if not self.save_history(proposed):return
                finally:self.end_write()
            self.sync_state='pending' if any(value.get('synced') is False for value in self.history_copy().values()) else 'synced'
        except Exception as error:
            if self.probe.uid!=owner or (read_only and epoch!=self.lifecycle_epoch):return
            from lazybuddy_hongguo.diagnostics import describe
            self.sync_error='progress_sync_failed';self.sync_state='failed';self.sync_diagnostic=describe(self.sync_error,stage=stage,exception=error)
            self.progress_refresh=(owner,time.monotonic(),True)
    @staticmethod
    def progress_writable():
        return os.environ.get('LAZYBUDDY_PROGRESS_REAL','1' if os.environ.get('LAZYBUDDY_INSTANCE','default')=='default' else '0')=='1'
    def upload_progress(self,series,value):
        self.cloud('progress_upload',dict(series=series,item=value['item'],episode=value['episode'],count=value['count'],
            time=round(value['time']*1000),duration=round(value['duration']*1000),updated=round(value['updated']*1000)))
    def choose_local(self,token):
        with self.sync_guard:
            offer=self.progress_offer
            if offer is None or offer[0]!=token:return 'expired',None
            self.progress_offer=None
            _,owner,epoch,expires,series,local,cloud=offer
            if (time.monotonic()>=expires or epoch!=self.lifecycle_epoch or self.stopping
                or self.probe.uid!=owner or self.probe.state!='signed_in' or not self.probe.saved):
                return 'expired',None
            if not self.progress_writable() or self.history_invalid:return 'unavailable',None
            stage='progress_lock'
            try:
                with acquire(history_path(owner).with_suffix('.sync-lock')) as locked:
                    if not locked:return 'unavailable',None
                    stage='progress_read'
                    current=progress_rows(self.cloud('progress_read')).get(series)
                    if current!=cloud:
                        with self.history_guard:
                            if (current and current['updated']>cloud['updated'] and self.probe.uid==owner
                                and epoch==self.lifecycle_epoch and self.history.get(series)==cloud):
                                self.save_history(dict(self.history,**{series:current}))
                        return 'changed',None
                    if not self.begin_write(epoch):return 'expired',None
                    try:
                        value=dict(local,updated=max(time.time(),cloud['updated']+.001),synced=True)
                        stage='progress_upload'
                        self.upload_progress(series,value)
                        stage='progress_confirm'
                        confirmed=progress_rows(self.cloud('progress_read')).get(series)
                        if not confirmed_checkpoint(confirmed,value):raise ValidationError('progress_not_confirmed')
                        stage='progress_merge'
                        with self.history_guard:
                            if self.probe.uid==owner and self.history.get(series)==cloud:
                                if not self.save_history(dict(self.history,**{series:value})):
                                    return 'failed',self.history_diagnostic
                        return 'synced',None
                    finally:self.end_write()
            except Exception as error:
                from lazybuddy_hongguo.diagnostics import describe
                return 'failed',describe('progress_sync_failed',stage=stage,exception=error)
    def pending_progress(self):
        with self.history_guard:return not self.history_invalid and any(value.get("synced") is False and uploadable(value) for value in self.history.values())
    def current_identity(self,owner):
        record=credentials.read()
        return (record is not None and record['uid']==owner and self.probe.uid==owner
                and self.probe.state=='signed_in' and self.probe.saved)
    def restore_local(self):
        self.probe.restore()
        if self.probe.state!='signed_in' or not self.probe.saved:return
        self.owner=self.probe.uid
        self.name=username(self.probe.client)
        self.history_error=None;self.history_diagnostic=None
        try:self.history=load_history(self.owner);self.history_invalid=False
        except (ValueError,OSError,json.JSONDecodeError) as failure:
            from lazybuddy_hongguo.diagnostics import describe
            self.history={};self.history_invalid=True;self.history_diagnostic=describe('history_invalid',stage='history_read',exception=failure)
        self.profile=credentials.read_device(self.owner)
    def call(self, request):
        command=request.get('command')
        if command=='restore':
            self.progress_offer=None
            self.owner=None
            self.probe.cancel(); self.probe.saved=False; self.probe.error=None
            cancelled=request.get('cancelled')
            if cancelled is None:self.probe.restore()
            else:self.probe.restore(cancelled)
        elif command=='login':
            self.progress_offer=None
            credentials.require_scope()
            self.progress_refresh=None
            self.probe.cancel(); self.probe=passport.Probe(persist=True); self.probe.start()
        elif command=='cancel':
            self.probe.cancel();self.probe.saved=False
            cancelled=request.get('cancelled')
            if cancelled is None:self.probe.restore()
            else:self.probe.restore(cancelled)
        elif command=='logout':
            self.progress_offer=None
            self.progress_refresh=None
            credentials.delete();self.probe.cancel();self.name='';self.owner=None;self.history={};self.favorites=[];self.profile=None;self.favorites_error=None;self.favorites_diagnostic=None;self.history_error=None;self.history_diagnostic=None;self.sync_error=None;self.sync_diagnostic=None;self.sync_state='idle'
        elif command in ('favorites','favorite_set'):
            if self.probe.state!='signed_in' or not self.probe.saved:raise ValueError('login_required')
            try:
                if command=='favorite_set':self.set_favorite(request.get('series'),request.get('favorite'))
                else:self.read_favorites()
                self.favorites_error=None;self.favorites_diagnostic=None
            except Exception as failure:
                from lazybuddy_hongguo.diagnostics import describe
                self.favorites_error='favorites_sync_failed' if command=='favorite_set' else 'favorites_unavailable'
                self.favorites_diagnostic=describe(self.favorites_error,stage='favorites',exception=failure)
        elif command=='sync':
            series=request.get('series')
            if series is not None:self.progress_offer=None
            flush=request.get('flush',False)
            if not flush or (not self.sync_error and self.pending_progress()):
                self.sync_progress(request.get('epoch'),automatic=request.get('automatic',False),
                    handoff=request.get('handoff',False),read_only=request.get('session') is not None or series is not None,
                    flush=flush,retry=not flush,series=series)
            snapshot=self.snapshot()
            if series is not None and self.progress_offer:
                token,_,_,_,_,local,cloud=self.progress_offer
                snapshot['progress_offer']=dict(token=token,series=series,local=local,remote=cloud)
            return snapshot
        elif command=='choose_local':
            result,diagnostic=self.choose_local(request.get('token'))
            snapshot=self.snapshot()
            snapshot['progress_choice_result']=result
            if diagnostic:
                snapshot.update(sync_error='progress_sync_failed',sync_diagnostic=diagnostic)
            return snapshot
        elif command=='progress':
            if self.history_invalid:return self.snapshot()
            if self.probe.state!='signed_in' or not self.probe.saved: raise ValueError('login_required')
            series=request.get('series'); value=request.get('value')
            if not isinstance(series,str) or not series.isascii() or not series.isdecimal() or not 1<=len(series)<=32 or not valid_progress(value): raise ValueError('history_invalid')
            context=request.get('context')
            if isinstance(context,dict):
                candidate=dict(value,**{key:context.get(key) for key in ('item','duration','count')},synced=False)
                if uploadable(candidate):value=candidate
            with self.history_guard:
                if self.save_history(dict(self.history,**{series:value})) and value.get('synced') is False:self.sync_state='pending'
        elif command!='status': raise ValueError('invalid_command')
        return self.snapshot()
