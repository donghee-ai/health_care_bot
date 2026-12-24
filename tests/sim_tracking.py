"""가상 사람·서보로 추적 제어기를 비교한다: python tests/sim_tracking.py <src폴더> [cooldown_ms]"""
import sys,types,math,random
import numpy as np
sys.path.insert(0,sys.argv[1])
import ptz_controller as M
from pose_utils import KP
FOV,VF=60,46
class Servo:
    def __init__(s): s.p={1:180.,2:180.};s.v={1:0.,2:0.};s.g={1:180.,2:180.}
    def step(s,dt):
        for i in (1,2):
            e=s.g[i]-s.p[i];want=math.copysign(min(50,math.sqrt(2*176*abs(e))),e)
            s.v[i]+=max(-176*dt,min(176*dt,want-s.v[i]));s.p[i]+=s.v[i]*dt
sv=None
M.bus=types.SimpleNamespace(write_pos_ex=lambda ser,i,d,**k:sv.g.__setitem__(i,d),
    read_position_deg=lambda ser,i:round(sv.p[i]*4095/360)*360/4095)
def person(az,pan,tilt,conf,rng,sq=0,tz=0):
    kp=np.zeros((17,3),np.float32);x=.5+(az-pan)/FOV
    for i,n in enumerate(M.KP):
        side=.05*(1 if 'left' in n else -1 if 'right' in n else 0)
        y={'sh':.25,'el':.38,'wr':.5,'hi':.5,'kn':.7,'an':.9}.get(n.split('_')[-1][:2],.12)
        if y<.7:y+=sq
        y+=(tilt-180)/VF+tz
        px,py=x+side+rng.gauss(0,.006),y+rng.gauss(0,.006)
        kp[i]=(py*480,px*640,conf if 0<px<1 and 0<py<1 else .05)
    return kp
def run(az,T,conf=lambda t:.8,sq=lambda t:0,chair=None,seed=1,tz=0):
    global sv;sv=Servo();rng=random.Random(seed)
    c=M.PTZController(command_cooldown_ms=float(sys.argv[2]) if len(sys.argv)>2 else 0)
    c.enabled=True;c._ser=object();errs=[];pans=[];tilts=[];dt=.001;q=None;new='capture_ms' in c.update.__code__.co_varnames
    for k in range(int(T/dt)):
        t=k*dt;sv.step(dt)
        if q is None and k%5==0:
            a=az(t);kp=None
            if a is not None and abs(a-sv.p[1])<FOV/2: kp=person(a,sv.p[1],sv.p[2],conf(t),rng,sq(t),tz)
            elif chair is not None and abs(chair-sv.p[1])<FOV/2: kp=person(chair,sv.p[1],sv.p[2],.4,rng)
            else: kp=np.zeros((17,3),np.float32)
            q=(t+.04+.09,t+.04,kp)
        elif q and t>=q[0]:
            a=(kw:={}) if not new else {'capture_ms':q[1]*1000}
            c.update(q[2],480,640,t*1000,**a);q=None
        if k%20==0:
            b=az(t);errs.append(None if b is None else abs(b-sv.p[1]));pans.append(sv.p[1]);tilts.append(sv.p[2])
    return errs,pans,tilts,c
def rep(n,r,skip=0):
    e=[x for x in r[0][int(skip*50):] if x is not None]
    print(f"{n:22s} 평균오차 {np.mean(e):5.1f}°  최대 {max(e):5.1f}°  화면안 {100*np.mean([x<FOV/2 for x in e]):5.1f}%  pan이동 {sum(abs(np.diff(r[1]))):6.1f}°  tilt이동 {sum(abs(np.diff(r[2]))):6.1f}°")
tri=lambda v,A:(lambda t:180+A*(2/math.pi)*math.asin(math.sin(math.pi*v*t/(2*A))))
if __name__=='__main__':
    rep('느린 걸음 15°/s',run(tri(15,50),30))
    rep('보통 걸음 27°/s',run(tri(27,60),30))
    rep('빠른 걸음 45°/s',run(tri(45,60),30))
    rep('갑자기 25° 이동',run(lambda t:180 if t<2 else 205,8),skip=5)
    rep('가만히 서 있기',run(lambda t:183,20))
    rep('제자리 스쿼트',run(lambda t:180,20,sq=lambda t:.1*(1-math.cos(2*math.pi*t/3))))
    rep('가려진 사람 걷기 0.4',run(tri(20,50),30,conf=lambda t:.8 if t<2 else .4))
    r=run(lambda t:min(180+30*max(t-3,0),240) if t<6 else None,16,chair=175)
    print('사람 퇴장 후 의자만: 6초 뒤 pan이동',round(sum(abs(np.diff(r[1][350:]))),1),'끝 각도',round(r[1][-1],1))
    # 놓친 뒤 약한 검출이 깜빡이는 상황 (실물에서 헛돌던 조건)
    fl=lambda t:.8 if t<4 else (.4 if int(t*3)%3==0 else .05)
    r=run(lambda t:min(180+30*max(t-2,0),235),40,conf=fl)
    print('놓친 뒤 깜빡임: 6초 뒤 pan이동',round(sum(abs(np.diff(r[1][300:]))),1),'끝 각도',round(r[1][-1],1))
    r=run(lambda t:180 if t<4 else None,14,tz=-.45)
    print('고개 숙인 채 놓침: 최대 기울기',round(max(abs(x-180) for x in r[2]),1),'끝 tilt',round(r[2][-1],1))
    rep('가려진 채 정지',run(lambda t:min(180+20*t,225),18,conf=lambda t:.8 if t<4 else .4),skip=5)
    assert max(abs(x-180) for x in r[2])>10,'고개가 안 움직여 시험이 무효'
    assert abs(r[2][-1]-180)<1,'놓친 뒤 고개가 복귀하지 않음'
