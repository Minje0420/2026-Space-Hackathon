"""SPACE_ONE: five preserved implementations and explicit integration adapters."""
from pathlib import Path
import argparse, importlib.util, json, sys
from interface_sdk.errors import InterfaceError
from space_one.common import ROOT,IntegrationError,read,run,python_for

def main(argv=None):
    p=argparse.ArgumentParser(description='SPACE_ONE 메탄 감시 임무 통합 실행기')
    p.add_argument('--python-map',type=Path,help='분야별 Python 경로. AI 키는 methane_ai')
    p.add_argument('--timeout',type=int,default=3600)
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('status',help='포함 기능·환경·보류 결정 확인')
    sub.add_parser('verify',help='배포된 소스 및 예제의 Git 해시 확인')
    demo=sub.add_parser('demo',help='기존 여섯 단계 fixture 연결 검사');demo.add_argument('--output',type=Path,required=True)
    module=sub.add_parser('module',help='원래 분야 CLI 그대로 실행')
    module.add_argument('name',choices=['orbit','adcs','power','scheduling','methane'])
    module.add_argument('--mode',choices=['fixture','model'],required=True);module.add_argument('--input',type=Path,required=True);module.add_argument('--output',type=Path,required=True)
    tool=sub.add_parser('tool',help='B-dot/MEKF/탑재 경로/전력/외부검증 등 기존 도구 실행')
    tool.add_argument('name',choices=['orbit','adcs','power','scheduling','methane','methane_ai','orbit_local','velocity_v4'])
    tool.add_argument('script');tool.add_argument('args',nargs=argparse.REMAINDER)
    plan=sub.add_parser('plan',help='궤도→ADCS→전력예산→스케줄→전력재검증')
    plan.add_argument('--request',type=Path,required=True);plan.add_argument('--output',type=Path,required=True)
    present=sub.add_parser('present',help='발표용 40초 계획과 합성 장면 메탄 검출')
    present.add_argument('--output',type=Path,required=True)
    for name,description in [('onboard','명시한 업링크·SOC로 최신 탑재 경로 실행'),('handoff-power','탑재 자세·부하 시계열을 전력 모델에 전달')]:
        parser=sub.add_parser(name,help=description);parser.add_argument('--request',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    precision=sub.add_parser('precision',help='봉인 LES 모델로 실제 관측 triplet 추론')
    precision.add_argument('--request',type=Path,required=True);precision.add_argument('--output',type=Path,required=True)
    precision.add_argument('--purpose',choices=['general','target']);precision.add_argument('--seed',type=int,choices=[7,17,27],default=7);precision.add_argument('--device',choices=['cpu','cuda'],default='cpu')
    analyze=sub.add_parser('analyze',help='계획과 실제 영상 manifest를 결합해 정밀 관측 분석')
    analyze.add_argument('--plan',type=Path,required=True);analyze.add_argument('--observations',type=Path,required=True);analyze.add_argument('--output',type=Path,required=True)
    analyze.add_argument('--purpose',choices=['general','target'],required=True);analyze.add_argument('--seed',type=int,choices=[7,17,27],default=7);analyze.add_argument('--device',choices=['cpu','cuda'],default='cpu')
    for parser in (precision, analyze):
        parser.add_argument('--capsule-root',type=Path,help='공식 capsule 디렉터리들을 담은 폴더')
    args=p.parse_args(argv)
    try:
        if args.command=='status':
            result={'root':str(ROOT),'upstream_snapshot':{'main-part-3,4':'17c82de3393715cac9cc4b2a4fb2e0b13862bae1',
                     'part1,5':'8e901081d733752e3ec5db24141239da2cfe574d'},
                'decisions':read(ROOT/'config/space_one_decisions.json'),
                'dependencies':{n:bool(importlib.util.find_spec(n)) for n in ['numpy','scipy','astropy','erfa','torch','torchvision','pytest']},
                'entry_points':list(sub.choices)}
        elif args.command=='verify':
            from space_one.verify import verify
            result=verify();print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if result['passed'] else 2
        elif args.command=='plan':
            from space_one.orchestrator import plan
            result=plan(args.request,args.output,args.python_map,args.timeout)
        elif args.command=='present':
            from space_one.presentation import present
            result=present(args.output,args.python_map,args.timeout)
        elif args.command=='precision':
            from space_one.orchestrator import infer
            result=infer(args.request,args.output,purpose=args.purpose,seed=args.seed,python_map=args.python_map,device=args.device,timeout=args.timeout,capsule_root=args.capsule_root)
        elif args.command=='analyze':
            from space_one.orchestrator import analyze_observations
            result=analyze_observations(args.plan,args.observations,args.output,purpose=args.purpose,seed=args.seed,python_map=args.python_map,device=args.device,timeout=args.timeout,capsule_root=args.capsule_root)
        elif args.command in ('onboard','handoff-power'):
            worker,module=('onboard_worker.py','adcs') if args.command=='onboard' else ('handoff_power_worker.py','power')
            command=[python_for(module,args.python_map),'-B','-X','utf8',str(ROOT/'space_one'/worker),'--request',str(args.request.resolve()),'--output',str(args.output.resolve())]
            result=run(command,ROOT,args.timeout);print(result['stdout'],end='');print(result['stderr'],end='',file=sys.stderr);return result['returncode']
        else:
            if args.command=='demo':
                cwd=ROOT
                command=[python_for('root',args.python_map),'-B','-X','utf8',str(ROOT/'run_demo.py'),'--output',str(args.output.resolve())]
                if args.python_map:
                    command.extend(['--python-map',str(args.python_map.resolve())])
            elif args.command=='module':
                cwd=ROOT/args.name
                command=[python_for(args.name,args.python_map),'-B','-X','utf8',str(cwd/'run.py'),'--mode',args.mode,'--input',str(args.input.resolve()),'--output',str(args.output.resolve())]
            else:
                cwd=ROOT/({'orbit_local':'research/20261115_orbit_constellation_search/orbit','velocity_v4':'ai/velocity_v4','methane_ai':'ai/sealed_les/project_source'}.get(args.name,args.name))
                script=(cwd/args.script).resolve()
                if not script.is_relative_to(cwd.resolve()) or script.suffix!='.py' or not script.is_file():raise IntegrationError('SCRIPT_MISSING','해당 분야 안의 기존 Python 도구를 지정하세요.')
                trailing=args.args[1:] if args.args[:1]==['--'] else args.args
                command=[python_for(args.name,args.python_map),'-B','-X','utf8',str(script),*trailing]
            result=run(command,cwd,args.timeout)
            print(result['stdout'],end='');print(result['stderr'],end='',file=sys.stderr)
            return result['returncode']
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False));return 0
    except (InterfaceError,ValueError,OSError,KeyError) as e:
        print(json.dumps({'status':'blocked','code':getattr(e,'code','INPUT_ERROR'),'message':str(e)},ensure_ascii=False),file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())
