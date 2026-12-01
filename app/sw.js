self.addEventListener('push',event=>{let data={title:'三店运营',body:'你有一条待确认消息',url:'/workbench'};try{Object.assign(data,event.data.json());}catch(e){}event.waitUntil(self.registration.showNotification(data.title,{body:data.body,tag:data.id||'operations',data:{url:'/workbench',notice:data.id}}));});
self.addEventListener('notificationclick',event=>{event.notification.close();event.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(windows=>{const found=windows.find(c=>new URL(c.url).origin===self.location.origin);if(found){found.postMessage({openNotifications:true});return found.focus();}return clients.openWindow('/workbench');}));});
self.addEventListener('fetch',event=>{
 const url=new URL(event.request.url);
 if(event.request.method!=='POST'||url.origin!==self.location.origin||url.pathname!=='/share-selection')return;
 event.respondWith((async()=>{
  const form=await event.request.formData();const value=['title','text','url'].map(k=>form.get(k)).filter(x=>typeof x==='string'&&x.trim()).join('\n');
  if(value.length>30000)return new Response('分享内容过长，请返回工作台手动粘贴。',{status:400,headers:{'Content-Type':'text/plain; charset=utf-8'}});
  const db=await new Promise((resolve,reject)=>{const request=indexedDB.open('workbench-share',1);request.onupgradeneeded=()=>request.result.createObjectStore('shares',{keyPath:'id'});request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error);});
  await new Promise((resolve,reject)=>{const tx=db.transaction('shares','readwrite');tx.objectStore('shares').put({id:crypto.randomUUID(),text:value,created:Date.now()});tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);});db.close();
  return Response.redirect(new URL('/workbench?share=1',self.location.origin).href,303);
 })());
});
