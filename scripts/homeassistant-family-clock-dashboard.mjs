import fs from 'fs';
const token=fs.readFileSync('/home/nic/.local/share/devin/homeassistant-mcp-token','utf8').trim();
const ws=new WebSocket('wss://homeassistant.paynepride.com/api/websocket');
let id=0,pending=new Map();const call=(type,extra={})=>new Promise((res,rej)=>{const mid=++id;pending.set(mid,{res,rej});ws.send(JSON.stringify({id:mid,type,...extra}));setTimeout(()=>rej(new Error('timeout '+type)),8000)});
function clockSvg(){
 const cats=[
  ['HOME',300,86,'#7bc47f'],['SCHOOL',435,142,'#64b5f6'],['ACTIVITY',474,300,'#ba68c8'],
  ['WORK',435,458,'#90caf9'],['OLIVET',300,514,'#4db6ac'],['AWAY',165,458,'#ffb74d'],
  ['ERRANDS',126,300,'#ff8a65'],['MORTAL PERIL',155,195,'#b0bec5']];
 let ticks='';for(let i=0;i<60;i++){const a=i*6*Math.PI/180,r1=i%5?274:264,r2=282,x1=300+r1*Math.sin(a),y1=300-r1*Math.cos(a),x2=300+r2*Math.sin(a),y2=300-r2*Math.cos(a);ticks+=`<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${i%5?'#6f7f92':'#d7c49a'}" stroke-width="${i%5?2:4}"/>`}
 const labels=cats.map(([t,x,y,c])=>{
  if(t==='MORTAL PERIL') return `<text x="${x}" y="${y}" text-anchor="middle" dominant-baseline="middle" fill="${c}" font-family="sans-serif" font-size="15" font-weight="700" letter-spacing="2"><tspan x="${x}" dy="-8">MORTAL</tspan><tspan x="${x}" dy="18">PERIL</tspan></text>`;
  return `<text x="${x}" y="${y}" text-anchor="middle" dominant-baseline="middle" fill="${c}" font-family="sans-serif" font-size="22" font-weight="700" letter-spacing="2">${t}</text>`;
 }).join('');
 const svg=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600"><defs><radialGradient id="bg" cx="50%" cy="45%" r="65%"><stop offset="0%" stop-color="#344155"/><stop offset="72%" stop-color="#182230"/><stop offset="100%" stop-color="#0b1119"/></radialGradient></defs><circle cx="300" cy="300" r="294" fill="url(#bg)" stroke="#b08d57" stroke-width="12"/><circle cx="300" cy="300" r="254" fill="none" stroke="#34495e" stroke-width="2" stroke-dasharray="4 8"/>${ticks}${labels}<circle cx="300" cy="300" r="8" fill="#d7c49a"/><text x="300" y="342" text-anchor="middle" fill="#d7c49a" font-family="serif" font-size="24" font-style="italic">Family Clock</text></svg>`;
 return 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
}
const people=[
 {key:'nicholas',label:'N',display_entity:'input_text.family_nicholas_name',entity:'input_select.family_nicholas_location',dx:-11,dy:-6,color:'#2e7d32'},
 {key:'kassia',label:'K',display_entity:'input_text.family_kassia_name',entity:'input_select.family_kassia_location',dx:11,dy:-6,color:'#6a1b9a'},
 {key:'child1',label:'K1',display_entity:'input_text.family_child_one_name',entity:'input_select.family_child_one_location',dx:-11,dy:8,color:'#0277bd'},
 {key:'child2',label:'K2',display_entity:'input_text.family_child_two_name',entity:'input_select.family_child_two_location',dx:11,dy:8,color:'#ef6c00'},
];
const locations=[
 {states:['Home'],x:50,y:19},
 {states:['School','Daycare'],x:73,y:29},
 {states:['Activity','Work'],x:76,y:50},
 {states:['Olivet'],x:50,y:81},
 {states:['Away','Errands','With Family'],x:24,y:68},
  {states:['Mortal Peril'],x:20,y:52},
];
const elements=[];
for(const loc of locations){for(const p of people){for(const st of loc.states){elements.push({
 type:'conditional',
 conditions:[{entity:p.entity,state:st}],
 elements:[{type:'state-label',entity:p.display_entity,prefix:'',tap_action:{action:'more-info'},style:{
   top:`calc(${loc.y+p.dy}% - 0px)`,left:`calc(${loc.x+p.dx}% - 0px)`,transform:'translate(-50%,-50%)',
   color:'white',background:p.color,'border-radius':'999px',padding:'3px 6px','font-size':'11px','font-weight':'700',
   'box-shadow':'0 1px 6px rgba(0,0,0,.55)','white-space':'nowrap'
 }}]
});}}}
const intro=`**Categorical whereabouts** — the clock shows *where someone is meant to be*, not exact GPS. Adult hands mirror their phone locations automatically. Kid hands can be manual or driven by the school schedule controls below.`;
const config={title:'Family Clock',views:[{title:'Clock',path:'clock',icon:'mdi:clock-outline',cards:[
 {type:'markdown',content:intro},
 {type:'picture-elements',image:clockSvg(),elements},
 {type:'entities',title:'Family names and manual kid clock hands',show_header_toggle:false,entities:['input_text.family_nicholas_name','input_text.family_kassia_name','input_text.family_child_one_name','input_select.family_child_one_location','input_text.family_child_two_name','input_select.family_child_two_location']},
 {type:'entities',title:'Kid school schedule',show_header_toggle:false,entities:['input_boolean.family_child_one_schedule_enabled','input_datetime.family_child_one_school_start','input_datetime.family_child_one_school_end','input_boolean.family_child_two_schedule_enabled','input_datetime.family_child_two_school_start','input_datetime.family_child_two_school_end']},
 {type:'entities',title:'Phone tracking health',show_header_toggle:false,entities:['person.nicholas','device_tracker.nic_pixel_6','sensor.nic_pixel_6_battery_level','person.kassia','device_tracker.kassia_pixel_5_2','sensor.kassia_pixel_5_battery_level']},
 {type:'entities',title:'Clock automation health',show_header_toggle:false,entities:[{entity:'automation.family_clock_mirror_nicholas_phone_location',secondary_info:'last-triggered'},{entity:'automation.family_clock_mirror_kassia_phone_location',secondary_info:'last-triggered'},{entity:'automation.family_clock_child_one_school_schedule',secondary_info:'last-triggered'},{entity:'automation.family_clock_child_two_school_schedule',secondary_info:'last-triggered'}]}
]}]};
ws.onmessage=async ev=>{const m=JSON.parse(ev.data);if(m.type==='auth_required')ws.send(JSON.stringify({type:'auth',access_token:token}));else if(m.type==='auth_ok'){const r=await call('lovelace/config/save',{url_path:'family-clock',config});console.log(JSON.stringify({success:r.success,error:r.error},null,2));ws.close();if(!r.success)process.exit(1)}else if(m.id&&pending.has(m.id)){pending.get(m.id).res(m);pending.delete(m.id)}};
ws.onerror=()=>{console.error('websocket error');process.exit(1)};
