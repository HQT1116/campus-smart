import json
from uuid import uuid4
import httpx
import pytest
from app.core.config import Settings
from app.main import create_app
from app.models.chat import Base
from test_academic_runtime import Model,Gateway
from test_auto_chat import Model as ChatModel,events


class Classifier:
    async def classify_intent(self,messages):
        return dict(scores=dict(general=.01,knowledge=.01,venue=.01,billing=.01,academic=.99),needs_clarification=False)


async def test_auto_academic_persists_v5_and_restores_without_execution(tmp_path,monkeypatch):
    gateway=Gateway()
    class Client:
        async def close(self): pass
    gateway.client=gateway.store=Client()
    monkeypatch.setattr('app.bootstrap.mcp.build_gateway',lambda *args:gateway)
    cfg=Settings(_env_file=None,mysql_url=f'sqlite+aiosqlite:///{tmp_path / "academic.db"}',
        intent_enabled=True,llm_model='fake').model_copy(update={'mcp_enabled':True,'academic_enabled':True})
    action=Model([dict(kind='academic_tool',name='search_papers',arguments={'query':'retrieval'}),
        dict(kind='finish',answer_status='answered',answer='Uses retrieval [P1].',cited_source_ids=['P1'])])
    app=create_app(cfg,llm=ChatModel(),intent_classifier=Classifier(),action_model=action)
    async with app.state.database.engine.begin() as c: await c.run_sync(Base.metadata.create_all)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            cid=(await client.post('/api/v1/conversations',json={})).json()['data']['conversation_id']
            rows=events(await client.post('/api/v1/chat/stream',json=dict(conversation_id=cid,
                client_request_id=str(uuid4()),message='Find retrieval papers',answer_mode='auto')))
            assert rows[-1]['type']=='done',rows
            assert rows[-1]['metadata_schema_version']==5
            assert any(r['type']=='academic_result' for r in rows)
            count=len(gateway.calls)
            cfg.academic_enabled=False
            snapshot=(await client.get('/api/v1/chat/runs/'+rows[0]['run_id'])).json()['data']
            history=(await client.get('/api/v1/conversations/'+cid+'/messages')).json()['data']['items']
            meta=snapshot['assistant_message']['metadata']
            assert meta==history[-1]['metadata'] and meta['state']['academic']['sources'][0]['source_id']=='P1'
            assert len(gateway.calls)==count
