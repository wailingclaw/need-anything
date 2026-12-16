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
      <image clip-path="url(#${id})" width="${w}" height="${h}" data-src="${url}"/>
    </svg>`
  }
  const hero = ask ? illustration('ask','0 137 1086 409',1086,1448,
    'M51 442 C-31 354 52 195 174 216 C214 220 264 245 265 286 C282 312 290 342 282 369 L323 373 Q319 345 332 332 Q317 302 332 266 L300 203 Q298 194 309 192 L332 185 Q342 184 365 235 Q375 232 386 245 Q405 246 423 282 Q436 277 439 291 C474 282 487 322 514 364 Q536 358 557 366 Q557 352 568 346 L625 233 Q651 177 735 206 Q750 200 764 207 L820 173 Q864 124 900 164 Q930 203 854 268 L937 391 Q947 411 927 427 Q935 428 947 449 L993 470 Q998 474 997 480 L1022 485 Q1040 486 1044 509 Q1054 516 1051 533 L1013 543 H853 L839 536 L848 483 Q827 494 812 472 L791 437 L691 541 L76 544 Q32 538 44 486 Q26 458 51 442Z') : ''
  root.classList.add('wnq')
  root.innerHTML = `<header class="${ask?'ask-head':'offers-head'}"><div class="brand">WutNeed?</div><h1></h1>${ask?'':'<p class="tagline"></p>'}${hero}<div class="tools"></div></header><div class="body"></div>`
  if (ask) {
    const picture = root.querySelector('.ask-head image')
    const dialog = root.closest('dialog')
    const show = () => picture.setAttribute('href',picture.dataset.src)
    if (!dialog || dialog.open) show()
    else {
      const firstOpen = new MutationObserver(() => {
        if (!dialog.open) return
        firstOpen.disconnect()
        show()
      })
      firstOpen.observe(dialog,{attributes:true,attributeFilter:['open']})
    }
  }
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
    const mascot=document.createElement('img')
    mascot.loading='lazy'
    mascot.src='/assets/quick-offers-jersey.svg'
    mascot.alt=''
    courier.append(mascot)
    courier.setAttribute('aria-hidden','true')
    body.append(courier)
    function relabel(){
      root.querySelector('h1').textContent=t('Quick Offers')
      root.querySelector('.tagline').textContent=t('Thoughtfulness in motion.')
      for(const [k,v] of entries){
        const button=root.querySelector('[data-category="'+k+'"]')
        button.lastChild.textContent=t(v);button.setAttribute('aria-label',t(v))
      }
    }
    new MutationObserver(relabel).observe(document.documentElement,{attributes:true,attributeFilter:['lang']})
    return {setCount}
  }

  const es=document.documentElement.lang.startsWith('es')
  const view=mountQuickAsk(body,{
    labels:{choose:t('Choose people or groups'),question:t('What do you need?'),send:t('Send Quick Ask'),
      remove:t('Remove'),sent:t('Sent'),...(es?{to:'Para',add:'Añadir personas o grupos',sending:'Enviando…',
      failed:'No se confirmó el envío. Revisa Mis solicitudes antes de volver a intentarlo.',pickError:'No se pudieron abrir los destinatarios.'}:
      {failed:'Send unconfirmed. Check My Asks before retrying.'})},
    maxLength:document.getElementById('wnQRText')?.maxLength,
    pick:current=>new Promise((resolve,reject)=>{
      handlers.pick(current,items=>resolve(items.map(r=>({...r,label:r.name}))))
      document.getElementById('wnQuickPairPicker').addEventListener('close',()=>resolve(null),{once:true})
    }),
    send:async draft=>(await handlers.send(draft))?.ok===true
  })
  function relabel(){
    const es=document.documentElement.lang.startsWith('es')
    root.querySelector('h1').textContent=t('Quick Ask')
    view.relabel({choose:t('Choose people or groups'),question:t('What do you need?'),send:t('Send Quick Ask'),
      remove:t('Remove'),sent:t('Sent'),to:es?'Para':'To',add:es?'Añadir personas o grupos':'Add people or groups',
      sending:es?'Enviando…':'Sending…',failed:es?'Revisa Mis solicitudes antes de volver a intentarlo.':'Check My Asks before retrying.',
      pickError:es?'No se pudieron abrir los destinatarios.':'Could not open recipients.'})
  }
  new MutationObserver(relabel).observe(document.documentElement,{attributes:true,attributeFilter:['lang']})
  return {setCount,update:view.update,reset:view.reset}

// Mount the reclining artwork and composer together in one empty slot below the existing heading.
function mountQuickAsk(slot, options) {
  const { pick, send, change, labels = {}, variant = 'conversation' } = options;
  if (typeof pick !== 'function' || typeof send !== 'function' || slot.children.length)
    throw new Error('Quick Ask requires an empty slot and picker and send callbacks.');
  const t = {to:'To', choose:'Choose people or groups', add:'Add people or groups',
    remove:'Remove', question:'What do you need?', send:'Send Quick Ask',
    sending:'Sending…', sent:'Request sent', failed:'Could not send. Your draft is saved here.',
    pickError:'Could not open recipients. Try again.', ...labels};
  const root = document.createElement('div');
  root.className = 'wnqa';
  root.dataset.layout = variant === 'mint' ? 'mint' : 'conversation';
  root.innerHTML = `
    <div class="qa-to">
      <button type="button" class="qa-pick"><span class="qa-icon" aria-hidden="true"></span><span></span></button>
      <div class="qa-chips"></div>
      <button type="button" class="qa-plus">+</button>
    </div>
    <div class="qa-write"><textarea rows="2"></textarea></div>
    <button type="button" class="qa-send">
      <svg aria-hidden="true" viewBox="0 0 24 24" width="23" height="23" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M2 10 22 2l-8 20-4-8Z M10 14 22 2"/></svg><span></span>
    </button>
    <div class="qa-status" role="status" aria-live="polite"></div>`;
  const el = s => root.querySelector(s);
  const input = el('textarea'), submit = el('.qa-send'), status = el('.qa-status');
  const plus = el('.qa-plus'), choose = el('.qa-pick'), chips = el('.qa-chips');
  el('.qa-icon').classList.add('pair-people');
  plus.setAttribute('aria-label', t.add);
  choose.setAttribute('aria-label', t.choose);
  input.placeholder = t.question;
  input.setAttribute('aria-label', t.question);
  if (options.maxLength) input.maxLength = options.maxLength;
  input.value = options.message ?? '';
  let recipients = [], pending = '', disposed = false;
  const snapshot = () => ({recipients:recipients.slice(), message:input.value});
  function fit() {
    input.style.height = 'auto';
    input.style.height = input.scrollHeight + 'px';
  }
  function update() {
    const busy = Boolean(pending);
    input.readOnly = pending === 'send';
    choose.disabled = plus.disabled = busy;
    for (const b of chips.children) b.disabled = busy;
    const label = pending === 'send' ? t.sending : t.send;
    submit.disabled = busy || !recipients.length || !input.value.trim();
    submit.setAttribute('aria-label', label);
    submit.title = label;
    submit.querySelector('span').textContent = label;
    root.setAttribute('aria-busy',String(busy));
  }
  function render(list) {
    const unique = new Map();
    for (const r of list) {
      if (r.id == null || !r.label) throw new Error('Missing recipient id or label');
      unique.set(JSON.stringify([r.kind, r.id]),r);
    }
    recipients = [...unique.values()];
    choose.lastElementChild.textContent = recipients.length ? t.to : t.choose;
    chips.replaceChildren();
    recipients.forEach((r,i) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('aria-label', t.remove + ' ' + r.label);
      const name = document.createElement('span');
      name.textContent = r.label;
      b.append(name, ' ×');
      b.onclick = () => {
        if (pending) return;
        render(recipients.filter((_,n) => n !== i));
        (chips.children[i] || chips.lastElementChild || choose).focus();
        status.textContent = '';
        change?.(snapshot());
      };
      chips.append(b);
    });
    update();
  }
  plus.onclick = choose.onclick = async () => {
    if (pending) return;
    pending = 'pick'; status.textContent = ''; update();
    try {
      const list = await pick(recipients.slice());
      if (!disposed && list != null) { render(list); change?.(snapshot()); }
    } catch { status.textContent = t.pickError; }
    finally { pending = ''; update(); if (!disposed) choose.focus(); }
  };
  input.oninput = () => {status.textContent = ''; fit(); update(); change?.(snapshot());};
  submit.onclick = async () => {
    if (pending || submit.disabled) return;
    if (!navigator.onLine) {
      status.textContent = document.documentElement.lang.startsWith('es') ? 'Sin conexión. Reconéctate y pulsa Enviar.' : 'Offline. Reconnect and tap Send.';
      return;
    }
    pending = 'send'; status.textContent = t.sending; update();
    try {
      const result = await send({...snapshot(), message:input.value.trim()});
      if (disposed) return;
      if (result !== true) throw new Error('Unconfirmed');
    } catch {
      if (!disposed) {
        const detail = root.closest('#wnQuickRequest')?.querySelector('#wnQRStatus');
        status.textContent = detail?.textContent?.trim() || t.failed;
        if (detail) detail.textContent = '';
      }
      return;
    } finally {pending = ''; update();}
    input.value = ''; render([]); fit(); status.textContent = t.sent;
    choose.focus(); change?.(snapshot());
  };
  render(options.recipients ?? []);
  slot.classList.add('wnqa-stack');
  slot.append(root);
  fit();
  let width = 0;
  const observer = new ResizeObserver(([e]) => {
    if (width !== e.contentRect.width) {width = e.contentRect.width; fit();}
  });
  observer.observe(input);
  return {snapshot, update, relabel(labels){
    Object.assign(t,labels);
    input.placeholder=t.question;input.setAttribute('aria-label',t.question);
    plus.setAttribute('aria-label',t.add);choose.setAttribute('aria-label',t.choose);
    render(recipients.slice());
  },reset(){
    if(pending==='send')return;
    input.value='';render([]);status.textContent='';fit();
  },destroy(){disposed = true; observer.disconnect(); root.remove(); slot.classList.remove('wnqa-stack');}};
}
}
