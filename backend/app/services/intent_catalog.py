"""Small, short-lived catalog of published public document metadata."""
import asyncio
import json
from time import monotonic


class PublishedCatalog:
    def __init__(self, provider):
        self.provider, self.rows, self.expires = provider, [], 0
        self.lock = asyncio.Lock()

    async def get(self):
        if monotonic() < self.expires: return [dict(row) for row in self.rows]
        async with self.lock:
            if monotonic() < self.expires: return [dict(row) for row in self.rows]
            raw = await self.provider.published_catalog()
            rows = []
            for item in raw[:20]:
                row = {key:str(item[key])[:120] for key in ('document_id', 'version_id', 'title')}
                if len(json.dumps(rows+[row], ensure_ascii=False)) > 2400: break
                rows.append(row)
            self.rows, self.expires = rows, monotonic()+15
            return [dict(row) for row in rows]
