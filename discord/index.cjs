'use strict';

const {createHmac, createCipheriv, createDecipheriv, randomBytes} = require('node:crypto');
const {openSync, fstatSync, readFileSync, closeSync, constants} = require('node:fs');
const {homedir} = require('node:os');
const {join} = require('node:path');

const NAMESPACE = 'pobitask';
const PLACES = ['서울역', '부산역', '광화문'];
const TARGETS = {'웹':'web_place','안드로이드':'android_place','아이폰':'ios_place'};
// The numeric indices are encoded in already issued buttons. Append new kinds.
const KINDS = [...Object.values(TARGETS), 'mock_order', 'web_rail', 'android_shop', 'ios_shop'];
const SHOPS = ['coupang', 'toss'];
const SHOP_TARGETS = {android_shop:'집 안드로이드', ios_shop:'맥 근처 아이폰'};
const SHOP_ENTRY = '(?:에서|의|[을를]?열(?:어서?|고))';
const SHOP_REQUEST = new RegExp(
  '^(?:(?:(?:집(?:에(?:둔|있는))?)?(안드로이드)(?:폰)?|(?:맥근처(?:에(?:둔|있는))?|지정한)?(아이폰))(?:에서|으로|의)?)?'+
  `(?:(쿠팡)|토스앱${SHOP_ENTRY}(?:토스쇼핑|쇼핑탭)|토스(?:쇼핑)?)`+
  `(?:앱)?${SHOP_ENTRY}?`+
  '오늘(?:의)?상품들?(?:목록)?(?:(?:을|를)?(?:좀)?(?:봐|보여|확인해|조회해|알려)(?:줘|주세요)|조회)?$'
);
const IDS = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
const SNOWFLAKE = /^[0-9]{5,25}$/;
const STATUSES = {
  queued:'접수',running:'조회 중',waiting_device:'기기 연결 대기',needs_user:'직접 확인 필요',
  needs_approval:'승인 대기',uncertain:'결과 확인 필요',succeeded:'완료',failed:'실패',cancelled:'취소'
};
const HELP = '공개 조회 예시 · /pobi 웹 서울역\n열차 시간표 · /pobi 내일열차\n단골 버스 · /pobi 단골버스 | /pobi 버스감시 | /pobi 감시목록\n폰 조회 · /pobi 안드로이드 부산역 또는 /pobi 아이폰 광화문\n쇼핑 조회 · /pobi 쿠팡 오늘 상품 봐줘 또는 /pobi 아이폰 토스쇼핑 오늘 상품 봐줘\n모의 승인 시험 · /pobi 모의주문\n작업 보기 · /pobi 목록 또는 /pobi 상태 작업번호';

function parse(text) {
  if (typeof text !== 'string' || text.length > 100) return null;
  const words = text.trim().split(/\s+/);
  if (words.length === 1 && ['', '도움', 'help'].includes(words[0])) return {op:'help'};
  if (words.length === 1 && words[0] === '목록') return {op:'list'};
  if (words.length === 1 && ['단골버스', '금요일버스'].includes(words[0])) return {op:'favorite_bus'};
  if (words.length === 1 && words[0] === '버스감시') return {op:'watch_bus'};
  if (words.length === 1 && words[0] === '감시목록') return {op:'watches'};
  if (words.length === 2 && words[0] === '상태' && IDS.test(words[1])) return {op:'get',id:words[1]};
  if (words.length === 1 && words[0] === '내일열차') return {op:'create',kind:'web_rail',place:''};
  if (words.length === 1 && words[0] === '모의주문') return {op:'create',kind:'mock_order',place:''};
  if (words.length === 2 && Object.hasOwn(TARGETS, words[0]) && PLACES.includes(words[1])) {
    return {op:'create',kind:TARGETS[words[0]],place:words[1]};
  }
  const shop=SHOP_REQUEST.exec(text.trim().replaceAll(' ','').replace(/[.!?]$/,''));
  if (shop) return {op:'create',kind:shop[2]?'ios_shop':'android_shop',place:shop[3]?'coupang':'toss'};
  return null;
}

function format(task) {
  if (!task || !IDS.test(task.id) || !Object.hasOwn(STATUSES,task.state)) return '작업 상태를 확인할 수 없습니다.';
  const base = task.id+' · '+STATUSES[task.state];
  let target;
  if (task.kind==='web_rail') target='맥 웹 · 서울 → 부산 열차 시간표';
  else {
    if (!Object.values(TARGETS).includes(task.kind) || !PLACES.includes(task.place)) return base;
    target=task.place+' · '+Object.keys(TARGETS).find(k=>TARGETS[k]===task.kind);
  }
  const updated=Date.parse(task.updated_at);
  const when=Number.isFinite(updated) ? '\n마지막 확인 <t:'+Math.floor(updated/1000)+':f>' : '';
  const result=task.state==='succeeded' && typeof task.result==='string' ? '\n'+task.result.slice(0,420) : '';
  return base+'\n'+target+when+result;
}

function readKey() {
  const path = join(homedir(),'Library','Application Support','PobiMobile','discord.key');
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile() || stat.uid !== process.getuid() || (stat.mode & 0o077) || stat.size>512) {
      throw new Error('Invalid service credential permissions');
    }
    return readFileSync(fd,'utf8').trim();
  } finally {
    closeSync(fd);
  }
}

function client(port, key, transport=fetch) {
  return async (method, path, data) => {
    const response = await transport('http://127.0.0.1:'+port+'/v1/'+path,{
      method, redirect:'error', signal:AbortSignal.timeout(4500),
      headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},
      body:data===undefined ? undefined : JSON.stringify(data)
    });
    if (!response.ok) throw new Error('Task request failed');
    return response.json();
  };
}

function createSurface({ownerId,accountId='default',dmChannelId,key,request,panel,clock=Date.now}) {
  function admitted(ctx) {
    return ctx.channel==='discord' && ctx.senderId===ownerId && ctx.accountId===accountId &&
      ctx.guildId===undefined && ctx.messageThreadId===undefined && ctx.threadParentId===undefined &&
      ctx.parentConversationId===undefined;
  }
  const buttonKey=createHmac('sha256',key).update('pobi-dm-button-v1').digest();
  const owner=Buffer.from(ownerId+'|'+accountId);
  function issue(op) {
    const nonce=randomBytes(12);
    const cipher=createCipheriv('aes-256-gcm',buttonKey,nonce);
    cipher.setAAD(owner);
    const data=Buffer.alloc(6);
    data[0]=KINDS.indexOf(op.kind);
    data[1]=Object.hasOwn(SHOP_TARGETS,op.kind) ? SHOPS.indexOf(op.place) : Math.max(0,PLACES.indexOf(op.place));
    data.writeUInt32BE(Math.floor(clock()/1000)+600,2);
    const ciphertext=Buffer.concat([cipher.update(data),cipher.final()]);
    return Buffer.concat([nonce,ciphertext,cipher.getAuthTag()]).toString('base64url');
  }
  function decode(value) {
    if (typeof value!=='string' || !/^[A-Za-z0-9_-]{46}$/.test(value)) return null;
    try {
      const bytes=Buffer.from(value,'base64url');
      if (bytes.toString('base64url')!==value) return null;
      const nonce=bytes.subarray(0,12);
      const cipher=createDecipheriv('aes-256-gcm',buttonKey,nonce);
      cipher.setAAD(owner);
      cipher.setAuthTag(bytes.subarray(18));
      const data=Buffer.concat([cipher.update(bytes.subarray(12,18)),cipher.final()]);
      const kind=KINDS[data[0]], place=(Object.hasOwn(SHOP_TARGETS,kind)?SHOPS:PLACES)[data[1]];
      if (!kind || !place || data.readUInt32BE(2)<=clock()/1000) return null;
      return {kind,place:kind==='mock_order'||kind==='web_rail'?'':place,request_key:'dm:'+nonce.toString('hex')};
    } catch {
      return null;
    }
  }
  return {
    command:{name:'pobi',channels:['discord'],description:'내 포비 작업',acceptsArgs:true,requireAuth:true,
      async handler(ctx) {
        if (!admitted(ctx) || ctx.from!=='discord:'+ownerId || ctx.isAuthorizedSender!==true ||
            !((SNOWFLAKE.test(dmChannelId) && ctx.channelId===dmChannelId) ||
              (ctx.channelId==='discord' && ctx.to==='user:'+ownerId))) {
          return {text:'소유자 개인 DM에서 열어 주세요.'};
        }
        const op=parse(ctx.args||'');
        if (!op || op.op==='help') return {text:HELP};
        try {
          ctx.assertOwnerCurrent?.();
        } catch {
          return {text:'소유자 개인 DM에서 열어 주세요.'};
        }
        try {
          if (op.op==='create') {
            await panel(ctx,op,issue(op));
            return {suppressReply:true};
          }
          if (op.op==='favorite_bus') {
            const {next_bus}=await request('GET','memory/prefs');
            const bus=next_bus || {origin:'강릉',destination:'서울',weekday:'금요일',time:'18:00',date:''};
            return {text:`단골 버스 · ${bus.origin} → ${bus.destination} (${bus.date||bus.weekday} ${bus.time})\n감시 등록은 /pobi 버스감시, 실제 예매 승인은 포비 아이폰 앱에서 진행해 주세요.`};
          }
          if (op.op==='watch_bus') {
            const watch=await request('POST','watches/create',{preset:'favorite_bus'});
            return {text:`감시 등록됨 · ${watch.title}\n상태: ${watch.state} (결제·확정 버튼은 포비 앱에서 직접 승인 후 실행)`};
          }
          if (op.op==='watches') {
            const {watches}=await request('GET','watches/list');
            const lines=(watches||[]).slice(0,6).map(w=>`${w.title} · ${w.state}${w.last_summary?' · '+w.last_summary:''}`);
            return {text:lines.join('\n').slice(0,1900)||'등록된 감시가 없습니다.'};
          }
          if (op.op==='get') return {text:format(await request('GET','tasks/'+op.id))};
          const {tasks}=await request('GET','tasks');
          return {text:tasks.slice(0,6).map(format).join('\n\n').slice(0,1900)||'아직 맡긴 작업이 없습니다.'};
        } catch {
          return {text:'작업 서비스를 확인할 수 없습니다. 잠시 뒤 목록에서 확인해 주세요.'};
        }
      }},
    interactiveHandler:{channel:'discord',namespace:NAMESPACE,async handler(ctx) {
      const reply=text=>ctx.respond?.followUp({text,ephemeral:true});
      if (!admitted(ctx) || ctx.conversationId!=='user:'+ownerId || ctx.auth?.isAuthorizedSender!==true ||
          ctx.interaction?.kind!=='button' || ctx.interaction.namespace!==NAMESPACE) {
        await reply('소유자 개인 DM에서 열어 주세요.');
        return {handled:true};
      }
      const op=decode(ctx.interaction.payload);
      if (!op) await reply('요청 버튼이 만료됐습니다. 기존 작업은 목록에서 확인하세요.');
      else {
        try {
          await reply(format(await request('POST','tasks',op)));
        } catch {
          await reply('접수 여부를 확인할 수 없습니다. 목록을 확인하거나 같은 버튼을 눌러 주세요.');
        }
      }
      return {handled:true};
    }}
  };
}

function previousPublicTask(tasks,op,now) {
  // Tomorrow on the KST calendar, independent of the gateway host timezone.
  const kstOffset=9*60*60*1000, day=24*60*60*1000;
  const tomorrow=new Date(now+kstOffset+day).toISOString().slice(0,10);
  return tasks.find(task=>{
    if (!IDS.test(task.id) || task.kind!==op.kind || !Object.hasOwn(STATUSES,task.state)) return false;
    if (task.place!==(op.kind==='web_rail'?tomorrow:op.place)) return false;
    const ended=['failed','succeeded','cancelled'].includes(task.state);
    return !ended || Date.parse(task.updated_at)>=now-24*60*60*1000;
  });
}
function createPanel(api,cfg,request) {
  return async (ctx,op,token)=>{
    const adapter=await api.runtime.channel.outbound.loadAdapter('discord');
    let text=op.kind==='mock_order'?'등록한 앱에서 확인할 작업을 접수합니다.':
      Object.hasOwn(SHOP_TARGETS,op.kind)?SHOP_TARGETS[op.kind]+'에서 조회할 작업을 접수합니다. 상세는 등록한 앱에서 확인하세요.':
      op.kind==='web_rail'?'내일 오전 서울에서 부산으로 가는 열차 시간표를 조회합니다.':
      op.place+' · '+Object.keys(TARGETS).find(k=>TARGETS[k]===op.kind)+' 조회를 맡깁니다.';
    let label='작업 접수';
    if (op.kind!=='mock_order' && !Object.hasOwn(SHOP_TARGETS,op.kind)) {
      const {tasks}=await request('GET','tasks');
      const previous=previousPublicTask(tasks,op,Date.now());
      if (previous) {
        text+='\n같은 부탁이 있습니다. 기존 작업은 /pobi 상태 '+previous.id+' 로 확인하세요.\n새 작업을 원할 때만 아래 버튼을 누르세요.';
        label='새 작업 접수';
      }
    }
    const components={reusable:true,blocks:[{type:'actions',buttons:[{label,style:'primary',
      callbackData:NAMESPACE+':'+token,callbackDataKind:'callback',allowedUsers:[cfg.ownerId]}]}]};
    return adapter.sendPayload({cfg:api.config,to:'user:'+cfg.ownerId,accountId:ctx.accountId,text,
      payload:{text,channelData:{discord:{components}}}});
  };
}
function register(api) {
  const cfg=api.pluginConfig || {};
  if (!SNOWFLAKE.test(cfg.ownerId)) throw new Error('Configure the Discord owner ID');
  const key=readKey();
  const request=client(cfg.port||18874,key);
  const surface=createSurface({...cfg,key,request,panel:createPanel(api,cfg,request)});
  api.registerCommand(surface.command);
  api.registerInteractiveHandler(surface.interactiveHandler);
}
module.exports={id:'pobi-mobile-tasks',name:'포비 작업',register,createSurface,createPanel,client};
