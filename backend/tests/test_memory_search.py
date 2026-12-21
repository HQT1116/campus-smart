from time import monotonic
import pytest
from app.schemas.memory import MemorySearchArgs
from app.services.run_budget import RunBudgetState,current_budget
from app.services.memory_search import MemorySearchService,RecallController
from test_memory_repository import memory_db,seed
from test_memory_compaction import Extraction,Embedding,Vector


async def test_recall_continue_has_no_index_calls_and_search_is_private(memory_db):
    from app.services.memory_compaction import MemoryCompactionService
    from app.services.memory import MemoryService
    cfg,db,chat,repo=memory_db;context=await seed(chat)
    embedding,vector=Embedding(),Vector()
    await MemoryCompactionService(repo,Extraction(),embedding,vector,cfg).process_one(context)
    prepared=type('Prepared',(),dict(user_memory_revision=await repo.revision('u'),rows=(),memory_policy='three_level_v1'))()
    search=MemorySearchService(repo,embedding,vector,cfg)
    class Model:
        async def decide(self,request):
            assert not request.observations and not request.history
            return {'kind':'continue'}
    token=current_budget.set(RunBudgetState(12,8,monotonic()+60))
    try:
        before=len(embedding.texts)
        assert await RecallController(Model(),search,cfg).recall(context,'general_agent',prepared)==[]
        assert len(embedding.texts)==before
        args=MemorySearchArgs(query='之前的场馆咨询')
        first=await search.search(context,'general_agent',args,prepared)
        assert first.status=='matched' and first.items[0].historical_only
        assert (await search.search(context,'general_agent',args,prepared)).status=='matched'
        assert (await search.search(context,'general_agent',args,prepared)).status=='limit_reached'
        foreign=context.model_copy(update={'user_id':'foreign'})
        with pytest.raises(Exception) as error: await search.search(foreign,'other',args,prepared)
        assert error.value.status==404
    finally: current_budget.reset(token)


@pytest.mark.parametrize('code,status,propagates', [
    ('MEMORY_RECALL_INPUT_LIMIT',400,True),('FORBIDDEN',403,True),('CONVERSATION_NOT_FOUND',404,True),
    ('MEMORY_RECALL_OUTPUT_TRUNCATED',503,False),('MODEL_TIMEOUT',503,False)])
async def test_recall_failure_does_not_mask_budget_or_permissions_and_audits_reason(memory_db,code,status,propagates):
    from app.core.errors import AppError
    from app.models.memory import MemoryAccessAudit
    from sqlalchemy import select
    cfg,db,chat,repo=memory_db;context=await seed(chat,1)
    prepared=type('Prepared',(),dict(user_memory_revision=0,rows=(),memory_policy='three_level_v1'))()
    search=MemorySearchService(repo,Embedding(),Vector(),cfg)
    class Model:
        async def decide(self,request): raise AppError(code,'安全错误说明',status)
    token=current_budget.set(RunBudgetState(12,8,monotonic()+60))
    try:
        controller=RecallController(Model(),search,cfg)
        if propagates:
            with pytest.raises(AppError) as error: await controller.recall(context,'general_agent',prepared)
            assert error.value.code==code
        else:
            result=await controller.recall(context,'general_agent',prepared)
            assert result[-1].status=='unavailable' and result[-1].degraded_code==code
            async with db.session() as s:
                audit=(await s.scalars(select(MemoryAccessAudit))).one()
                assert audit.status=='deferred' and audit.error_code==code
        assert current_budget.get().memory_calls==0
    finally: current_budget.reset(token)
