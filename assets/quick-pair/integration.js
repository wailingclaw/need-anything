(() => {
  'use strict'
  const by = id => document.getElementById(id)
  const spanish = {
    'Quick Offers':'Ofertas rápidas','Quick Ask':'Pide algo','Thoughtfulness in motion.':'La consideración en movimiento.',
    'Groceries':'Supermercado','Food & Drinks':'Comida y bebidas','Shopping':'Compras','Errands':'Recados','Something Else':'Otra cosa',
    'Choose people or groups':'Elige personas o grupos','What do you need?':'¿Qué necesitas?','Send Quick Ask':'Enviar solicitud',
    'People':'Personas','Groups':'Grupos','Cancel':'Cancelar','Done':'Listo','Send to':'Enviar a','Remove':'Quitar','Sent':'Enviado',
    'Search people and groups':'Buscar personas y grupos','Select the people or groups who should receive this request.':'Elige quién recibirá la solicitud.'
  }
  const translate = text => document.documentElement.lang.startsWith('es') && spanish[text] || window.naT?.(text) || text

  function mountOffers() {
    const landing=by('qaLanding')
    if(!landing||by('wnQuickOffersApproved')||typeof mountQuick!=='function')return
    const root=document.createElement('section')
    root.id='wnQuickOffersApproved'
    landing.prepend(root)
    mountQuick(root,'offers',{
      action:()=>{},
      offer:key=>{
        const category={groceries:'groceries',food:'food_drinks',shopping:'shopping',errands:'errands',other:'other'}[key]
        const control=by('qaCategories')?.querySelector(`[data-qa-category="${category}"]`)
        if(!control)throw new Error('Offer category is unavailable.')
        control.click()
      }
    },'/assets/quick-pair/art/',{translate})
  }

  function picker() {
    let dialog=by('wnQuickPairPicker')
    if(dialog)return dialog
    dialog=document.createElement('dialog')
    dialog.id='wnQuickPairPicker'
    dialog.innerHTML='<h2>Send to</h2><p class="wnqp-help">Select the people or groups who should receive this request.</p><input class="wnqp-search" type="search" placeholder="Search people and groups" aria-label="Search people and groups"><div class="wnqp-list"></div><div class="wnqp-actions"><button type="button" class="wnqp-cancel">Cancel</button><button type="button" class="wnqp-confirm">Done</button></div>'
    document.body.append(dialog)
    return dialog
  }

  function availableRecipients(){
    const rows=[]
    for(const [kind,id] of [['person','wnQRPeople'],['group','wnQRGroups']]){
      for(const source of by(id)?.querySelectorAll('button[data-qr-key]')||[]){
        rows.push({kind,id:source.dataset.qrKey,name:(source.lastElementChild || source).textContent.trim()})
      }
    }
    return rows
  }

  function chooseRecipients(current,commit,offerRows=null){
    const dialog=picker(),list=dialog.querySelector('.wnqp-list')
    const chosen=new Map(current.map(item=>[item.kind+':'+item.id,item]))
    list.replaceChildren()
    const done=dialog.querySelector('.wnqp-confirm')
    const paintCount=()=>{done.textContent=translate('Done')+(chosen.size?' ('+chosen.size+')':'')}
    dialog.setAttribute('aria-labelledby','wnToHeading')
    dialog.querySelector('h2').id='wnToHeading'
    const rows=offerRows||availableRecipients()

    const emptyPicker=rows.length===0,es=document.documentElement.lang.startsWith('es')
    dialog.querySelector('.wnqp-search').hidden=emptyPicker
    done.hidden=emptyPicker
    dialog.querySelector('.wnqp-actions').style.gridTemplateColumns=emptyPicker?'1fr':''
    if(emptyPicker){
      const empty=document.createElement('p');empty.className='wnqp-empty'
      empty.textContent=es?'Conéctate con alguien para empezar. Vuelve a tu borrador cuando acepte.':'Connect with someone first. Return to your draft once they accept.'
      const find=document.createElement('button')
      find.type='button';find.className='full wnFirstContact';find.textContent=es?'Buscar a alguien':'Find a person'
      find.onclick=()=>{dialog.close('find');window.wnFindContact(true)}
      list.append(empty,find)
    }
    for(const kind of ['person','group']){
      const matching=rows.filter(item=>item.kind===kind)
      if(!matching.length)continue
      const heading=document.createElement('h3')
      heading.className='wnqp-group-title';heading.textContent=translate(kind==='person'?'People':'Groups')
      list.append(heading)
      for(const item of matching){
      const key=item.kind+':'+item.id,b=document.createElement('button')
      b.type='button';b.className='wnqp-choice';b.textContent=item.name
      b.dataset.initial=kind==='group'?'✦':(Array.from(item.name.replace(/^@/,'').trim())[0]||'•').toUpperCase()
      b.setAttribute('aria-label',item.name)
      b.setAttribute('aria-pressed',String(chosen.has(key)))
      b.onclick=()=>{if(chosen.has(key))chosen.delete(key);else chosen.set(key,item);b.setAttribute('aria-pressed',String(chosen.has(key)));paintCount();hint.textContent=''}
      list.append(b)
      }
    }
    dialog.querySelector('h2').textContent=translate('Send to')
    const hint=dialog.querySelector('.wnqp-help')
    const art=by('wnRDashboard')?.querySelector('[data-kind="people"] img')||by('wnRPeopleNav')?.querySelector('img')
    if(art){const img=document.createElement('img');img.src=art.src;img.alt='';dialog.querySelector('h2').prepend(img)}
    hint.textContent='';hint.setAttribute('role','status')
    const none=document.createElement('p');none.hidden=true;none.setAttribute('role','status')
    none.textContent=document.documentElement.lang.startsWith('es')?'No hay coincidencias.':'No matches. Try another name.'
    list.append(none)
    const search=dialog.querySelector('.wnqp-search')
    search.value='';search.placeholder=translate('Search people and groups')
    search.setAttribute('aria-label',search.placeholder)
    search.oninput=()=>{const query=search.value.trim().toLowerCase();list.querySelectorAll('.wnqp-choice').forEach(b=>b.hidden=!!query&&!b.textContent.toLowerCase().includes(query));list.querySelectorAll('.wnqp-group-title').forEach(h=>{let next=h.nextElementSibling,visible=false;while(next&&!next.classList.contains('wnqp-group-title')){if(next.classList.contains('wnqp-choice')&&!next.hidden)visible=true;next=next.nextElementSibling}h.hidden=!visible});none.hidden=!rows.length||!!list.querySelector('.wnqp-choice:not([hidden])')}
    dialog.querySelector('.wnqp-cancel').textContent=translate('Cancel')
    paintCount()
    dialog.querySelector('.wnqp-cancel').onclick=()=>dialog.close('cancel')
    dialog.querySelector('.wnqp-confirm').onclick=()=>{
      const items=[...chosen.values()]
      if(items.filter(x=>x.kind==='person').length>20||items.filter(x=>x.kind==='group').length>5){
        hint.textContent=document.documentElement.lang.startsWith('es')?'Hasta 20 personas y 5 grupos.':'Choose up to 20 people and 5 groups.';return
      }
      if(commit(items)!==false)dialog.close('done')
    }
    dialog.showModal();list.scrollTop=0
  }

  function awaitExistingSend(){
    return new Promise((resolve,reject)=>{
      const success=by('wnQRSuccess'),status=by('wnQRStatus')
      let finished=false
      const done=(error)=>{if(finished)return;finished=true;observer.disconnect();clearTimeout(timer);error?reject(error):resolve({ok:true})}
      const check=()=>{
        if(success&&!success.hidden)return done()
        const message=status?.textContent?.trim()
        if(message)return done(new Error(message))
      }
      const observer=new MutationObserver(check)
      observer.observe(by('wnQuickRequest'),{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden']})
      const timer=setTimeout(()=>done(new Error(document.documentElement.lang.startsWith('es')?'Envío sin confirmar. Revisa Mis solicitudes.':'Send unconfirmed. Check My Asks.')),30000)
      check()
    })
  }

  async function sendThroughExisting({recipients,message}){
    const wanted=new Set(recipients.map(item=>item.id))
    const controls=[...by('wnQRPeople').querySelectorAll('button[data-qr-key]'),...by('wnQRGroups').querySelectorAll('button[data-qr-key]')]
    if(!wanted.size||[...wanted].some(id=>!controls.some(c=>c.dataset.qrKey===id)))throw Error(document.documentElement.lang.startsWith('es')?'Vuelve a elegir a quién enviar la solicitud.':'Choose people or groups again.')
    for(const control of controls){
      const selected=control.getAttribute('aria-pressed')==='true'
      if(selected!==wanted.has(control.dataset.qrKey))control.click()
    }
    const field=by('wnQRText')
    field.value=message
    field.dispatchEvent(new Event('input',{bubbles:true}))
    const result=awaitExistingSend()
    by('wnQRForm').requestSubmit()
    return result
  }

  function mountAsk(){
    const compose=by('wnQRCompose')
    if(!compose||by('wnQuickAskApproved')||typeof mountQuick!=='function')return
    const root=document.createElement('section')
    root.id='wnQuickAskApproved'
    compose.prepend(root)
    const ui=mountQuick(root,'ask',{
      action:()=>{},pick:chooseRecipients,send:sendThroughExisting
    },'/assets/quick-pair/art/',{translate})
    const qr=by('wnQuickRequest')
    const close=by('wnQRClose')
    new MutationObserver(()=>{if(!close.disabled)ui.update()}).observe(close,{attributes:true,attributeFilter:['disabled']})
    new MutationObserver(()=>{if(!qr.open)ui.reset()}).observe(qr,{attributes:true,attributeFilter:['open']})
  }

  function keepQuickAskLabel(){
    const nav=by('navQuickRequest')
    if(!nav)return
    const sync=()=>{
      const label=translate('Quick Ask')
      if(nav.lastElementChild?.textContent!==label)nav.lastElementChild.textContent=label
      nav.setAttribute('aria-label',label)
    }
    sync();new MutationObserver(sync).observe(nav,{subtree:true,childList:true,characterData:true})
  }

  function offerForm(){
    const picker=by('qaRecipientPicker'), form=by('qaCompose')
    if(!picker||!form||by('wnChooseOffer'))return
    const fold=document.createElement('details'), label=document.createElement('summary')
    fold.id='wnChooseOffer'
    const icon=picker.querySelector('summary img')?.cloneNode()
    if(icon)label.append(icon)
    const copy=document.createElement('span')
    label.append(copy)
    form.prepend(fold)
    fold.append(label,picker)
    label.onclick=e=>{
      if(typeof window.wnOfferPeople!=='function')return
      e.preventDefault()
      window.wnOfferPeople(chooseRecipients)
    }
    by('qaDialog').addEventListener('close',()=>by('wnQuickPairPicker')?.close())
    fold.after(form.querySelector(".qa-preview"))
    const sync=()=>{
      fold.hidden=picker.hidden
      if(form.hidden)fold.open=false
      const selected=[...picker.querySelectorAll('button[data-id][aria-pressed=true]')]
      const n=selected.length
      copy.textContent=n===1?(selected[0].querySelector('.qa-person-label,.wn-group-name')||selected[0]).textContent:translate('Choose people or groups')+(n?' ('+n+')':'')
    }
    const watch=new MutationObserver(sync)
    watch.observe(picker,{subtree:true,childList:true,attributes:true,attributeFilter:['hidden','aria-pressed']})
    watch.observe(form,{attributes:true,attributeFilter:['hidden']})
    watch.observe(document.documentElement,{attributes:true,attributeFilter:['lang']})
    sync()
    const place=by('wnQAPlace')
    by('wnTimerSendRow').before(place)
    const title=by('qaTitle'), mark=form.querySelector('.wn-ref-offer-mark')
    if(mark&&title){
      title.before(mark)
      by('qaCategories').addEventListener('click',e=>{
        const button=e.target.closest('[data-qa-category]')
        if(!button)return
        const key=button.dataset.qaCategory.replace('food_drinks','food')
        const icon=by('wnQuickOffersApproved').querySelector('[data-category="'+key+'"] .pair-icon')
        if(icon)mark.replaceChildren(icon.cloneNode(true))
      },true)
    }
  }
  function nativeArt(){
    const source=by('qaCategories')
    function sync(){
      for(const native of source.querySelectorAll('[data-qa-category]')){
        const key=native.dataset.qaCategory.replace('food_drinks','food')
        const icon=document.querySelector('#wnQuickOffersApproved [data-category="'+key+'"] .pair-icon')
        if(icon)icon.style.backgroundImage=native.style.getPropertyValue('--wn-r-category')
      }
      const people=document.querySelector('#wnRDashboard [data-kind="people"] img')||by('wnRPeopleNav')?.querySelector('img')
      if(people)for(const el of document.querySelectorAll('.pair-people,#wnChooseOffer>summary img')){
        if(el.tagName==='IMG')el.src=people.src
        else el.style.backgroundImage='url("'+people.src+'")'
      }
    }
    const watch=new MutationObserver(sync)
    for(const node of [source,by('wnRDashboard'),by('wnRPeopleNav')])if(node)watch.observe(node,{subtree:true,childList:true,attributes:true,attributeFilter:['style','src']})
    sync()
  }
  function mount(){mountOffers();offerForm();mountAsk();keepQuickAskLabel();nativeArt()}
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount,{once:true});else mount()
})()
