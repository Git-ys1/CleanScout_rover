// The preview and the exported video use the same pixels. All times are China Standard Time.
export const clock = ms => ms ? new Date(ms+28800000).toISOString().slice(11,19) : '—'
export const date = ms => ms ? new Date(ms+28800000).toISOString().slice(0,10) : ''
const temp = v => Number.isFinite(v) ? v.toFixed(1)+' ℃' : '—'
const teal = '#00796e', ink = '#142f42', gray = '#526b7a', orange = '#b6421b'
const font = '"Microsoft YaHei", "PingFang SC", sans-serif'

export function draw(ctx, {mode, thermal, image, patrol, first, last, answer, connected, history, crossing}) {
  function box(x,y,w,h,fill,r=20) {
    ctx.fillStyle = fill
    ctx.beginPath()
    ctx.roundRect(x,y,w,h,r)
    ctx.fill()
  }
  function text(value,x,y,size,color=ink,bold=false,align='left',width=1180) {
    ctx.font = (bold ? 'bold ' : '') + size + 'px ' + font
    ctx.fillStyle = color
    ctx.textAlign = align
    ctx.textBaseline = 'middle'
    ctx.fillText(value,x,y,width)
  }
  const round = patrol?.round
  const bActive = round && !round.ended && round.point===2
  const a = mode==='A'
  const reading = thermal && a ? thermal : null
  const danger = reading?.level==='danger'
  const warn = reading?.level==='warning'
  const color = warn || danger ? orange : teal
  const id = round ? '第 '+round.id+' 轮   /   '+date(round.started) : '等待巡检'
  box(0,0,1280,720,'#edf3f5',0)
  box(0,0,1280,108,'#113346',0)
  box(38,26,56,56,'#b0eee1',13)
  text(mode,66,54,33,'#103c43',true,'center')
  text(a ? '温度监测与现场预警' : '巡检测温记录交接',116,55,38,'white',true)
  text(id,1240,55,25,'#d1eaef',false,'right')
  const point = a && !bActive ? (round?.ended ? '本轮已结束' : round?.point ? round.point+' 号测点' : '未标记测点') : 'B 点  ·  2 号测点'
  if (a) {
    box(36,137,602,496,'white')
    if (reading && image) {
      ctx.drawImage(image,0,0,640,480,53,154,568,426)
    } else {
      box(53,154,568,426,'#e1ebef',8)
      text(reading ? '正在加载热像' : '暂无实时画面',337,367,28,gray,false,'center')
    }
    text('MLX90640    /    热成像',55,605,21,gray)
    text(clock(reading?.capturedAtMs),618,605,23,ink,true,'right')
    box(661,137,583,496,'white')
    text(point,692,191,30,ink,true)
    box(1032,163,182,52,warn || danger?'#ffebe2':'#e3f6f1',26)
    const status = !reading ? '数据中断' : danger ? '高温风险' : warn ?
      reading.maxC<reading.warningC ? '预警保持' : '测试预警' : '正常'
    text(status,1123,190,25,reading ? color : gray,true,'center')
    text('画面最高温度',692,266,24,gray)
    text(temp(reading?.maxC),687,340,82,color,true)
    text('测试预警线   '+temp(reading?.warningC),694,422,27,ink,true)
    if (reading) {
      const lo=Math.min(reading.warningC-3,...history.map(p=>p.maxC))-1
      const hi=Math.max(reading.warningC+3,...history.map(p=>p.maxC))+1
      const y=v=>588-118*(v-lo)/(hi-lo)
      ctx.save()
      ctx.lineWidth=2
      ctx.strokeStyle='#d06a2c'
      ctx.setLineDash([8,6])
      ctx.beginPath()
      ctx.moveTo(694,y(reading.warningC))
      ctx.lineTo(1210,y(reading.warningC))
      ctx.stroke()
      ctx.setLineDash([])
      ctx.lineWidth=4
      ctx.strokeStyle=color
      let prev
      ctx.beginPath()
      for (const row of history) {
        const x=1210-516*(reading.capturedAtMs-row.capturedAtMs)/60000
        if (prev && row.capturedAtMs-prev<10000) ctx.lineTo(x,y(row.maxC))
        else ctx.moveTo(x,y(row.maxC))
        prev=row.capturedAtMs
      }
      ctx.stroke()
      ctx.fillStyle=color
      ctx.beginPath()
      ctx.arc(1210,y(reading.maxC),6,0,Math.PI*2)
      ctx.fill()
      ctx.restore()
    }
    text('近 60 秒',694,607,18,gray)
    text('现在',1210,607,18,gray,false,'right')
  } else {
    text(point,40,166,33,ink,true)
    const delta=first && last ? Math.round(Number(last.maxC.toFixed(1))*10)-Math.round(Number(first.maxC.toFixed(1))*10) : null
    const change=delta===null ? '等待两次测量' : delta===0 ? '两次读数相同' :
      (delta>0?'升高 ':'降低 ')+temp(Math.abs(delta)/10)
    text(change,1236,166,32,delta>0?orange:teal,true,'right')
    for (const [i,row] of [first,last].entries()) {
      const x=36+i*615
      const hot=row && row.maxC>=row.warning
      const highlight=row && answer?.evidence?.split(',').includes(String(row.id))
      box(x,212,593,206,highlight?'#9ccfc4':'#d5e2e6')
      box(x+3,215,587,200,'white',18)
      text(i?'最近复测':'首次测温',x+32,259,26,gray,true)
      text(clock(row?.captured),x+557,259,27,ink,true,'right')
      text(temp(row?.maxC),x+30,348,65,hot?orange:teal,true)
      text(row ? row.suspect ? '需核验' : hot ? '达到预警线' : '低于预警线' : '等待记录',x+555,350,23,hot?orange:gray,true,'right')
    }
    box(36,445,1208,188,'#12394b')
    text('爱丽丝01   /   最新巡检回答',68,485,23,'#96dfd4',true)
    text(clock(answer?.asked),1208,485,22,'#c0dae2',false,'right')
    const words = answer?.reply || '等待本轮 B 点问答'
    const lines=[]
    let line=''
    ctx.font='bold 31px '+font
    for (const ch of words) {
      if (ctx.measureText(line+ch).width>1120) { lines.push(line); line='' }
      line+=ch
    }
    lines.push(line)
    text(lines[0],68,lines.length>1?541:562,31,'white',true)
    if(lines.length>1) text(lines[1]+(lines.length>2?'…':''),68,588,31,'white',true)
  }
  if(a && crossing) {
    text('本段首次达线    '+clock(crossing.time)+'    '+temp(crossing.max),40,678,25,orange,true)
  } else {
    text('CleanScout    /    实测数据    ·    北京时间',40,678,22,gray)
  }
  const note=!connected?'巡检同步中断，记录可能滞后':a ? '室内测试    /    预警不代表火灾' : '同一轮次    /    按采集时间核对'
  text(note,1238,678,22,connected ? gray : orange,false,'right')
}
