import {test} from 'node:test';
import assert from 'node:assert/strict';
import {EyeMotion,blinkClosure,eyeMix} from '../src/avatar/eyes.ts';

test('blinks come at a human rate: every 3.4–7.7 seconds',()=>{
 const motion=new EyeMotion(()=>.5),starts:number[]=[],frames=new Set<number>();
 let blinking=false;
 for(let now=0;now<=600000;now+=10){const frame=motion.sample(now,'idle');frames.add(frame);const inBlink=frame>=2&&frame<=4;if(inBlink&&!blinking)starts.push(now);blinking=inBlink;}
 assert.ok(starts.length>=75&&starts.length<=180);
 for(let i=1;i<starts.length;i++)assert.ok(starts[i]-starts[i-1]>=3400&&starts[i]-starts[i-1]<=7700);
 assert.ok(frames.has(2)&&frames.has(3)&&frames.has(4));
});
test('a blink closes and reopens within 260ms',()=>{
 const motion=new EyeMotion(()=>.5),seen:[number,number][]=[];
 for(let now=0;now<7000;now+=5){const frame=motion.sample(now,'idle');if(frame>=2&&frame<=4)seen.push([now,frame]);}
 const start=seen[0][0];assert.ok(start>=5400&&start<=5430);
 assert.deepEqual(seen.filter((v,i)=>i===0||v[1]!==seen[i-1][1]).map(v=>v[1]),[2,3,4,3,2]);
 assert.ok(seen[seen.length-1][0]-start<260);
});
test('small glances keep the eyes alive between blinks',()=>{
 let seed=11;const motion=new EyeMotion(()=>(seed=(seed*16807)%2147483647)/2147483647);let micro=0,last=1;const kinds=new Set<number>();
 for(let now=0;now<120000;now+=10){const frame=motion.sample(now,'listening');if(frame>=8&&last<8)micro++;if(frame>=8)kinds.add(frame);last=frame;assert.ok(frame>=1&&frame<=10);}
 assert.ok(micro>=8&&micro<=30);assert.equal(kinds.size,3);
});
test('side glances are separated by at least 16 seconds',()=>{
 const motion=new EyeMotion(()=>.5),starts:number[]=[];let glancing=false;
 for(let now=0;now<180000;now+=10){const eye=motion.sample(now,'speaking');const glance=eye===5||eye===6;if(glance&&!glancing){starts.push(now);glancing=true;}if(eye===1)glancing=false;}
 assert.ok(starts.length>=6&&starts.length<=12);
 for(let i=1;i<starts.length;i++)assert.ok(starts[i]-starts[i-1]>=16000);
});
test('thinking glances up once; a brief TTS preparation does not trigger it',()=>{
 const motion=new EyeMotion(()=>.5);motion.sample(0,'idle');motion.sample(500,'thinking');
 assert.equal(motion.sample(1399,'thinking'),1);assert.equal(motion.sample(1400,'thinking'),7);
 assert.equal(motion.sample(2500,'thinking'),1);assert.notEqual(motion.sample(4500,'thinking'),7);
 const brief=new EyeMotion(()=>.5);brief.sample(0,'thinking');brief.sample(200,'speaking');assert.equal(brief.sample(1000,'speaking'),1);
});
test('reduced motion and resuming never accumulate blink bursts',()=>{
 const motion=new EyeMotion(()=>0);motion.sample(0,'idle');assert.equal(motion.sample(7000,'idle',false),1);
 assert.equal(motion.sample(60000,'idle',true),1);assert.equal(motion.sample(62199,'idle'),1);
 motion.reset(120000);assert.equal(motion.sample(120000,'idle'),1);assert.equal(motion.sample(122199,'idle'),1);
});
test('blink closes fast, opens slower, and lid frames cross-fade',()=>{
 assert.equal(blinkClosure(0),0);assert.equal(blinkClosure(100),1);assert.equal(blinkClosure(260),0);
 assert.ok(blinkClosure(40)>blinkClosure(220));
 for(let t=1;t<260;t++)assert.ok(Math.abs(blinkClosure(t)-blinkClosure(t-1))<0.03);
 assert.deepEqual(eyeMix(9,0),[[9,1]]);assert.deepEqual(eyeMix(1,1),[[4,1]]);
 const mid=eyeMix(1,0.51);assert.deepEqual(mid.map(v=>v[0]),[2,3]);assert.ok(Math.abs(mid[0][1]+mid[1][1]-1)<1e-9&&Math.abs(mid[1][1]-0.5)<1e-9);
});
