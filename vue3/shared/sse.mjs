// CarbonRag-inspired event framing, adapted to the CleanScout POST stream contract.
// Decode bytes incrementally before calling this parser; never expose provider reasoning fields.
export function createSseParser(onEvent) {
  let pending = ''
  return {
    push(text) {
      pending += text
      if (pending.length > 2_000_000) throw new Error('流式消息超过大小限制')
      let match
      while ((match = /\r?\n\r?\n/.exec(pending))) {
        const block = pending.slice(0, match.index)
        pending = pending.slice(match.index + match[0].length)
        let event = 'message', data = []
        for (const line of block.split(/\r?\n/)) {
          if (line.startsWith('event:')) event = line.slice(6).trim()
          if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
        }
        if (data.length) onEvent({ event, data: data.join('\n') })
      }
    },
    finish() { if (pending.trim()) throw new Error('流式消息意外中断') },
  }
}
