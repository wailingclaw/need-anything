// Plain browser script. Mount in a dedicated empty section above the app's shared navigation.
function mountQuick(root, mode, handlers, assets = 'art/', options = {}) {
  const ask = mode === 'ask'
  if (!ask && mode !== 'offers') throw new Error('Expected ask or offers')
  const t = options.translate || (text => text)
  // Use the original pixels, with a transparent SVG viewport outside the silhouette.
  function illustration(name,viewBox,w,h,outline) {
    const url=new URL(name+'.png',new URL(assets,document.baseURI)).href
    const id='wn-'+mode+'-outline'
    return `<svg aria-hidden="true" viewBox="${viewBox}" overflow="hidden">
      <defs><clipPath id="${id}"><path d="${outline}"/></clipPath></defs>
      ${ask ? `<defs><radialGradient id="wnAskLight">
        <stop stop-color="#aeffef" stop-opacity=".62"/>
        <stop offset=".42" stop-color="#63ffd7" stop-opacity=".26"/>
        <stop offset="1" stop-color="#54efcf" stop-opacity="0"/>
      </radialGradient></defs>
      <ellipse cx="316" cy="235" rx="83" ry="94" fill="url(#wnAskLight)"/>` : ''}
      <image clip-path="url(#${id})" width="${w}" height="${h}" href="${url}"/>
    </svg>`
  }
  const hero = ask ? illustration('ask','0 140 1086 407',1086,1448,
    'M51 442 C-39 319 93 153 226 240 Q263 264 264 309 Q289 333 282 367 L323 373 Q319 345 332 332 Q317 302 332 266 L300 203 Q298 194 309 192 L332 185 Q342 184 365 235 Q375 232 386 245 Q405 246 423 282 Q436 277 439 291 C474 282 487 322 514 364 Q536 358 557 366 Q557 352 568 346 L625 233 Q651 177 735 206 Q750 200 764 207 L820 173 Q864 124 900 164 Q930 203 854 268 L937 391 Q947 411 927 427 Q935 428 947 449 L993 470 Q998 474 997 480 L1022 485 Q1040 486 1044 509 Q1054 516 1051 533 L1013 543 H853 L839 536 L848 483 Q827 494 812 472 L791 437 L691 541 L76 544 Q32 538 44 486 Q26 458 51 442Z') : ''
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
  // The app shell owns the live bell and profile.
  function setCount() {}
  const body = root.querySelector('.body')
  if (!ask) {
    body.classList.add('grid')
    const entries = [
      ['groceries','Groceries'], ['food','Food & Drinks'],
      ['shopping','Shopping'], ['errands','Errands'], ['other','Something Else']
    ]
    for (const [key,label] of entries) {
      const b = button(t(label),()=>handlers.offer(key),'<span class="pair-icon" aria-hidden="true"></span>')
      b.className='category'
      b.dataset.category=key
      b.append(document.createTextNode(t(label)))
      body.append(b)
    }
    const courier=document.createElement('div')
    courier.className='courier'
    courier.innerHTML=illustration('offer-character','0 120 1024 450',1024,1536,
      'M609 248 C615 183 668 137 732 136 C841 134 897 270 806 335 L790 346 Q809 368 804 386 L810 388 L832 335 Q836 321 850 321 H887 Q905 322 896 344 L875 396 Q888 411 882 425 Q897 437 897 448 Q911 454 914 481 H612 Q626 519 608 547 L602 544 Q589 564 582 550 Q568 555 568 537 Q551 546 556 519 Q560 501 550 493 L532 486 Q522 495 500 486 L471 480 Q445 471 443 435 Q444 399 499 378 Q521 368 545 371 Q562 362 578 363 L591 329 Q596 314 644 323 Q610 297 609 248Z')
    courier.setAttribute('aria-hidden','true')
    body.append(courier)
    return {setCount}
  }
  const path = d => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${d}"/></svg>`
  body.innerHTML = `<div class="to"><span class="pair-people" aria-hidden="true"></span></div><textarea></textarea><button type="button" class="send" disabled>${path('M2 9L22 2 15 22 10 14 2 9ZM10 14L22 2M10 14V20L13 17')}</button><span role="status" hidden></span>`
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
    if(send.disabled||busy||!recipients.length||!field.value.trim())return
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
  return {setRecipients,setCount,reset,update}
}
