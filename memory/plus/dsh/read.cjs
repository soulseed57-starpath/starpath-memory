/* DSH v4: one or more independent Zstandard frames per file. Never emit tool
   arguments, reasoning, system messages, automatic summaries or attachments. */
const fs = require('node:fs'), z = require('node:zlib');
// Reject other workspaces at the header before extracting message bodies.
const pathApi = require('node:path');
const canonical = p => pathApi.toNamespacedPath(pathApi.resolve(p)).toLowerCase();
const project = process.argv[2] && canonical(process.argv[2]);
const magic = Buffer.from('28b52ffd', 'hex');
function read(path) {
  const raw = fs.readFileSync(path);
  let header, rows = [];
  for (let i=0; i<raw.length;) {
    if (!raw.subarray(i,i+4).equals(magic)) throw Error('format');
    let j=raw.indexOf(magic,i+4), decoded;
    for (;;) {
      try {
        decoded=z.zstdDecompressSync(raw.subarray(i,j<0?raw.length:j),{maxOutputLength:64*1024*1024});
        if (!decoded.length) throw Error('incomplete');
        break;
      } catch(err) {
        if(j<0) throw err;
        j=raw.indexOf(magic,j+4);
      }
    }
    for(const line of decoded.toString().split('\n')) {
      if (!line.trim()) continue;
      const e=JSON.parse(line);
      if (!header) {
        if(e.type!=='session'||!e.id||!e.cwd) throw Error('header');
        if(e.delegationDepth||e.origin==='subagent') return {skip:true};
        if (project && canonical(e.cwd)!==project) return {skip:true};
        header={id:e.id,cwd:e.cwd};
        continue;
      }
      if(!['user/message','assistant/message'].includes(e.type)) continue;
      const user=e.type==='user/message', m=user?e.data:e.data.message;
      if(user && m.source?.kind!=='user') continue;
      if(!Array.isArray(m.content)||!Number.isSafeInteger(e.seq)) throw Error('shape');
      const text=m.content.filter(x=>x.type==='text').map(x=>x.text).join('\n').trim();
      if(!text)continue;
      const phase=user?'user':m.content.some(x=>x.type==='tool-call')?'commentary':'final_answer';
      rows.push([e.seq,new Date(e.time).toISOString(),phase,text]);
    }
    if(j<0)break;
    i=j;
  }
  if(!header)throw Error('empty');
  return {header,rows};
}
for(const path of JSON.parse(fs.readFileSync(0,'utf8'))) {
  try { console.log(JSON.stringify(read(path))); }
  catch { console.log('{"error":true}'); }
}

