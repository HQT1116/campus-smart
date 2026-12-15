"""Offline JSON-lines worker; runs only in the optional transformer environment."""
import json
import math
import os
import sys


def emit(value):
    sys.stdout.buffer.write(json.dumps(value).encode('utf-8') + bytes([10]))
    sys.stdout.buffer.flush()


def main():
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    tokenizer = AutoTokenizer.from_pretrained(sys.argv[1], local_files_only=True, trust_remote_code=False)
    model = AutoModelForSequenceClassification.from_pretrained(sys.argv[1], local_files_only=True, trust_remote_code=False)
    model.eval()
    emit({'ready': True})
    while True:
        raw = sys.stdin.buffer.readline(128001)
        if not raw:
            return
        try:
            if len(raw) > 128000:
                return
            request = json.loads(raw)
            query, docs = request['query'], request['documents']
            if (not isinstance(query, str) or not query.strip() or len(query) > 2000 or
                not isinstance(docs, list) or not 1 <= len(docs) <= 30 or
                any(not isinstance(d, str) or not d.strip() or len(d) > 10000 for d in docs)):
                raise ValueError('Invalid input')
            scores = []
            with torch.inference_mode():
                for offset in range(0, len(docs), 8):
                    batch = docs[offset:offset+8]
                    inputs = tokenizer([query]*len(batch), batch, padding=True, truncation=True,
                                       max_length=512, return_tensors='pt')
                    scores.extend(model(**inputs).logits.reshape(-1).float().tolist())
            if len(scores) != len(docs) or any(not math.isfinite(s) for s in scores):
                raise ValueError('Invalid output')
            emit({'scores': scores})
        except Exception:
            emit({'error': 'RERANK_WORKER_FAILED'})


if __name__ == '__main__':
    try:
        main()
    except Exception:
        emit({'error': 'RERANK_WORKER_UNAVAILABLE'})
