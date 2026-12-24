"""Single version dispatch entry; legacy contracts retain their limits."""
def decode_chat_metadata(value):
    from app.schemas.orchestration import decode_chat_metadata as decode_legacy
    from app.schemas.planner_loop import PlannerLoopMetadata
    if type(value.get('schema_version')) is not int: raise ValueError('Invalid metadata version')
    if value['schema_version']==5:
        from app.schemas.chat_metadata_v5 import METADATA_V5
        return METADATA_V5.validate_python(value)
    return PlannerLoopMetadata.model_validate(value) if value['schema_version'] == 4 else decode_legacy(value)
