"""Score fusion and evidence boundaries shared by the fixed retrieval pipeline."""


def reciprocal_rank_fusion(branches):
    scores = {}
    for branch in branches:
        for rank, identity in enumerate(dict.fromkeys(branch), 1):
            scores[identity] = scores.get(identity, 0.0) + 1 / (60 + rank)
    return [dict(id=identity, rrf_score=score) for identity, score in
            sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))]
