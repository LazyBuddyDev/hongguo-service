"""Pure, bounded API diagnostics. No file logging or knowledge of any host."""
import os,urllib.parse,urllib.error,traceback,socket,ssl,http.client,time
from datetime import datetime,timezone
from pathlib import Path
from .errors import MEDIA_CODES
SERVICE_CODES={'history_save_failed','history_invalid','progress_save_failed','service_started','invalid_request','unsupported_version','suspend_failed','search_unavailable','search_failed','cover_unavailable','cover_failed','media_unavailable','unknown_method','invalid_favorite','account_request_failed','favorites_unavailable','favorites_sync_failed','progress_sync_failed','credential_save_failed','login_step_failed','saved_session_read_failed'}
UPSTREAM_KINDS={'unknown','auth','rate_limited','content_gone','param','challenge','client_rejected','device_rejected','end_of_list','http','empty_response','invalid_response'}
VALIDATION_REASONS={'account_response_invalid','account_rejected','progress_rejected','progress_invalid','progress_incomplete','progress_not_confirmed','favorites_rejected','favorites_invalid','favorites_incomplete','favorites_not_confirmed'}

class ValidationError(ValueError):
    def __init__(self,reason,diagnostic=None,business_code=None):
        super().__init__(reason)
        self.diagnostic=dict(diagnostic) if isinstance(diagnostic,dict) else {}
        self.diagnostic['validation_reason']=reason
        if type(business_code) is int and business_code!=0:
            self.diagnostic['upstream_business_code']=business_code

def host(url):
    try:
        value=urllib.parse.urlsplit(url or '').hostname
        return value if value and len(value)<=253 else None
    except ValueError:return None

def safe_response_meta(value):
    if not isinstance(value,dict):return {}
    enums={'http_version':{'http/1.0','http/1.1','http/2.0','http/3.0','absent','other'},'content_type':{'application/json','application/x-protobuf','text/html','application/octet-stream','absent','other'},'content_encoding':{'gzip','br','deflate','identity','absent','other'},'transfer_encoding':{'chunked','identity','absent','other'}}
    result={key:item for key,allowed in enums.items() if isinstance(item:=value.get(key),str) and item in allowed}
    for key in ('uncompressed','request_id_present','location_present'):
        if type(value.get(key)) is bool:result[key]=value[key]
    for key,low,high in [('declared_length',-1,2**63-1),('date_delta_seconds',-31536000,31536000)]:
        if type(value.get(key)) is int and low<=value[key]<=high:result[key]=value[key]
    return result

def exception_chain(error):
    chain=[]
    while isinstance(error,BaseException) and len(chain)<6 and all(error is not item for item in chain):
        chain.append(error)
        reason=getattr(error,'reason',None)
        error=reason if isinstance(reason,BaseException) else error.__cause__
    return chain

def network_details(chain):
    result={}
    for error in reversed(chain):
        kind=('http' if isinstance(error,urllib.error.HTTPError) else
              'dns' if isinstance(error,socket.gaierror) else
              'tls_certificate' if isinstance(error,ssl.SSLCertVerificationError) else
              'tls' if isinstance(error,ssl.SSLError) else
              'timeout' if isinstance(error,TimeoutError) else
              'connection_reset' if isinstance(error,ConnectionResetError) else
              'connection_refused' if isinstance(error,ConnectionRefusedError) else
              'connection_closed' if isinstance(error,(BrokenPipeError,http.client.RemoteDisconnected)) else
              'incomplete_read' if isinstance(error,http.client.IncompleteRead) else
              'transport' if isinstance(error,(OSError,urllib.error.URLError,http.client.HTTPException)) else None)
        if kind:
            result.update(network_kind=kind,cause_type=type(error).__name__)
            for key,attr in [('os_errno','errno'),('winerror','winerror'),('tls_verify_code','verify_code')]:
                value=getattr(error,attr,None)
                if type(value) is int and -2147483648<=value<=4294967295:result[key]=value
            break
    return result

def describe(event,*,stage,context=None,status=None,hop=None,source=None,target=None,mode=None,exception_type=None,browser_code=None,exception=None,body_bytes=None,body_read_ok=None,response_meta=None,range_start=None,range_end=None,helper_exit_code=None,upstream_code=None,upstream_diagnostic=None):
    context=context or {}
    response_meta=safe_response_meta(response_meta)
    chain=exception_chain(exception)
    http_error=next((error for error in chain if isinstance(error,urllib.error.HTTPError)),None)
    if http_error is not None:
        if status is None:status=http_error.code
        if source is None:source=http_error.url
    if source is None:source=next((getattr(error,'request_url',None) for error in chain if getattr(error,'request_url',None)),None)
    series=context.get('series');episode=context.get('episode');quality=context.get('quality')
    row=dict(time_utc=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),pid=os.getpid(),
        event=event if isinstance(event,str) and (event in MEDIA_CODES or event in SERVICE_CODES or event in ('media_redirect','browser_media_error','danmaku_unavailable')) else 'media_request_failed',stage=stage,
        series=series if isinstance(series,str) and series.isascii() and series.isdecimal() and len(series)<=32 else None,
        episode=episode if type(episode) is int else None,quality=quality if quality in ('360p','480p','720p','1080p') else None,
        response_meta=response_meta,http_status=status if type(status) is int and 100<=status<=599 else None,body_bytes=body_bytes if type(body_bytes) is int and 0<=body_bytes<=8*1024*1024+1 else None,body_read_ok=body_read_ok if type(body_read_ok) is bool else None,hop=hop,source_host=host(source),target_host=host(target),mode=mode or ('direct' if os.environ.get('NO_PROXY')=='*' else 'system'),exception_type=exception_type or (type(exception).__name__ if exception is not None else None),browser_code=browser_code,level='info' if event in ('media_redirect','service_started') else 'error')
    row.update(network_details(chain),occurred_at_ms=time.time_ns()//1000000)
    for key,value in [('range_start',range_start),('range_end',range_end),('helper_exit_code',helper_exit_code)]:
        if type(value) is int and (0<=value<=128*1024*1024 if key.startswith('range_') else -2147483648<=value<=4294967295):row[key]=value
    if isinstance(upstream_code,str) and upstream_code in MEDIA_CODES:row['upstream_code']=upstream_code
    origin=next((error for error in reversed(chain) if error.__traceback__),None)
    frames=[] if event=='media_redirect' else (traceback.extract_tb(origin.__traceback__,limit=-6) if origin is not None else traceback.extract_stack(limit=6)[:-1])
    row['stack_origin']='exception' if origin is not None else 'error_boundary'
    row['stack']=[dict(file=Path(frame.filename).name,function=frame.name,line=frame.lineno) for frame in frames]
    raw=upstream_diagnostic if isinstance(upstream_diagnostic,dict) else getattr(exception,'diagnostic',None)
    if isinstance(raw,dict):
        for key in ('network_kind','cause_type','upstream_stage'):
            value=(raw.get('upstream_stage') or raw.get('stage')) if key=='upstream_stage' else raw.get(key)
            if isinstance(value,str) and value.isascii() and len(value)<=80 and value.replace('_','').isalnum():row[key]=value
        for key in ('os_errno','winerror','tls_verify_code','helper_exit_code'):
            value=raw.get(key)
            if type(value) is int and -2147483648<=value<=4294967295:row[key]=value
        if type(raw.get('http_status')) is int and 100<=raw['http_status']<=599:row['http_status']=raw['http_status']
        value=raw.get('source_host')
        if isinstance(value,str) and len(value)<=253 and value.isascii() and all(c.isalnum() or c in '.-' for c in value):row['source_host']=value
        if type(raw.get('body_bytes')) is int and 0<=raw['body_bytes']<=8*1024*1024+1:row['body_bytes']=raw['body_bytes']
        if type(raw.get('body_read_ok')) is bool:row['body_read_ok']=raw['body_read_ok']
        if raw.get('response_meta'):row['response_meta']=safe_response_meta(raw['response_meta'])
        if isinstance(raw.get('upstream_code'),str) and raw['upstream_code'] in MEDIA_CODES:row['upstream_code']=raw['upstream_code']
        for key,allowed in [('upstream_kind',UPSTREAM_KINDS),('validation_reason',VALIDATION_REASONS)]:
            item=raw.get(key)
            if isinstance(item,str) and item in allowed:row[key]=item
        number=raw.get('upstream_business_code')
        if type(number) is int and number!=0 and -(2**31)<=number<2**31:row['upstream_business_code']=number
    return row

def failure(event,**details):
    error=ValueError(event)
    error.diagnostic=describe(event,**details)
    return error
