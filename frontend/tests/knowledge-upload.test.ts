import assert from 'node:assert/strict'
import test from 'node:test'
import { listKnowledgeDocuments, uploadKnowledgeDocument } from '../src/services/api.ts'
import { suggestKnowledgeKey } from '../src/utils/knowledge.ts'

const savedFetch = globalThis.fetch

test('knowledge upload sends multipart data without a JSON content type', async () => {
  try {
  let seen: RequestInit | undefined
  globalThis.fetch = async (_url, init) => {
    seen = init
    return Response.json({ data: { document_id:'d', version_id:'v', version:1, source_key:'rules', title:'Rules', source_url:null, status:'ready', chunk_count:1, error_code:null, enabled:true, active:true }, error:null, request_id:'r' }, { status:201 })
  }
  const file = new File(['rules'], 'rules.txt', { type: 'text/plain' })
  const result = await uploadKnowledgeDocument(file, { source_key:'rules', title:'Rules' })
  assert.equal(result.status, 'ready')
  assert.equal(seen?.method, 'POST')
  assert.ok(seen?.body instanceof FormData)
  assert.equal((seen?.headers as Record<string,string>)['Content-Type'], undefined)
  assert.equal((seen?.body as FormData).get('source_key'), 'rules')
  } finally { globalThis.fetch = savedFetch }
})

test('knowledge document list keeps structured API errors', async () => {
  try {
  globalThis.fetch = async () => Response.json({ data:null, error:{ code:'RAG_NOT_CONFIGURED', message:'校园资料服务尚未配置', request_id:'r' }, request_id:'r' }, { status:503 })
  await assert.rejects(listKnowledgeDocuments(), error => (error as Error & { code:string }).code === 'RAG_NOT_CONFIGURED')
  } finally { globalThis.fetch = savedFetch }
})

test('suggests a valid source key for non-ASCII file names', () => {
  const key = suggestKnowledgeKey('体育馆预约规则.pdf')
  assert.match(key, /^[A-Za-z0-9][A-Za-z0-9/_.-]*$/)
  assert.match(key, /^document-/)
  assert.match(suggestKnowledgeKey('venue rules.md'), /^venue-rules$/)
})
