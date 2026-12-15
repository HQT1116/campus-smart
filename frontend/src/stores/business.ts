import { ref } from 'vue'
import { defineStore } from 'pinia'
import { listPreviews, prepareBusiness, confirmBusiness, cancelBusiness, listVenues, listReservations, listBills, getAvailability } from '../services/business.ts'
import type { BusinessKind, BusinessFields, BusinessPreview, BusinessResult, Venue, Availability } from '../services/business.ts'

export const useBusinessStore=defineStore('business',()=>{
  const previews=ref<BusinessPreview[]>([]),venues=ref<Venue[]>([]),reservations=ref<BusinessResult[]>([]),bills=ref<BusinessResult[]>([])
  const availability=ref<Availability|null>(null),error=ref<string|null>(null),loading=ref(false)
  const pending=ref<Record<string,boolean>>({})
  const keys=new Map<string,string>()
  let generation=0
  let scope:string|undefined
  const errorText=(e:unknown)=>e instanceof Error?e.message:'业务请求失败，请刷新核对。'
  function replace(p:BusinessPreview) {
    const index=previews.value.findIndex(row=>row.preview_id===p.preview_id)
    if(index>=0) previews.value[index]=p
    else previews.value.unshift(p)
  }
  async function load(conversationId?:string) {
    const current=++generation
    if(scope!==conversationId) {previews.value=[];availability.value=null;scope=conversationId}
    loading.value=true; error.value=null
    try {
      const [ps,vs,rs,bs]=await Promise.all([listPreviews(conversationId),listVenues(),listReservations(),listBills()])
      if(current!==generation) return
      previews.value=ps;venues.value=vs;reservations.value=rs;bills.value=bs
    } catch(e) {if(current===generation) error.value=errorText(e)}
    finally {if(current===generation) loading.value=false}
  }
  async function preview(kind:BusinessKind,fields:BusinessFields,conversationId?:string) {
    if(pending.value.preview) return
    const current=generation
    error.value=null;pending.value.preview=true
    try {const result=await prepareBusiness(kind,fields,conversationId);if(current===generation) replace(result)}
    catch(e) {if(current===generation) error.value=errorText(e)}
    finally {delete pending.value.preview}
  }
  async function confirm(p:BusinessPreview) {
    if(pending.value[p.preview_id] || p.status!=='pending_confirmation') return
    if(Date.parse(p.expires_at)<=Date.now()) {error.value='预览已过期，请重新预览。';return}
    const key=keys.get(p.preview_id)??crypto.randomUUID()
    keys.set(p.preview_id,key)
    const current=generation
    error.value=null;pending.value[p.preview_id]=true
    try {
      const result=await confirmBusiness(p,key)
      if(current!==generation) return
      replace({...p,status:'confirmed',result})
      // Refresh private result lists only. Never replay confirmation after a failed response.
      const [rs,bs]=await Promise.all([listReservations(),listBills()])
      if(current===generation) {reservations.value=rs;bills.value=bs}
    } catch(e) {if(current===generation) error.value=errorText(e)}
    finally {delete pending.value[p.preview_id]}
  }
  async function cancel(p:BusinessPreview) {
    if(pending.value[p.preview_id]) return
    const current=generation
    error.value=null;pending.value[p.preview_id]=true
    try {const result=await cancelBusiness(p.preview_id);if(current===generation) replace(result)}
    catch(e) {if(current===generation) error.value=errorText(e)}
    finally {delete pending.value[p.preview_id]}
  }
  async function check(venueId:string,date:string) {
    const current=generation
    error.value=null;availability.value=null
    try {const result=await getAvailability(venueId,date);if(current===generation) availability.value=result}
    catch(e) {if(current===generation) error.value=errorText(e)}
  }
  return {previews,venues,reservations,bills,availability,error,loading,pending,load,preview,confirm,cancel,check}
})
