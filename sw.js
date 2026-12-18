self.addEventListener('push', event => {
  let data = {};

  try {
    data = event.data?.json() || {};
  } catch {}

  event.waitUntil(
    self.registration.showNotification(
      data.title || 'WutNeed?',
      {
        body: data.body || 'Your list has an update',
        icon: '/whatneed-192.png?v=blue-dome-676e42eb',
        badge: '/icon.svg?v=blue-dome-676e42eb',
        data: {
          url: data.url || '/'
        },
        tag: typeof data.tag === 'string' ? data.tag.slice(0,128) : 'need-anything-' + Date.now()
      }
    )
  );
});

// An open app can handle a tap without throwing away its current screen.
// A new worker may still control an older page. Navigate if it cannot acknowledge.
function deliverTap(client,hash){
  return new Promise(resolve=>{
    const channel=new MessageChannel();
    const finish=value=>{
      clearTimeout(timer);
      channel.port1.close();
      resolve(value);
    };
    const timer=setTimeout(()=>finish(false),1200);
    channel.port1.onmessage=event=>finish(event.data==='received');
    try{
      client.postMessage({type:'wn-notification',hash},[channel.port2]);
    }catch{finish(false);}
  });
}

self.addEventListener('notificationclick',event=>{
  const notification=event.notification;
  notification.close();
  let url;
  try{url=new URL(notification.data?.url || '/',self.location.origin);}
  catch{return;}
  if(url.origin!==self.location.origin || url.pathname!=='/')return;
  if(!url.hash && !url.search){
    const old=/^wn95-([0-9a-f-]{36})$/i.exec(notification.tag || '');
    url.hash=old?'wnpush=note.'+old[1]:'wnpush=inbox';
  }
  event.waitUntil((async()=>{
    const windows=await self.clients.matchAll({type:'window',includeUncontrolled:true});
    for(const client of windows){
      const page=new URL(client.url);
      if(page.origin!==url.origin || !['/','/index.html'].includes(page.pathname) ||
          (client.frameType && client.frameType!=='top-level'))continue;
      try{
        if(url.hash.startsWith('#wnpush=') && !url.search){
          await client.focus();
          if(await deliverTap(client,url.hash))return;
        }
        const target=new URL(url.href);
        if(target.hash.startsWith('#wnpush='))target.searchParams.set('wnopen',String(Date.now()));
        const next=await client.navigate(target.href);
        if(next){await next.focus();return;}
      }catch{}
    }
    await self.clients.openWindow(url.href);
  })());
});

self.addEventListener('install', event => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', event => {
  event.waitUntil(self.clients.claim());
});
