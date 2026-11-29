import json,os,tempfile,unittest,socket,ssl,urllib.error
from pathlib import Path
from unittest.mock import patch
from lazybuddy_hongguo import diagnostics as d
from lazybuddy_hongguo.backend.account import Account, progress_rows
class Tests(unittest.TestCase):
 def test_account_progress_diagnostic_keeps_safe_code_and_validation_reason(self):
  try:
   Account.require_success({'code':0,'data':{'error_code':112,'message':'SECRET_BODY'}},{'stage':'progress_read','http_status':200})
  except ValueError as error:
   row=d.describe('progress_sync_failed',stage='progress_read',exception=error)
  self.assertEqual((row['upstream_business_code'],row['validation_reason'],row['http_status']),(112,'account_rejected',200))
  self.assertNotIn('SECRET',str(row))
  for payload,reason in [({'code':0},'progress_invalid'),({'code':0,'video_data':[{}]*500},'progress_incomplete')]:
   with self.assertRaises(d.ValidationError) as error:progress_rows(payload)
   self.assertEqual(d.describe('progress_sync_failed',stage='progress_read',exception=error.exception)['validation_reason'],reason)
 def test_progress_wrapping_allows_only_bounded_upstream_evidence(self):
  for code,kind in [(112,'client_rejected'),(2**40,'SECRET_MESSAGE'),(True,'SECRET_QUERY')]:
   error=d.failure('account_request_failed',stage='account_helper',upstream_diagnostic={
    'stage':'progress_read','upstream_business_code':code,'upstream_kind':kind,'message':'SECRET'})
   row=d.describe('progress_sync_failed',stage='progress_read',exception=error)
   self.assertEqual(row.get('upstream_business_code'),112 if code==112 else None)
   self.assertEqual(row.get('upstream_kind'),'client_rejected' if code==112 else None)
   self.assertNotIn('SECRET',str(row))
 def test_helper_diagnostic_is_projected_not_copied(self):
  row=d.describe('danmaku_unavailable',stage='danmaku_upstream',upstream_diagnostic={'stage':'catalog','network_kind':'dns','cause_type':'DNSError','os_errno':11001,'source_host':'safe.example','secret':'SECRET'})
  self.assertEqual(row['network_kind'],'dns');self.assertEqual(row['upstream_stage'],'catalog');self.assertEqual(row['source_host'],'safe.example')
  self.assertNotIn('SECRET',json.dumps(row))
  row=d.describe('danmaku_unavailable',stage='danmaku_upstream',upstream_code=['SECRET'],upstream_diagnostic={'upstream_code':{'SECRET':1}})
  self.assertNotIn('SECRET',json.dumps(row));self.assertNotIn('upstream_code',row)
 def test_account_wrapping_preserves_original_helper_stage(self):
  error=d.failure('account_request_failed',stage='account_helper',upstream_diagnostic={'stage':'catalog','http_status':503})
  row=d.describe('progress_sync_failed',stage='progress_read',exception=error)
  self.assertEqual(row['upstream_stage'],'catalog');self.assertEqual(row['http_status'],503)
 def test_network_causes_are_classified_without_exception_messages(self):
  for error,kind in [(socket.gaierror(11001,'SECRET'),'dns'),(TimeoutError('SECRET'),'timeout'),(ssl.SSLCertVerificationError(1,'SECRET'),'tls_certificate'),(ssl.SSLError('SECRET'),'tls'),(ConnectionResetError(10054,'SECRET'),'connection_reset')]:
   try:raise error
   except Exception as cause:
    wrapped=urllib.error.URLError(cause)
    row=d.describe('progress_sync_failed',stage='progress_read',exception=wrapped)
   self.assertEqual(row.get('network_kind'),kind)
   self.assertEqual(row['cause_type'],type(error).__name__)
   self.assertTrue(any(frame['function']=='test_network_causes_are_classified_without_exception_messages' for frame in row['stack']))
   self.assertNotIn('SECRET',json.dumps(row));self.assertGreater(row['occurred_at_ms'],0)
 def test_http_error_status_and_host_survive_wrapping(self):
  cause=urllib.error.HTTPError('https://safe.example/path?SECRET',503,'SECRET',{},None)
  try:raise ValueError('SECRET') from cause
  except Exception as error:row=d.describe('progress_sync_failed',stage='progress_read',exception=error)
  self.assertEqual(row['http_status'],503);self.assertEqual(row['source_host'],'safe.example')
  self.assertEqual(row['network_kind'],'http');self.assertNotIn('SECRET',json.dumps(row))
  cause.close()
 def test_deep_exception_keeps_the_actual_origin(self):
  def origin():raise ValueError('SECRET')
  def nested(depth):return nested(depth-1) if depth else origin()
  try:nested(10)
  except Exception as error:row=d.describe('progress_sync_failed',stage='test',exception=error)
  self.assertTrue(any(frame['function']=='origin' for frame in row['stack']))
  self.assertEqual(row['stack_origin'],'exception')
 def test_error_details_are_pure_and_redacted(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_LOG_DIR=root):
   try:raise ValueError('SECRET')
   except ValueError as error:row=d.describe('media_request_failed',stage='prepare',exception=error)
   self.assertEqual(row['exception_type'],'ValueError');self.assertTrue(row['stack']);self.assertNotIn('SECRET',json.dumps(row));self.assertEqual(list(Path(root).iterdir()),[])
 def test_response_metadata_and_urls_are_filtered(self):
  row=d.describe('media_redirect_target_rejected',stage='redirect',source='https://user:SECRET@safe.example/private?token=SECRET',response_meta={'content_type':'application/json','declared_length':0,'cookie':'SECRET','content_encoding':'SECRET'})
  self.assertNotIn('SECRET',json.dumps(row));self.assertEqual(row['source_host'],'safe.example');self.assertEqual(row['response_meta'],{'content_type':'application/json','declared_length':0})
 def test_service_api_error_returns_diagnostics_without_files(self):
  from lazybuddy_hongguo.protocol import Service
  with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_LOG_DIR=root):
   service=Service(lambda:None);reply=service.handle({'version':99,'method':'health'});service.close()
   self.assertFalse(reply['ok']);self.assertEqual(reply['error']['diagnostic']['stage'],'api');self.assertEqual(list(Path(root).iterdir()),[])
 def test_exception_carries_read_status(self):
  error=d.failure('app_playback_empty_response',stage='playback',status=200,body_bytes=0,body_read_ok=True)
  self.assertEqual(error.args[0],'app_playback_empty_response');self.assertTrue(error.diagnostic['body_read_ok'])
