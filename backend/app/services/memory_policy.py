def select_compaction_batch(rows):
    ordered = sorted(rows, key=lambda row: row.seq)
    if len({row.id for row in ordered}) != len(ordered):
        raise ValueError('Duplicate source message')
    return tuple(ordered[:5]) if len(ordered) >= 15 else ()
