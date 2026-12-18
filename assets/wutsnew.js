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
stack.id='wnInboxStack'
head.id='wnInboxHead'
menu.id='wnInboxOptions'
stack.prepend(top,head,menu,tabs,undo)
stack.append(foot)
menu.hidden=true
shell()
function back(){
 if(!thread)return dialog.close()
 if(saving)return
 shownThread=shownChoices=null;thread=null;serial++;draw();dialog.scrollTop=scroll;api.refresh()
}
async function preferences(){
 const ctx=api
 if(!ctx)return
 try{
   const opt=await ctx.request('notifications/options',{})
   if(!ctx.valid())return
   const quiet=(opt.quiet||'').split('-'),controls=[],panel=el('form','stack')
   panel.append(el('strong','',tr('Quiet hours for banners and phone alerts','Silenciar avisos de la aplicación y del teléfono')))
   for(const [i,title] of [tr('From','Desde'),tr('Until','Hasta')].entries()){
     const label=el('label','',title),field=el('input')
     field.type='time';field.value=quiet[i]||'';controls.push(field);label.append(field);panel.append(label)
   }
   const selected={}
   const people=new Map(events.flatMap(x=>x.editors||[x.actor]).map(person=>[person.id,'@'+person.username]))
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
 const more=btn('⋯',()=>toggleMenu(menu.hidden))
 function toggleMenu(open){
   menu.hidden=!open;more.setAttribute('aria-expanded',String(open))
 }
 more.setAttribute('aria-label',tr('Options','Opciones'))
 more.setAttribute('aria-controls',menu.id)
 const title=el('h2','',thread?'@'+thread.actor.username:easy()?tr('Inbox','Avisos'):'WutsNew')
 head.replaceChildren(arrow,title,more)
 toggleMenu(false)
 stack.classList.toggle('wu-in-chat',!!thread)
 const settings=btn(tr('Notification settings','Ajustes de avisos'),()=>{toggleMenu(false);api?.settings()})
 if(thread){
   const x=thread,hint=el('span','wf-hint'),logo=el('img')
   logo.src=api.art(ask(x)?'request':'offers');logo.alt=''
   hint.append(logo,category(x)[2]);title.append(hint)
   const deadline=el('div','wf-window',tr('The deadline for new replies has passed. You can still message @','Terminó el plazo para responder. Puedes seguir escribiendo a @')+x.actor.username+'.')
   deadline.hidden=true
   menu.replaceChildren(deadline,btn(tr('Refresh','Actualizar'),()=>{
     if(thread!==x||saving)return
     toggleMenu(false);more.focus();loadMessages()
   }),settings,btn(tr('Report conversation','Denunciar conversación'),()=>{
     if(thread!==x||!api?.valid())return
     toggleMenu(false);api.reportContent('@'+x.actor.username+' · '+x.quickAskRecipientId)
   },'wf-report'))
 }else{
   menu.replaceChildren(btn(tr('Mark all as read','Marcar todo como leído'),()=>{toggleMenu(false);id('readAllNotifications').click()}),
     settings,btn(tr('Quiet hours & muting','Silencio y horarios'),preferences),
     btn(tr('Refresh','Actualizar'),()=>{toggleMenu(false);if(tab===2)loadSent();else api?.refresh()}))
 }
}
const replyOpen=x=>x.offerStatus==='open'&&Date.parse(x.expiresAt)>Date.now()
// A yes creates a separate commitment. Closing the reply window only stops new replies.
const canFulfill=x=>x.response==='yes'&&['open','expired'].includes(x.offerStatus)
 &&x.canFulfill!==false&&x.replacement?.status!=='withdrawn'
const repliesClosed=x=>x.offerStatus==='expired'||(x.offerStatus==='open'&&Date.parse(x.expiresAt)<=Date.now())
const needs=x=>x.kind==='quick_ask_request'?x.response==='pending'&&replyOpen(x):x.pending===true||x.kind==='connection_request'||x.kind==='circle_invitation'||(x.kind==='list_invitation'&&x.listStatus==='pending')
// A message can need attention without being a first reply.
const proposed=x=>x.replacement?.status==='pending'&&(x.kind==='quick_ask_response')===ask(x)&&canFulfill(x)
const freshReply=x=>!x.readAt&&!x.latestMine&&!x.latestPickup&&(replyOpen(x)||canFulfill(x))&&(
  x.kind==='quick_ask_response'&&(x.response==='yes'||!!x.latest)||
  x.kind==='quick_ask_request'&&!!x.latest)
const correction=x=>!x.readAt&&x.latestPickup&&x.pickupCorrected&&!x.latestMine
const attention=x=>needs(x)||proposed(x)||freshReply(x)||correction(x)||!!(x.shopAddition&&!x.readAt)
const priority=x=>x.kind==='lastCall'&&x.pending?6:correction(x)||x.shopAddition&&!x.readAt||proposed(x)?5:
  freshReply(x)||x.kind==='quick_ask_request'&&needs(x)?4:needs(x)?3:x.kind==='changes'?0:x.readAt?1:2
const rank=(a,b)=>priority(b)-priority(a)||Date.parse(b.createdAt)-Date.parse(a.createdAt)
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
   try{await ctx.request('notifications/dismiss',{notificationId:x.id,editBatch:x.editBatch});if(ctx.valid())ctx.refresh()}
   catch(e){if(ctx.valid()){revert();status.textContent=e.message}}
 },5500))
 undo.replaceChildren(tr('Dismissed','Oculto'),btn(tr('Undo','Deshacer'),revert))
 draw()
}
let waitingOnly=false,sent=[],sentNext=null,sentLoading=false,sentError=false,sentGeneration=0
const outgoing=x=>x.kind==='quick_ask_response'
const when=x=>new Date(x.expiresAt).toLocaleString(document.documentElement.lang||'en',{weekday:'short',hour:'numeric',minute:'2-digit'})
const amShopper=x=>outgoing(x)!==ask(x)
const holdPickup=x=>!!x.replacement&&!['original','approved'].includes(x.replacement.status)
// Shared with Quick Ask, Quick Offers and linked rows. Render this string as text only.
// A conversation can be closed without a pickup. Never infer pickup from its text.
function favorStatus(x,includeName=true){
 if(x?.response!=='yes')return null
 const state=x.offerStatus||x.status,r=x.replacement
 const suffix=includeName&&r?.name?' · '+r.name:''
 const chosen=r?.status==='approved'?suffix:''
 if(x.pickupConfirmed)return tr('Picked up','Recogido')+chosen
 if(x.pickupCorrected&&(!x.replacementUpdatedAfterPickup||state==='completed'||state==='canceled'))
   return tr('Pickup corrected · Not picked up','Corrección · Sin recoger')+chosen
 if(state==='canceled')return tr('Canceled','Cancelada')
 if(r?.status==='withdrawn')return tr('Can no longer pick it up','Ya no puede recogerlo')
 if(r?.status==='unavailable')return tr('Couldn’t find it','No se encontró')
 if(state==='completed')return tr('Closed · Pickup unconfirmed','Cerrada · Recogida sin confirmar')
 if(r?.status==='pending')return tr('Substitute proposed','Sustitución propuesta')+suffix
 if(r?.status==='declined')return tr('Substitute declined','Sustitución rechazada')+suffix
 if(r?.status==='approved')return tr('Substitute approved','Sustitución aceptada')+suffix
 if(r?.status==='original')return tr('Original found · Pending pickup','Se encontró el original · Falta recogerlo')
 return tr('Pending pickup','Pendiente de recogida')
}
window.wnFavorStatus=favorStatus
function outcome(x,includeName=true){
 const text=favorStatus(x,includeName)
 if(!text)return null
 const tone=x.pickupConfirmed?'wu-picked':
   (x.pickupCorrected&&!x.replacementUpdatedAfterPickup||x.offerStatus==='canceled'||x.replacement?.status==='unavailable')?'wu-corrected':'wu-pending'
 return el('strong','wu-outcome '+tone,text)
}
let choiceSheet=null
function replacementControls(x,group){
 if(!canFulfill(x)||x.pickupConfirmed)return
 const ctx=api,choice=x.replacement,state=choice?.status,version=choice?.revision||0,pick=x.pickupRevision||0
 const controls=group.closest('.wf-favor')||group
 const current=()=>ctx.valid()&&x===thread&&version===(x.replacement?.revision||0)&&pick===(x.pickupRevision||0)&&!saving
 const who='@'+x.actor.username
 async function decide(action,name=''){
   if(!current())return
   const payload={body:name||action,clientId:crypto.randomUUID(),replacementAction:action,replacementRevision:version,
      replacementName:name,pickupRevision:pick,language:tr('en','es')}
   saving=true;controls.querySelectorAll('button').forEach(b=>b.disabled=true)
   status.textContent=tr('Sending…','Enviando…')
   try{await loadMessages(payload)}
   finally{
    saving=false
    if(current())controls.querySelectorAll('button').forEach(b=>b.disabled=false)
   }
 }
 const action=(caption,fn,cls='')=>group.append(btn(caption,fn,cls))
 if(!amShopper(x)){
   if(state==='pending'){
     action(tr('Yes, please','Sí, por favor'),()=>decide('approved'),'wu-primary')
     action(tr('No thanks','No, gracias'),()=>decide('declined'))
   }
   return
 }
 if(state==='withdrawn')return
 if(state!=='unavailable')action(state==='pending'?tr('Withdraw suggestion','Retirar propuesta'):tr('Couldn’t find it','No lo encontré'),()=>{
   if(confirm(tr('Tell '+who+' you couldn’t find it? Pickup will stay unconfirmed.','¿Avisar a '+who+' de que no lo encontraste? La recogida seguirá sin confirmar.')))decide('unavailable')
 })
 if(state!=='pending')action(tr('Suggest a replacement','Proponer una sustitución'),()=>{
   if(!current()||choiceSheet)return
   const panel=choiceSheet=el('dialog','wn-sheet'),title=el('h2','',tr('Suggest a replacement','Proponer una sustitución'))
   title.id='wnChoiceHeading';panel.setAttribute('aria-labelledby',title.id)
   const f=el('form','stack'),label=el('label','',tr('Replacement item','Artículo alternativo')),field=el('input')
   field.id='wnReplacementName';field.maxLength=100;field.required=true;field.autocomplete='off'
   label.append(field)
   const hint=el('p','',tr('Wait for '+who+' to approve before picking it up.','Espera a que '+who+' acepte antes de recogerlo.'))
   const offer=btn(tr('Send suggestion','Enviar propuesta'),null,'primary')
   offer.type='submit';offer.disabled=true
   field.oninput=()=>offer.disabled=!field.value.trim()
   f.append(label,hint,offer,btn(tr('Cancel','Cancelar'),()=>panel.close(),'outline'))
   f.onsubmit=e=>{
     e.preventDefault()
     if(!field.value.trim()||offer.disabled)return
     offer.disabled=true;panel.close()
     if(current())decide('pending',field.value.trim())
     else status.textContent=tr('Check the latest reply first.','Consulta primero la última respuesta.')
   }
   panel.onclose=()=>{panel.remove();if(choiceSheet===panel)choiceSheet=null}
   panel.append(title,f);document.body.append(panel);panel.showModal();field.focus()
 })
 if(['unavailable','pending','declined'].includes(state))action(tr('Found the original','Encontré el original'),()=>{
   if(confirm(tr('Tell '+who+' you found the original item? This ends any pending suggestion.','¿Avisar a '+who+' de que encontraste el original? Se cancela la propuesta pendiente.')))decide('original')
 })
 if(ask(x))action(tr('I can no longer help','Ya no puedo ayudar'),()=>{
   if(confirm(tr('Tell '+who+' you can no longer help? This only ends your commitment.','¿Avisar a '+who+' de que ya no puedes ayudar? Solo se cancela tu compromiso.')))decide('withdrawn')
 })
}
// The heading identifies the event. The larger line tells you what the item is.
const tripKinds=new Set(['start','lastCall','done','changes'])
function category(x){
 if(x.quickAskRecipientId){
   if(ask(x))return ['ask','request',outgoing(x)?tr('My ask','Mi solicitud'):tr('Asked me','Me pidieron')]
   const label=outgoing(x)?(x.response==='pending'||x.pickupConfirmed||x.pickupCorrected||!replyOpen(x)?tr('My offer','Mi oferta'):tr('Offer reply','Respuesta a mi oferta')):tr('Offered me','Me ofrecieron')
   return ['offer','offers',label]
 }
 if(x.kind==='lastCall')return ['lastCall','lastCall',tr('Last Call','Última llamada')]
 const labels={
   changes:x.shopAddition&&!x.readAt?tr('Added to your trip','Novedades en tu compra'):Number(x.edits)===1?tr('1 list change','1 cambio en la lista'):tr(x.edits+' list changes',x.edits+' cambios en la lista'),
   start:tr('Shopping started','Compra iniciada'),done:tr('Shopping finished','Compra terminada'),
   list_invitation:tr('List invitation','Invitación a una lista'),list_accepted:tr('List joined','Se unió a la lista'),
   circle_invitation:tr('Group invitation','Invitación de grupo'),circle_accepted:tr('Group joined','Se unió al grupo'),
   connection_request:tr('Connection request','Solicitud de conexión'),connection_accepted:tr('Connected','Conexión aceptada')
 }
 const isList=tripKinds.has(x.kind)||x.kind.startsWith('list_')
 return [isList?'list':'invite',isList?'lists':'people',labels[x.kind]||tr('Activity','Actividad')]
}
function decorate(card,x,detail){
 const [tone,key,type]=category(x),header=card.querySelector('.notification-person')
 const stamp=header.querySelector('small')||el('small','muted',relative(x.createdAt))
 const menu=header.querySelector('.wn-inbox-menu'),badge=header.querySelector('.people-badge')
 const art=el('img','wu-symbol')
 art.alt='';art.src=api.art(key)
 card.dataset.signal=tone
 const byline=el('div','wu-byline')
 const who=x.editors?.length>1?tr(x.editors.length+' people',x.editors.length+' personas'):'@'+x.actor.username
 byline.append(el('strong','wu-type',type),el('bdi','wu-who',who))
 const emblem=el('span','wu-emblem')
 emblem.append(tone==='invite'&&badge?badge:art)
 header.replaceChildren(emblem,byline,stamp)
 if(menu)header.append(menu)
 if(detail){
   detail.classList.add('wu-body')
   header.after(detail)
   if(tripKinds.has(x.kind))detail.classList.add('wu-title')
   if(x.editors?.length>1)detail.after(el('small','muted',x.editors.map(person=>'@'+person.username).join(', ')))
   if(x.quickAskRecipientId&&!card.classList.contains('wn-sent'))addTime(x,card,detail)
 }
}
function addTime(x,card,open){
 const bar=card.querySelector('.notification-actions')
 if(bar&&proposed(x))bar.append(btn(tr('Review swap','Revisar cambio'),()=>openThread(x),'wu-primary'))
 if(!replyOpen(x)||x.response!=='pending')return
 const ends=new Date(x.expiresAt),today=ends.toDateString()===new Date().toDateString()
 const clock=today?ends.toLocaleTimeString(document.documentElement.lang||'en',{hour:'numeric',minute:'2-digit'}):when(x)
 const due=el('time','wu-deadline',(needs(x)?tr('Reply by ','Responde antes de '):tr('Replies until ','Respuestas hasta '))+clock)
 due.dateTime=ends.toISOString()
 if(bar?.childElementCount&&!card.classList.contains('wn-sent')&&bar.childElementCount===1)bar.append(due)
 else open.append(due)
}
function messagePreview(x){
 const open=btn('',()=>openThread(x),'wu-link')
 const item=!ask(x)&&x.response==='yes'&&x.responseText?x.responseText:original(x)
 const r=x.replacement,approved=r?.status==='approved'&&r.name
 const main=approved||item||tr('View conversation','Ver conversación')
 const title=el('span','wu-title')
 title.append(api.translate(el('bdi'),main));open.append(title)
 const info=(text,cls='wu-detail')=>open.append(el('span',cls,text))
 const detail=(prefix,text)=>{
   const line=el('span','wu-detail',prefix)
   line.append(api.translate(el('bdi'),text));open.append(line)
 }
 const result=outcome(x,!approved)
 if(result){
   open.append(result)
   if(approved)detail(tr('Instead of ','En lugar de '),item)
   if(repliesClosed(x))info(tr('Replies closed','Respuestas cerradas'),'wu-deadline')
   if(ask(x)&&outgoing(x)&&!r&&!x.pickupRevision&&!x.latest){
     const answer=replyText(x)
     if(answer&&!['I got you','I can help!','I can help','Yo me encargo','Puedo ayudar'].includes(answer))
       detail('@'+x.actor.username+' · ',answer)
   }
 }else if(x.response==='no')info(tr('Declined','Rechazada'))
 else if(!replyOpen(x)){
   info(x.offerStatus==='completed'?(ask(x)?tr('Request completed','Solicitud completada'):tr('Offer completed','Oferta completada')):
     x.offerStatus==='canceled'?tr('Canceled','Cancelada'):
     repliesClosed(x)?tr('Expired without a reply','Caducó sin respuesta'):tr('Closed','Cerrada'))
 }else if(x.response==='pending'&&outgoing(x))info(tr('Waiting for a response','Esperando respuesta'))
 else if(easy()&&needs(x)&&ask(x))info(tr('Can you help with this?','¿Puedes ayudar con esto?'))
 // A later message is a follow-up. It must never become the pickup item.
 if(x.latest&&!x.latestPickup&&x.latest!==main&&!x.pickupRevision&&!r)
   detail(x.latestMine?tr('You · ','Tú · '):'@'+x.actor.username+' · ',x.latest)
 else if(x.latest&&r&&!x.latestMine&&!x.latestPickup&&!x.readAt&&!x.pickupRevision&&!proposed(x))
   info(tr('View latest message','Ver último mensaje'))
 return open
}
function pickupControls(x,host,inside=false,record){
 const text=!amShopper(x)?'':x.replacement?.status==='approved'?x.replacement.name:outgoing(x)&&!ask(x)?x.responseText:!outgoing(x)&&ask(x)?original(x):''
 if(!text||x.response!=='yes'||x.replacement?.status==='withdrawn')return
 if(record===undefined)record=api.pickupLink(x)
 let note
 // In the conversation a shopper can explicitly confirm an agreed item even without a list.
 if(x.pickupConfirmed||(!holdPickup(x)&&(inside||record?.done)&&canFulfill(x))){
   const ctx=api
   const valid=()=>ctx.valid()&&(!inside||thread===x)
   note=ctx.pickupSendButton(x,record,()=>valid()&&!saving,()=>{
     for(const r of sent.concat(events))if(r.quickAskRecipientId===x.quickAskRecipientId)Object.assign(r,{pickupConfirmed:x.pickupConfirmed,pickupRevision:x.pickupRevision,pickupCorrected:x.pickupCorrected,replacement:x.replacement,replacementUpdatedAfterPickup:false,latest:'',latestMine:true,latestPickup:true})
     if(thread===x)loadMessages()
     else if(!thread)draw()
   })
   if(inside)note.classList.add('wu-primary')
   host.append(note)
 }
 if(record){
   const status=record.done?tr('Checked off','Marcado'):tr('On list','En la lista')
   host.append(btn(status+(record.name?' · '+record.name:'')+' ›',()=>api.openPickup(x),inside?'':'wu-primary'))
 }else if(!x.pickupConfirmed&&!holdPickup(x)&&canFulfill(x)&&(!inside||(api.canAddPickup?.()??api.lists().length))){
   const add=btn(tr('Add to list','Añadir a la lista'),()=>api.addPickup(x,text,()=>{
     if(api?.valid()){if(thread)loadMessages();else draw()}
   }),'wu-primary')
   if(inside){
     const plus=el('span','wf-plus','＋');plus.setAttribute('aria-hidden','true')
     add.prepend(plus);note?.classList.remove('wu-primary');host.prepend(add)
   }else host.append(add)
 }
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
 const header=el('div','notification-person')
 card.append(header,actions)
 const open=messagePreview(x)
 decorate(card,x,open)
 pickupControls(x,actions)
 if(replyOpen(x)||canFulfill(x)){
   const finish=async(decision,b)=>{
     const ctx=api
     if(saving||sentLoading||!ctx?.valid()||!(replyOpen(x)||canFulfill(x)))return
     const cancel=decision==='canceled'
     const prompt=cancel
       ?tr('Cancel for everyone? This also closes pending pickups.','¿Cancelar para todos? Se cerrarán las recogidas pendientes.')
       :ask(x)
         ?tr('Close this request for everyone? This ends any unfinished favors without confirming pickup.','¿Cerrar esta solicitud para todos? Esto finaliza los favores pendientes sin confirmar la recogida.')
         :tr('Close this offer for everyone? This ends any unfinished favors without confirming pickup.','¿Cerrar esta oferta para todos? Esto finaliza los favores pendientes sin confirmar la recogida.')
     if(!confirm(prompt+'\n\n'+original(x))||!ctx.valid())return
     saving=true;b.disabled=true;b.textContent=tr('Saving…','Guardando…')
     try{
       await ctx.request('quick-ask/close',{askId:x.askId,decision})
       if(!ctx.valid())return
       const ids=new Set(sent.filter(y=>y.askId===x.askId).map(y=>y.recipientId))
       sent.concat(events).filter(r=>r.askId===x.askId||ids.has(r.quickAskRecipientId)).forEach(r=>Object.assign(r,{offerStatus:decision,canFulfill:false}))
       draw()
     }catch(e){if(ctx.valid()){status.textContent=e.message;draw()}}
     finally{saving=false}
   }
   const done=btn(ask(x)?tr('Close request','Cerrar solicitud'):tr('Close offer','Cerrar oferta'),e=>finish('completed',e.currentTarget))
   const cancel=btn(ask(x)?tr('Cancel request','Cancelar solicitud'):tr('Cancel offer','Cancelar oferta'),e=>finish('canceled',e.currentTarget),'wn-cancel-send')
   done.disabled=cancel.disabled=sentLoading
   if(x.response!=='no')actions.append(done)
   actions.append(cancel)
 }
 addTime(x,card,open)
 return card
}

function row(x){
 const card=api.card(x),copy=card.querySelector('.notification-person>div:nth-child(2)')
 card.classList.add('wu-row');card.classList.toggle('wnAttention',attention(x))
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
 if(x.listId&&x.kind!=='list_invitation'){
   if(tripKinds.has(x.kind)){
     const line=copy.querySelector('p')
     line.textContent=x.listName||tr('Shared list','Lista compartida')
     if(easy()&&x.kind==='lastCall'&&x.pending)line.append(el('span','wu-checkout',tr('Need anything before checkout?','¿Necesitas algo antes de pagar?')))
   }
   const visit=decision=>api.visit(x,decision).catch(e=>{status.textContent=e.message})
   const actions=el('div','notification-actions')
   if(x.pending)actions.append(btn(tr('Add items','Agregar artículos'),()=>visit('adding')),btn(tr('I’m good','Estoy bien'),()=>visit('good')))
   else actions.append(btn(tr('Open list','Abrir lista'),()=>visit()))
   card.append(actions)
 }
 if(x.quickAskRecipientId){
   const open=messagePreview(x)
   copy.querySelector('p').replaceWith(open)
   const actions=card.querySelector('.notification-actions')
   if(actions){actions.replaceChildren();pickupControls(x,actions)}
   if(needs(x)&&actions){
     actions.append(btn(ask(x)?tr('I got you','Yo me encargo'):tr('Reply','Responder'),()=>ask(x)?respond(x,'yes',tr('I got you','Yo me encargo')):openThread(x),'wu-primary'),btn(decline(x),()=>respond(x,'no','')))
   }
 }
 decorate(card,x,copy.querySelector('.wu-link,p'))
 return card
}
function draw(){
 if(!api?.valid()||thread)return
 const y=dialog.scrollTop
 shell();tabs.hidden=false;list.replaceChildren()
 const all=events.filter(x=>!hidden.has(x.id)),count=all.filter(attention).length
 tabs.replaceChildren(...[tr('All','Todo'),tr('Needs You',count===1?'Pendiente':'Pendientes'),tr('Sent','Enviados'),tr('Activity','Actividad')].map((name,i)=>{
   const b=btn(name,()=>{tab=i;dialog.scrollTop=0;if(i===2)loadSent();else draw();tabs.children[i]?.focus()});if(i===1&&count){b.append(' ',el('span','wu-count',String(count)));b.classList.add('wnAttention')}b.setAttribute('aria-pressed',String(tab===i));return b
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
   const shown=waitingOnly?sent.filter(x=>replyOpen(x)&&x.response==='pending'):sent
   for(const x of shown)list.append(sentRow(x))
   if(sentLoading)list.append(el('p','muted',tr('Loading…','Cargando…')))
   else if(sentError||sentNext!=null)list.append(btn(sentError?tr('Try again','Reintentar'):tr('More','Más'),()=>loadSent(sentNext||0)))
   else if(!shown.length)list.append(el('p','wu-empty',waitingOnly
     ?tr('No open messages are waiting for a reply.','No hay mensajes abiertos sin respuesta.')
     :tr('Nothing sent yet.','Todavía no has enviado nada.')))
   clearTimeout(expiry)
   const times=sent.filter(replyOpen).map(x=>Date.parse(x.expiresAt)-Date.now())
   if(times.length)expiry=setTimeout(()=>{if(!thread)draw();else if(!saving&&!choiceSheet)loadMessages()},Math.min(2147483647,Math.max(100,Math.min(...times)+100)))
   return
 }
 const visible=all.filter(x=>!tab||attention(x)===(tab===1))
 // Prioritize unanswered cards without marking anything read or changing the source order.
 if(tab===0||tab===1)visible.sort(rank)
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
 if(launch){const rid=launch;launch=null;void openLinked(rid)}
 clearTimeout(expiry)
 const times=all.filter(replyOpen).map(x=>Date.parse(x.expiresAt)-Date.now())
 if(times.length)expiry=setTimeout(()=>{if(!thread)draw();else if(!saving&&!choiceSheet)loadMessages()},Math.min(2147483647,Math.max(100,Math.min(...times)+100)))
}
async function respond(x,decision,responseText){
 if(saving||!needs(x)||!api?.valid())return
 saving=true
 const ctx=api
 try{
   await ctx.request('quick-ask/respond',{recipientId:x.quickAskRecipientId,decision,responseText})
   if(!ctx.valid())return
   replies.delete(x.quickAskRecipientId);input.value='';retry=null
   x.response=decision;x.responseText=responseText;x.readAt=true;x.canFulfill=decision==='yes'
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
// The current decision already appears in the card. Keep its message in history
// as soon as there is a later reply or a different outcome. Never hide pickup events.
function shownInCard(x,m){
 const r=x.replacement
 if(!r||m.pickupEvent||x.pickupConfirmed||!canFulfill(x)||x.pickupCorrected&&!x.replacementUpdatedAfterPickup)return false
 if(m.replacementEvent)return m.replacementEvent===r.status
 // Older previews return a generated sentence instead of a typed event.
 const phrases={
   pending:['Suggested replacement: ','Sustitución propuesta: '],
   approved:['Replacement approved: ','Sustitución aceptada: '],
   declined:['Replacement declined: ','Sustitución rechazada: ']
 }[r.status]
 return !!phrases&&!!m.mine===(amShopper(x)===(r.status==='pending'))&&phrases.some(prefix=>m.body===prefix+r.name)
}
function favorCard(x,swap,record,expanded){
 const box=el('section','wf-favor'),heading=el('div','wf-heading'),copy=el('div','wf-copy')
 const line=el('div','wf-flag'),title=el('h3'),icon=el('img'),rail=el('div','wf-row')
 icon.alt='';icon.src=api.art(swap?'request':'lists')
 title.id='wnFavorItem';box.setAttribute('aria-labelledby',title.id)
 copy.append(line,title);heading.append(icon,copy);box.append(heading,rail)
 if(swap){
   line.textContent=tr('Suggested by @','Propuesta de @')+x.actor.username
   title.append(tr('','¿Prefieres '),api.translate(el('bdi'),x.replacement.name),tr(' instead?','?'))
   replacementControls(x,rail)
   return box
 }
 const approved=x.replacement?.status==='approved'
 line.textContent=record?.done&&!x.replacement&&!x.pickupCorrected
   ?tr('Checked off · Please confirm','Marcado · Falta confirmar'):favorStatus(x,!approved)
 title.append(api.translate(el('bdi'),approved?x.replacement.name:ask(x)?original(x):x.responseText))
 pickupControls(x,rail,true,record)
 const actions=el('div','notification-actions')
 if(rail.childElementCount){
   const details=el('details','wf-changes')
   details.append(el('summary','',tr('Change of plans?','¿Cambió el plan?')),actions)
   details.open=expanded
   details.addEventListener('toggle',()=>{
     if(!details.open||!details.isConnected)return
     const top=details.getBoundingClientRect().top-dialog.getBoundingClientRect().top
     const end=(form.hidden?details:form).getBoundingClientRect().bottom
     // Keep both the last choice and composer reachable above the sticky footer.
     const offset=Math.min(end-foot.getBoundingClientRect().top+6,top-8)
     if(offset>0)dialog.scrollTop+=offset
   })
   box.append(details)
 }else{
   rail.remove();box.append(actions)
 }
 replacementControls(x,actions)
 return box
}
// Preserve focus, translation controls and the open disclosure during polling.
// A new item, revision or role must never inherit the previous action's focus.
let shownThread=null,shownChoices=null
async function loadMessages(payload={}){
 const x=thread,version=++serial,ctx=api
 if(!x)return
 try{
   const key=x.quickAskRecipientId,submitted=payload.body&&!payload.replacementAction&&replies.get(key)
   const data=await ctx.request('quick-ask/thread',{recipientId:key,...payload})
   if(submitted&&replies.get(key)===submitted)replies.delete(key)
   if(version!==serial||thread!==x||!ctx.valid())return
   const bottom=dialog.scrollHeight-dialog.scrollTop-dialog.clientHeight<90
   if(!x.readAt){x.readAt=true;const badge=top.querySelector('button span');if(badge&&Number(badge.textContent)>0){badge.textContent=Number(badge.textContent)-1;badge.hidden=badge.textContent==='0'}}
   const mine=x.kind==='quick_ask_response'
   const bubble=(v,own)=>api.translate(el('p',own?'wu-mine':'wu-theirs'),v)
   // Replace the inbox and Sent snapshots together so Back cannot resurrect a stale outcome.
   const latest=data.messages.at(-1)
   for(const r of new Set([x,...events,...sent]))if(r.quickAskRecipientId===key){
     Object.assign(r,{replacement:data.replacement||null,replacementUpdatedAfterPickup:!!data.replacementUpdatedAfterPickup,
       pickupRevision:data.pickupRevision,pickupConfirmed:data.pickupConfirmed,pickupCorrected:data.pickupCorrected,
       offerStatus:data.offerStatus||r.offerStatus,canFulfill:data.canFulfill??data.active,
       linked:data.linked,pickupMark:data.pickupMark??r.pickupMark,latest:latest?.body||'',latestMine:!!latest?.mine,
       latestPickup:!!latest?.pickupEvent,readAt:true})
     if(data.response){r.response=data.response;r.responseText=data.responseText}
   }
   const acting=canFulfill(x)&&amShopper(x)&&!x.pickupConfirmed
   const swap=proposed(x)&&!x.pickupConfirmed
   const record=amShopper(x)?ctx.pickupLink(x):null
   const deadline=menu.querySelector('.wf-window')
   if(deadline)deadline.hidden=!repliesClosed(x)||!canFulfill(x)
   const choices=JSON.stringify([key,x.response,x.pickupRevision,x.replacement?.revision,record?.item,
     x.offerStatus,canFulfill(x),ctx.canAddPickup?.()??ctx.lists().length])
   const snapshot=JSON.stringify([choices,document.documentElement.lang,data.messages,x.responseText,
     x.replacement,x.pickupConfirmed,x.pickupCorrected,x.replacementUpdatedAfterPickup,
     data.pending,data.canDiscuss,record?.done,record?.name,replyOpen(x)])
   if(!payload.body&&shownThread===snapshot&&!status.textContent)return
   const parts=[bubble(original(x),mine)]
   if(x.responseText||x.response==='no'){
     const old=x.replacement?.status==='withdrawn'?tr('Earlier reply · ','Antes · '):''
     parts.push(bubble(old+(replyText(x)||decline(x)),!mine))
   }
   for(const m of data.messages){
     if(m===latest&&shownInCard(x,m))continue
     const message=m.pickupEvent==='confirm'?tr('Picked up ✓','Recogido ✓'):m.pickupEvent==='correct'?tr('Correction: I haven’t picked it up.','Corrección: aún no lo recogí.'):m.body
     parts.push(bubble(message,m.mine))
   }
   const result=outcome(x)
   const sameChoices=shownChoices===choices
   const expanded=sameChoices&&!!history.querySelector('.wf-changes[open]')
   const focused=sameChoices&&history.contains(document.activeElement)?document.activeElement.dataset.wfKey:null
   if(acting||swap)parts.push(favorCard(x,swap,record,expanded))
   else{
     if(result){
       if(repliesClosed(x))result.append(el('small','wu-window',tr('Replies closed','Respuestas cerradas')))
       parts.push(result)
     }
     const actions=el('div','notification-actions')
     if(data.pending&&ask(x)&&needs(x)){
       actions.append(btn(tr('I can help','Puedo ayudar'),()=>respond(x,'yes',tr('I can help','Puedo ayudar'))),
         btn(tr('I can’t','No puedo'),()=>respond(x,'no','')))
     }
     pickupControls(x,actions,true,record)
     if(actions.childElementCount)parts.push(actions)
   }
   history.replaceChildren(...parts)
   shownThread=snapshot;shownChoices=choices
   history.querySelectorAll('.wf-favor button,.wf-changes summary,.notification-actions button').forEach((b,i)=>{
     b.dataset.wfKey=String(i)
     if(focused===String(i)&&!saving)b.focus({preventScroll:true})
   })
   const draft=replies.get(key)
   form.hidden=!canFulfill(x)&&!data.canDiscuss&&!(data.pending&&needs(x))
   input.placeholder=canFulfill(x)?tr('Message @','Mensaje a @')+x.actor.username:tr('Reply…','Responder…')
   input.setAttribute('aria-label',input.placeholder)
   if(form.hidden||(payload.body&&!payload.replacementAction)||(draft?.first&&!data.pending)){
     replies.delete(key);retry=null;input.value=''
   }else if(draft&&!input.value){
     input.value=draft.text;retry=draft.retry
   }
   status.textContent=!form.hidden||result?'':x.offerStatus==='completed'?tr('Completed. Replies are closed.','Completada. Respuestas cerradas.'):
     x.offerStatus==='canceled'?tr('Canceled. Replies are closed.','Cancelada. Respuestas cerradas.'):
     x.offerStatus==='expired'||Date.parse(x.expiresAt)<=Date.now()?tr('Expired. Replies are closed.','Caducada. Respuestas cerradas.'):
     data.pending?tr('Waiting for a reply.','Esperando respuesta.'):tr('Replies are closed.','Respuestas cerradas.')
   if(bottom||payload.body)dialog.scrollTop=dialog.scrollHeight
 }catch(e){if(version===serial&&ctx.valid()){
    status.textContent=payload.body&&(!e.status||e.status>=500)
      ?tr('Send not confirmed. Check the conversation before trying again.','Envío sin confirmar. Revisa la conversación antes de intentarlo de nuevo.')
      :e.message
    shownThread=null
    if([401,403,404,409].includes(e.status)){
      replies.delete(x.quickAskRecipientId);input.value='';retry=null;form.hidden=true
      if(e.status!==409)history.replaceChildren()
      else history.querySelectorAll('.wf-favor,.notification-actions,.wu-outcome').forEach(n=>n.remove())
      const deadline=menu.querySelector('.wf-window')
      if(deadline)deadline.hidden=true
      status.textContent=e.status===409?tr('Conversation changed. Reopen it to check.','La conversación cambió. Ábrela de nuevo para revisar.'):tr('Conversation unavailable. Return to WutsNew.','Conversación no disponible. Vuelve a WutsNew.')
    }
   }}
}
// An item can outlive its notice. Re-check membership before opening a missing row.
let launch=null
window.wnOpenPickupThread=rid=>{
 if(!rid||saving)return false
 if(dialog.open){
   if(thread)return thread.quickAskRecipientId===rid
   if(api?.valid()&&dialog.dataset.naView==='inbox'){void openLinked(rid);return true}
   return false
 }
 launch=rid
 id('openNotifications').click()
 if(!dialog.open){launch=null;return false}
 return true
}
async function openLinked(rid){
 const ctx=api,gen=serial
 const valid=()=>ctx?.valid()&&api===ctx&&gen===serial&&!thread
 const found=events.find(x=>x.quickAskRecipientId===rid&&x.response==='yes')
 if(found){openThread(found);return}
 try{
   for(const direction of ['sent','received']){
     const result=await ctx.request('quick-ask/list',{direction,recipientId:rid})
     if(!valid())return
     const r=result.items.find(item=>item.recipientId===rid&&item.response==='yes')
     if(r){
       openThread({...r,quickAskRecipientId:rid,actor:{username:r.username},readAt:true,
        kind:direction==='sent'?'quick_ask_response':'quick_ask_request',offerStatus:r.status})
       return
     }
   }
 }catch(e){}
 if(valid())status.textContent=tr('This conversation is no longer available.','Esta conversación ya no está disponible.')
}
function openThread(x){
 shownThread=shownChoices=null
 scroll=dialog.scrollTop;thread=x;retry=null;input.value='';menu.hidden=true
 input.placeholder=tr('Reply…','Responder…');input.setAttribute('aria-label',input.placeholder);send.setAttribute('aria-label',tr('Send','Enviar'))
 shell();tabs.hidden=true;history.replaceChildren(api.translate(el('p','wu-theirs'),original(x)));list.replaceChildren(history,form)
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
   if(first&&!ask(thread)){await respond(thread,'yes',body);return}
   if(retry?.body!==body)retry={body,clientId:crypto.randomUUID()}
   rememberReply()
   saving=true
   await loadMessages(retry)
 }finally{
   saving=false
   input.readOnly=false;send.disabled=false;send.textContent='↑'
   form.removeAttribute('aria-busy')
 }
}
setInterval(()=>{if(thread&&!choiceSheet&&!saving&&api?.valid()&&!document.hidden&&dialog.dataset.naView==='inbox')loadMessages()},10000)
dialog.addEventListener('close',()=>{
 shownThread=shownChoices=null;launch=null;choiceSheet?.close();serial++;sentGeneration++;waitingOnly=false;sent=[];sentNext=null;sentLoading=false;sentError=false;thread=null;tab=0;api=null;events=[];input.value='';history.replaceChildren();menu.replaceChildren();shell();undo.replaceChildren();clearTimeout(expiry)
 pending.forEach(clearTimeout);pending.clear();hidden.clear()
})
// Resolve only against the current account's visible inbox.
function revealAlert(notificationId){
 if(!api?.valid())return false
 const item=events.find(x=>(x.id===notificationId||x.quickAskNoticeIds?.includes(notificationId)||x.editBatch?.some(pair=>pair[0]===notificationId))&&!hidden.has(x.id))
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
window.wuts={rank,proposed,clearDrafts,revealAlert,sending:()=>saving,paused:()=>!!thread||saving||!menu.hidden||!!list.querySelector('details[open]'),
 render(rows,ctx){api=ctx;if(tab===2&&!sentLoading&&!thread)loadSent();events=rows.sort((a,b)=>Date.parse(b.createdAt)-Date.parse(a.createdAt));draw()}}
})()
