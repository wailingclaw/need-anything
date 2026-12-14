(()=>{
'use strict'
const id=x=>document.getElementById(x),dialog=id('notificationDialog'),list=id('notificationItems')
const tr=(en,es)=>document.documentElement.lang.startsWith('es')?es:en
function el(tag,cls='',text=''){
 const n=document.createElement(tag);n.className=cls;n.textContent=text;return n
}
function btn(text,fn,cls=''){
 const b=el('button',cls,text);b.type='button';b.onclick=fn;return b
}
let api,events=[],tab=0,thread=null,scroll=0,saving=false,expiry,serial=0
const hidden=new Set(),pending=new Map()
const top=el('div','wu-top'),head=el('div','wu-head'),tabs=el('div','wu-tabs'),menu=el('div','wu-menu')
const status=id('notificationStatus'),foot=el('nav','wu-foot'),undo=el('div','wu-undo')
const stack=list.parentElement
stack.prepend(top,head,menu,tabs,undo)
stack.append(foot)
menu.hidden=true
shell()
function back(){
 if(!thread)return dialog.close()
 if(saving)return
 thread=null;serial++;draw();dialog.scrollTop=scroll;api.refresh()
}
async function preferences(){
 const ctx=api
 if(!ctx)return
 try{
   const opt=await ctx.request('notifications/options',{})
   if(!ctx.valid())return
   const quiet=(opt.quiet||'').split('-'),controls=[],panel=el('form','stack')
   panel.append(el('strong','',tr('Quiet hours for push alerts','Silenciar avisos')))
   for(const [i,title] of [tr('From','Desde'),tr('Until','Hasta')].entries()){
     const label=el('label','',title),field=el('input')
     field.type='time';field.value=quiet[i]||'';controls.push(field);label.append(field);panel.append(label)
   }
   const selected={}
   const people=new Map(events.map(x=>[x.actor.id,'@'+x.actor.username]))
   for(const [key,title,choices] of [['people',tr('Mute people','Silenciar personas'),people],['lists',tr('Mute lists','Silenciar listas'),new Map(ctx.lists().map(x=>[x.id,x.name]))]]){
     selected[key]=new Set(opt[key]||[])
     for(const value of selected[key])if(!choices.has(value))choices.set(value,tr('Previously muted','Silenciado antes'))
     if(choices.size)panel.append(el('strong','',title))
     for(const [value,name] of choices){
       const label=el('label'),box=el('input')
       box.type='checkbox';box.checked=selected[key].has(value)
       box.onchange=()=>box.checked?selected[key].add(value):selected[key].delete(value)
       label.append(box,' '+name);panel.append(label)
     }
   }
   const save=btn(tr('Save','Guardar'));save.type='submit'
   const feedback=el('span');feedback.setAttribute('role','status')
   panel.append(feedback,save,btn(tr('Cancel','Cancelar'),()=>draw()))
   panel.onsubmit=async e=>{
     e.preventDefault()
     const [a,b]=controls.map(x=>x.value)
     if((a||b)&&(!a||!b||a===b)){feedback.textContent=tr('Choose both times or clear both.','Elige o borra ambas horas.');return}
     try{
       await ctx.request('notifications/options',{quiet:a?a+'-'+b:'',zone:Intl.DateTimeFormat().resolvedOptions().timeZone,people:[...selected.people],lists:[...selected.lists]})
       if(ctx.valid())draw()
     }catch(e){feedback.textContent=e.message}
   }
   menu.replaceChildren(panel);controls[0].focus()
 }catch(e){if(ctx.valid()){menu.hidden=true;status.textContent=e.message}}
}
function shell(){
 top.replaceChildren(el('strong','','WutNeed?'))
 for(const name of ['openNotifications','openIdentityProfile']){
   const src=id(name),b=btn('',()=>{if(name==='openNotifications')back();else{dialog.close();src.click()}})
   b.setAttribute('aria-label',src.getAttribute('aria-label')||name)
   for(const child of src.children){const clone=child.cloneNode(true);clone.removeAttribute('id');b.append(clone)}
   if(!b.childElementCount)b.textContent=src.textContent
   top.append(b)
 }
 foot.replaceChildren()
 for(const name of ['wnRHomeNav','navLists','navQuickAsk','navQuickRequest','wnRPeopleNav']){
   const src=id(name)
   if(!src)continue
   const b=btn('',()=>{dialog.close();src.click()})
   if(src.querySelector('img'))b.append(src.querySelector('img').cloneNode())
   b.append(src.innerText.trim()||src.getAttribute('aria-label'))
   foot.append(b)
 }
 const arrow=btn('‹',back)
 arrow.setAttribute('aria-label',tr('Back','Volver'))
 const more=btn('⋯',()=>{menu.hidden=!menu.hidden;more.setAttribute('aria-expanded',String(!menu.hidden))})
 more.setAttribute('aria-label',tr('Options','Opciones'))
 head.replaceChildren(arrow,el('h2','',thread?'@'+thread.actor.username:'WutsNew'),more)
 menu.hidden=true
 menu.replaceChildren(btn(tr('Mark all as read','Marcar todo como leído'),()=>{menu.hidden=true;id('readAllNotifications').click()}),
 btn(tr('Notification settings','Ajustes de avisos'),()=>{menu.hidden=true;api?.settings()}),
 ...(!thread?[btn(tr('Quiet hours & muting','Silencio y horarios'),preferences)]:[]),
 btn(tr('Refresh','Actualizar'),()=>api?.refresh()))
}
const active=x=>x.offerStatus==='open'&&Date.parse(x.expiresAt)>Date.now()
const needs=x=>x.pending===true||x.kind==='connection_request'||x.kind==='circle_invitation'||(x.kind==='list_invitation'&&x.listStatus==='pending')||
 (x.kind==='quick_ask_request'&&x.response==='pending'&&active(x))
const ask=x=>x.message?.startsWith('[Quick Request] ')
const original=x=>(x.message||'').replace(/^\[Quick Request\] /,'')
const decline=x=>ask(x)?tr('Maybe next time','Quizás después'):tr('I’m good','Estoy bien')
function relative(time){
 const mins=Math.max(0,Math.floor((Date.now()-Date.parse(time))/60000))
 return mins<1?tr('now','ahora'):mins<60?mins+'m':mins<1440?Math.floor(mins/60)+'h':Math.floor(mins/1440)+'d'
}
function dismiss(x){
 if(pending.has(x.id))return
 const ctx=api
 hidden.add(x.id)
 const revert=()=>{clearTimeout(pending.get(x.id));pending.delete(x.id);hidden.delete(x.id);undo.replaceChildren();if(ctx.valid())draw()}
 pending.set(x.id,setTimeout(async()=>{
   pending.delete(x.id);undo.replaceChildren()
   if(!ctx.valid())return
   try{await ctx.request('notifications/dismiss',{notificationId:x.id});if(ctx.valid())ctx.refresh()}
   catch(e){if(ctx.valid()){revert();status.textContent=e.message}}
 },5500))
 undo.replaceChildren(tr('Dismissed','Oculto'),btn(tr('Undo','Deshacer'),revert))
 draw()
}
function row(x){
 const card=api.card(x),copy=card.querySelector('.notification-person>div:nth-child(2)')
 card.classList.add('wu-row')
 const time=copy.querySelector('small')
 time.textContent=relative(x.createdAt);time.setAttribute('aria-label',(x.readAt?'':tr('Unread ','Sin leer '))+new Date(x.createdAt).toLocaleString())
 copy.querySelector('strong').textContent='@'+x.actor.username
 const remove=card.querySelector('.wn-inbox-menu-actions button:last-child')
 if(remove){
   if(needs(x)){remove.remove();const actions=card.querySelector('.wn-inbox-menu-actions');if(!actions.children.length)actions.parentNode.remove()}
   else remove.replaceWith(btn(tr('Dismiss','Ocultar'),()=>dismiss(x)))
 }
 if(x.kind==='circle_accepted'&&x.circleId)card.append(btn(tr('View group','Ver grupo'),()=>api.group(x).catch(e=>status.textContent=e.message)))
 if(x.listId){
   const title={changes:tr(x.edits+' list changes','Cambios en lista ('+x.edits+')'),start:tr('Shopping started','Compra iniciada'),done:tr('Shopping finished','Compra terminada'),lastCall:tr('Last Call','Última llamada')}[x.kind]
   if(title)copy.querySelector('p').textContent=title+' · '+x.listName
   const visit=decision=>api.visit(x,decision).catch(e=>{status.textContent=e.message})
   const actions=el('div','notification-actions')
   if(x.pending)actions.append(btn(tr('Add items','Agregar artículos'),()=>visit('adding')),btn(tr('I’m good','Estoy bien'),()=>visit('good')))
   else actions.append(btn(tr('Open list','Abrir lista'),()=>visit()))
   card.append(actions)
 }
 if(x.quickAskRecipientId){
   const message=x.latest||x.responseText||(x.response==='no'?decline(x):original(x))
   const open=btn(message||tr('View exchange','Ver conversación'),()=>openThread(x),'wu-link')
   copy.querySelector('p').replaceWith(open)
   const actions=card.querySelector('.notification-actions')
   if(actions)actions.replaceChildren()
   if(needs(x)&&actions){
     actions.append(btn(ask(x)?tr('I got you','Yo me encargo'):tr('Reply','Responder'),()=>ask(x)?respond(x,'yes',tr('I got you','Yo me encargo')):openThread(x),'wu-primary'),btn(decline(x),()=>respond(x,'no','')))
   }else if(x.response==='pending'||!active(x))copy.append(el('small','',x.offerStatus==='completed'?tr('Completed','Completada'):tr('Closed','Cerrada')))
 }
 return card
}
function draw(){
 if(!api?.valid()||thread)return
 const y=dialog.scrollTop
 shell();tabs.hidden=false;list.replaceChildren()
 const all=events.filter(x=>!hidden.has(x.id)),count=all.filter(needs).length
 tabs.replaceChildren(...[tr('All','Todo'),tr('Needs You','Pendiente')+(count?'  '+count:''),tr('Activity','Actividad')].map((name,i)=>{
   const b=btn(name,()=>{tab=i;dialog.scrollTop=0;draw();tabs.children[i].focus()});b.setAttribute('aria-pressed',String(tab===i));return b
 }))
 const visible=all.filter(x=>!tab||needs(x)===(tab===1))
 for(const x of visible)list.append(row(x))
 if(!visible.length){
   const empty=el('div','wu-empty')
   if(tab!==2){
     const art=el('img');art.src='/assets/wutsnew-crossed.svg';art.alt='';art.style.pointerEvents='none'
     empty.append(art,el('strong','',tr('You’re all caught up.','Estás al día.')),el('p','',tr('Enjoy the quiet.','Disfruta la calma.')))
   }else empty.textContent=tr('No activity yet.','Aún no hay actividad.')
   list.append(empty)
 }
 dialog.scrollTop=y
 clearTimeout(expiry)
 const times=all.filter(active).map(x=>Date.parse(x.expiresAt)-Date.now())
 if(times.length)expiry=setTimeout(()=>thread?loadMessages():draw(),Math.min(2147483647,Math.max(100,Math.min(...times)+100)))
}
async function respond(x,decision,responseText){
 if(saving||!needs(x)||!api?.valid())return
 saving=true
 const ctx=api
 try{
   await ctx.request('quick-ask/respond',{recipientId:x.quickAskRecipientId,decision,responseText})
   if(!ctx.valid())return
   x.response=decision;x.responseText=responseText;x.readAt=true
   thread=null;serial++;draw();status.textContent=tr('Response sent','Respuesta enviada')
   setTimeout(()=>{if(ctx.valid()&&!thread)ctx.refresh()},1000)
 }catch(e){if(ctx.valid())status.textContent=e.message+' '+tr('Try again.','Inténtalo de nuevo.')}
 finally{saving=false}
}
const history=el('div','wu-history'),form=el('form','wu-composer'),input=el('textarea')
input.maxLength=1000;input.rows=1
const send=btn('↑',null,'wu-primary');send.type='submit';form.append(input,send)
let retry=null
async function loadMessages(payload={}){
 const x=thread,version=++serial
 if(!x)return
 try{
   const data=await api.request('quick-ask/thread',{recipientId:x.quickAskRecipientId,...payload})
   if(version!==serial||!api.valid())return
   const bottom=dialog.scrollHeight-dialog.scrollTop-dialog.clientHeight<90
   if(!x.readAt){x.readAt=true;const badge=top.querySelector('button span');if(badge&&Number(badge.textContent)>0){badge.textContent=Number(badge.textContent)-1;badge.hidden=badge.textContent==='0'}}
   const mine=x.kind==='quick_ask_response'
   const bubble=(v,own)=>el('p',own?'wu-mine':'wu-theirs',v)
   const parts=[bubble(original(x),mine)]
   if(x.responseText||x.response==='no')parts.push(bubble(x.responseText||decline(x),!mine))
   for(const m of data.messages)parts.push(bubble(m.body,m.mine))
   history.replaceChildren(...parts)
   form.hidden=!data.active&&!(data.pending&&needs(x))
   if(payload.body){retry=null;input.value=''}
   status.textContent=''
   if(bottom||payload.body)dialog.scrollTop=dialog.scrollHeight
 }catch(e){if(version===serial&&api.valid()){status.textContent=e.message;form.hidden=!payload.body&&!needs(x);if([401,403,404,409].includes(e.status)){form.hidden=true;if(e.status!==409)history.replaceChildren()}}}
}
function openThread(x){
 scroll=dialog.scrollTop;thread=x;retry=null;input.value='';menu.hidden=true
 input.placeholder=tr('Reply…','Responder…');input.setAttribute('aria-label',input.placeholder);send.setAttribute('aria-label',tr('Send','Enviar'))
 shell();tabs.hidden=true;history.replaceChildren(el('p','wu-theirs',original(x)));list.replaceChildren(history,form)
 form.hidden=!needs(x);dialog.scrollTop=0;loadMessages()
}
form.onsubmit=async e=>{
 e.preventDefault()
 const body=input.value.trim()
 if(!thread||saving||!body)return
 if(needs(thread)){input.readOnly=true;try{await respond(thread,'yes',body)}finally{input.readOnly=false}return}
 if(retry?.body!==body)retry={body,clientId:crypto.randomUUID()}
 saving=true;input.readOnly=true
 try{await loadMessages(retry)}finally{saving=false;input.readOnly=false}
}
setInterval(()=>{if(thread&&!saving&&api?.valid()&&!document.hidden&&dialog.dataset.naView==='inbox')loadMessages()},10000)
dialog.addEventListener('close',()=>{
 serial++;thread=null;tab=0;api=null;events=[];input.value='';history.replaceChildren();menu.replaceChildren();shell();undo.replaceChildren();clearTimeout(expiry)
 pending.forEach(clearTimeout);pending.clear();hidden.clear()
})
window.wuts={paused:()=>!!thread||saving||!menu.hidden||!!list.querySelector('details[open]'),
 render(rows,ctx){api=ctx;events=rows.sort((a,b)=>Date.parse(b.createdAt)-Date.parse(a.createdAt));draw()}}
})()
