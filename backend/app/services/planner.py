import asyncio
import re
from pydantic import ValidationError
from datetime import datetime
from zoneinfo import ZoneInfo
from app.adapters.planner import parse_planner_json, planning_messages
from app.adapters.tokens import Utf8TokenCounter
from app.core.errors import AppError
from app.schemas.orchestration import PlannerRequest, PlannerModelResponse, TaskSpec, ValidatedPlan

PROMPTS = {
 'ambiguous_scope':'请分别说明每个事项要查询的内容或要预览的操作，我再为你处理。',
 'dependency_required':'这些事项需要前一步的结果或条件判断。当前请先发送前一步问题，再根据结果发送后续事项。',
 'conditional_request':'这些事项需要前一步的结果或条件判断。当前请先发送前一步问题，再根据结果发送后续事项。',
 'same_domain_conflict':'同类的多笔预约或账单预览需要分别处理，请每次发送一笔，并核对对应预览。',
 'unsupported_scope':'这次需要处理的事项超出当前范围，请拆分后分别发送。',
}


class PlannerService:
    def __init__(self,model,settings): self.model,self.settings=model,settings

    async def plan(self,context,route,prepared):
        if len(route.target_agents)>self.settings.multi_agent_max_tasks:
            return ValidatedPlan('needs_split','unsupported_scope',())
        # Conservative deterministic guard complements (and does not replace) model semantics.
        text=context.message
        if re.search(r'如果|若是|只有|否则|才(?:帮|给|能|去|预约|创建)|if\s|unless\s',text,re.I):
            return ValidatedPlan('needs_split','conditional_request',())
        if re.search(r'根据.*(?:结果|费用|价格)|查到.*(?:再|生成)|把.*(?:价格|费用|结果).*(?:写入|生成|账单)',text):
            return ValidatedPlan('needs_split','dependency_required',())
        if re.search(r'(?:两|二|三|四|多|[2-9])(?:笔|个|项).*(?:预约|账单)|(?:预约|账单).*(?:两|二|三|四|多|[2-9])(?:笔|个|项)',text):
            return ValidatedPlan('needs_split','same_domain_conflict',())
        history=[{'role':r[0],'content':r[1]} for r in prepared.rows[-8:]]
        request=PlannerRequest(message=text,target_agents=route.target_agents,history=history,
            summary=prepared.summary_text,current_time=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
        if getattr(self,'memory',None):
            request=request.model_copy(update={'memory_observations':await self.memory.recall(context,'planner',prepared)})
        while Utf8TokenCounter().count_messages(planning_messages(request))>self.settings.planner_input_max_tokens:
            if request.history: request=request.model_copy(update={'history':request.history[1:]})
            elif len(request.memory_observations)>1: request=request.model_copy(update={'memory_observations':request.memory_observations[1:]})
            elif request.memory_observations: request=request.model_copy(update={'memory_observations':[]})
            else: raise AppError('PLANNER_CONTEXT_LIMIT','任务规划上下文过长，请缩短问题或新建对话。',400)
        try:
            async with asyncio.timeout(self.settings.planner_timeout_seconds):
                response=await self.model.plan_tasks(request)
        except TimeoutError:
            raise AppError('PLANNER_TIMEOUT','任务规划超时，请稍后重试。',503) from None
        except AppError as exc:
            if exc.code=='PLANNER_INVALID_PLAN': raise
            if exc.code=='MODEL_TIMEOUT':
                raise AppError('PLANNER_TIMEOUT','任务规划超时，请稍后重试。',503) from None
            raise AppError('PLANNER_UNAVAILABLE','任务规划暂时不可用，请稍后重试。',503) from None
        except Exception:
            raise AppError('PLANNER_UNAVAILABLE','任务规划暂时不可用，请稍后重试。',503) from None
        try:
            response=PlannerModelResponse.model_validate(response.model_dump() if isinstance(response,PlannerModelResponse) else response)
        except (ValidationError,ValueError,TypeError):
            raise AppError('PLANNER_INVALID_PLAN','任务规划格式无效，请拆分问题后重试。',503) from None
        plan=parse_planner_json(response.raw_json)
        if plan.decision=='execute' and (set(t.agent_id for t in plan.tasks)!=set(route.target_agents) or
                any(t.request_excerpt not in text for t in plan.tasks)):
            raise AppError('PLANNER_INVALID_PLAN','任务规划范围无效，请拆分问题后重试。',503)
        tasks=tuple(TaskSpec(task_id=f't{i}',ordinal=i,**t.model_dump(exclude={'depends_on'}))
                    for i,t in enumerate(plan.tasks,1))
        return ValidatedPlan(plan.decision,plan.reason_code,tasks)
