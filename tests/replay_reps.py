"""실제 기록 재생: python tests/replay_reps.py <stats.jsonl> [src폴더]

같은 기록을 카운터만으로 한 번, 사람 확인(PersonGate)·자동 초기화까지 넣어 한 번 돌려 비교한다.
기록에는 원본 keypoint가 없어서 각도는 녹화 당시 값을 쓴다. 따라서 몸 기준(SquatDepth)이
바뀐 효과는 이 재생으로 알 수 없다.
"""
import sys,json
sys.path.insert(0,sys.argv[2] if len(sys.argv)>2 else 'src')
from exercise_counter import SquatCounter,OverheadPressCounter,LateralRaiseCounter
from workout import Workout

R=[json.loads(l) for l in open(sys.argv[1]) if l.strip().endswith('}')]
MODES=('squat','overhead','lateral')


def frames():
    """(시각 ms, 종목, 각도, 점수). 기록이 봇 프레임을 일부 건너뛰므로 양옆 값으로 채운다."""
    for a,b in zip(R,R[1:]):
        n=max(1,b['frame']-a['frame']);same=a['exercise_active']==b['exercise_active']
        u,v=a['angle_deg']['used'],b['angle_deg']['used']
        p,q=a['ptz'].get('person_score'),b['ptz'].get('person_score')
        for k in range(n):
            w=k/n;t=(a['t']+w*(b['t']-a['t']))*1000+1000
            ang=u if k==0 else (u+w*(v-u) if same and None not in (u,v) else None)
            yield t,a['exercise_active'],ang,None if p is None else p+w*((q if q is not None else p)-p)


old={'squat':SquatCounter(),'overhead':OverheadPressCounter(),'lateral':LateralRaiseCounter()}
new=Workout(SquatCounter(),OverheadPressCounter(),LateralRaiseCounter())
ev={m:([],[]) for m in MODES};total=dict.fromkeys(MODES,0);seen=n=resets=0
has_score=R[0]['ptz'].get('person_score') is not None
for t,m,ang,score in frames():
    n+=1
    if m in old and old[m].update(ang,t): ev[m][0].append(round(t/1000-1,1))
    if has_score:
        resets+=bool(new.observe(score,t));seen+=new.gate.present
        if new.count(m,ang,t): ev[m][1].append(round(t/1000-1,1));total[m]+=1
for m in MODES:
    X=[x for x in R if x['exercise_active']==m]
    if not X: continue
    print(f"{m:8s} 당시 {X[-1][m]['reps']-X[0][m]['reps']:2d} | 카운터만 {old[m].reps:2d} (너무 빨라 버림 {old[m].n_too_fast})"
          + (f" | 사람 확인 포함 {total[m]:2d}" if has_score else ' | 사람 점수 기록 없음'))
    print('   카운터만     ',ev[m][0])
    if has_score: print('   사람 확인 포함',ev[m][1])
if has_score: print(f"사람 있음 {100*seen/n:.0f}% / 자동 초기화 {resets}회")
