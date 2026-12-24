"""실제 기록 재생: python tests/replay_reps.py <stats.jsonl>"""
import sys,json
sys.path.insert(0,'src')
from exercise_counter import SquatCounter,OverheadPressCounter,LateralRaiseCounter
R=[json.loads(l) for l in open(sys.argv[1]) if l.strip().endswith('}')]
for m,C in (('squat',SquatCounter),('overhead',OverheadPressCounter),('lateral',LateralRaiseCounter)):
    X=[x for x in R if x['exercise_active']==m];c=C();ev=[]
    # 기록이 봇 프레임을 일부 건너뛰므로, 빠진 프레임은 양옆 값으로 채운다
    F=[]
    for a,b in zip(X,X[1:]):
        n=max(1,b['frame']-a['frame']);u,v=a['angle_deg']['used'],b['angle_deg']['used']
        for k in range(n):
            w=k/n;F.append((a['t']+w*(b['t']-a['t']),u if k==0 else (u+w*(v-u) if None not in (u,v) else None)))
    for t,a in F:
        if c.update(a,t*1000+1000): ev.append((round(t,1),round(c.last_rep_min_angle)))
    if X: print(m,'당시',X[-1][m]['reps']-X[0][m]['reps'],'재생',c.reps,ev)
