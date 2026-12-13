// Plain browser script. Mount in a dedicated empty section above the app's shared navigation.
function mountQuick(root, mode, handlers, assets = 'art/', options = {}) {
  const ask = mode === 'ask'
  if (!ask && mode !== 'offers') throw new Error('Expected ask or offers')
  const t = options.translate || (text => text)
  const src = new URL(mode+'.png', new URL(assets, document.baseURI)).href
  // The original raster is an art atlas. Only the specified illustration regions render.
  function sprite(box, clip = 'none') {
    return `<svg aria-hidden="true" viewBox="${box}" overflow="hidden"><image width="1086" height="1448" href="${src}" style="clip-path:${clip}"/></svg>`
  }
  const hero = ask ? sprite('0 0 1086 547','polygon(0px 166px,600px 166px,600px 108px,1086px 108px,1086px 547px,0px 547px)') : ''
  root.classList.add('wnq')
  root.innerHTML = `<header class="${ask?'ask-head':'offers-head'}"><div class="brand">WutNeed?</div><h1></h1>${ask?'':'<p class="tagline"></p>'}${hero}<div class="tools"></div></header><div class="body"></div>`
  root.querySelector('h1').textContent = t(ask?'Quick Ask':'Quick Offers')
  if (!ask) root.querySelector('.tagline').textContent = t('Thoughtfulness in motion.')
  const tools = root.querySelector('.tools')
  function button(label, run, markup) {
    const b = document.createElement('button')
    b.type = 'button'
    b.setAttribute('aria-label',label)
    b.innerHTML = markup
    b.onclick = run
    return b
  }
  if (options.headerActions) tools.append(options.headerActions)
  else {
    const bell = button(t('Notifications'),()=>handlers.action('Notifications'),sprite(ask?'860 29 70 64':'870 33 66 60','polygon(0px 0px,907px 0px,907px 37px,941px 65px,941px 100px,0px 100px)'))
    const badge = document.createElement('small')
    badge.hidden = true
    bell.append(badge)
    tools.append(bell,button(t('Profile'),()=>handlers.action('Profile'),sprite('962 12 88 86')))
    setCount(options.unread)
  }
  function setCount(n) {
    const badge = tools.querySelector(':scope > button > small')
    if (options.headerActions || !badge) return
    badge.hidden = !(n>0)
    badge.textContent = n>99?'99+':String(n||0)
    badge.parentNode.setAttribute('aria-label', t('Notifications')+(n>0?' ('+badge.textContent+')':''))
  }
  const body = root.querySelector('.body')
  if (!ask) {
    body.classList.add('grid')
    const entries = [
      ['groceries','Groceries',552], ['food','Food & Drinks',683],
      ['shopping','Shopping',809], ['errands','Errands',935], ['other','Something Else',1060]
    ]
    const art=new URL('offer-character.png?v=hoodie1',new URL(assets,document.baseURI)).href
    // Display only artwork regions. Text, controls and account state stay live.
    function region(box) {
      return `<svg aria-hidden="true" viewBox="${box}" overflow="hidden"><image width="1024" height="1536" href="${art}"/></svg>`
    }
    for (const [key,label,center] of entries) {
      const b = button(t(label),()=>handlers.offer(key),region('80 '+(center-54)+' 108 108'))
      b.className='category'
      b.dataset.category=key
      b.append(document.createTextNode(t(label)))
      body.append(b)
    }
    const courier=document.createElement('div')
    courier.className='courier'
    // Clip the original art at y=481. Only the fingers cross the panel edge.
    courier.innerHTML=region('0 120 1024 450').replace('<image ',`<defs><clipPath id="wnSleeve"><path d="M608 248 C626 95 842 98 852 249 Q853 303 797 348 L819 391 832 334 Q835 320 851 320 H889 Q904 321 897 343 L879 399 883 424 Q911 442 914 481 H610 Q626 513 609 544 L601 544 Q587 568 582 551 Q570 554 567 539 Q548 547 556 520 L556 508 549 492 535 485 Q505 496 473 481 C415 466 444 374 544 371 Q561 360 578 363 L595 324 Q604 315 643 323 Q606 290 608 248Z"/></clipPath></defs><image clip-path="url(#wnSleeve)" `)
    courier.setAttribute('aria-hidden','true')
    body.append(courier)
    return {setCount}
  }
  const path = d => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${d}"/></svg>`
  body.innerHTML = `<div class="to">${sprite('53 569 86 86')}</div><textarea></textarea><button type="button" class="send" disabled>${path('M2 9L22 2 15 22 10 14 2 9ZM10 14L22 2M10 14V20L13 17')}</button><span role="status" hidden></span>`
  const row=body.firstChild, field=body.querySelector('textarea'), send=body.querySelector('.send'), status=body.lastChild
  const add=button(t('Choose people or groups'),()=>handlers.pick([...recipients],setRecipients),path('M11 2a10 10 0 1 0 .01 0M6 16q3-5 6 0M9 8a1.6 1.6 0 1 0 .01 0M14 12h5m-2.5-2.5v5'))
  add.className='add'
  add.replaceChildren(row.firstElementChild,t('Choose people or groups'))
  send.querySelector('svg').remove()
  row.append(add)
  field.placeholder=t('What do you need?')
  field.setAttribute('aria-label',field.placeholder)
  send.append(t('Send Request'))
  let recipients=[], busy=false
  function update(){
    send.disabled=busy||!recipients.length||!field.value.trim()
    row.querySelectorAll('button').forEach(b=>b.disabled=busy)
  }
  function setRecipients(items){
    if(busy)return
    recipients=[...new Map(items.map(x=>[JSON.stringify([x.kind,x.id]),x])).values()]
    row.querySelectorAll('.chip').forEach(el=>el.remove())
    recipients.forEach((item,i)=>{
      const b=button(t('Remove')+' '+item.name,()=>setRecipients(recipients.filter((_,j)=>j!==i)),'')
      b.className='chip'
      b.textContent=item.name+' ×'
      row.insertBefore(b,add)
    })
    update()
  }
  field.oninput=()=>{status.hidden=true;update()}
  send.onclick=async()=>{
    if(send.disabled||busy)return
    busy=true
    update()
    field.readOnly=true
    status.hidden=true
    try {
      const result=await handlers.send({recipients:[...recipients],message:field.value.trim()})
      if(result===false||result?.ok===false) throw new Error('Send failed')
      field.value=''
      status.textContent=t('Sent')
    } catch (error) {
      status.textContent=error?.message||t('Could not send. Please try again.')
    } finally {
      status.hidden=false
      busy=false
      field.readOnly=false
      update()
    }
  }
  setRecipients(options.recipients||[])
  function reset(){
    if(busy)return
    field.value=''
    status.hidden=true
    setRecipients([])
  }
  return {setRecipients,setCount,reset}
}
