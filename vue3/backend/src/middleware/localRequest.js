const loopbackAddresses = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1'])
const loopbackAuthority = /^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i
const loopbackOrigin = /^https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i
const proxyHeader = /^(?:forwarded|via|x-forwarded(?:-.*)?|x-real-ip|cf-connecting-ip|true-client-ip|x-original-forwarded-for)$/i

export function isLoopbackAddress(address) {
  return loopbackAddresses.has(address)
}

export function isDirectLoopbackRequest(req) {
  const { host, origin } = req.headers
  return isLoopbackAddress(req.socket.remoteAddress) && isLoopbackAddress(req.socket.localAddress) &&
    loopbackAuthority.test(host || '') && (!origin || loopbackOrigin.test(origin)) &&
    !Object.keys(req.headers).some(header => proxyHeader.test(header))
}
