import { test, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { createPinia, setActivePinia } from 'pinia'
import { useBusinessStore } from '../src/stores/business.ts'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })
const fields = {bill_type:'facility_fee',amount:20.25,due_date:'2099-12-31'}
const p = {preview_id:'11111111-1111-1111-1111-111111111111',kind:'bill',conversation_id:null,status:'pending_confirmation',fields,
  result:null,simulated:true,created_at:'2026-12-15T00:00:00Z',expires_at:'2099-12-31T00:00:00Z'}
const result = {bill_id:'b1',...fields,status:'created',simulated:true}

test('preview never confirms until user action; repeated clicks have one pending request', async () => {
  setActivePinia(createPinia())
  const posts:{path:string;body:Record<string,unknown>}[]=[]
  let resolveConfirm:((value:Response)=>void)|undefined
  globalThis.fetch=async (url,init) => {
    if(init?.method==='POST') posts.push({path:String(url),body:JSON.parse(String(init.body))})
    if(String(url).endsWith('/bills/preview')) return Response.json({data:p})
    if(String(url).endsWith('/bills/confirm')) return await new Promise<Response>(resolve=>{resolveConfirm=resolve})
    return Response.json({data:[]})
  }
  const store=useBusinessStore()
  await store.preview('bill',fields)
  assert.equal(posts.length,1)
  assert.equal(store.previews[0].status,'pending_confirmation')
  const first=store.confirm(store.previews[0])
  const duplicate=store.confirm(store.previews[0])
  assert.equal(posts.length,2)
  assert.deepEqual(Object.keys(posts[1].body).sort(),['confirmed','idempotency_key','preview_id'])
  assert.equal(posts[1].body.confirmed,true)
  resolveConfirm?.(Response.json({data:result}))
  await Promise.all([first,duplicate])
  assert.equal(store.previews[0].status,'confirmed')
  assert.equal(store.previews[0].result?.bill_id,'b1')
})

test('confirmation failure is visible; manual retry reuses same key and reload performs only GET', async () => {
  setActivePinia(createPinia())
  const keys:unknown[]=[]
  let restored=false
  globalThis.fetch=async (url,init) => {
    if(String(url).endsWith('/bills/confirm')) {
      keys.push(JSON.parse(String(init?.body)).idempotency_key)
      if(keys.length===1) throw new Error('连接中断，请刷新核对结果')
      return Response.json({data:result})
    }
    assert.notEqual(init?.method,'POST','restoration must never replay writes')
    if(String(url).includes('/business/previews')) return Response.json({data:[restored?{...p,status:'confirmed',result}:p]})
    return Response.json({data:[]})
  }
  const store=useBusinessStore()
  await store.load()
  await store.confirm(store.previews[0])
  assert.match(store.error ?? '',/连接中断/)
  await store.confirm(store.previews[0])
  assert.equal(keys.length,2)
  assert.equal(keys[0],keys[1])
  restored=true
  await store.load()
  assert.equal(store.previews[0].result?.bill_id,'b1')
  assert.equal(keys.length,2)
})

test('API errors and malformed previews cannot become confirmable cards', async () => {
  setActivePinia(createPinia())
  globalThis.fetch=async () => Response.json({data:null,error:{code:'VALIDATION_ERROR',message:'金额最多两位小数'}},{status:400})
  const store=useBusinessStore()
  await store.preview('bill',fields)
  assert.match(store.error ?? '',/金额最多两位小数/)
  assert.equal(store.previews.length,0)
  globalThis.fetch=async () => Response.json({data:{...p,fields:{amount:'NaN'}}})
  await store.preview('bill',fields)
  assert.equal(store.previews.length,0)
  assert.ok(store.error)
})

test('switching conversation clears old previews even when the next request fails', async () => {
  setActivePinia(createPinia())
  globalThis.fetch=async url => Response.json({data:String(url).includes('/business/previews')?[p]:[]})
  const store=useBusinessStore()
  await store.load('conversation-a')
  assert.equal(store.previews.length,1)
  globalThis.fetch=async () => Response.json({data:null,error:{code:'DATABASE_UNAVAILABLE',message:'数据库暂不可用'}},{status:503})
  await store.load('conversation-b')
  assert.equal(store.previews.length,0)
  assert.match(store.error??'',/数据库暂不可用/)
})

test('late preview responses do not add old cards after a conversation change', async () => {
  setActivePinia(createPinia())
  let resolvePreview:((value:Response)=>void)|undefined
  globalThis.fetch=async (url,init)=>{
    if(init?.method==='POST') return await new Promise<Response>(resolve=>{resolvePreview=resolve})
    return Response.json({data:[]})
  }
  const store=useBusinessStore()
  await store.load('a')
  const preparing=store.preview('bill',fields,'a')
  await store.load('b')
  resolvePreview?.(Response.json({data:{...p,conversation_id:'a'}}))
  await preparing
  assert.equal(store.previews.length,0)
})
