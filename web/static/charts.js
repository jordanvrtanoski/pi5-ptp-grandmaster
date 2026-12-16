"use strict";
const NS="http://www.w3.org/2000/svg";
function sv(t,a,txt){const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(txt!=null)e.textContent=txt;return e}
function tip(ev,lines){const t=document.getElementById("tip");if(!lines){t.hidden=true;return}
 t.replaceChildren(...lines.map((l,i)=>{const e=document.createElement(i?"span":"b");e.textContent=l;if(i){e.className="muted";e.style.display="block"}return e}));
 t.hidden=false;const w=t.offsetWidth,h=t.offsetHeight;t.style.left=Math.min(innerWidth-w-8,ev.clientX+14)+"px";t.style.top=Math.max(8,ev.clientY-h-12)+"px"}
function niceTicks(a,b,n){const r=(b-a)/n,p=10**Math.floor(Math.log10(r)),m=r/p,s=p*(m>5?10:m>2?5:m>1?2:1),o=[];for(let v=Math.ceil(a/s)*s;v<=b+s*1e-6;v+=s)o.push(Math.abs(v)<s*1e-6?0:v);return o}
const clock=(t,sec)=>new Date(t*1000).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",...(sec?{second:"2-digit"}:{})});
/* rows: [time, value, min, max]; opt: t0,t1,unit,fmt,min span,zero,marks,label */
function lineChart(el,rows,o){
 const W=Math.max(280,el.clientWidth),H=o.h||200,L=58,R=12,T=o.marks&&o.marks.length?22:8,B=24;
 let lo=Infinity,hi=-Infinity;for(const r of rows)if(r[1]!=null){lo=Math.min(lo,r[2]??r[1]);hi=Math.max(hi,r[3]??r[1])}
 if(lo===Infinity){const p=document.createElement("p");p.className="muted";p.textContent="No data yet.";el.replaceChildren(p);return}
 if(o.zero){const m=Math.max(Math.abs(lo),Math.abs(hi),o.span/2);lo=-m*1.08;hi=m*1.08}else{const c=(lo+hi)/2,s=Math.max(hi-lo,o.span)*.56;lo=c-s;hi=c+s}
 const x=t=>L+(t-o.t0)/(o.t1-o.t0)*(W-L-R),y=v=>T+(hi-v)/(hi-lo)*(H-T-B),s=sv("svg",{viewBox:`0 0 ${W} ${H}`,height:H,role:"img","aria-label":o.label,tabindex:0});
 let lastLabel=-99;for(const m of o.marks||[]){const a=Math.max(L,x(m.a)),b=Math.min(W-R,x(m.b));if(b<=L||a>=W-R)continue;s.append(sv("rect",{x:a,y:T,width:Math.max(1,b-a),height:H-T-B,fill:"var(--mark)"}),sv("line",{x1:a,x2:a,y1:T-4,y2:H-B,stroke:"var(--axis)"}));
  const w=m.label.length*6.6+6;if(a>lastLabel&&a+w<W){s.append(sv("text",{x:a+3,y:14},m.label));lastLabel=a+w}}
 for(const v of niceTicks(lo,hi,4)){s.append(sv("line",{x1:L,x2:W-R,y1:y(v),y2:y(v),stroke:v===0&&o.zero?"var(--axis)":"var(--grid)"}),sv("text",{x:L-8,y:y(v)+4,"text-anchor":"end"},o.fmt(v)))}
 const span=o.t1-o.t0,st=[60,120,300,600,900,1800,3600,7200,10800,14400,21600].find(q=>span/q<=W/95)||21600,tz=new Date(o.t0*1000).getTimezoneOffset()*60;
 for(let t=Math.ceil((o.t0-tz)/st)*st+tz;t<=o.t1;t+=st){const p=x(t);if(p>L+14&&p<W-R-14)s.append(sv("text",{x:p,y:H-6,"text-anchor":"middle"},clock(t)))}
 const n=Math.max(1,Math.ceil(rows.length/((W-L-R)/1.5)));let d="",up="",band=[],prev=null;
 for(let i=0;i<rows.length;i+=n){const g=rows.slice(i,i+n).filter(r=>r[1]!=null);if(!g.length){prev=null;continue}
  const t=g[g.length>>1][0],a=Math.min(...g.map(r=>r[2]??r[1])),b=Math.max(...g.map(r=>r[3]??r[1])),v=g.reduce((q,r)=>q+r[1],0)/g.length,gap=prev==null||t-prev>o.gap*n;
  if(a!==b)band.push(`M${x(t).toFixed(1)} ${y(a).toFixed(1)}V${y(b).toFixed(1)}`);d+=`${gap?"M":"L"}${x(t).toFixed(1)} ${y(v).toFixed(1)}`;prev=t}
 if(band.length)s.append(sv("path",{d:band.join(""),stroke:"var(--s1)","stroke-opacity":.3,"stroke-width":Math.max(1.5,(W-L-R)/(rows.length/n)*.7).toFixed(1),fill:"none"}));
 s.append(sv("path",{d,stroke:"var(--s1)","stroke-width":2,"stroke-linejoin":"round","stroke-linecap":"round",fill:"none"}));
 const c=sv("line",{y1:T,y2:H-B,stroke:"var(--axis)",visibility:"hidden"}),dot=sv("circle",{r:4,fill:"var(--s1)",stroke:"var(--surface)","stroke-width":2,visibility:"hidden"});s.append(c,dot);
 const pts=rows.filter(r=>r[1]!=null);let cur=pts.length-1;
 const show=(i,ev)=>{cur=i;const r=pts[i],m=(o.marks||[]).find(k=>k.a<=r[0]&&r[0]<k.b);c.setAttribute("x1",x(r[0]));c.setAttribute("x2",x(r[0]));dot.setAttribute("cx",x(r[0]));dot.setAttribute("cy",y(r[1]));c.setAttribute("visibility","visible");dot.setAttribute("visibility","visible");
  tip(ev,[o.fmt(r[1])+" "+o.unit,...(r[2]!=null?[`from ${o.fmt(r[2])} to ${o.fmt(r[3])} ${o.unit}`]:[]),clock(r[0],1),...(m?["Scenario: "+m.label]:[])])};
 const hide=()=>{c.setAttribute("visibility","hidden");dot.setAttribute("visibility","hidden");tip(null,null);el.dataset.hold=""};
 s.addEventListener("pointermove",ev=>{const b=s.getBoundingClientRect(),t=o.t0+((ev.clientX-b.left)/b.width*W-L)/(W-L-R)*(o.t1-o.t0);let a=0,z=pts.length-1;while(z-a>1){const m=a+z>>1;pts[m][0]<t?a=m:z=m}el.dataset.hold="1";show(Math.abs(pts[a][0]-t)<Math.abs(pts[z][0]-t)?a:z,ev)});
 s.addEventListener("pointerleave",hide);s.addEventListener("blur",hide);
 s.addEventListener("keydown",ev=>{if(ev.key!=="ArrowLeft"&&ev.key!=="ArrowRight")return;ev.preventDefault();el.dataset.hold="1";const i=Math.max(0,Math.min(pts.length-1,cur+(ev.key==="ArrowLeft"?-1:1))),b=s.getBoundingClientRect();show(i,{clientX:b.left+x(pts[i][0])/W*b.width,clientY:b.top+30})});
 el.replaceChildren(s)}
function skyPlot(el,sats){const S=280,C=S/2,R=112,s=sv("svg",{viewBox:`0 0 ${S} ${S}`,role:"img","aria-label":"Sky view: satellites by direction and height. The table beside it lists the same data."});
 for(const e of [0,30,60])s.append(sv("circle",{cx:C,cy:C,r:R*(90-e)/90,fill:"none",stroke:e?"var(--grid)":"var(--axis)"}));
 s.append(sv("line",{x1:C-R,x2:C+R,y1:C,y2:C,stroke:"var(--grid)"}),sv("line",{y1:C-R,y2:C+R,x1:C,x2:C,stroke:"var(--grid)"}));
 for(const [t,a,b] of [["N",C,C-R-8],["S",C,C+R+18],["E",C+R+12,C+4],["W",C-R-12,C+4]])s.append(sv("text",{x:a,y:b,"text-anchor":"middle"},t));
 for(const q of sats){if(q.el==null||q.az==null||q.el<0||(!q.ss&&!q.used&&q.sys!=="GPS"))continue;const r=R*(90-q.el)/90,a=q.az*Math.PI/180,x=C+r*Math.sin(a),y=C-r*Math.cos(a),g=sv("g",{});
  g.append(sv("circle",{cx:x,cy:y,r:14,fill:"transparent"}),sv("circle",{cx:x,cy:y,r:6,fill:q.used?"var(--s1)":"var(--surface)",stroke:q.used?"var(--surface)":"var(--axis)","stroke-width":2}),sv("text",{x:x+(x>C+R-20?-9:9),y:y+4,"text-anchor":x>C+R-20?"end":"start"},q.id));
  g.addEventListener("pointermove",ev=>tip(ev,[q.ss?q.ss+" dBHz":"No signal",`${q.sys} ${q.id}${q.used?", in use":""}`,`${Math.round(q.el)}° high, direction ${Math.round(q.az)}°`]));g.addEventListener("pointerleave",()=>tip(null,null));s.append(g)}
 el.replaceChildren(s)}
