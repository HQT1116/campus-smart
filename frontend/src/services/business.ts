import { request } from './api.ts'

export type BusinessKind = 'reservation' | 'bill'
export interface ReservationFields { venue_id:string; date:string; start_time:string; end_time:string }
export interface BillFields { bill_type:'facility_fee'|'utilities'|'other'; amount:number; due_date:string }
export type BusinessFields = ReservationFields | BillFields
export interface BusinessResult { reservation_id?:string; bill_id?:string; status:string; simulated?:boolean; venue_id?:string; date?:string; start_time?:string; end_time?:string; bill_type?:string; amount?:number; due_date?:string }
export interface BusinessPreview { preview_id:string; kind:BusinessKind; conversation_id:string|null; status:'pending_confirmation'|'confirmed'|'cancelled'|'expired'; fields:BusinessFields; result:BusinessResult|null; simulated:true; created_at:string; expires_at:string }
export interface Venue { venue_id:string; name:string; type:string }
export interface Availability { venue_id:string; date:string; slots:{start_time:string;end_time:string;available:boolean}[] }
const paths:Record<BusinessKind,string>={reservation:'/reservations',bill:'/bills'}

export function validatedPreview(value:unknown):BusinessPreview {
  if (!value || typeof value!=='object') throw new Error('业务预览格式无效，请刷新。')
  const p=value as BusinessPreview, f=p.fields
  if(typeof p.preview_id!=='string' || !/^[0-9a-f-]{36}$/.test(p.preview_id) || p.simulated!==true
    || !['reservation','bill'].includes(p.kind) || !['pending_confirmation','confirmed','cancelled','expired'].includes(p.status)
    || (p.conversation_id!==null && typeof p.conversation_id!=='string')
    || !Number.isFinite(Date.parse(p.expires_at)) || !Number.isFinite(Date.parse(p.created_at))
    || !f || typeof f!=='object') throw new Error('业务预览格式无效，请刷新。')
  if(p.kind==='reservation') {
    const r=f as ReservationFields
    if(typeof r.venue_id!=='string' || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(r.date)
      || !['18:00/19:00','19:00/20:00'].includes(r.start_time+'/'+r.end_time)) throw new Error('预约预览字段无效。')
  } else {
    const b=f as BillFields
    if(!['facility_fee','utilities','other'].includes(b.bill_type) || typeof b.amount!=='number'
      || !Number.isFinite(b.amount) || b.amount<=0 || b.amount>100000
      || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(b.due_date)) throw new Error('账单预览字段无效。')
  }
  if(p.status==='confirmed' && (!p.result || typeof p.result!=='object'
    || typeof (p.kind==='reservation'?p.result.reservation_id:p.result.bill_id)!=='string')) throw new Error('业务结果格式无效。')
  return p
}

export async function listPreviews(conversationId?:string) {
  const rows=await request<unknown>('/business/previews'+(conversationId?'?conversation_id='+encodeURIComponent(conversationId):''))
  if(!Array.isArray(rows)) throw new Error('业务预览列表格式无效。')
  return rows.map(validatedPreview)
}
export async function prepareBusiness(kind:BusinessKind, fields:BusinessFields, conversationId?:string) {
  return validatedPreview(await request<unknown>(paths[kind]+'/preview',{method:'POST',body:JSON.stringify({...fields,...(conversationId?{conversation_id:conversationId}:{})})}))
}
export const confirmBusiness=(p:BusinessPreview,key:string)=>request<BusinessResult>(paths[p.kind]+'/confirm',{method:'POST',body:JSON.stringify({preview_id:p.preview_id,confirmed:true,idempotency_key:key})})
export const cancelBusiness=async (id:string)=>validatedPreview(await request<unknown>('/business/previews/'+encodeURIComponent(id)+'/cancel',{method:'POST',body:'{}'}))
export const listVenues=()=>request<Venue[]>('/venues')
export const listReservations=()=>request<BusinessResult[]>('/reservations')
export const listBills=()=>request<BusinessResult[]>('/bills')
export const getAvailability=(id:string,date:string)=>request<Availability>('/venues/'+encodeURIComponent(id)+'/availability',{method:'POST',body:JSON.stringify({date})})
