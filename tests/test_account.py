import contextlib,importlib.util,json,math,pathlib,tempfile,unittest,sys,threading
from unittest.mock import patch
from lazybuddy_hongguo.backend import account as a
class Tests(unittest.TestCase):
 def test_remote_position_must_be_present_and_explicit_zero_is_valid(self):
  row=dict(series_id='12345',vid='12346',vid_index=3,episode_count=5,last_watch_time=1700000000000,current_total_time=60000)
  with self.assertRaisesRegex(ValueError,'progress_invalid'):
   a.progress_rows({'code':0,'video_data':[row]})
  for milliseconds in (0,21625):
   record=a.progress_rows({'code':0,'video_data':[dict(row,current_play_time=milliseconds)]})['12345']
   self.assertEqual((record['episode'],record['time'],record['updated']),(3,milliseconds/1000,1700000000))
 def test_local_resume_offer_revalidates_cloud_and_never_replays(self):
  for scenario,expected in [('success','synced'),('changed','changed'),('expired','expired'),('upload','failed'),('confirm','failed'),('isolated','unavailable')]:
   with self.subTest(scenario=scenario),tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_PROGRESS_REAL='0' if scenario=='isolated' else '1'):
    account=self.favorite_account()
    account.history={'12345':dict(episode=1,time=8.,duration=30.,count=3,item='12346',updated=100.,synced=False)}
    newer=dict(series_id='12345',vid='12347',vid_index=2,episode_count=3,last_watch_time=200,current_play_time=2000,current_total_time=30000)
    seen=[]
    def cloud(mode,wire=None):
     seen.append(mode)
     if mode=='progress_upload':
      self.assertEqual((wire['episode'],wire['time']),(1,8000))
      if scenario=='upload':raise OSError('offline')
      return {'code':0}
     if len(seen)==2 and scenario=='changed':
      return {'code':0,'video_data':[dict(newer,current_play_time=3000)]}
     if len(seen)==4 and scenario!='confirm':
      return {'code':0,'video_data':[dict(newer,vid='12346',vid_index=1,last_watch_time=300,current_play_time=8000)]}
     return {'code':0,'video_data':[newer]}
    with patch.object(account,'cloud',side_effect=cloud),patch.object(a.time,'monotonic',return_value=10) as clock,patch.object(a.time,'time',return_value=300):
     account.pause_writes()
     offer=account.call(dict(command='sync',automatic=True,handoff=True,session=1,series='12345'))['progress_offer']
     self.assertEqual((offer['local']['episode'],offer['remote']['episode']),(1,2))
     account.resume_writes()
     if scenario=='expired':clock.return_value=131
     reply=account.call(dict(command='choose_local',token=offer['token']))
     self.assertEqual(reply['progress_choice_result'],expected)
     self.assertEqual(account.call(dict(command='choose_local',token=offer['token']))['progress_choice_result'],'expired')
     self.assertEqual(seen.count('progress_upload'),int(scenario in ('success','upload','confirm')))
     self.assertEqual(account.history['12345']['episode'],1 if scenario=='success' else 2)
     if scenario in ('upload','confirm'):
      self.assertFalse(account.pending_progress())
      self.assertEqual(reply['sync_diagnostic']['stage'],'progress_upload' if scenario=='upload' else 'progress_confirm')
 def test_sync_failure_keeps_original_exception_stack_without_secret_values(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root):
   account=self.favorite_account()
   def fail_read(*args):raise ValueError('SECRET_COOKIE')
   with patch.object(account,'cloud',side_effect=fail_read):account.sync_progress()
   diagnostic=account.snapshot()['sync_diagnostic']
   self.assertEqual(diagnostic['stage'],'progress_read')
   self.assertTrue(any(row['function']=='fail_read' for row in diagnostic['stack']))
   self.assertNotIn('SECRET_COOKIE',json.dumps(diagnostic))
 def test_progress_readback_must_match_the_full_checkpoint(self):
  for overrides in ({'vid':'124'}, {'last_watch_time':99}, {'current_play_time':9999}):
   with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='default'):
    x=self.favorite_account()
    local=dict(episode=1,time=10.,updated=200.,item='12346',duration=30.,count=2,synced=False)
    x.history={'12345':local}
    row=dict(series_id='12345',vid='12346',vid_index=1,episode_count=2,last_watch_time=200,current_play_time=10000,current_total_time=30000)|overrides
    with patch.object(x,'cloud',side_effect=[{'code':0,'video_data':[]},{'code':0},{'code':0,'video_data':[row]}]):
     x.sync_progress()
    self.assertFalse(a.load_history('123')['12345']['synced'])
    self.assertEqual(x.sync_state,'failed')
    self.assertEqual(x.sync_diagnostic['validation_reason'],'progress_not_confirmed')
 def test_quiescing_allows_accepted_write_readback_and_skips_next_upload(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='default'):
   x=self.favorite_account();checkpoint=dict(episode=1,time=10.,updated=200.,item='12346',duration=30.,count=2,synced=False)
   x.history={'12345':checkpoint,'23456':dict(checkpoint,item='23457')}
   def cloud(mode,progress=None):
    if mode=='progress_upload':x.pause_writes();x.resume_writes();return {'code':0}
    if x.lifecycle_epoch==0:return {'code':0,'video_data':[]}
    return {'code':0,'video_data':[dict(series_id='12345',vid='12346',vid_index=1,episode_count=2,last_watch_time=200,current_play_time=10000,current_total_time=30000)]}
   with patch.object(x,'cloud',side_effect=cloud) as wire:
    x.sync_progress()
   self.assertEqual([call.args[0] for call in wire.call_args_list],['progress_read','progress_upload','progress_read'])
   self.assertTrue(x.history['12345']['synced']);self.assertFalse(x.history['23456']['synced'])
 def test_history_capacity_protects_pending_and_previous_file(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root),patch.object(a,'HISTORY_LIMIT',200):
   x=self.favorite_account();old=dict(episode=1,time=1.,updated=100.,synced=True)
   pending=dict(old,updated=200.,synced=False)
   x.history={'1':old,'2':old,'3':old,'4':pending}
   self.assertTrue(x.save_history())
   self.assertIn('4',a.load_history('123'));self.assertNotIn('1',x.history)
   initial=a.history_path('123').read_bytes()
   self.assertFalse(x.save_history({str(i):pending for i in range(12)}))
   self.assertEqual(a.history_path('123').read_bytes(),initial)
   self.assertEqual(x.snapshot()['error'],'history_save_failed')
   self.assertTrue(x.save_history());self.assertIsNone(x.snapshot()['error'])
 def test_incomplete_favorites_never_replaces_confirmed_list(self):
  x=self.favorite_account();x.favorites=[{'id':'12345','title':'fixture'}]
  for meta in ({'has_more':True},{'next_cursor':'more'},{'total':2}):
   with patch.object(x,'request',return_value={'shelf':{'code':0,'data':{'video_shelf_info':[],**meta}}}) as request:
    response=x.call({'command':'favorites'})
   self.assertEqual(response['favorites'],[{'id':'12345','title':'fixture'}])
   self.assertEqual(response['favorites_error'],'favorites_unavailable');request.assert_called_once_with('favorites')
 def test_explicit_sync_can_retry_but_final_flush_does_not_reset_a_failure(self):
  account=self.favorite_account();account.sync_error='progress_sync_failed'
  with patch.object(account,'_sync_progress') as sync,patch.object(a,'acquire') as lock:
   lock.return_value.__enter__.return_value=True
   account.call(dict(command='sync',flush=True));self.assertEqual(account.sync_error,'progress_sync_failed');sync.assert_not_called()
   account.call(dict(command='sync'));sync.assert_called_once();self.assertIsNone(account.sync_error)
 def test_automatic_refresh_coalesces_recent_reads_and_backs_off_after_failure(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root):
   account=self.favorite_account()
   with patch.object(a.time,'monotonic',return_value=10) as clock,patch.object(account,'cloud',return_value={'code':0,'video_data':[]}) as cloud:
    account.call(dict(command='sync',automatic=True))
    account.call(dict(command='sync',automatic=True))
    self.assertEqual(cloud.call_count,1)
    cloud.side_effect=ValueError('rejected')
    account.call(dict(command='sync',automatic=True,handoff=True))
    self.assertEqual(cloud.call_count,2)
    cloud.side_effect=None
    clock.return_value=309
    account.call(dict(command='sync',automatic=True,handoff=True))
    self.assertEqual(cloud.call_count,2)
    clock.return_value=310
    account.call(dict(command='sync',automatic=True,handoff=True))
    self.assertEqual([call.args[0] for call in cloud.call_args_list],['progress_read']*3)
    self.assertIsNone(account.sync_error)
 def test_suspended_handoff_reads_once_without_uploading_pending_progress(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_PROGRESS_REAL='1'):
   account=self.favorite_account()
   account.history={'12345':dict(episode=1,time=2.,updated=100.,synced=False,item='12346',duration=30.,count=3)}
   account.pause_writes()
   with patch.object(account,'cloud',return_value={'code':0,'video_data':[]}) as cloud:
    account.call(dict(command='sync',automatic=True,handoff=True,session=1))
   cloud.assert_called_once_with('progress_read')
   self.assertFalse(account.history['12345']['synced'])
 def test_stale_service_cannot_overwrite_another_services_newer_checkpoint(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root):
   older=self.favorite_account();newer=self.favorite_account()
   older.history={'12345':dict(episode=1,time=10.,updated=100.)}
   newer.call(dict(command='progress',series='12345',value=dict(episode=1,time=20.,updated=200.)))
   self.assertTrue(older.save_history());self.assertEqual(a.load_history('123')['12345']['time'],20.)
   self.assertEqual(older.history['12345']['time'],20.)
 def test_busy_cross_process_sync_does_not_block_or_duplicate_the_transaction(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root):
   account=self.favorite_account()
   with a.acquire(a.history_path('123').with_suffix('.sync-lock')) as locked:
    self.assertTrue(locked)
    with patch.object(account,'cloud') as cloud:
     account.sync_progress();cloud.assert_not_called()
   self.assertEqual(account.sync_state,'pending')
 def test_old_final_transaction_does_not_upload_a_new_services_playing_checkpoint(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='default'):
   older=self.favorite_account();newer=self.favorite_account()
   older.history={'12345':dict(episode=1,time=10.,updated=100.,item='12346',duration=30.,count=2,synced=False)}
   def cloud(mode):
    newer.call(dict(command='progress',series='12345',value=dict(episode=1,time=20.,updated=200.),context=dict(item='12346',count=2,duration=30.)))
    return dict(code=0,video_data=[])
   with patch.object(older,'cloud',side_effect=cloud) as wire:older.sync_progress();self.assertEqual(wire.call_count,1)
   self.assertEqual(older.history['12345']['time'],20.);self.assertFalse(older.history['12345']['synced'])
 def test_cancelling_login_restores_saved_identity_without_deleting_credentials(self):
  x=a.Account()
  with patch.object(x.probe,'restore') as restore,patch.object(a.credentials,'delete') as delete:
   x.call(dict(command='cancel'));restore.assert_called_once();delete.assert_not_called()
  self.assertEqual(x.probe.state,'cancelled')
 def test_upload_does_not_hold_history_lock_or_confirm_a_newer_checkpoint(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='default'):
   x=a.Account();x.owner=x.probe.uid='123';x.probe.state='signed_in';x.probe.saved=True
   original=dict(episode=1,time=10.,updated=200.,item='12346',duration=30.,count=2,synced=False)
   x.history={'12345':original}
   entered=threading.Event();release=threading.Event();updated=threading.Event()
   def cloud(mode,progress=None):
    if mode=='progress_upload':entered.set();release.wait(3);return {'code':0}
    if not entered.is_set():return {'code':0,'video_data':[]}
    return {'code':0,'video_data':[dict(series_id='12345',vid='12346',vid_index=1,episode_count=2,last_watch_time=200,current_play_time=10000,current_total_time=30000)]}
   with patch.object(x,'cloud',side_effect=cloud):
    worker=threading.Thread(target=x.sync_progress);worker.start()
    try:
     self.assertTrue(entered.wait(2))
     def observe():
      x.call(dict(command='progress',series='12345',value=dict(episode=1,time=20.,updated=300.),context=dict(item='12346',count=2,duration=30.)))
      updated.set()
     observer=threading.Thread(target=observe);observer.start()
     self.assertTrue(updated.wait(1),'cloud upload blocked local playback checkpoints')
    finally:release.set();worker.join(4)
    observer.join(2)
   self.assertFalse(worker.is_alive());self.assertEqual(x.history['12345']['time'],20.)
   self.assertFalse(x.history['12345']['synced']);self.assertEqual(x.sync_state,'pending')
 def test_final_flush_skips_clean_history_but_keeps_dirty_and_explicit_reads(self):
  x=a.Account();x.owner=x.probe.uid='123';x.probe.state='signed_in';x.probe.saved=True
  x.history={'12345':dict(episode=1,time=2.,updated=100.,synced=True)}
  with patch.object(x,'sync_progress') as sync:
   x.call({'command':'sync','flush':True});sync.assert_not_called()
   x.call({'command':'sync'});self.assertEqual(sync.call_count,1)
   x.history['12345']['synced']=False
   x.call({'command':'sync','flush':True});self.assertEqual(sync.call_count,1)
   x.history['12345'].update(item='12346',duration=30.,count=1)
   x.call({'command':'sync','flush':True});self.assertEqual(sync.call_count,2)
 def test_shelf_requires_real_schema_and_preserves_ids(self):
  row={'series_id':'7696437705822981182','series_title':'示例','series_cover_url':'https://p3-novel.byteimg.com/a','episode_cnt':222}
  result=a.parse_favorites({'code':0,'data':{'video_shelf_info':[row,row]}})
  self.assertEqual([(v['id'],v['episodes']) for v in result],[(row['series_id'],222)])
  self.assertEqual(a.parse_favorites({'code':0,'data':{'video_shelf_info':None}}),[])
  for value in ({'code':0,'data':None},{'code':0,'data':{}},{'code':1,'data':{'video_shelf_info':[]}}):
   with self.assertRaises(ValueError):a.parse_favorites(value)
 def test_failed_save_never_reports_signed_in(self):
  x=a.Account();x.probe.state='signed_in';x.probe.saved=False;x.probe.error='credential_save_failed'
  self.assertEqual(x.snapshot()['state'],'failed')
 def test_progress_is_per_account_atomic_and_validated(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root):
   x=a.Account();x.probe.state='signed_in';x.probe.saved=True;x.probe.uid='123';x.owner='123'
   x.call({'command':'progress','series':'12345','value':{'episode':4,'time':42.5,'updated':100.}})
   self.assertEqual(a.load_history('123')['12345']['time'],42.5)
   self.assertEqual(a.load_history('456'),{})
   self.assertFalse(list(pathlib.Path(root).glob('*.tmp')))
   self.assertNotEqual(a.history_path('123'),a.history_path('456'))
   for invalid in (float('nan'),float('inf'),-1,True):
    self.assertFalse(a.valid_progress({'episode':1,'time':invalid,'updated':1.}))
 def test_logout_clears_memory_and_only_calls_explicit_delete(self):
  x=a.Account();x.favorites=[{}];x.history={'fixture':{}};x.name='fixture';x.owner='123'
  with patch.object(a.credentials,'delete') as delete:
   x.call({'command':'logout'});delete.assert_called_once()
  self.assertEqual(x.favorites,[]);self.assertEqual(x.history,{});self.assertEqual(x.name,'')
 def test_corrupt_history_is_never_overwritten(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root),patch.object(a,'username',return_value='fixture'):
   x=a.Account();x.probe.state='signed_in';x.probe.saved=True;x.probe.uid='123'
   path=a.history_path('123');path.write_text('unreadable fixture',encoding='utf-8')
   self.assertEqual(x.snapshot()['error'],'history_invalid')
   x.probe.error=None
   x.call({'command':'progress','series':'12345','value':{'episode':1,'time':20.,'updated':100.}})
   self.assertEqual(path.read_text(encoding='utf-8'),'unreadable fixture')
 def test_write_failure_keeps_auth_and_original_file(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root):
   x=a.Account();x.probe.state='signed_in';x.probe.saved=True;x.probe.uid='123';x.owner='123'
   value={'episode':1,'time':20.,'updated':100.};x.call({'command':'progress','series':'12345','value':value})
   original=a.history_path('123').read_bytes()
   with patch.object(a.pathlib.Path,'write_text',side_effect=PermissionError):
    response=x.call({'command':'progress','series':'12345','value':dict(value,time=40.)})
   self.assertEqual(response['state'],'signed_in');self.assertEqual(response['error'],'history_save_failed')
   self.assertEqual(a.history_path('123').read_bytes(),original)
 def test_cloud_progress_requires_complete_schema_and_preserves_ids(self):
  row=dict(series_id='7696437705822981182',vid='7696437705822981183',vid_index=3,episode_count=222,
   last_watch_time=1700000000000,current_play_time=12500,current_total_time=30000)
  result=a.progress_rows({'code':0,'video_data':[row]});self.assertEqual(result[row['series_id']]['time'],12.5)
  self.assertEqual(result[row['series_id']]['updated'],1700000000.)
  for invalid in ({'code':0,'data':None},{'code':0,'video_data':[row]*500},{'code':1,'video_data':[]}):
   with self.assertRaises(ValueError):a.progress_rows(invalid)
 def test_sync_uses_newest_timestamp_and_uploads_only_dirty_local_progress(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='default'):
   x=a.Account();x.owner=x.probe.uid='123';x.probe.state='signed_in';x.probe.saved=True
   local=dict(episode=4,time=10.,updated=200.,item='12346',duration=30.,count=222,synced=False)
   x.history={'12345':local}
   remote=dict(series_id='12345',vid='12346',vid_index=4,episode_count=222,last_watch_time=100,current_play_time=5000,current_total_time=30000)
   confirmed=dict(remote,last_watch_time=200,current_play_time=10000)
   with patch.object(x,'cloud',side_effect=[{'code':0,'video_data':[remote]},{'code':0},{'code':0,'video_data':[confirmed]}]) as wire:
    x.sync_progress()
    self.assertEqual(wire.call_args_list[1].args[0],'progress_upload')
    self.assertTrue(x.history['12345']['synced']);self.assertEqual(x.sync_state,'synced')
   # A newer rewind in the official App takes priority over the higher local episode.
   remote.update(vid_index=1,vid='12347',last_watch_time=300,current_play_time=2000)
   with patch.object(x,'cloud',return_value={'code':0,'video_data':[remote]}) as wire:
    x.sync_progress();self.assertEqual(x.history['12345']['episode'],1);self.assertEqual(wire.call_count,1)
 def test_sync_failure_retains_pending_record_and_does_not_retry(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='default'):
   x=a.Account();x.owner=x.probe.uid='123';x.probe.state='signed_in';x.probe.saved=True
   x.history={'12345':dict(episode=1,time=10.,updated=200.,item='12346',duration=30.,count=222,synced=False)}
   with patch.object(x,'cloud',side_effect=[{'code':0,'video_data':[]},ValueError('rejected')]) as wire:
    x.sync_progress();x.sync_progress();self.assertEqual(wire.call_count,2)
   self.assertFalse(a.load_history('123')['12345']['synced']);self.assertEqual(x.sync_state,'failed')
 def test_isolated_progress_is_read_only_without_extra_write_authorization(self):
  with tempfile.TemporaryDirectory() as root,patch.dict(a.os.environ,LAZYBUDDY_DATA_DIR=root,LAZYBUDDY_INSTANCE='qa',LAZYBUDDY_PROGRESS_REAL='0'):
   x=a.Account();x.owner=x.probe.uid='123';x.probe.state='signed_in';x.probe.saved=True
   x.history={'12345':dict(episode=1,time=10.,updated=200.,item='12346',duration=30.,count=222,synced=False)}
   with patch.object(x,'cloud',return_value={'code':0,'video_data':[]}) as wire:
    x.sync_progress();self.assertEqual(wire.call_count,1)
   self.assertEqual(x.sync_state,'read_only');self.assertFalse(x.history['12345']['synced'])
 def favorite_account(self):
  x=a.Account();x.owner=x.probe.uid='123';x.probe.state='signed_in';x.probe.saved=True
  return x
 def test_favorite_add_requires_official_readback(self):
  row={'series_id':'7696437705822981182','series_title':'样例'}
  empty={'shelf':{'code':0,'data':{'video_shelf_info':[]}}};full={'shelf':{'code':0,'data':{'video_shelf_info':[row]}}}
  with patch.dict(a.os.environ,LAZYBUDDY_INSTANCE='default'):
   x=self.favorite_account()
   with patch.object(x,'request',side_effect=[empty,{'shelf':{'code':0}},full]) as wire:
    response=x.call({'command':'favorite_set','series':row['series_id'],'favorite':True})
    self.assertIsNone(response['favorites_error']);self.assertTrue(x.favorites)
    self.assertEqual([call.args[0] for call in wire.call_args_list],['favorites','favorite_set','favorites'])
    self.assertEqual(wire.call_args_list[1].kwargs,{'series':row['series_id'],'favorite':True})
 def test_favorite_remove_only_writes_and_updates_cache_after_success(self):
  for reply,error in [({'shelf':{'code':0}},None),({'shelf':{'code':9}},'favorites_sync_failed'),({'shelf':[]},'favorites_sync_failed'),(TimeoutError(),'favorites_sync_failed')]:
   with self.subTest(reply=reply),patch.dict(a.os.environ,LAZYBUDDY_INSTANCE='default'):
    x=self.favorite_account()
    rows=[{'id':'12345','title':'target'},{'id':'67890','title':'neighbor'}]
    x.favorites=rows
    with patch.object(x,'request',side_effect=[reply]) as wire:
     response=x.call({'command':'favorite_set','series':'12345','favorite':False})
    wire.assert_called_once_with('favorite_set',series='12345',favorite=False)
    self.assertEqual(response['favorites_error'],error)
    self.assertEqual(response['favorites'],rows if error else rows[1:])
 def test_favorite_write_never_claims_success_without_matching_readback(self):
  empty={'shelf':{'code':0,'data':{'video_shelf_info':[]}}}
  with patch.dict(a.os.environ,LAZYBUDDY_INSTANCE='default'):
   x=self.favorite_account()
   with patch.object(x,'request',side_effect=[empty,{'shelf':{'code':0}},empty]) as wire:
    response=x.call({'command':'favorite_set','series':'12345','favorite':True})
    self.assertEqual(wire.call_count,3);self.assertEqual(response['favorites_error'],'favorites_sync_failed');self.assertEqual(x.favorites,[])
   with patch.object(x,'request',side_effect=[empty,ValueError('denied')]) as wire:
    response=x.call({'command':'favorite_set','series':'12345','favorite':True})
    self.assertEqual(wire.call_count,2);self.assertEqual(response['state'],'signed_in')
 def test_favorite_writes_need_separate_permission_in_isolated_instances(self):
  x=self.favorite_account()
  with patch.dict(a.os.environ,LAZYBUDDY_INSTANCE='qa',LAZYBUDDY_FAVORITES_REAL='0',LAZYBUDDY_PROGRESS_REAL='1'),patch.object(x,'request') as wire:
   response=x.call({'command':'favorite_set','series':'12345','favorite':True})
   wire.assert_not_called();self.assertEqual(response['favorites_error'],'favorites_sync_failed')
 def test_favorite_set_is_idempotent_and_validates_target(self):
  x=self.favorite_account();empty={'shelf':{'code':0,'data':{'video_shelf_info':[]}}}
  with patch.dict(a.os.environ,LAZYBUDDY_INSTANCE='default'),patch.object(x,'request',return_value=empty) as wire:
   x.set_favorite('12345',False);wire.assert_called_once_with('favorite_set',series='12345',favorite=False)
   x.pause_writes();wire.reset_mock()
   with self.assertRaisesRegex(ValueError,'account_suspended'):x.set_favorite('12345',False)
   wire.assert_not_called()
   for series,value in [('outside',True),('12345',1),('0',False)]:
    with self.assertRaises(ValueError):x.set_favorite(series,value)
if __name__=='__main__':unittest.main()
