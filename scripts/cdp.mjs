// usage: node cdp.mjs <url> <outprefix> [waitMs]
import fs from 'fs'
const [url,out,wait='7000']=process.argv.slice(2)
const t=await (await fetch('http://localhost:9222/json/new?'+encodeURIComponent(url),{method:'PUT'})).json()
const ws=new WebSocket(t.webSocketDebuggerUrl);await new Promise(r=>ws.onopen=r)
let id=0;const p=new Map();const reqs=[]
ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&p.has(m.id)){p.get(m.id)(m.result??m.error);p.delete(m.id)}
 if(m.method==='Network.responseReceived'){const r=m.params.response;if(['XHR','Fetch','Document'].includes(m.params.type))reqs.push([m.params.requestId,m.params.type,r.status,r.url])}}
const send=(method,params={})=>new Promise(r=>{const i=++id;p.set(i,r);ws.send(JSON.stringify({id:i,method,params}))})
await send('Network.enable');await send('Page.enable');await send('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false})
await send('Page.reload');await new Promise(r=>setTimeout(r,+wait))
const ev=async x=>(await send('Runtime.evaluate',{expression:x,returnByValue:true,awaitPromise:true})).result?.value
fs.writeFileSync(out+'.txt',await ev('location.href+"\\n"+document.title+"\\n"+document.body.innerText')??'')
fs.writeFileSync(out+'.links.txt',await ev('[...new Set([...document.querySelectorAll("a[href]")].map(a=>a.href+" | "+a.innerText.replace(/\\s+/g," ").slice(0,80)))].join("\\n")')??'')
const h=Math.min(await ev('document.documentElement.scrollHeight'),12000)
const s=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width:1440,height:h,scale:0.6}})
if(s.data)fs.writeFileSync(out+'.png',Buffer.from(s.data,'base64'))
fs.writeFileSync(out+'.reqs.json',JSON.stringify(reqs,null,1))
await fetch('http://localhost:9222/json/close/'+t.id);ws.close()
