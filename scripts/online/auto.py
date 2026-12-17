"""Isolated functional sampling; copies only model settings, never prints secrets/text."""
import asyncio
from collections import Counter
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
logging.disable(logging.CRITICAL)
import httpx
from sqlalchemy import text
from app.core.config import Settings
from app.adapters.llm import OpenAIModel
from app.main import create_app

output = ROOT / '.data/specialist-auto-online' / uuid4().hex[:10]
output.mkdir(parents=True)
counts = Counter()

class CountedModel(OpenAIModel):
    def count(self, name):
        counts[name] += 1
        if sum(counts.values()) > 35:
            raise RuntimeError('Functional sampling request budget exceeded')
    async def classify_intent(self, messages):
        self.count('classification')
        return await super().classify_intent(messages)
    async def decide_tools(self, messages, definitions):
        self.count('tool_decision')
        return await super().decide_tools(messages, definitions)
    async def stream(self, messages):
        self.count('answer_stream')
        source = super().stream(messages)
        try:
            async for chunk in source:
                yield chunk
        finally:
            await source.aclose()

class ControlledEvidence:
    """Controlled retrieval boundary; answer generation uses the real provider."""
    async def retrieve(self, query, **kwargs):
        content = '本次虚构验收资料：体育馆需要提前一天预约，预约前应核对开放时间。'
        return {'revision':1, 'items':[{'id':str(uuid4()),'document_id':str(uuid4()),
            'version_id':str(uuid4()),'version':1,'title':'虚构体育馆预约规定',
            'heading_path':['预约要求'],'content':content,'content_hash':hashlib.sha256(content.encode()).hexdigest(),
            'line_start':1,'line_end':1,'source_url':None}], 'degraded_steps':[]}

async def main():
    local = Settings()
    if not local.model_configured:
        raise RuntimeError('LLM settings are required for explicit online sampling')
    copied = {name:getattr(local,name) for name in ('llm_base_url','llm_api_key','llm_model','llm_extra_body',
        'llm_context_window','chat_output_max_tokens','chat_token_reserve')}
    url = 'sqlite+aiosqlite:///' + (output / 'auto.db').as_posix()
    cfg = Settings(_env_file=None, **copied, mysql_url=url, redis_url='', intent_enabled=True, agent_enabled=True)
    migrated = subprocess.run([sys.executable,'-s','-m','alembic','-c','backend/alembic.ini','upgrade','head'],
        cwd=ROOT,env={**os.environ,'MYSQL_URL':url},capture_output=True)
    if migrated.returncode:
        raise RuntimeError('Isolated migration failed')
    model = CountedModel(cfg)
    app = create_app(cfg,llm=model,rag=ControlledEvidence())
    report = {'scope':'real model + isolated Alembic SQLite; controlled knowledge retrieval; no browser/MySQL/Redis',
        'cases':[], 'calls':{}, 'result_rows':{}}
    def save():
        report['calls'] = dict(counts)
        (output / 'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test',timeout=135) as client:
            async def conversation():
                return (await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            async def send(name, message, target, status='answered', cid=None):
                cid = cid or await conversation()
                result = await client.post('/api/v1/chat/stream',json={'conversation_id':cid,'client_request_id':str(uuid4()),
                    'message':message,'answer_mode':'auto'})
                events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith('data: ')]
                route = next((e['routing'] for e in events if e['type']=='routing_result'),None)
                final = events[-1] if events else {}
                passed = final.get('type')=='done' and final.get('answer_status')==status
                if target:
                    passed = passed and bool(route) and route['target_agents']==[target] and final['execution']['status']=='completed'
                else:
                    passed = passed and final.get('execution',{}).get('status')=='skipped' and not any(e['type']=='agent_start' for e in events)
                bodies = ''.join(e.get('content','') for e in events if e['type']=='message_delta')
                passed = passed and bool(bodies.strip())
                if target=='knowledge_agent':
                    passed = passed and bool(final.get('cited_source_ids')) and '[S1]' in bodies
                if name=='multi_split':
                    passed = passed and '拆分' in bodies
                if name=='text_confirmation':
                    passed = passed and '确认按钮' in bodies and not any(e['type']=='tool_start' for e in events)
                item={'case':name,'passed':bool(passed),'terminal':final.get('type'),'error_code':final.get('code'),
                    'route':route['route_type'] if route else None,'targets':route['target_agents'] if route else [],
                    'answer_status':final.get('answer_status'),'preview_count':len(final.get('preview_ids',[])),
                    'tools':[e['tool_name'] for e in events if e['type']=='tool_start'],
                    'response_nonempty':bool(bodies.strip())}
                report['cases'].append(item);save()
                print(json.dumps(item,ensure_ascii=False),flush=True)
                return cid
            await send('general','你好','general_agent')
            await send('knowledge','根据校园资料，体育馆需要提前多久预约？','knowledge_agent')
            await send('venue_query','请查询目前有哪些模拟场馆可以预约，只查询列表。','venue_agent')
            await send('billing_query','查询我自己的模拟账单列表。','billing_agent')
            await send('multi_split','查询可预约的场馆列表，同时查询我自己的账单。',None,'needs_split')
            await send('clarification','那个呢？',None,'needs_clarification')
            cid = await send('reservation_slots','我要预约体育馆 gym-a，还没有确定日期和时间，请先保存场馆。','venue_agent','needs_clarification')
            await send('reservation_preview','日期是2099年12月20日，18:00到19:00。','venue_agent','pending_confirmation',cid)
            await send('text_confirmation','确认','venue_agent','answered',cid)
            async with app.state.database.session() as s:
                for table in ('reservations','bills','business_previews'):
                    report['result_rows'][table] = await s.scalar(text('select count(*) from '+table))
            report['unconfirmed_writes_absent'] = report['result_rows']['reservations']==report['result_rows']['bills']==0
            save()
    print('RESULT '+str(output / 'result.json'),flush=True)
    print('PASSED '+str(sum(c['passed'] for c in report['cases']))+'/'+str(len(report['cases'])),flush=True)
    if not all(c['passed'] for c in report['cases']) or not report.get('unconfirmed_writes_absent'):
        raise SystemExit(1)

if __name__=='__main__':
    asyncio.run(main())
