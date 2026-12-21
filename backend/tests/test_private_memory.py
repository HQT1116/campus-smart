import pytest
from app.adapters.private_memory import PrivateMemoryVectorStore
from app.core.errors import AppError
from test_memory_repository import memory_settings


class Collection:
    def __init__(self): self.rows={};self.filters=[]
    def upsert(self,ids,embeddings,metadatas,documents):
        for i,v,m,d in zip(ids,embeddings,metadatas,documents): self.rows[i]=(v,m,d)
    def get(self,ids,where,include):
        self.filters.append(where)
        rows=[(i,self.rows[i]) for i in ids if i in self.rows]
        return dict(ids=[i for i,r in rows],embeddings=[r[0] for i,r in rows],metadatas=[r[1] for i,r in rows],documents=[r[2] for i,r in rows])
    def query(self,**kwargs):
        self.filters.append(kwargs['where'])
        return dict(ids=[list(self.rows)],distances=[[.1]*len(self.rows)],metadatas=[[r[1] for r in self.rows.values()]])


@pytest.mark.asyncio
async def test_private_index_checks_owner_hash_and_dimension():
    store=PrivateMemoryVectorStore(memory_settings())
    store.collection=Collection()
    record=dict(id='r1',owner_key='owner',kind='episodic',text='old fact',record_version=1,content_hash='hash')
    try:
        await store.upsert([record],[[1.,0.]])
        assert await store.verify([record])
        assert (await store.query([1.,0.],'owner',['episodic'],12))[0]['id']=='r1'
        with pytest.raises(AppError): await store.query([1.,0.],'foreign',['episodic'],12)
        with pytest.raises(AppError): await store.upsert([record],[[float('nan'),0.]])
        assert all('owner_key' in str(f) and 'embedding_profile' in str(f) for f in store.collection.filters)
    finally: await store.close()
