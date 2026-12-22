const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function setup(){
 const memory={};
 const ctx=vm.createContext({console,Date,JSON,Number,String,Error,
  PropertiesService:{getScriptProperties:()=>({getProperty:k=>memory[k]||null,setProperty:(k,v)=>memory[k]=v})},
  Utilities:{formatDate:(date,zone,format)=>{
   const parts=Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',hourCycle:'h23'}).formatToParts(date).map(p=>[p.type,p.value]));
   return format==='H'?parts.hour:`${parts.year}-${parts.month}-${parts.day}`;
  }}
 });
 vm.runInContext(fs.readFileSync(__dirname+'/Code.gs','utf8'),ctx);
 return {ctx,memory};
}
test('LA cutoff survives summer and winter clock changes',()=>{
 const {ctx}=setup();
 for(const [at,day] of [['2026-11-27T00:00:00Z','2026-11-26'],['2026-11-26T23:59:00Z','2026-11-25'],['2027-03-14T22:59:00Z','2027-03-13'],['2027-03-14T23:00:00Z','2027-03-14']]) assert.equal(ctx.dueDay(new Date(at)),day);
});
test('active run and cooldown prevent duplicate dispatches',()=>{
 const {ctx}=setup();let calls=[];
 ctx.github=(path,payload)=>{calls.push({path,payload});return payload?null:{workflow_runs:[{status:'in_progress'}]};};
 assert.equal(ctx.dispatch('daily.yml',{},new Date()),false);assert.equal(calls.length,1);
 calls=[];ctx.github=(path,payload)=>{calls.push({path,payload});return payload?null:{workflow_runs:[]};};
 assert.equal(ctx.dispatch('daily.yml',{report_date:'2026-11-26'},new Date()),true);
 assert.equal(ctx.dispatch('daily.yml',{},new Date()),false);
 assert.equal(calls.filter(c=>c.payload).length,1);
});

function timer(players, translate, cache = {}, manual = {}) {
  const {ctx, memory} = setup();
  const calls = [];
  ctx.LockService = {getScriptLock: () => ({tryLock: () => true, releaseLock() {}})};
  ctx.stateFile = name => ({
    'daily-delivery.json': {},
    'player-name-requests.json': {daily: {players}},
    'player-name-cache.json': cache,
    'player-names.json': manual
  })[name];
  ctx.LanguageApp = {translate};
  ctx.dispatch = (workflow, inputs) => calls.push([workflow, inputs]);
  return {ctx, memory, calls};
}

test('untranslated name, cooldown and translation outage leave both checks running', () => {
  for (const translate of [name => name, () => {throw Error('quota');}]) {
    const {ctx, calls} = timer({'403400': 'Mert Can Ayhan'}, translate);
    ctx.footballTick();
    ctx.footballTick();
    assert.deepEqual(calls.map(c => c[0]), ['daily.yml','real-madrid.yml','daily.yml','real-madrid.yml']);
  }
});

test('skip cached and curated names, isolate failures and preserve original identity on fallback', () => {
  const tried = [];
  const {ctx, calls} = timer({'1':'Old', '2':'Manual', '3':'Bad', '4':'Player Name'},
    (name, source) => {
      tried.push([name, source]);
      if (name === 'Bad') throw Error('unavailable');
      return source ? name : '球员';
    }, {'1':{english:'Old', chinese:'原名'}}, {'2':'人工'});
  ctx.footballTick();
  assert.deepEqual(tried, [['Bad','en'],['Player Name','en'],['Player Name','']]);
  assert.equal(calls[2][0], 'player-names.yml');
  assert.deepEqual(JSON.parse(calls[2][1].translations), [{id:'4',english:'Player Name',chinese:'球员'}]);
});

test('large unresolved queue does not starve player 101', () => {
  const players = Object.fromEntries(Array.from({length:101}, (_,i) => [i+1, 'Name '+(i+1)]));
  const {ctx, calls} = timer(players, name => name === 'Name 101' ? '球员' : name);
  ctx.console = {log(){}, warn(){}};
  const now = Date.now();
  ctx.resolveNameRequests(new Date(now));
  ctx.resolveNameRequests(new Date(now + 600000));
  assert.equal(calls.length, 1);
  assert.equal(JSON.parse(calls[0][1].translations)[0].id, '101');
});
