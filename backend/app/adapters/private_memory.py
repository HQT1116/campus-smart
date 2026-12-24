"""Private index adapter. SQL remains authoritative; every operation is owner scoped."""
import asyncio
import math
from concurrent.futures import ThreadPoolExecutor
from numbers import Real
from app.core.errors import AppError


class PrivateMemoryVectorStore:
    def __init__(self,settings,client=None):
        self.settings,self.client,self.collection=settings,client,None
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='private-memory')
        self.slots=asyncio.Semaphore(4)
        self.closed=False

    def _collection(self,create=False):
        if self.collection is None:
            if self.client is None:
                import chromadb
                self.client=chromadb.PersistentClient(path=str(self.settings.memory_chroma_persist_dir))
            name='private-memory-'+self.settings.embedding_profile[:32]
            if create:
                self.collection=self.client.get_or_create_collection(name=name,embedding_function=None,
                    configuration={'hnsw':{'space':'cosine'}},metadata={'embedding_profile':self.settings.embedding_profile,'scope':'private_memory'})
            else: self.collection=self.client.get_collection(name=name,embedding_function=None)
            if (self.collection.metadata.get('embedding_profile')!=self.settings.embedding_profile or
                self.collection.metadata.get('scope')!='private_memory' or
                self.collection.configuration.get('hnsw',{}).get('space')!='cosine'):
                self.collection=None
                raise AppError('MEMORY_INDEX_INCONSISTENT','私人记忆索引配置不兼容。',503)
        return self.collection

    async def _call(self,fn):
        if self.closed: raise AppError('MEMORY_INDEX_UNAVAILABLE','私人记忆索引已关闭。',503)
        await self.slots.acquire()
        future=asyncio.get_running_loop().run_in_executor(self.executor,fn)
        future.add_done_callback(lambda _:self.slots.release())
        try: return await asyncio.shield(future)
        except AppError: raise
        except Exception: raise AppError('MEMORY_INDEX_UNAVAILABLE','私人记忆索引暂时不可用。',503) from None

    def valid(self,vector):
        return (len(vector)==self.settings.embedding_dimensions and
            all(isinstance(v,Real) and not isinstance(v,bool) and math.isfinite(v) for v in vector) and any(v!=0 for v in vector))

    def where(self,owner,kinds=None):
        filters=[{'owner_key':owner},{'embedding_profile':self.settings.embedding_profile}]
        if kinds: filters.append({'kind':{'$in':list(kinds)}})
        return {'$and':filters}

    async def upsert(self,records,vectors):
        if len(records)!=len(vectors) or any(not self.valid(v) for v in vectors):
            raise AppError('MEMORY_INDEX_INCONSISTENT','私人记忆向量无效。',503)
        if not records: return
        if len({r['owner_key'] for r in records})!=1: raise AppError('MEMORY_INDEX_INCONSISTENT','私人记忆归属无效。',503)
        metas=[{k:r[k] for k in ('owner_key','kind','record_version','content_hash')}|
            {'source_conversation_id':r.get('source_conversation_id') or ''}|
            {'embedding_profile':self.settings.embedding_profile} for r in records]
        await self._call(lambda:self._collection(True).upsert(ids=[r['id'] for r in records],embeddings=vectors,
            metadatas=metas,documents=[r['text'] for r in records]))

    async def verify(self,records):
        if not records: return True
        raw=await self._call(lambda:self._collection().get(ids=[r['id'] for r in records],
            where=self.where(records[0]['owner_key']),include=['embeddings','metadatas','documents']))
        try:
            by_id={i:(v,m,d) for i,v,m,d in zip(raw['ids'],raw['embeddings'],raw['metadatas'],raw['documents'],strict=True)}
            for r in records:
                v,m,d=by_id[r['id']]
                if d!=r['text'] or not self.valid(v) or any(m.get(k)!=r[k] for k in ('owner_key','kind','record_version','content_hash','source_conversation_id')) or m.get('embedding_profile')!=self.settings.embedding_profile: return False
            return True
        except (KeyError,TypeError,ValueError): return False

    async def query(self,vector,owner,kinds,limit,source_conversation_id=None):
        if not self.valid(vector) or not 1<=limit<=12: raise AppError('MEMORY_INDEX_INCONSISTENT','私人记忆检索参数无效。',503)
        def read():
            from chromadb.errors import NotFoundError
            try:
                where=self.where(owner,kinds)
                if source_conversation_id:
                    where={'$and':[where,{'source_conversation_id':source_conversation_id}]}
                return self._collection().query(query_embeddings=[vector],where=where,
                    n_results=limit,include=['metadatas','distances'])
            except NotFoundError:
                self.collection=None
                return dict(ids=[[]],distances=[[]],metadatas=[[]])
        raw=await self._call(read)
        try:
            result=[]
            for i,d,m in zip(raw['ids'][0],raw['distances'][0],raw['metadatas'][0],strict=True):
                if not math.isfinite(d) or m['owner_key']!=owner or m['embedding_profile']!=self.settings.embedding_profile or m['kind'] not in kinds: raise ValueError()
                result.append(dict(id=i,distance=d,content_hash=m['content_hash'],record_version=m['record_version']))
            return result
        except (KeyError,TypeError,ValueError,IndexError): raise AppError('MEMORY_INDEX_INCONSISTENT','私人记忆索引返回无效结果。',503) from None

    async def delete(self,owner,ids):
        def remove():
            from chromadb.errors import NotFoundError
            try: self._collection().delete(ids=list(ids),where=self.where(owner))
            except NotFoundError: self.collection=None
        if ids: await self._call(remove)

    async def close(self):
        self.closed=True
        self.executor.shutdown(wait=False,cancel_futures=True)
