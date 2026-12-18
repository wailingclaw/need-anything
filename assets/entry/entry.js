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
    header.innerHTML = '<strong>WutNeed<span>?</span></strong><button type="button" class="we-access" aria-haspopup="dialog"><svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor" aria-hidden="true"><circle cx="12" cy="4" r="2.6"/><path d="M3 7Q12 10 21 7M12 9v5m-5 7 5-8 5 8" stroke="currentColor" stroke-width="3" stroke-linecap="round" fill="none"/></svg><span></span></button>';
    const button=header.lastElementChild;
    button.onclick=()=>welcome.dispatchEvent(new CustomEvent('wn-entry-access',{detail:button}));
    return header;
  };
  const top=bar(), authTop=bar();
  welcome.prepend(top);
  row.before(authTop);
  const art=welcome.querySelector('.wn-welcome-art');
  const stage=make('div','we-stage');
  art.before(stage);
  stage.append(art);
  const portrait=make('div','we-portrait');
  portrait.setAttribute('aria-hidden','true');
  row.append(portrait);
  const back=make('button','we-back');
  back.type='button';
  back.innerHTML='<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M16 4 8 12l8 8" stroke="currentColor" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  heading.before(back);
  let fromWelcome=false;
  for(const id of ['wnUWStandard','wnUWLogin']) by(id).addEventListener('click',()=>{fromWelcome=true;},true);
  back.onclick=()=>{
    if (by('identityLoginForm').hasAttribute('aria-busy') || by('identityCreateForm').querySelector('[type=submit]').disabled) return;
    const restore=fromWelcome;
    if(restore) dialog.addEventListener('close',()=>{
      if(!guest.classList.contains('hide') && !welcome.open) {
        welcome.showModal();
        by('wnUWStandard').focus();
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
    for(const header of [top,authTop]) set(header.querySelector('button span'),t('Accessibility','Accesibilidad'));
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
  dialog.addEventListener('close',()=>{fromWelcome=false;maskers.forEach(mask=>mask(true));});
  new MutationObserver(update).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
  update();
  welcome.classList.add('we-ready');
  dialog.classList.add('we-ready');
})();
