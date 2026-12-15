"""Revision-scoped Okapi BM25; deterministic CJK tokenizer, no model dependency."""
import asyncio
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import math
import re

from app.core.errors import AppError

TOKENIZER_VERSION = 'cjk-bigram-v1'


def tokenize(text):
    result = []
    for word in re.findall(r'[一-鿿]+|[a-zA-Z0-9]+(?:[-_./:][a-zA-Z0-9]+)*', text.lower()):
        if '一' <= word[0] <= '鿿':
            result.extend(word)
            result.extend(word[i:i+2] for i in range(len(word)-1))
        else:
            result.append(word)
    return result


class BM25Index:
    def __init__(self, rows):
        self.rows = rows
        self.postings = defaultdict(list)
        self.lengths = []
        for i, row in enumerate(rows):
            terms = tokenize(row['title'] + ' ' + ' '.join(row.get('heading_path', [])) + ' ' + row['content'])
            self.lengths.append(len(terms))
            for term, frequency in Counter(terms).items():
                self.postings[term].append((i, frequency))
        self.average = sum(self.lengths) / max(1, len(rows)) or 1

    def query(self, query, top_n):
        terms = set(tokenize(query))
        scores, matches = defaultdict(float), Counter()
        for term in terms:
            postings = self.postings.get(term, [])
            idf = math.log(1 + (len(self.rows) - len(postings) + 0.5) / (len(postings) + 0.5))
            for i, freq in postings:
                scores[i] += idf * freq * 2.5 / (freq + 1.5 * (0.25 + 0.75 * self.lengths[i] / self.average))
                matches[i] += 1
        order = sorted(scores, key=lambda i: (-scores[i], self.rows[i]['id']))[:top_n]
        return [dict(id=self.rows[i]['id'], version_id=self.rows[i]['version_id'],
                     content_hash=self.rows[i]['content_hash'], bm25_score=scores[i],
                     coverage=matches[i]/len(terms)) for i in order]


class BM25Retriever:
    def __init__(self, repository):
        self.repository = repository
        self.key, self.index = None, None
        self.lock = asyncio.Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bm25')
        self.slots = asyncio.Semaphore(2)

    async def query(self, query, snapshot, top_n):
        key = (snapshot.get('knowledge_base_id'), snapshot['profile'], snapshot['revision'],
               tuple(snapshot['version_ids']), TOKENIZER_VERSION)
        async with self.lock:
            await self.slots.acquire()
            try:
                rows = None
                if self.key != key:
                    rows = await self.repository.active_chunks(snapshot['version_ids'], 50000)
                    if sum(len(r['content']) for r in rows) > 20_000_000:
                        raise AppError('BM25_CORPUS_LIMIT', '关键词索引正文超过本机容量限制。', 503)
                loop = asyncio.get_running_loop()
                cached_index = self.index
                def work():
                    index = BM25Index(rows) if rows is not None else cached_index
                    return index, index.query(query, top_n)
                future = loop.run_in_executor(self.executor, work)
            except BaseException:
                self.slots.release()
                raise
            future.add_done_callback(lambda _: self.slots.release())
            index, result = await asyncio.shield(future)
            self.index, self.key = index, key
            return result

    async def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)
