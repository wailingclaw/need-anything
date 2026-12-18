// Present the app's existing forms. No new credential storage, requests or submit handlers.
(() => {
  'use strict';
  const by = id => document.getElementById(id);
  const welcome = by('wnUWelcome'), dialog = by('identityProfileDialog');
  const guest = by('identityGuestPanel');
  if (!welcome || !guest || !by('wnRulesCheck')) return;
  const t = (en, es) => document.documentElement.lang === 'es' ? es : en;
  const make = (tag, cls) => Object.assign(document.createElement(tag), {className:cls});
  const set = (el, value) => { if (el.textContent !== value) el.textContent=value; };
  const heading = by('identityDialogHeading'), row = heading.parentElement;
  const bar = () => {
    const header = make('div','we-bar');
    header.innerHTML='<strong>WutNeed<span>?</span></strong>';
    header.append(accessButton());
    return header;
  };
  // A single accessibility mark for guests and members, independent of voice input.
  const seal=make('span','we-seal');
  seal.setAttribute('aria-hidden','true');
  seal.innerHTML='<svg viewBox="0 0 32 32" focusable="false" fill="currentColor"><circle cx="16" cy="7.5" r="3"/><path d="M6 11.4q10 3.5 20 0M16 14v5m0-1-5.5 8m5.5-8 5.5 8" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round"/><path d="M14 14h4v6h-4z"/></svg>';
  const panels=by('wnUniversal');
  const profileAccess=by('wnProfileAccess');
  const attachSeal=target=>target?.replaceChildren(seal.cloneNode(true));
  attachSeal(panels.querySelector('.wn-u-emblem'));
  profileAccess?.querySelector('img')?.replaceWith(seal.cloneNode(true));
  attachSeal(document.querySelector('.wn-u-profile-entry .wn-u-row-icon'));
  const easyShortcut=by('wnEasyShortcut');
  if(easyShortcut){
    easyShortcut.prepend(seal.cloneNode(true));
    easyShortcut.setAttribute('aria-controls','wnUniversal');
  }
  profileAccess?.setAttribute('aria-controls','wnUniversal');
  const accessButton=()=>{
    const b=make('button','we-access');
    b.type='button';b.setAttribute('aria-haspopup','dialog');b.setAttribute('aria-controls','wnUniversal');
    b.append(seal.cloneNode(true),make('span','we-access-label'));
    b.onclick=()=>welcome.dispatchEvent(new CustomEvent('wn-entry-access',{detail:b}));
    return b;
  };
  const top=bar(), authTop=bar();
  welcome.prepend(top);
  row.before(authTop);
  const heroArt=welcome.querySelector('.wn-welcome-art');
  const stage=make('div','we-stage');
  heroArt.before(stage);
  stage.append(heroArt);
  const portrait=make('div','we-portrait');
  portrait.setAttribute('aria-hidden','true');
  row.append(portrait);
  const back=make('button','we-back');
  back.type='button';
  back.innerHTML='<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M16 4 8 12l8 8" stroke="currentColor" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  heading.before(back);
  let fromWelcome=false;
  const guestBar=bar();
  by('wnEntry').prepend(guestBar);

  // Keep screen and language controls within reach. Voice stays opt-in.
  const languageLine=make('div','we-language');
  const langLabel=make('strong',''), langOptions=make('div','we-langs');
  langLabel.id='weLanguageLabel';
  langOptions.setAttribute('role','group');langOptions.setAttribute('aria-labelledby',langLabel.id);
  for(const [code,name] of [['en','English'],['es','Español']]){
    const b=make('button','');b.type='button';b.lang=code;b.textContent=name;
    b.onclick=()=>{if(!document.documentElement.lang.startsWith(code))by('languageSwitch').click();};
    langOptions.append(b);
  }
  languageLine.append(langLabel,langOptions);
  const prefs=by('wnUPreferences');
  const speech=make('details','we-tools');speech.id='wnSpeechTools';
  const speechHead=make('summary',''),voiceIcon=make('img',''),voiceLabel=make('span','');
  voiceIcon.alt='';voiceIcon.src=welcome.artFor('access');speechHead.append(voiceIcon,voiceLabel);
  const motion=by('wnUOptions').querySelector('[data-wn-pref="motion"]').closest('label');
  motion.className='we-reduce';
  const motionText=make('span','');motion.replaceChildren(motion.querySelector('input'),motionText);
  const hint=make('p','we-device-note');
  const advanced=[by('wnUIntro'),panels.querySelector('.wn-v5-activation'),panels.querySelector('.wn-u-hero'),by('wnUForm'),by('wnUConfirmBox'),panels.querySelector('.wn-u-result'),by('wnUActions'),prefs,by('wnUDisableAll')];
  speech.append(speechHead,...advanced);
  speech.addEventListener('toggle',()=>{
    if(!speech.open)panels.dispatchEvent(new Event('wn-hide-voice'));
  });
  panels.append(motion,languageLine,speech,hint);
  const how=make('dialog','we-look');how.id='wnFirstLook';
  how.setAttribute('aria-labelledby','weQuestion');
  const tools=make('div','we-look-tools');
  const previous=make('button','we-look-back');previous.type='button';
  const question=make('h2','');question.id='weQuestion';question.tabIndex=-1;
  const audience=make('div','we-for');audience.setAttribute('role','group');
  audience.setAttribute('aria-labelledby',question.id);
  const story=make('div','we-stories');story.setAttribute('aria-live','polite');story.setAttribute('aria-atomic','true');
  const next=make('button','we-continue');next.type='button';
  const note=make('p','we-safe');
  tools.append(previous,accessButton());
  how.append(tools,question,audience,story,next,note);
  document.body.append(how);
  let selected='',finish=null,fromLook=false;
  function art(key){
    const img=make('img','');img.alt='';img.src=welcome.artFor(key);return img;
  }
  const choices=[
    ['family','groups/family','Family','Familia'],
    ['friends','groups/friends','Friends','Amigos'],
    ['solo','lists','Just me','Solo yo']
  ];
  for(const [key,icon] of choices){
    const b=make('button','');b.type='button';b.dataset.for=key;
    b.append(art(icon),make('span',''));
    b.onclick=()=>{selected=selected===key?'':key;renderStory();};
    audience.append(b);
  }
  function example(key,label,words){
    const card=make('div','we-example we-'+key);
    const title=make('strong',''),copy=make('p','');
    title.textContent=label;copy.textContent=words;
    card.append(art(key),title,copy);return card;
  }
  function renderStory(){
    set(previous,t('‹  Back','‹  Atrás'));
    set(question,t('Who do you usually pick things up for?','¿Para quién sueles hacer compras?'));
    for(const [key,,en,es] of choices){
      const b=audience.querySelector('[data-for="'+key+'"]');
      set(b.lastElementChild,t(en,es));b.setAttribute('aria-pressed',String(key===selected));
    }
    if(selected==='solo'){
      story.replaceChildren(
        example('lists',t('My Lists','Mis listas'),t('Start with milk and eggs. Check them off as you shop.','Empieza con leche y huevos. Márcalos al comprar.')),
        example('privacy',t('Private until you share','Tú decides si compartes'),t('Shop on your own. You can invite someone later.','Compra por tu cuenta. Puedes invitar a alguien después.'))
      );
    }else{
      const family=selected==='family',friends=selected==='friends';
      story.replaceChildren(
        example('offers',t('Quick Offer','Oferta rápida'),
          friends?t('“I’m getting coffee. Want one?”','«Voy por café. ¿Quieres uno?»'):
          family?t('“I’m at the store. Need anything for dinner?”','«Estoy en la tienda. ¿Falta algo para la cena?»'):
          t('“I’m going to the store. Need anything?”','«Voy a la tienda. ¿Necesitas algo?»')),
        example('request',t('Quick Ask','Pide algo'),
          friends?t('“Could you grab ice on the way over?”','«¿Puedes traer hielo de camino?»'):
          family?t('“Can you bring milk on your way home?”','«¿Puedes traer leche de camino a casa?»'):
          t('“Can you pick up some eggs for me?”','«¿Me puedes traer huevos?»'))
      );
    }
    set(next,selected?t('Continue to sign up','Continuar al registro'):t('Skip to sign up','Saltar al registro'));
    set(note,t('Just examples. Nothing gets sent.','Son ejemplos. No se enviará nada.'));
  }
  function showLook(){
    renderStory();how.showModal();how.scrollTop=0;question.focus({preventScroll:true});
  }
  welcome.firstLook=callback=>{finish=callback;selected='';showLook();};
  previous.onclick=()=>how.close();
  next.onclick=()=>{
    if(!how.open||!finish)return;
    how.close();fromLook=true;fromWelcome=true;
    finish(selected||'skip');
  };
  function entryLabels(){
    for(const el of document.querySelectorAll('.we-access .we-access-label'))set(el,t('Accessibility','Accesibilidad'));
    set(langLabel,t('Language','Idioma'));
    for(const b of langOptions.children)b.setAttribute('aria-pressed',String(document.documentElement.lang.startsWith(b.lang)));
    set(motionText,t('Reduce motion','Reducir movimiento'));
    set(voiceLabel,t('Voice & quick actions','Voz y acciones rápidas'));
    set(hint,t('Settings apply on this device.','Estos ajustes se aplican en este dispositivo.'));
    if(how.open)renderStory();
    if(welcome.open){
      set(by('wnUWTitle'),t('Heading to the store?\nSee what everyone needs.','¿Vas a la tienda?\nPregunta qué hace falta.'));
      set(by('wnUWStandard'),t('Get started','Empezar'));
      set(by('wnUWLogin'),t('Sign in','Iniciar sesión'));
    }
  }


  for(const id of ['wnUWStandard','wnUWLogin']) by(id).addEventListener('click',()=>{fromWelcome=true;},true);
  back.onclick=()=>{
    if (by('identityLoginForm').hasAttribute('aria-busy') || by('identityCreateForm').querySelector('[type=submit]').disabled) return;
    const restore=fromWelcome;
    const toLook=fromLook && dialog.dataset.wnAccountMode==='create';
    if(dialog.dataset.wnAccountMode==='recover'){
      by('wnBackToSignIn').click();
      by('identityRecoverToggle').focus();
      return;
    }
    if(restore) dialog.addEventListener('close',()=>{
      if(!guest.classList.contains('hide') && !welcome.open) {
        welcome.showModal();
        if(toLook)showLook();else by('wnUWStandard').focus();
      }
    },{once:true});
    by('closeIdentityProfile').click();
  };
  const hints=[];
  for(const [id,en,es] of [
    ['identityNewUsername','3–24 letters, numbers or underscores','3–24 letras, números o guiones bajos'],
    ['identityNewPassword','8–128 characters','8–128 caracteres']
  ]){
    const hint=make('small','we-hint');
    hint.id=id+'Hint';
    by(id).setAttribute('aria-describedby',hint.id);
    by(id).after(hint);
    hints.push([hint,en,es]);
  }
  const maskers=['identityPassword','identityNewPassword'].map(id=>{
    const input=by(id), box=make('div','we-password'), show=make('button','we-show');
    input.before(box);
    box.append(input,show);
    show.type='button';
    show.setAttribute('aria-controls',id);
    function mask(hidden){
      input.type=hidden?'password':'text';
      set(show,hidden?t('Show','Mostrar'):t('Hide','Ocultar'));
      show.setAttribute('aria-label',hidden?t('Show password','Mostrar contraseña'):t('Hide password','Ocultar contraseña'));
    }
    show.onclick=()=>mask(input.type==='text');
    input.form.addEventListener('reset',()=>mask(true));
    input.form.addEventListener('submit',()=>mask(true),true);
    return mask;
  });
  const privacy=guest.querySelector('.wn-signup-privacy');
  const toggle=by('identityNewDiscoverable');
  const label=toggle.closest('label');
  const help=make('small','we-hint');
  help.id='we-search-help';
  toggle.setAttribute('aria-describedby',help.id);
  const title=make('span','we-search');
  label.append(title,toggle);
  // Keep the native control and its existing change handler.
  privacy.replaceWith(label,help);
  by('identityLoginForm').querySelector('[type=submit]').before(by('identityRecoverToggle'));
  function update(){
    const create=dialog.dataset.wnAccountMode==='create';
    entryLabels();
    back.setAttribute('aria-label',t('Back','Atrás'));
    for(const [hint,en,es] of hints)set(hint,t(en,es));
    set(title,t('Username search','Búsqueda por usuario'));
    set(help,t('People who know your exact @username can send you a request.','Quien conozca tu @usuario exacto puede enviarte una solicitud.'));
    set(guest.querySelector('label[for=identityNewPassword]'),t('Password','Contraseña'));
    if(create)set(by('wnBackToSignIn'),t('Already have an account? Sign in','¿Ya tienes cuenta? Inicia sesión'));
    maskers.forEach(mask=>mask(true));
  }
  // Keep registration feedback visible below the button on short screens.
  const feedback=by("identityStatus");
  new MutationObserver(()=>{
    if(dialog.open && dialog.dataset.wnAccountMode==="create" && !guest.classList.contains("hide") && feedback.textContent.trim()){
      feedback.scrollIntoView({block:"nearest"});
    }
  }).observe(feedback,{childList:true,characterData:true,subtree:true});
  dialog.addEventListener('wn-entry-mode',update);
  dialog.addEventListener('close',()=>{
    fromWelcome=false;fromLook=false;
    if(!how.open&&guest.classList.contains('hide'))selected='';
    maskers.forEach(mask=>mask(true));
  });
  new MutationObserver(update).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
  update();
  welcome.classList.add('we-ready');
  dialog.classList.add('we-ready');
})();
