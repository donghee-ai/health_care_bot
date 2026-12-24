"""가상 골격(3D → 정면 투영)으로 카운터 비교: python tests/sim_counters.py <src폴더>"""
import sys,math,random
import numpy as np
sys.path.insert(0,sys.argv[1])
import angles as A
from exercise_counter import SquatCounter,OverheadPressCounter,LateralRaiseCounter
from pose_utils import KP
def squat_kp(th,rng,yaw,cam_tilt=0,noise=4):
    """th=허벅지가 수직에서 앞으로 기운 각도(도). 키 약 400px, 원근 투영."""
    t=math.radians(th);Z=3.0;f=800;kp=np.zeros((17,3),np.float32);kp[:,2]=.8
    shin=math.radians(th*.35);an=(0,0);kn=(.43*math.sin(shin),.43*math.cos(shin))
    hp=(kn[0]-.43*math.sin(t),kn[1]+.43*math.cos(t));ln=math.radians(th*.4);sh=(hp[0]+.5*math.sin(ln),hp[1]+.5*math.cos(ln))
    for n,(fw,up) in (('ankle',an),('knee',kn),('hip',hp),('shoulder',sh)):
        for s,sx in (('left',.14),('right',-.14)):
            x=sx*math.cos(yaw)+fw*math.sin(yaw);z=Z-fw*math.cos(yaw)+sx*math.sin(yaw)
            kp[KP[f'{s}_{n}']]=(240-f*(up-.9)/z+cam_tilt+rng.gauss(0,noise),320+f*x/z+rng.gauss(0,noise),.8)
    return kp
def squat(reps,depth,yaw=0,drop=0,spike=0,noise=4,period=3,ankles=True,cam=0,seed=0):
    rng=random.Random(seed);c=SquatCounter();d=A.SquatDepth() if hasattr(A,'SquatDepth') else None
    for k in range(int((reps*period+4)*10.5)):
        t=k/10.5;p=(t-2)/period
        th=depth*(1-math.cos(2*math.pi*p))/2 if 0<p<reps else 5
        kp=squat_kp(th,rng,math.radians(yaw),cam*math.sin(t),noise)
        if not ankles: kp[KP['left_ankle'],2]=kp[KP['right_ankle'],2]=.1
        if rng.random()<spike: kp[rng.choice([11,12,13,14,15,16]),0]+=rng.choice([-1,1])*rng.uniform(60,200)
        if rng.random()<drop: kp[:,2]=.1
        a=d.update(kp) if d else A.pick_angle(A.knee_angle(kp,'left'),A.knee_angle(kp,'right'))
        c.update(a,t*1000+1000)
    return c.reps
def arm(C,peak,reps=10,drop=0,spike=0,seed=0,period=3):
    rng=random.Random(seed);c=C()
    for k in range(int((reps*period+4)*10.5)):
        t=k/10.5;p=(t-2)/period;a=15+(peak-15)*(1-math.cos(2*math.pi*p))/2 if 0<p<reps else 15
        a+=rng.gauss(0,4)
        if rng.random()<spike:a=rng.uniform(0,180)
        c.update(None if rng.random()<drop else a,t*1000+1000)
    return c.reps
def show(n,want,f): 
    v=[f(s) for s in range(20)];print(f"{n:26s} 정답 {want:2d}  평균 {np.mean(v):5.1f}  범위 {min(v)}~{max(v)}  정확 {sum(x==want for x in v)}/20")
if __name__=='__main__':
    show('스쿼트 정면',10,lambda s:squat(10,90,seed=s))
    show('스쿼트 비스듬히 45°',10,lambda s:squat(10,90,yaw=45,seed=s))
    show('스쿼트 옆모습',10,lambda s:squat(10,90,yaw=90,seed=s))
    show('스쿼트 발목 안 보임',10,lambda s:squat(10,90,ankles=False,seed=s))
    show('스쿼트 카메라 흔들림',10,lambda s:squat(10,90,cam=40,seed=s))
    show('스쿼트 검출 30% 끊김',10,lambda s:squat(10,90,drop=.3,seed=s))
    show('스쿼트 빠르게 1.5초',10,lambda s:squat(10,90,period=1.5,seed=s))
    show('살짝만 굽힘(세면 안됨)',0,lambda s:squat(10,40,seed=s))
    show('서 있는데 값이 튐',0,lambda s:squat(10,0,spike=.15,seed=s))
    show('프레스 10회',10,lambda s:arm(OverheadPressCounter,165,seed=s))
    show('레터럴 10회',10,lambda s:arm(LateralRaiseCounter,95,seed=s))
    show('프레스 정지+튄 값',0,lambda s:arm(OverheadPressCounter,15,spike=.15,seed=s))
    show('레터럴 정지+튄 값',0,lambda s:arm(LateralRaiseCounter,15,spike=.15,seed=s))
    show('레터럴 빠르게 2초',10,lambda s:arm(LateralRaiseCounter,95,period=2,seed=s))
    show('레터럴 검출 30% 끊김',10,lambda s:arm(LateralRaiseCounter,95,drop=.3,seed=s))
    def seated(s):
        rng=random.Random(s);c=SquatCounter()
        for k in range(600):
            t=k/10.5;c.update((90 if 10<t<35 else 160)+rng.gauss(0,5),t*1000+1000)
        return c.reps
    show('의자에 25초 앉았다 일어남',0,seated)
