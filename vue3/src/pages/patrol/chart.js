const svgSrc = body => 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(body)
const paths = {
  refresh:'M20 11a8 8 0 1 0-2.3 6M20 4v7h-7',
  chart:'M3 4v16h18M6 14l5-6 4 4 6-8',
  list:'M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1',
  voice:'M3 10v4M7.5 6v12M12 3v18M16.5 7v10M21 10v4',
}
export const icon = key => svgSrc(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#22677a" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[key]}"/></svg>`)

export function makeChart(series) {
  if (!series.length) return null
  const first = series[0].at
  const span = series[series.length-1].at-first
  const warning = series[0].warning
  const fixed = series.every(p => p.warning === warning)
  const values = series.flatMap(p => [p.value,p.warning])
  const low = Math.floor(Math.min(...values)-.5)
  const step = Math.max(1,Math.ceil((Math.max(...values)+.5-low)/4))
  const top = low+4*step
  const ticks = Array.from({length:5},(_,i)=>top-step*i)
  const times = Array.from({length:span ? 5 : 1},(_,i)=>first+span*i/4)
  const y = v => (top-v)*25/step
  const coords = series.map(p => ({...p, x:span ? (p.at-first)*100/span : 50, y:y(p.value)}))
  const point = (x,y) => (x*10).toFixed(2)+','+(y*2).toFixed(2)
  const line = coords.map(p => point(p.x,p.y)).join(' ')
  const limit = fixed ? point(0,y(warning))+' '+point(100,y(warning)) :
    coords.map((p,i)=> (i ? point(p.x,y(coords[i-1].warning))+' ' : '')+point(p.x,y(p.warning))).join(' ')
  const image = svgSrc(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 200" preserveAspectRatio="none">
    <defs><linearGradient id="fill" x1="0" x2="0" y1="0" y2="1">
      <stop stop-color="#20868b" stop-opacity=".24"/><stop offset="1" stop-color="#20868b" stop-opacity=".016"/>
    </linearGradient></defs>
    ${span ? `<polygon points="0,200 ${line} 1000,200" fill="url(#fill)"/>
    <polyline points="${line}" fill="none" stroke="#14747b" stroke-width="3" stroke-linejoin="round"/>`
      : `<circle cx="500" cy="${coords[0].y*2}" r="6" fill="#14747b"/>`}
    <polyline points="${limit}" fill="none" stroke="#db8b31" stroke-width="2" stroke-dasharray="7 6"/>
  </svg>`)
  return {coords, image, ticks, times, warning, fixed}
}
