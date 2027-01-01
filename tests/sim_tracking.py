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
    for i,n in enumerate(KP):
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
    # 둘러보기: 놓치고 10초 뒤 좌우를 한 번만 훑는다
    at=lambda r,a,b:r[1][int(a*50):int(b*50)]
    r=run(lambda t:180 if t<4 else None,60)
    print('빈 방 둘러보기: 4~13초',round(min(at(r,4,13))),round(max(at(r,4,13))),' 13~32초',round(min(at(r,13,32))),round(max(at(r,13,32))),' 32초 뒤',round(min(at(r,32,60))),round(max(at(r,32,60))))
    assert max(abs(x-180) for x in at(r,4,13))<2,'10초 전에 움직임'
    assert min(at(r,13,32))<123 and max(at(r,13,32))>237,'좌우를 다 보지 않음'
    assert max(abs(x-180) for x in at(r,33,60))<2,'한 번만 돌고 중앙에 서야 함'
    r=run(lambda t:180 if t<4 else None if t<9 else 180,30)
    assert max(abs(x-180) for x in r[1])<3,'5초 비웠다 돌아온 사람을 두고 돌면 안 됨'
    for side in (105,255):
        r=run(lambda t:180 if t<4 else None if t<8 else side,40)
        print('옆에 선 사람 찾기',side,'끝 각도',round(r[1][-1],1)); assert abs(r[1][-1]-side)<7,'옆 사람을 못 찾음'
    r=run(lambda t:None,40); assert max(abs(x-180) for x in r[1])<1,'본 적 없는 사람을 찾아 돌면 안 됨'
    r=run(lambda t:180 if t<4 else None,80,chair=185)
    print('의자만 남은 방: 10~20초 최대',round(max(abs(x-180) for x in at(r,10,20)),1),' 전체 이동',round(sum(abs(np.diff(at(r,10,80))))))
    assert sum(abs(np.diff(at(r,10,80))))<260,'의자를 보고 여러 번 돎'
    # 직접 조작과 추적 루프가 동시에 서보 선을 써도 한 번에 하나만
    import threading,time as _t
    busy=[0];bad=[0]
    def use(*a,**k):
        busy[0]+=1;bad[0]+=busy[0]>1;_t.sleep(.0005);busy[0]-=1;return 180.
    old=M.bus;M.bus=types.SimpleNamespace(write_pos_ex=use,read_position_deg=use)
    c=M.PTZController();c.enabled=True;c._ser=object()
    th=threading.Thread(target=lambda:[c.manual_pan(1) for _ in range(300)]);th.start()
    while th.is_alive(): c._pose_now(0)
    M.bus=old;print('서보 선 동시 사용',bad[0]);assert bad[0]==0
    print('통과')
