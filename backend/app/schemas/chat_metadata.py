"""Single version dispatch entry; legacy contracts retain their limits."""
def decode_chat_metadata(value):
    from app.schemas.orchestration import decode_chat_metadata as decode_legacy
    from app.schemas.planner_loop import PlannerLoopMetadata
    if type(value.get('schema_version')) is not int: raise ValueError('Invalid metadata version')
    return PlannerLoopMetadata.model_validate(value) if value['schema_version'] == 4 else decode_legacy(value)
