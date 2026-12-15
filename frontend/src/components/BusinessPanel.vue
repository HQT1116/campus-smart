<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useBusinessStore } from '../stores/business'
import type { BusinessKind, BusinessPreview, BillFields, ReservationFields } from '../services/business'

const props=defineProps<{conversationId?:string;kind?:BusinessKind;compact?:boolean;refreshKey?:number}>()
const business=useBusinessStore()
const kind=ref<BusinessKind>(props.kind??'reservation')
const day=ref(''),venue=ref('gym-a'),slot=ref('18:00/19:00')
const billType=ref<BillFields['bill_type']>('facility_fee'),amount=ref(''),dueDate=ref('')
const types:Record<string,string>={facility_fee:'场馆费用',utilities:'水电费',other:'其他费用'}
const states:Record<BusinessPreview['status'],string>={pending_confirmation:'等待你确认',confirmed:'已确认',cancelled:'已取消',expired:'已过期'}
const rows=computed(()=>business.previews.filter(p=>(props.compact||!props.kind||p.kind===props.kind)
  && (!props.compact||p.status==='pending_confirmation'||p.status==='confirmed')))
const venueName=(id:string)=>business.venues.find(v=>v.venue_id===id)?.name??id
const reservationFields=(p:BusinessPreview)=>p.fields as ReservationFields
const billFields=(p:BusinessPreview)=>p.fields as BillFields
watch(()=>[props.conversationId,props.kind,props.refreshKey],()=>{
  if(props.kind) kind.value=props.kind
  void business.load(props.compact?props.conversationId:undefined)
},{immediate:true})
function prepare() {
  if(kind.value==='reservation') {
    const [start_time,end_time]=slot.value.split('/')
    void business.preview('reservation',{venue_id:venue.value,date:day.value,start_time,end_time})
  } else void business.preview('bill',{bill_type:billType.value,amount:Number(amount.value),due_date:dueDate.value})
}
</script>

<template>
  <section class="business-panel" :class="{compact}" aria-label="模拟校园业务">
    <div class="business-heading"><h2>{{ compact?'业务预览与结果':kind==='reservation'?'我的预约':'账单中心' }}</h2><button type="button" :disabled="business.loading" @click="business.load(compact?conversationId:undefined)">刷新</button></div>
    <p class="business-note">模拟服务 · 核对预览后点击确认，才会创建预约或账单。预览有效期 10 分钟。</p>
    <p v-if="business.error" role="alert" class="business-error">{{ business.error }}</p>
    <form v-if="!compact" class="business-form" @submit.prevent="prepare">
      <template v-if="kind==='reservation'">
        <label>场馆<select v-model="venue" required><option v-for="v in business.venues" :key="v.venue_id" :value="v.venue_id">{{v.name}}</option></select></label>
        <label>日期<input v-model="day" type="date" required></label>
        <label>时间段<select v-model="slot"><option value="18:00/19:00">18:00–19:00</option><option value="19:00/20:00">19:00–20:00</option></select></label>
        <button type="button" :disabled="!day" @click="business.check(venue,day)">查询空闲时间</button>
      </template>
      <template v-else>
        <label>账单类型<select v-model="billType"><option v-for="(label,value) in types" :key="value" :value="value">{{label}}</option></select></label>
        <label>金额（元）<input v-model="amount" type="number" min="0.01" max="100000" step="0.01" required></label>
        <label>截止日期<input v-model="dueDate" type="date" required></label>
      </template>
      <button type="submit" :disabled="business.pending.preview">{{business.pending.preview?'正在生成…':'生成预览'}}</button>
    </form>
    <div v-if="!compact && kind==='reservation' && business.availability" class="availability">
      <strong>{{venueName(business.availability.venue_id)}} · {{business.availability.date}}</strong>
      <span v-for="s in business.availability.slots" :key="s.start_time">{{s.start_time}}–{{s.end_time}}：{{s.available?'可预约':'已被预约'}}</span>
    </div>
    <p v-if="business.loading" aria-live="polite">正在读取业务记录…</p>
    <div v-for="p in rows" :key="p.preview_id" class="preview-card">
      <div class="business-heading"><strong>{{p.kind==='reservation'?'模拟预约':'模拟账单'}}</strong><span>{{states[p.status]}}</span></div>
      <dl v-if="p.kind==='reservation'">
        <dt>场馆</dt><dd>{{venueName(reservationFields(p).venue_id)}}（{{reservationFields(p).venue_id}}）</dd>
        <dt>日期</dt><dd>{{reservationFields(p).date}}</dd><dt>时间段</dt><dd>{{reservationFields(p).start_time}}–{{reservationFields(p).end_time}}</dd>
      </dl>
      <dl v-else><dt>账单类型</dt><dd>{{types[billFields(p).bill_type]}}</dd><dt>金额</dt><dd>¥ {{billFields(p).amount.toFixed(2)}}</dd><dt>截止日期</dt><dd>{{billFields(p).due_date}}</dd></dl>
      <div v-if="p.status==='pending_confirmation'" class="preview-actions">
        <small>有效至 {{new Date(p.expires_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}}</small>
        <button type="button" :disabled="business.pending[p.preview_id]" @click="business.cancel(p)">取消预览</button>
        <button type="button" class="primary" :disabled="business.pending[p.preview_id]" @click="business.confirm(p)">{{business.pending[p.preview_id]?'正在处理…':p.kind==='reservation'?'确认模拟预约':'确认创建模拟账单'}}</button>
      </div>
      <p v-if="p.result" class="business-success" role="status">创建成功 · 编号 {{p.result.reservation_id??p.result.bill_id}}</p>
    </div>
    <p v-if="!business.loading && !rows.length" class="business-note">{{compact?'暂无待确认的业务预览。':'暂无业务预览，可填写上方表单。'}}</p>
    <template v-if="!compact">
      <h3>{{kind==='reservation'?'已确认的预约':'已创建的账单'}}</h3>
      <ul class="business-results" v-if="kind==='reservation'"><li v-for="r in business.reservations" :key="r.reservation_id">{{venueName(r.venue_id??'')}} · {{r.date}} · {{r.start_time}}–{{r.end_time}}<small>{{r.reservation_id}}</small></li><li v-if="!business.reservations.length">暂无预约</li></ul>
      <ul class="business-results" v-else><li v-for="b in business.bills" :key="b.bill_id">{{types[b.bill_type??'']??b.bill_type}} · ¥ {{b.amount?.toFixed(2)}} · 截止 {{b.due_date}}<small>{{b.bill_id}}</small></li><li v-if="!business.bills.length">暂无账单</li></ul>
    </template>
  </section>
</template>

<style scoped>
.business-panel{padding:32px;max-width:850px;width:100%;margin:0 auto;overflow-y:auto}.business-panel.compact{padding:18px 0}.business-heading{display:flex;justify-content:space-between;align-items:center;gap:12px}.business-heading h2{font-size:20px;margin:0}.business-note{color:#738095;font-size:13px;line-height:1.7}.business-error{color:#b03232;background:#fff0ed;padding:12px;border-radius:8px}.business-form{display:flex;flex-wrap:wrap;gap:14px;align-items:end;background:white;border:1px solid #e1e7ef;padding:20px;border-radius:10px;margin:20px 0}.business-form label{display:grid;gap:8px;font-size:13px}input,select,button{font:inherit;border:1px solid #dce3ef;border-radius:6px;padding:8px;background:white;color:#394255}button{cursor:pointer}button:disabled{cursor:wait;opacity:.55}button.primary,button[type=submit]{background:#6879e8;color:white;border-color:#6879e8}.preview-card{padding:18px;margin:14px 0;border:1px solid #d9e1ef;background:white;border-radius:10px;font-size:14px}dl{display:grid;grid-template-columns:85px 1fr;gap:10px}dt{color:#738095}dd{margin:0}.preview-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.preview-actions small{width:100%;color:#738095}.business-success{color:#268052;overflow-wrap:anywhere}.business-results{list-style:none;padding:0}.business-results li{padding:14px 0;border-bottom:1px solid #e2e7ef;font-size:14px}.business-results small{display:block;margin-top:6px;color:#738095;overflow-wrap:anywhere}.availability{display:grid;gap:9px;background:#f0f5ff;padding:15px;border-radius:8px;font-size:13px}
</style>
