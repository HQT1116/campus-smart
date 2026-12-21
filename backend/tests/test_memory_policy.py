import pytest
from pydantic import ValidationError


def test_batch_threshold_and_odd_boundary():
    from app.schemas.memory import WorkingMessage
    from app.services.memory_policy import select_compaction_batch
    rows = [WorkingMessage(id=f'm{i}', run_id=f'r{(i+1)//2}', seq=i,
        role='user' if i % 2 else 'assistant', content=str(i), source_time='2026-12-17T00:00:00Z')
        for i in range(1, 17)]
    assert select_compaction_batch(rows[:14]) == ()
    assert [m.seq for m in select_compaction_batch(rows[:15])] == [1,2,3,4,5]
    assert [m.seq for m in select_compaction_batch(rows)] == [1,2,3,4,5]
    assert rows[5].role == 'assistant'


def test_optional_preferences_and_search_identity_rejected():
    from app.schemas.memory import CompactionDraft, MemorySearchArgs
    assert CompactionDraft(summary='历史事项', source_message_ids=['m1']).preferences == []
    with pytest.raises(ValidationError):
        MemorySearchArgs(query='过去的偏好', user_id='other')
    with pytest.raises(ValidationError):
        MemorySearchArgs(query='过去', top_k=4)


def test_preference_normalization_and_empty_extraction():
    from app.services.memory_preferences import same_preference, preference_rank
    assert same_preference(' 羽毛球 ', '羽毛球')
    assert same_preference('EN', 'en')
    assert not same_preference('羽毛球', '篮球')
    assert preference_rank('manual') > preference_rank('explicit') > preference_rank('inferred')
