'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {createSurface,createPanel}=require('./index.cjs');
const manifest=require('./openclaw.plugin.json');

test('gateway startup discovers the Discord command registered by the plugin',()=>{
  const {make}=setup();
  assert.equal(manifest.activation?.onStartup,true);
  assert.deepEqual(manifest.contracts?.commands,[make().command.name]);
});
const ctx={channel:'discord',senderId:'12345',accountId:'default',from:'discord:12345',to:'user:12345',
  channelId:'discord',isAuthorizedSender:true};
const button={channel:'discord',senderId:'12345',accountId:'default',conversationId:'user:12345',
  auth:{isAuthorizedSender:true},interaction:{namespace:'pobitask',kind:'button'}};
function setup(){
  const calls=[], replies=[],panels=[];
  let now=1_800_000_000_000;
  const options={ownerId:'12345',key:'fixture-key',clock:()=>now,
    request:async(...args)=>{calls.push(args);return {id:'00000000-0000-0000-0000-000000000001',state:'needs_approval'};},
    panel:async(...args)=>panels.push(args)};
  const make=()=>createSurface(options);
  const click=(surface,token,c=button)=>surface.interactiveHandler.handler({...c,interaction:{...c.interaction,payload:token},
    respond:{followUp:async r=>replies.push(r.text)}});
  return {make,click,calls,replies,panels,later:()=>{now+=610_000;}};
}

test('only authenticated owner DM is routed; unrelated commands stay registered separately',async()=>{
  const {make,calls,panels}=setup();
  const surface=make();
  assert.equal(surface.command.name,'pobi');
  for(const delta of [{channel:'slack'},{senderId:'99999'},{guildId:'12345'},{isAuthorizedSender:false},{accountId:'other'}]){
    await surface.command.handler({...ctx,...delta,args:'목록'});
  }
  assert.equal(calls.length,0);
  await surface.command.handler({...ctx,args:'https://unregistered.example/'});
  assert.equal(panels.length,0);
});
test('same public button supplies a stable key even after reconstructing the plugin',async()=>{
  const {make,click,calls,panels}=setup();
  await make().command.handler({...ctx,args:'웹 서울역'});
  const token=panels[0][2];
  await Promise.all([click(make(),token),click(make(),token)]);
  assert.deepEqual(calls[0],calls[1]);
  assert.equal(calls[0][2].place,'서울역');
});
test('mock task and public query buttons cannot be confused; invalid and expired buttons stop',async()=>{
  const {make,click,calls,panels,later,replies}=setup();
  await make().command.handler({...ctx,args:'모의주문'});
  const token=panels[0][2];
  await click(make(),token);
  assert.deepEqual(Object.keys(calls[0][2]).sort(),['kind','place','request_key']);
  assert.equal(calls[0][2].kind,'mock_order');
  assert.equal(replies[0].split('\n').length,1);
  await click(make(),(token.startsWith('0')?'1':'0')+token.slice(1));
  later();await click(make(),token);
  assert.equal(calls.length,1);
});
test('rail request is fixed and carries no free text',async()=>{
  const {make,click,calls,panels}=setup();
  await make().command.handler({...ctx,args:'내일열차'});
  await click(make(),panels[0][2]);
  assert.equal(calls[0][2].kind,'web_rail');
  assert.equal(calls[0][2].place,'');
});

test('complete shopping requests retain their device and provider in the signed button',async()=>{
  const {make,click,calls,panels}=setup();
  for(const [args,kind,place] of [
    ['쿠팡 앱을 열어서 오늘 상품을 봐줘','android_shop','coupang'],
    ['토스 앱의 토스쇼핑에서 오늘 상품 봐줘','android_shop','toss'],
    ['토스 앱 열어서 오늘 상품 봐줘','android_shop','toss'],
    ['아이폰에서 토스 앱을 열고 오늘의 상품들을 보여줘','ios_shop','toss'],
    ['토스 앱에서 쇼핑 탭의 오늘 상품을 알려줘','android_shop','toss'],
    ['아이폰에서 쿠팡 앱을 열고 오늘 상품을 봐줘','ios_shop','coupang'],
    ['아이폰에서 쿠팡 오늘의 상품 보여 주세요!','ios_shop','coupang'],
    ['맥 근처 아이폰 토스쇼핑 오늘 상품','ios_shop','toss'],
    ['집 안드로이드폰에서 토스 앱을 열어서 토스쇼핑에서 오늘 상품 조회해줘','android_shop','toss'],
  ]){
    await make().command.handler({...ctx,args});
    const token=panels.at(-1)[2];
    await click(make(),token);
    const data=calls.at(-1)[2];
    assert.deepEqual(Object.keys(data).sort(),['kind','place','request_key']);
    assert.deepEqual([data.kind,data.place],[kind,place]);
    await click(make(),token);
    assert.deepEqual(calls.at(-1),calls.at(-2));
  }
  const count=panels.length;
  for(const args of ['토스 앱에서 오늘 잔액 보여줘','쿠팡 오늘 상품 결제해줘',
    '토스 앱 열어서 오늘 금융상품 봐줘','토스 앱 열어서 오늘 상품 보고 결제해줘','쿠팡 앱에서 토스쇼핑 오늘 상품 봐줘',
    '쿠팡 오늘 상품 봐줘 그리고 주문해줘','쿠팡 오늘 상품 봐줘; 토스쇼핑 오늘 상품 봐줘',
    '앱에서 쿠팡 오늘 상품','웹에서 토스쇼핑 오늘 상품 봐줘']){
    await make().command.handler({...ctx,args});
  }
  assert.equal(panels.length,count);
});

test('shopping confirmation identifies only the device and all status surfaces conceal product details',async()=>{
  const cfg={ownerId:ctx.senderId};
  const task={id:'00000000-0000-0000-0000-000000000001',state:'succeeded',kind:'ios_shop',
    place:'toss',result:'개인 상품 19,900원',detail:'사용자 확인',updated_at:'2026-11-26T00:00:00Z'};
  const responses=[],calls=[];
  const request=async(method,path)=>{
    calls.push([method,path]);return method==='GET' && path==='tasks'?{tasks:[task]}:task;
  };
  let sent;
  const api={config:{},runtime:{channel:{outbound:{loadAdapter:async()=>({sendPayload:async x=>{sent=x;}})}}}};
  const surface=createSurface({...cfg,key:'fixture',request,panel:createPanel(api,cfg,request)});
  await surface.command.handler({...ctx,args:'아이폰 토스쇼핑 오늘 상품'});
  assert.deepEqual(calls,[]);
  assert.match(sent.text,/맥 근처 아이폰/);
  assert.doesNotMatch(JSON.stringify(sent),/토스|상품|19,900|ios_shop/);
  const token=sent.payload.channelData.discord.components.blocks[0].buttons[0].callbackData.split(':')[1];
  await surface.interactiveHandler.handler({...button,interaction:{...button.interaction,payload:token},
    respond:{followUp:async r=>{assert.equal(r.ephemeral,true);responses.push(r.text);}}});
  for (const args of ['목록','상태 '+task.id]) responses.push((await surface.command.handler({...ctx,args})).text);
  assert.deepEqual(responses,Array(3).fill(task.id+' · 완료'));
});

test('sensitive Discord preview is generic through the actual outbound panel',async()=>{
  let captured;
  const api={config:{},runtime:{channel:{outbound:{loadAdapter:async()=>({
    sendPayload:async data=>{captured=data;}
  })}}}};
  const cfg={ownerId:ctx.senderId};
  const panel=createPanel(api,cfg);
  const surface=createSurface({...cfg,key:'local-fixture',panel});
  await surface.command.handler({...ctx,args:'모의주문'});
  assert.equal(captured.text,'등록한 앱에서 확인할 작업을 접수합니다.');
  const buttons=captured.payload.channelData.discord.components.blocks[0].buttons;
  assert.equal(buttons[0].label,'작업 접수');
  assert.equal(buttons[0].callbackDataKind,'callback');
  assert.doesNotMatch(JSON.stringify(captured),/주문|결제|금액|mock_order/);
  assert.match(buttons[0].callbackData,/^pobitask:[A-Za-z0-9_-]{46}$/);
});
test('only public DM results show last confirmed timestamp',async()=>{
  const id='00000000-0000-0000-0000-000000000001';
  const task={id,place:'서울역',kind:'web_place',state:'queued',updated_at:'2026-11-25T08:00:00Z'};
  const surface=createSurface({ownerId:ctx.senderId,key:'fixture',request:async()=>task});
  const query={...ctx,args:'상태 '+id};
  assert.match((await surface.command.handler(query)).text,/마지막 확인 <t:[0-9]+:f>/);
  task.kind='mock_order';
  assert.equal((await surface.command.handler(query)).text,id+' · 접수');
});

test('native commands require the configured one-to-one DM channel ID',async()=>{
  const calls=[];
  const surface=createSurface({ownerId:ctx.senderId,key:'fixture',dmChannelId:'23456',
    request:async()=>{calls.push(1);return {tasks:[]};}});
  for(const channelId of ['33333',undefined,'23456']){
    await surface.command.handler({...ctx,to:'slash:'+ctx.senderId,channelId,args:'목록'});
  }
  assert.equal(calls.length,1);
});

test('public request shared from a phone shows its existing ID before another submission',async()=>{
  const cfg={ownerId:ctx.senderId};
  const id='00000000-0000-0000-0000-000000000001';let panel, calls=[];
  const api={config:{},runtime:{channel:{outbound:{loadAdapter:async()=>({
    sendPayload:async data=>{panel=data;}
  })}}}};
  const request=async(method,path)=>{
    calls.push([method,path]);return {tasks:[{id,kind:'web_place',place:'서울역',state:'running'}]};
  };
  const surface=createSurface({...cfg,key:'fixture',request,panel:createPanel(api,cfg,request)});
  await surface.command.handler({...ctx,args:'웹 서울역'});
  assert.deepEqual(calls,[['GET','tasks']]);
  assert.ok(panel.text.includes(id));
  assert.equal(panel.payload.channelData.discord.components.blocks[0].buttons[0].label,'새 작업 접수');
});

test('favorite bus, bus watch creation, and watch listing route through pobi API safely',async()=>{
  const calls=[];
  const request=async(method,path,body)=>{
    calls.push([method,path,body]);
    if (path==='memory/prefs') return {next_bus:{origin:'강릉',destination:'서울',weekday:'금요일',date:'2026-12-04',time:'18:00'}};
    if (path==='watches/create') return {id:'w1',title:'강릉 → 서울 금요일 18:00',state:'watching'};
    return {watches:[{id:'w1',title:'강릉 → 서울 금요일 18:00',state:'watching',last_summary:'대기 중'}]};
  };
  const surface=createSurface({ownerId:ctx.senderId,key:'fixture',request});
  const r1=await surface.command.handler({...ctx,args:'단골버스'});
  assert.match(r1.text,/강릉 → 서울/);
  assert.match(r1.text,/2026-12-04 18:00/);
  const r2=await surface.command.handler({...ctx,args:'버스감시'});
  assert.match(r2.text,/감시 등록됨/);
  const r3=await surface.command.handler({...ctx,args:'감시목록'});
  assert.match(r3.text,/강릉 → 서울 금요일 18:00 · watching/);
  assert.deepEqual(calls,[
    ['GET','memory/prefs',undefined],
    ['POST','watches/create',{preset:'favorite_bus'}],
    ['GET','watches/list',undefined],
  ]);
});

test('assertOwnerCurrent failure reports owner-DM denial instead of backend outage', async () => {
  let called = false;
  const surface = createSurface({
    ownerId: ctx.senderId,
    key: 'fixture',
    request: async () => {
      called = true;
      return {tasks: []};
    },
  });
  const res = await surface.command.handler({
    ...ctx,
    args: '목록',
    assertOwnerCurrent: () => {
      throw new Error('stale owner');
    },
  });
  assert.equal(called, false);
  assert.equal(res.text, '소유자 개인 DM에서 열어 주세요.');
});
