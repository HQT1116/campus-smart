"""One public index owner, used by the knowledge domain process only."""
class DeferredRag:
    """Routes are wired synchronously; resources are acquired in ASGI lifespan."""
    service=None
    def __getattr__(self,name):
        if self.service is None: raise RuntimeError('Knowledge server has not started')
        return getattr(self.service,name)


def build_rag(settings, database, model=None, *, own):
    from app.repositories.knowledge import KnowledgeRepository
    from app.adapters.embedding import OpenAIEmbedding
    from app.adapters.vector import ChromaVectorStore
    from app.services.rag import RagService
    repo = KnowledgeRepository(database, settings)
    embedding = own(OpenAIEmbedding(settings))
    vector = own(ChromaVectorStore(settings))
    lexical = reranker = None
    if settings.rag_bm25_enabled:
        from app.adapters.lexical import BM25Retriever
        lexical = own(BM25Retriever(repo))
    if settings.rag_rerank_enabled:
        from app.adapters.rerank import HTTPReranker, LocalReranker
        reranker = own(LocalReranker(settings) if settings.rerank_provider == 'local' else HTTPReranker(settings))
    return RagService(repo, embedding, vector, settings, lexical=lexical, reranker=reranker, rewriter=model)
