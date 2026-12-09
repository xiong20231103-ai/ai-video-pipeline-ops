import copy,unittest,subprocess
from pathlib import Path
from cloud.notification_facts import current_facts,with_replenishment_snapshot

def fixture():
 current=dict(taskId='parent',project='真黄颢',material='碳岩板',productionDate='12.9',gapActive=True,missingCount=2)
 child=dict(taskId='child',canonicalTaskId='child',replenishForTaskId='parent',replenishmentParentBatchId='batch',project='真黄颢',material='碳岩板',productionDate='12.9',status='pending_confirmation',startMode='auto_start_first',urls=['u1','u2'])
 return dict(currentProjectStatus=dict(identity=dict(batchId='batch',canonicalTaskId='parent',project='真黄颢'),errors=[]),currentTaskBox=dict(batchId='batch',current=current),receiverQueue=dict(items=[child]))

class ReceivedTests(unittest.TestCase):
 def test_real_summary_joins_queue_from_full_dashboard(self):
  b=fixture();queue=b.pop('receiverQueue');gap=dict(b['currentTaskBox']['current'],batchId='batch');b['currentTaskBox']['current'].pop('productionDate')
  joined=with_replenishment_snapshot(b,dict(projectGaps=dict(items=[gap]),receiverQueue=queue))
  self.assertEqual([],current_facts(joined));self.assertNotIn('receiverQueue',b)
 def test_queued_and_running_do_not_request_more_links(self):
  for state in ['pending_confirmation','imported_waiting_start','running','downloading']:
   b=fixture();b['receiverQueue']['items'][0]['status']=state;self.assertEqual([],current_facts(b))
 def test_partial_receipt_only_requests_outstanding(self):
  b=fixture();b['receiverQueue']['items'][0]['urls']=['u1'];self.assertEqual('下载需补链：1条',current_facts(b)[0]['message'])
 def test_duplicates_do_not_double_count(self):
  b=fixture();c=b['receiverQueue']['items'][0];c['urls']=['u1'];b['receiverQueue']['items'].append(dict(c,taskId='child2',canonicalTaskId='child2'));self.assertEqual('下载需补链：1条',current_facts(b)[0]['message'])
 def test_conflicts_cancelled_failure_and_stale_queue_do_not_suppress(self):
  for patch in [dict(replenishForTaskId='wrong'),dict(material='wrong'),dict(productionDate='12.8'),dict(replenishmentParentBatchId='wrong'),dict(status='failed'),dict(status='cancelled')]:
   b=fixture();b['receiverQueue']['items'][0].update(patch);self.assertEqual('下载需补链：2条',current_facts(b)[0]['message'])
 def test_unrelated_task_failure_is_preserved(self):
  b=fixture();b['currentProjectStatus']['errors']=[dict(component='capcut',phase='export',errorCode='REAL_FAILURE',status='failed')];self.assertEqual('task_failed',current_facts(b)[0]['kind'])
 def test_browser_helper_accepts_explicit_parent_and_deduplicates(self):
  js=(Path(__file__).parents[1]/'static/app.js').read_text(encoding='utf-8').split('function currentLocalDateLabel')[0]
  import json
  b=fixture();g=b['currentTaskBox']['current'];g['date']='12.9';c=b['receiverQueue']['items'][0];c['date']='12.9'
  code=js+'\nconst r=replenishmentQueueStatus('+json.dumps(g,ensure_ascii=False)+','+json.dumps([c],ensure_ascii=False)+');if(r.queued!==2||r.remaining!==0||!r.message.includes("无需重复补交"))throw Error(JSON.stringify(r));'
  subprocess.run(['node','-e',code],check=True)
