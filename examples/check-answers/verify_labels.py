# -*- coding: utf-8 -*-
"""생성기와 따로, 코드만 보고 Q1(반복문 유무·불필요한 곳 수)과 Q2(대상 이름) 라벨을 다시 확인한다."""
import ast, json, sys, collections

def loop_targets(tree):
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.For, ast.comprehension)):
            for t in ast.walk(n.target):
                if isinstance(t, ast.Name):
                    out.add(t.id)
        if isinstance(n, ast.While):
            # while 반복 변수: 조건에 쓰이고 본문에서 += 1 되는 이름
            names = {t.id for t in ast.walk(n.test) if isinstance(t, ast.Name)}
            for b in ast.walk(n):
                if isinstance(b, ast.AugAssign) and isinstance(b.target, ast.Name) and b.target.id in names:
                    out.add(b.target.id)
    return out

def assigned(tree):
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}

problems = collections.Counter()
for tk in ('T1', 'T2', 'T3', 'T4'):
    for line in open(f'out/{tk}.jsonl', encoding='utf-8'):
        r = json.loads(line)
        tree = ast.parse(r['code'])
        loops = sum(isinstance(n, (ast.For, ast.While)) for n in ast.walk(tree))
        if r['scope'] == '범위 밖':
            continue
        if r['Q1'] == 0 and loops:
            problems['Q1=0 but has loop'] += 1
        if r['Q1'] != 0 and not loops:
            problems['Q1>0 but no loop'] += 1
        nf = len(r['feats'])
        if {3: nf != 0, 2: nf != 1, 1: nf < 2}.get(r['Q1'], False):
            problems['Q1 feature count'] += 1
        targets = assigned(tree) - loop_targets(tree)
        named = set(r['names'].values())
        if targets != named:
            problems['Q2 target set mismatch'] += 1
            if problems['Q2 target set mismatch'] < 4:
                print('mismatch', r['id'], sorted(targets), sorted(named))
        U = set(r['unclear_names'])
        lvl = 2 if not U else (0 if U == targets else 1)
        if lvl != r['Q2']:
            problems['Q2 level'] += 1
        if tk == 'T3' and r['forbidden']:
            problems['T3 in-scope uses forbidden call'] += 1
print(dict(problems) or 'no problems found')
