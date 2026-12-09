"""Conservative snapshot notification facts. No I/O, execution or credentials."""
import hashlib,json,re
from datetime import datetime,timezone

INFLIGHT={'requested','accepted','running','recovering','persisted','receiver_acknowledged','workbench_acknowledged','executing'}
BLOCKED={'failed','blocked','stalled','login_required'}
CONFIRM_AFTER={'capcut_draft_release_pending':120}

def object_value(value):
 if value is None:return {}
 if not isinstance(value,dict):raise ValueError('Invalid snapshot object')
 return value
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def public_text(value,limit=180):
 value=str(value or '')
 value=re.sub(r'https?://\S+','[地址已省略]',value,flags=re.I)
 value=re.sub(r'(?i)(Bearer\s+|tskey-)[A-Za-z0-9._~+/=-]+','[密钥已省略]',value)
 value=re.sub(r'(?i)((?:access[_-]?token|token|password|secret|api[_-]?key|webhook)\s*[=:]\s*)\S+',r'\1[已省略]',value)
 value=re.sub(r'(?i)[A-Z]:[\\/][^\r\n]*','[本机路径已省略]',value)
 value=re.sub(r'/(?:home|root|etc|opt|var|Users|mnt)/[^\r\n]*','[系统路径已省略]',value)
 value=value.replace('<','[').replace('>',']')
 value=' '.join(value.split())
 return value[:limit]
def fact(kind,identity,phase,code,message,*,severity='normal',once=False):
 fields={k:str(identity.get(k) or '') for k in ('batchId','canonicalTaskId','attemptId','project')}
 if not fields['batchId'] or not fields['canonicalTaskId']:return None
 code=public_text(code,100);phase=public_text(phase,80);message=public_text(message)
 base=digest([kind,fields,phase,code])
 return {'baseKey':base,'kind':kind,'identity':fields,'phase':phase,'code':code,'message':message,'severity':severity,'once':once}
def replenishment_received(body,current,identity):
 queue=body.get('receiverQueue') or {}
 if not isinstance(queue,dict) or queue.get('error'):return 0
 urls=set();parent=identity['canonicalTaskId']
 for child in queue.get('items') or []:
  if not isinstance(child,dict):continue
  cid=child.get('taskId')
  if not cid or child.get('replenishForTaskId')!=parent:continue
  if child.get('canonicalTaskId') not in (None,'',cid,parent):continue
  if child.get('replenishmentParentBatchId') not in (None,'',identity['batchId']):continue
  if child.get('status') not in {'pending_confirmation','imported_waiting_start','running','downloading'}:continue
  if child.get('project')!=(current.get('project') or identity.get('project')) or child.get('material')!=current.get('material'):continue
  date=current.get('productionDate') or current.get('date')
  if not date or (child.get('productionDate') or child.get('date'))!=date:continue
  values=child.get('urls') or []
  if isinstance(values,list):urls.update(u.strip() for u in values if isinstance(u,str) and u.strip())
 return len(urls)

def with_replenishment_snapshot(summary,dashboard):
 """Join only a fresh full snapshot to its exact parent in the summary."""
 body=dict(summary);identity=(body.get('currentProjectStatus') or {}).get('identity') or {}
 box=body.get('currentTaskBox') or {};current=box.get('current') or {}
 parent=identity.get('canonicalTaskId') or identity.get('taskId')
 for gap in (dashboard.get('projectGaps') or {}).get('items') or []:
  if not isinstance(gap,dict) or gap.get('taskId')!=parent or gap.get('batchId')!=identity.get('batchId'):continue
  if gap.get('project')!=identity.get('project'):continue
  body['receiverQueue']=dashboard.get('receiverQueue') or {}
  merged={**gap,**current}
  merged['productionDate']=gap.get('productionDate') or gap.get('date') or box.get('productionDate')
  body['currentTaskBox']={**box,'current':merged}
  break
 return body

def current_facts(body,*,cloud_inflight=False):
 """Only current task-scoped facts; aggregate/date failures are never events."""
 body=object_value(body);status=object_value(body.get('currentProjectStatus'));identity=status.get('identity') or {}
 if not isinstance(identity,dict):return []
 identity={**identity,'canonicalTaskId':identity.get('canonicalTaskId') or identity.get('taskId')}
 if not identity.get('canonicalTaskId') or not identity.get('batchId'):return []
 box=object_value(body.get('currentTaskBox'));current=object_value(box.get('current'))
 if box.get('batchId')!=identity['batchId'] or (current.get('canonicalTaskId') or current.get('taskId'))!=identity['canonicalTaskId']:return []
 missing=current.get('missingCount')
 # The real summary current item exposes expected/downloadCompleted, while
 # /api/project-gaps has missingCount. Do not require a synthetic-only field.
 if missing is None and type(current.get('expected')) is int and type(current.get('downloadCompleted')) is int and 0<=current['downloadCompleted']<current['expected']:
  missing=current['expected']-current['downloadCompleted']
 result=[];gap=bool(current.get('gapActive')) and type(missing) is int and missing>0
 outstanding=max(0,missing-replenishment_received(body,current,identity)) if gap else 0
 if gap and outstanding:
  item=fact('download_gap',identity,'download','DOWNLOAD_LINKS_MISSING','下载需补链：'+str(outstanding)+'条')
  if item:result.append(item)
 errors=status.get('errors')
 if not isinstance(errors,list):return result
 for error in errors:
  if not isinstance(error,dict):continue
  component=str(error.get('component') or '')
  code=str(error.get('errorCode') or '')
  phase=str(error.get('phase') or '')
  if not code or not component or not phase:continue
  if 'cleanup' in (component+' '+phase+' '+code).lower():continue
  if error.get('status') not in BLOCKED:continue
  if status.get('state')=='completed' and component!='upload':continue
  if gap and component in {'download','workbench'}:continue
  attempt=error.get('attemptId') or identity.get('attemptId')
  item=fact('task_failed',{**identity,'attemptId':attempt},component+'/'+phase,code,error.get('message') or code)
  if item and phase in CONFIRM_AFTER:item['confirmAfter']=CONFIRM_AFTER[phase]
  if item:result.append(item)
 # allowed means "there is a legal target", not "press continue now".
 control=object_value(object_value(body.get('controls')).get('continue'))
 auto=object_value(body.get('autoRecovery'))
 stages=status.get('stages') or []
 if not isinstance(stages,list):raise ValueError('Unknown task stages')
 running=any(isinstance(s,dict) and s.get('status')=='running' and s.get('taskScoped') is True for s in stages)
 auto_running=auto.get('state') in INFLIGHT
 login_needed=status.get('state')=='login_required' or any('LOGIN' in str(e.get('errorCode','')).upper() for e in errors if isinstance(e,dict))
 if (auto.get('enabled') is False and status.get('state') in BLOCKED and identity.get('attemptId') and control.get('allowed') is True
     and control.get('continueCanRetry') is True and control.get('stale') is not True
     and control.get('state') not in INFLIGHT and not cloud_inflight and not running and not auto_running and not login_needed and not (gap and not outstanding)):
  if result:
   # One task/error must not produce a failure alert and another "continue"
   # alert for the same observation. The failure/gap carries the review hint.
   for item in result:item['needsManualReview']=True
  else:
   item=fact('manual_attention',identity,'recovery','REVIEW_SAFE_CONTINUE','当前项目需要人工核对，可在新鲜页面检查安全继续；本通知不执行操作。')
   if item:result.append(item)
 return result
def completion_facts(body,*,baseline_at,now):
 boxes=object_value(object_value(body).get('taskBoxes')).get('items') or []
 if not isinstance(boxes,list):raise ValueError('Invalid batch collection')
 result=[]
 for box in boxes:
  if not isinstance(box,dict):continue
  receipt=object_value(box.get('completionReceipt'))
  if receipt.get('status')!='completed_verified' or not re.fullmatch('[a-fA-F0-9]{64}',str(receipt.get('receiptHash') or '')):continue
  total=box.get('totalVideos');done=box.get('completedVideos');projects=box.get('projectCount')
  if type(total) is not int or total<=0 or type(done) is not int or done!=total or type(projects) is not int or projects<=0 or type(box.get('completedProjects')) is not int or box.get('completedProjects')!=projects:continue
  try:stamp=datetime.fromisoformat(str(receipt.get('completedAt')).replace('Z','+00:00'));assert stamp.tzinfo is not None;at=stamp.timestamp()
  except (ValueError,TypeError,AssertionError):continue
  if at>now+60:continue
  item=fact('batch_completed',{'batchId':box.get('batchId'),'canonicalTaskId':receipt['receiptHash'],'project':'批次'},'production','COMPLETED_VERIFIED','批次生产完成，共'+str(total)+'条；此通知不代表上传完成。',once=True)
  if item:item['historical']=at<=baseline_at;result.append(item)
 return result
def source_fresh(row,now,maximum):
 """Include source scan age, not just a recently repeated cache receipt."""
 if not row or row.get('status')!=200:return False
 age=now-row['last_success']
 health=object_value(json.loads(row.get('source_health') or '{}'))
 scan=health.get('scanAgeSeconds')
 return type(scan) in (int,float) and 0<=scan and 0<=age and age+scan<=maximum
