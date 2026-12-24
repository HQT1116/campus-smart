export interface MemoryActivity {activity_id:string;operation:'compact'|'profile'|'search'|'read_source'|'query_history'|'retrieve';consumer_id:string;status:'running'|'succeeded'|'empty'|'deferred'|'failed'|'interrupted';result_count:number;elapsed_ms:number;error_code:string|null}
export interface MemoryRecord {id:string;kind:'episodic'|'preference';preference_key:string|null;value:string|null;text:string;record_version:number;basis:string|null;confidence:number|null;source_conversation_id:string|null;source_message_ids:string[];source_time:string;expires_at:string}
export interface MemoryPage {items:MemoryRecord[];total:number;page:number;page_size:number}
export interface MemoryAPI {list:(page:number,conversationId?:string)=>Promise<MemoryPage>;detail:(id:string)=>Promise<MemoryRecord>;edit:(key:string,value:string,version:number,idempotencyKey:string)=>Promise<MemoryRecord>;remove:(id:string,version:number,idempotencyKey:string)=>Promise<unknown>}

export function memoryActivity(value:unknown):MemoryActivity {
  const a=value as MemoryActivity
  if(!a||Object.keys(a).some(k=>!['activity_id','operation','consumer_id','status','result_count','elapsed_ms','error_code'].includes(k))
    ||typeof a.activity_id!=='string'||!a.activity_id||typeof a.consumer_id!=='string'
    ||!['compact','profile','search','read_source','query_history','retrieve'].includes(a.operation)||!['running','succeeded','empty','deferred','failed','interrupted'].includes(a.status)
    ||!Number.isInteger(a.result_count)||a.result_count<0||!Number.isInteger(a.elapsed_ms)||a.elapsed_ms<0
    ||(a.error_code!==null&&typeof a.error_code!=='string'))throw new Error('记忆活动格式无效。')
  return a
}

export class MemoryPanelState {
  items:MemoryRecord[]=[];selected:MemoryRecord|null=null;value='';error='';busy=false;total=0;page=1
  private conversationId?:string
  api:MemoryAPI
  private retry:{signature:string;key:string}|null=null
  constructor(api:MemoryAPI){this.api=api}
  async load(page=1,conversationId=this.conversationId){this.conversationId=conversationId;this.busy=true;this.error='';try{const result=await this.api.list(page,conversationId);this.items=result.items;this.total=result.total;this.page=page}catch(error){this.error=error instanceof Error?error.message:'读取记忆失败'}finally{this.busy=false}}
  async select(row:MemoryRecord){this.busy=true;this.error='';try{this.selected=await this.api.detail(row.id);this.value=this.selected.value??'';this.retry=null}catch(error){this.error=error instanceof Error?error.message:'读取记忆失败'}finally{this.busy=false}}
  key(signature:string){if(this.retry?.signature!==signature)this.retry={signature,key:crypto.randomUUID()};return this.retry!.key}
  async save(){if(!this.selected?.preference_key||this.busy)return;this.busy=true;this.error='';try{
    const row=this.selected,key=this.key(JSON.stringify(['edit',row.id,this.value,row.record_version]))
    const result=await this.api.edit(row.preference_key!,this.value,row.record_version,key)
    this.selected=result;this.value=result.value??'';this.retry=null;await this.load(this.page)
  }catch(error){this.error=error instanceof Error?error.message:'更新失败，请重试'}finally{this.busy=false}}
  async forget(){if(!this.selected||this.busy)return;this.busy=true;this.error='';try{
    const row=this.selected;await this.api.remove(row.id,row.record_version,this.key(JSON.stringify(['delete',row.id,row.record_version])))
    this.selected=null;this.retry=null;await this.load(this.page)
  }catch(error){this.error=error instanceof Error?error.message:'删除失败，请重试'}finally{this.busy=false}}
}

export const preferenceNames:Record<string,string>={response_language:'回答语言',answer_length:'回答长度',answer_format:'回答格式',preferred_sport:'偏好运动',preferred_venue_name:'偏好场馆',preferred_time_of_day:'偏好时段'}
