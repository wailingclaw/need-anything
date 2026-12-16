(()=>{
'use strict'
const id=x=>document.getElementById(x),dialog=id('notificationDialog'),list=id('notificationItems')
const easy=()=>document.documentElement.hasAttribute('data-wn-easy')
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
   if(!src||(easy()&&name!=='wnRHomeNav'&&name!=='navLists'))continue
   const b=btn('',()=>{dialog.close();src.click()})
   if(src.querySelector('img'))b.append(src.querySelector('img').cloneNode())
   b.append(src.innerText.trim()||src.getAttribute('aria-label'))
   foot.append(b)
 }
 const arrow=btn('‹',back)
 arrow.setAttribute('aria-label',tr('Back','Volver'))
 const more=btn('⋯',()=>{menu.hidden=!menu.hidden;more.setAttribute('aria-expanded',String(!menu.hidden))})
 more.setAttribute('aria-label',tr('Options','Opciones'))
 head.replaceChildren(arrow,el('h2','',thread?'@'+thread.actor.username:easy()?tr('Inbox','Avisos'):'WutsNew'),more)
 menu.hidden=true
 menu.replaceChildren(btn(tr('Mark all as read','Marcar todo como leído'),()=>{menu.hidden=true;id('readAllNotifications').click()}),
 btn(tr('Notification settings','Ajustes de avisos'),()=>{menu.hidden=true;api?.settings()}),
 ...(!thread?[btn(tr('Quiet hours & muting','Silencio y horarios'),preferences)]:[]),
 btn(tr('Refresh','Actualizar'),()=>tab===2?loadSent():api?.refresh()))
}
const active=x=>x.offerStatus==='open'&&Date.parse(x.expiresAt)>Date.now()
const needs=x=>x.kind==='quick_ask_request'?x.response==='pending'&&active(x):x.pending===true||x.kind==='connection_request'||x.kind==='circle_invitation'||(x.kind==='list_invitation'&&x.listStatus==='pending')
const replyText=x=>ask(x)&&['I can help!','I got you'].includes(x.responseText)?tr(x.responseText,'Yo me encargo'):x.responseText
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
let waitingOnly=false,sent=[],sentNext=null,sentLoading=false,sentError=false,sentGeneration=0
const outgoing=x=>x.kind==='quick_ask_response'
const when=x=>new Date(x.expiresAt).toLocaleString(document.documentElement.lang||'en',{weekday:'short',hour:'numeric',minute:'2-digit'})
function context(x,parts=false){
 const body=original(x)
 const title=ask(x)?(outgoing(x)?tr('You asked','Pediste'):tr('Quick Ask','Pide algo')):(outgoing(x)?tr('You offered','Ofreciste'):tr('Quick Offer','Oferta rápida'))
 const reply=x.latest||replyText(x)||(x.response==='no'?decline(x):'')
 const state=x.offerStatus==='completed'?tr('Completed','Completada'):x.offerStatus==='canceled'?tr('Canceled','Cancelada')
   :x.offerStatus==='expired'||(x.offerStatus==='open'&&Date.parse(x.expiresAt)<=Date.now())?(x.response==='yes'?tr('Replies closed','Respuestas cerradas'):tr('Expired','Vencida'))
   :!active(x)?tr('Closed','Cerrada'):x.response==='pending'?tr('Waiting','Pendiente'):x.response==='no'?tr('Declined','Rechazada'):tr('Replied','Respondida')
 const yourTurn=easy()&&!outgoing(x)&&x.response==='pending'&&active(x)
 const heading=yourTurn&&ask(x)?tr('Can you help with this?','¿Puedes ayudar con esto?')+'\n'+body:title+' · '+body
 const timing=yourTurn?tr('Reply by ','Responde antes de ')+when(x):state+(active(x)?' · '+tr('Ends ','Termina ')+when(x):'')
 const picked=x.pickupConfirmed?(ask(x)===outgoing(x)?'@'+x.actor.username+tr(' confirmed pickup',' confirmó la recogida'):tr('You confirmed pickup','Confirmaste la recogida')):''
 const lines=[heading,reply,picked?picked+' · '+timing:timing]
 return parts?lines:lines.filter(Boolean).join('\n')
}
function pickupControls(x,host,inside=false){
 const text=outgoing(x)&&!ask(x)?x.responseText:!outgoing(x)&&ask(x)?original(x):''
 if(!text||x.response!=='yes')return
 if(x.pickupConfirmed){host.append(el('span','wu-checkout',tr('Pickup confirmed ✓','Recogida confirmada ✓')));return}
 const record=api.pickupLink(x)
 if(record){
   const status=record.done?tr('Checked off','Marcado'):tr('On list','En la lista')
   host.append(btn(status+(record.name?' · '+record.name:'')+' ›',()=>api.openPickup(x),'wu-primary'))
   if(record.shared){
     host.append(el('span','wu-checkout',tr('Pickup sent to @','Aviso enviado a @')+x.actor.username+' ✓'))
   }else if(record.done&&(!active(x)||x.canSend===false)){
     host.append(el('span','wu-checkout',tr('Checked off on your list. Conversation closed. No pickup message sent.','Marcado en tu lista. Conversación cerrada. No se envió aviso.')))
   }else if(record.done&&active(x)&&x.canSend!==false&&api.pickupSendButton){
     const ctx=api
     const valid=()=>ctx.valid()&&active(x)&&(!inside||thread===x)
     const note=ctx.pickupSendButton(x,record,()=>valid()&&!saving,()=>{
       if(thread===x)loadMessages()
       else if(!thread)draw()
     })
     note.classList.add('wu-primary')
     host.append(note)
   }
 }else host.append(btn(tr('Add to list','Añadir a la lista'),()=>api.addPickup(x,text,()=>{
   if(api?.valid()){if(thread)loadMessages();else draw()}
 }),'wu-primary'))
}
function statusNode(message){status.textContent=message}
async function loadSent(offset=0){
 const ctx=api,gen=++sentGeneration
 if(!ctx?.valid())return
 sentLoading=true;sentError=false;status.textContent='';draw()
 try{
   const data=await ctx.request('quick-ask/list',{direction:'sent',offset,waitingOnly})
   if(gen!==sentGeneration||!ctx.valid())return
   const rows=data.items.map(item=>({...item,actor:{username:item.username},kind:'quick_ask_response',offerStatus:item.status,
     quickAskRecipientId:item.recipientId,readAt:true}))
   const unique=new Map((offset?sent:[]).concat(rows).map(x=>[x.recipientId,x]))
   sent=[...unique.values()];sentNext=data.nextOffset>offset?data.nextOffset:null
 }catch(e){if(gen===sentGeneration&&ctx.valid()){sentError=true;status.textContent=e.message}}
 finally{if(gen===sentGeneration){sentLoading=false;if(ctx.valid())draw()}}
}
function sentRow(x){
 const card=el('article','wu-row notification-card wn-sent'),actions=el('div','notification-actions')
 const copy=btn('',()=>openThread(x),'wu-link')
 const [summary,reply,state]=context(x,true)
 copy.append(el('span','wn-sent-summary',summary))
 if(reply)copy.append(el('span','wn-sent-reply','@'+x.actor.username+' · '+reply))
 copy.append(el('span','wn-sent-state',state))
 card.append(el('strong','','@'+x.actor.username+' · '+relative(x.createdAt)),copy,actions)
 pickupControls(x,actions)
 if(active(x)){
   const finish=async(decision,b)=>{
     const ctx=api
     if(saving||sentLoading||!ctx?.valid()||!active(x))return
     const cancel=decision==='canceled'
     const prompt=cancel
       ?tr('Cancel for everyone? They won’t be able to reply.','¿Cancelar para todos? Ya no podrán responder.')
       :tr('Mark complete for everyone?','¿Marcar como completada para todos?')
     if(!confirm(prompt+'\n\n'+original(x))||!ctx.valid())return
     saving=true;b.disabled=true;b.textContent=tr('Saving…','Guardando…')
     try{
       await ctx.request('quick-ask/close',{askId:x.askId,decision})
       if(!ctx.valid())return
       const ids=new Set(sent.filter(y=>y.askId===x.askId).map(y=>y.recipientId))
       sent.concat(events).filter(r=>r.askId===x.askId||ids.has(r.quickAskRecipientId)).forEach(r=>r.offerStatus=decision)
       draw()
     }catch(e){if(ctx.valid()){status.textContent=e.message;draw()}}
     finally{saving=false}
   }
   const done=btn(tr('Mark complete','Marcar completada'),e=>finish('completed',e.currentTarget))
   const cancel=btn(ask(x)?tr('Cancel ask','Cancelar solicitud'):tr('Cancel offer','Cancelar oferta'),e=>finish('canceled',e.currentTarget),'wn-cancel-send')
   done.disabled=cancel.disabled=sentLoading
   if(x.response!=='no')actions.append(done)
   actions.append(cancel)
 }
 return card
}

function row(x){
 const card=api.card(x),copy=card.querySelector('.notification-person>div:nth-child(2)')
 card.classList.add('wu-row');card.classList.toggle('wnAttention',needs(x));card.dataset.signal=x.quickAskRecipientId?(ask(x)?'ask':'offer'):'invite'
 card.dataset.notice=x.id
 const time=copy.querySelector('small')
 time.textContent=relative(x.createdAt);time.setAttribute('aria-label',(x.readAt?'':tr('Unread ','Sin leer '))+new Date(x.createdAt).toLocaleString())
 copy.querySelector('strong').textContent='@'+x.actor.username
 if(x.kind==='connection_accepted')copy.querySelector('p').textContent=tr('Accepted your request.','Aceptó tu solicitud.')
 const remove=card.querySelector('.wn-inbox-menu-actions button:last-child')
 if(remove){
   if(needs(x)){remove.remove();const actions=card.querySelector('.wn-inbox-menu-actions');if(!actions.children.length)actions.parentNode.remove()}
   else remove.replaceWith(btn(tr('Dismiss','Ocultar'),()=>dismiss(x)))
 }
 if(x.kind==='circle_accepted'&&x.circleId)card.append(btn(tr('View group','Ver grupo'),()=>api.group(x).catch(e=>status.textContent=e.message)))
 if(x.listId){
   const title={changes:Number(x.edits)===1?tr('1 list change','1 cambio en la lista'):tr(x.edits+' list changes',x.edits+' cambios en la lista'),start:tr('Shopping started','Compra iniciada'),done:tr('Shopping finished','Compra terminada'),lastCall:tr('Last Call','Última llamada')}[x.kind]
   if(title){
     const line=copy.querySelector('p')
     line.textContent=title+' · '+x.listName
     if(easy()&&x.kind==='lastCall'&&x.pending)line.append(el('span','wu-checkout',tr('Need anything before checkout?','¿Necesitas algo antes de pagar?')))
   }
   const visit=decision=>api.visit(x,decision).catch(e=>{status.textContent=e.message})
   const actions=el('div','notification-actions')
   if(x.pending)actions.append(btn(tr('Add items','Agregar artículos'),()=>visit('adding')),btn(tr('I’m good','Estoy bien'),()=>visit('good')))
   else actions.append(btn(tr('Open list','Abrir lista'),()=>visit()))
   card.append(actions)
 }
 if(x.quickAskRecipientId){
   const message=context(x)
   const open=btn(message||tr('View exchange','Ver conversación'),()=>openThread(x),'wu-link')
   copy.querySelector('p').replaceWith(open)
   const actions=card.querySelector('.notification-actions')
   if(actions){actions.replaceChildren();pickupControls(x,actions)}
   if(needs(x)&&actions){
     actions.append(btn(ask(x)?tr('I got you','Yo me encargo'):tr('Reply','Responder'),()=>ask(x)?respond(x,'yes',tr('I got you','Yo me encargo')):openThread(x),'wu-primary'),btn(decline(x),()=>respond(x,'no','')))
   }
 }
 return card
}
function draw(){
 if(!api?.valid()||thread)return
 const y=dialog.scrollTop
 shell();tabs.hidden=false;list.replaceChildren()
 const all=events.filter(x=>!hidden.has(x.id)),count=all.filter(needs).length
 tabs.replaceChildren(...[tr('All','Todo'),tr('Needs You',count===1?'Pendiente':'Pendientes')+(count?'  '+count:''),tr('Sent','Enviados'),tr('Activity','Actividad')].map((name,i)=>{
   const b=btn(name,()=>{tab=i;dialog.scrollTop=0;if(i===2)loadSent();else draw();tabs.children[i]?.focus()});b.classList.toggle('wnAttention',i===1&&!!count);b.setAttribute('aria-pressed',String(tab===i));return b
 }))
 if(tab===2){
   const filters=el('div','wn-sent-filter')
   filters.setAttribute('role','group');filters.setAttribute('aria-label',tr('Sent messages','Mensajes enviados'))
   for(const waiting of [false,true]){
     const b=btn(waiting?tr('Waiting','Sin respuesta'):tr('All sent','Todos'),()=>{
       if(saving||waitingOnly===waiting)return
       waitingOnly=waiting;sent=[];sentNext=null;dialog.scrollTop=0
       loadSent()
       list.querySelector('.wn-sent-filter [aria-pressed=true]')?.focus()
     })
     b.setAttribute('aria-pressed',String(waiting===waitingOnly))
     filters.append(b)
   }
   list.append(filters)
   const shown=waitingOnly?sent.filter(x=>active(x)&&x.response==='pending'):sent
   for(const x of shown)list.append(sentRow(x))
   if(sentLoading)list.append(el('p','muted',tr('Loading…','Cargando…')))
   else if(sentError||sentNext!=null)list.append(btn(sentError?tr('Try again','Reintentar'):tr('More','Más'),()=>loadSent(sentNext||0)))
   else if(!shown.length)list.append(el('p','wu-empty',waitingOnly
     ?tr('No open messages are waiting for a reply.','No hay mensajes abiertos sin respuesta.')
     :tr('Nothing sent yet.','Todavía no has enviado nada.')))
   clearTimeout(expiry)
   const times=sent.filter(active).map(x=>Date.parse(x.expiresAt)-Date.now())
   if(times.length)expiry=setTimeout(()=>thread?loadMessages():draw(),Math.min(2147483647,Math.max(100,Math.min(...times)+100)))
   return
 }
 const visible=all.filter(x=>!tab||needs(x)===(tab===1))
 // Prioritize unanswered cards without marking anything read or changing the source order.
 if(easy()&&tab===0)visible.sort((a,b)=>Number(!!needs(b))-Number(!!needs(a)))
 for(const x of visible)list.append(row(x))
 if(!visible.length){
   const empty=el('div','wu-empty')
   if(tab!==3){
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
   replies.delete(x.quickAskRecipientId);input.value='';retry=null
   x.response=decision;x.responseText=responseText;x.readAt=true
   thread=null;serial++;draw();status.textContent=tr('Response sent','Respuesta enviada')
   setTimeout(()=>{if(ctx.valid()&&!thread)ctx.refresh()},1000)
 }catch(e){if(ctx.valid())status.textContent=e.message+' '+tr('Try again.','Inténtalo de nuevo.')}
 finally{saving=false}
}
const history=el('div','wu-history'),form=el('form','wu-composer'),input=el('textarea')
input.maxLength=1000;input.rows=1;input.autocomplete='off'
const send=btn('↑',null,'wu-primary');send.type='submit';form.append(input,send)
// Keep unsent text in memory, scoped to this account and recipient row.
// Reuse a message ID on a manual retry if the connection dropped after sending.
const replies=new Map()
let retry=null
function clearDrafts(){
 replies.clear();retry=null;input.value=''
}
function rememberReply(){
 if(!thread||!api?.valid()||!thread.quickAskRecipientId)return
 const id=thread.quickAskRecipientId
 if(!input.value.trim()){replies.delete(id);retry=null;return}
 if(retry?.body!==input.value.trim())retry=null
 replies.set(id,{text:input.value,retry,first:needs(thread)})
}
input.addEventListener('input',rememberReply)
async function loadMessages(payload={}){
 const x=thread,version=++serial,ctx=api
 if(!x)return
 try{
   const key=x.quickAskRecipientId,submitted=payload.body&&replies.get(key)
   const data=await ctx.request('quick-ask/thread',{recipientId:key,...payload})
   if(submitted&&replies.get(key)===submitted)replies.delete(key)
   if(version!==serial||thread!==x||!ctx.valid())return
   const bottom=dialog.scrollHeight-dialog.scrollTop-dialog.clientHeight<90
   if(!x.readAt){x.readAt=true;const badge=top.querySelector('button span');if(badge&&Number(badge.textContent)>0){badge.textContent=Number(badge.textContent)-1;badge.hidden=badge.textContent==='0'}}
   const mine=x.kind==='quick_ask_response'
   const bubble=(v,own)=>api.translate(el('p',own?'wu-mine':'wu-theirs'),v)
   const parts=[bubble(original(x),mine)]
   if(x.responseText||x.response==='no')parts.push(bubble(replyText(x)||decline(x),!mine))
   for(const m of data.messages)parts.push(bubble(m.body,m.mine))
   const actions=el('div','notification-actions')
   x.canSend=!!data.active
   pickupControls(x,actions,true)
   actions.append(btn(tr('Report','Denunciar'),()=>api.reportContent('@'+x.actor.username+' · '+x.quickAskRecipientId)))
   history.replaceChildren(...parts,actions)
   const draft=replies.get(key)
   form.hidden=!data.active&&!(data.pending&&needs(x))
   if(form.hidden||payload.body||(draft?.first&&!data.pending)){
     replies.delete(key);retry=null;input.value=''
   }else if(draft&&!input.value){
     input.value=draft.text;retry=draft.retry
   }
   status.textContent=!form.hidden?'':x.offerStatus==='completed'?tr('Completed. Replies are closed.','Completada. Respuestas cerradas.'):
     x.offerStatus==='canceled'?tr('Canceled. Replies are closed.','Cancelada. Respuestas cerradas.'):
     x.offerStatus==='expired'||Date.parse(x.expiresAt)<=Date.now()?tr('Expired. Replies are closed.','Caducada. Respuestas cerradas.'):
     data.pending?tr('Waiting for a reply.','Esperando respuesta.'):tr('Replies are closed.','Respuestas cerradas.')
   if(bottom||payload.body)dialog.scrollTop=dialog.scrollHeight
 }catch(e){if(version===serial&&ctx.valid()){
    status.textContent=payload.body&&(!e.status||e.status>=500)
      ?tr('Send not confirmed. Check the conversation before trying again.','Envío sin confirmar. Revisa la conversación antes de intentarlo de nuevo.')
      :e.message
    if([401,403,404,409].includes(e.status)){
      replies.delete(x.quickAskRecipientId);input.value='';retry=null;form.hidden=true
      if(e.status!==409)history.replaceChildren()
      status.textContent=e.status===409?tr('Conversation changed. Reopen it to check.','La conversación cambió. Ábrela de nuevo para revisar.'):tr('Conversation unavailable. Return to WutsNew.','Conversación no disponible. Vuelve a WutsNew.')
    }
   }}
}
function openThread(x){
 scroll=dialog.scrollTop;thread=x;retry=null;input.value='';menu.hidden=true
 input.placeholder=tr('Reply…','Responder…');input.setAttribute('aria-label',input.placeholder);send.setAttribute('aria-label',tr('Send','Enviar'))
 shell();tabs.hidden=true;history.replaceChildren(el('p','wu-theirs',original(x)));list.replaceChildren(history,form)
 form.hidden=true;dialog.scrollTop=0;status.textContent=tr('Opening conversation…','Abriendo conversación…');loadMessages()
}
form.onsubmit=async e=>{
 e.preventDefault()
 const body=input.value.trim()
 if(!thread||saving||!body||form.hidden||!api?.valid())return
 const first=needs(thread)
 send.disabled=true;input.readOnly=true;send.textContent='…'
 form.setAttribute('aria-busy','true')
 try{
   if(first){await respond(thread,'yes',body);return}
   if(retry?.body!==body)retry={body,clientId:crypto.randomUUID()}
   rememberReply()
   saving=true
   await loadMessages(retry)
 }finally{
   if(!first)saving=false
   input.readOnly=false;send.disabled=false;send.textContent='↑'
   form.removeAttribute('aria-busy')
 }
}
setInterval(()=>{if(thread&&!saving&&api?.valid()&&!document.hidden&&dialog.dataset.naView==='inbox')loadMessages()},10000)
dialog.addEventListener('close',()=>{
 serial++;sentGeneration++;waitingOnly=false;sent=[];sentNext=null;sentLoading=false;sentError=false;thread=null;tab=0;api=null;events=[];input.value='';history.replaceChildren();menu.replaceChildren();shell();undo.replaceChildren();clearTimeout(expiry)
 pending.forEach(clearTimeout);pending.clear();hidden.clear()
})
// Resolve only against the current account's visible inbox.
function revealAlert(notificationId){
 if(!api?.valid())return false
 const item=events.find(x=>x.id===notificationId&&!hidden.has(x.id))
 if(saving)return false
 serial++;thread=null;tab=0;dialog.scrollTop=0;input.value='';retry=null
 draw()
 if(!item)return false
 if(item.quickAskRecipientId&&!(ask(item)&&needs(item))){
   openThread(item)
   return true
 }
 const card=Array.from(list.children).find(c=>c.dataset.notice===item.id)
 if(!card)return false
 card.tabIndex=-1
 card.focus({preventScroll:true})
 card.scrollIntoView({block:'center',behavior:'instant'})
 card.animate?.([{outline:'2px solid #dbbeff'},{outline:'2px solid transparent'}],
   {duration:2300,easing:'ease-in'})
 return true
}
window.wuts={clearDrafts,revealAlert,sending:()=>saving,paused:()=>!!thread||saving||!menu.hidden||!!list.querySelector('details[open]'),
 render(rows,ctx){api=ctx;if(tab===2&&!sentLoading&&!thread)loadSent();events=rows.sort((a,b)=>Date.parse(b.createdAt)-Date.parse(a.createdAt));draw()}}
})()
