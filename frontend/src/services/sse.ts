export interface RawEvent { type: string; [key: string]: unknown }

/** Parse lines incrementally, including CRLF split across network chunks. */
export async function consumeEvents(body: ReadableStream<Uint8Array>, onEvent: (event: RawEvent) => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let buffer = '', name = '', data: string[] = []
  function line(value: string) {
    if (value === '') {
      if (data.length) {
        let parsed: RawEvent
        try { parsed = JSON.parse(data.join('\n')) as RawEvent }
        catch { throw new Error('聊天数据格式无效，请刷新查询状态。') }
        if (!name || parsed.type !== name) throw new Error('聊天事件类型不一致。')
        onEvent(parsed) // Business exceptions must reach the caller.
      }
      name = ''; data = []
    } else if (!value.startsWith(':')) {
      const colon = value.indexOf(':')
      const field = colon < 0 ? value : value.slice(0, colon)
      let content = colon < 0 ? '' : value.slice(colon + 1)
      if (content.startsWith(' ')) content = content.slice(1)
      if (field === 'event') name = content
      if (field === 'data') data.push(content)
    }
  }
  try {
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      while (true) {
        const match = /[\r\n]/.exec(buffer)
        if (!match) break
        const index = match.index
        if (buffer[index] === '\r' && index === buffer.length - 1 && !done) break
        const count = buffer[index] === '\r' && buffer[index + 1] === '\n' ? 2 : 1
        const current = buffer.slice(0, index)
        buffer = buffer.slice(index + count)
        line(current)
      }
      if (done) {
        if (buffer || data.length) throw new Error('聊天流提前结束，请刷新查询状态。')
        return
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
