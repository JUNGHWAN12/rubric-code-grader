# -*- coding: utf-8 -*-
"""판단형 AI 점검용 가상 답안 생성기: 과제(T1~T4)마다 300건.

답안 하나 = 코드 + 해결 과정 설명(3~5문장) + 의도한 판정(G, Q1~Q4) + 실제로 실행해 구한 C1·C2.
- Q1: 반복문이 없으면 0, 있으면 일부러 넣은 '불필요한 곳'(같은 목록 다시 반복, 중복 코드, 불필요한 중첩)의 개수로 정한다.
- Q2: 반복 변수를 뺀 변수 이름 가운데 역할을 알 수 없는 이름이 전부(0)·일부(1)·없음(2).
- Q3: 핵심 단계마다 설명을 일치(M)·다름(D)·미언급(N)으로 만들고 조합으로 단계를 정한다. 다름은 코드와 어긋나는 서술만 쓴다.
- Q4: 경계 상황과 처리 결과를 밝히는 문장(코드를 실제로 실행해 맞는 문장만)이 있으면 예.
- G: 핵심 단계를 내장 함수, 리스트 내포, 정렬 등으로 대신한 풀이는 범위 밖(예). 범위 밖이면 Q1~Q4는 '-'.
"""
import ast, hashlib, json, random, re, subprocess, sys, tempfile, os
from concurrent.futures import ThreadPoolExecutor

SEED = 20261207
N_TASK, N_OOS = 300, 36

TESTS = {
    'T1': ([('80 90 70', '240 80.0'), ('1 2', '3 1.5'), ('1 2 2', '5 1.7')],
           [('', '자료 없음'), ('100', '100 100.0')]),
    'T2': ([('1 2 3 4 6', '3 2 4 6'), ('7 8 10 3', '2 8 10')],
           [('', '0'), ('1 3 5', '0'), ('-2 0 7', '2 -2 0')]),
    'T3': ([('3 9 2', '9 1'), ('5 2 8 6 1', '8 2')],
           [('', '자료 없음'), ('5', '5 0'), ('7 7 1', '7 0'), ('-3 -1 -8', '-1 1'), ('1 2 9', '9 2')]),
    'T4': ([('1 3 2 5 6', '3'), ('1 2 3', '2')],
           [('', '0'), ('4', '0'), ('5 5 5', '0')]),
}
TITLE = {'T1': '합계와 평균', 'T2': '짝수 골라내기', 'T3': '최댓값과 위치', 'T4': '증가 횟수'}
PROMPT = '숫자를 입력하세요: '

# ───────── 이름 ─────────
NAMES = {
    'list': (['numbers', 'nums', 'values', 'data', 'scores', 'num_list', '숫자들'], ['a', 'x', 'q', 'k', 'z']),
    'sum': (['total', 'total_sum', 'sum_value', 'sum', '합계'], ['t', 'b', 'x1', 'tmp', 'z']),
    'count': (['count', 'cnt', 'n_count', '개수'], ['y', 'k2', 'u', 'w']),
    'avg': (['average', 'avg', 'mean', '평균'], ['r', 'y2', 'w2', 'p']),
    'sum2': (['total2', 'sum2', 'check_total', '합계2'], ['t2', 'b2', 'z2']),
    'evens': (['evens', 'even_list', 'even_nums', '짝수들'], ['b', 'r', 'y', 'w']),
    'ecount': (['count', 'even_count', 'cnt', '개수'], ['k', 'u', 'y2']),
    'max': (['max_value', 'max_num', 'biggest', 'largest', '최댓값', 'max'], ['a', 'b', 'p', 'q', 't']),
    'pos': (['max_pos', 'pos', 'index', 'idx', 'max_index', '위치'], ['b', 'k', 'j2', 'u']),
    'icount': (['count', 'up_count', 'increase', 'cnt', '횟수'], ['a', 'k', 't', 'u']),
    'prev': (['prev', 'before', 'last', '이전값'], ['p', 'b', 'w']),
    'ups': (['ups', 'is_up', 'up_list', '증가여부'], ['r', 'y', 'w']),
}
TRIPLES = ([('num1', 'num2', 'num3'), ('first', 'second', 'third'), ('score1', 'score2', 'score3')],
           [('a', 'b', 'c'), ('x', 'y', 'z')])
ELEM_VARS = ['v', 'n', 'num', 'value', 'x', 'item']
IDX_VARS = ['i', 'j', 'k', 'idx']


def pick_names(R, roles, q2):
    """roles: 역할 목록. q2 목표(0 전부 불명, 1 일부, 2 없음)에 맞춰 이름을 고른다."""
    n = len(roles)
    if q2 == 2:
        unclear = set()
    elif q2 == 0:
        unclear = set(roles)
    else:
        assert n >= 2
        unclear = set(R.sample(roles, R.randint(1, n - 1)))
    used, out = set(), {}
    for role in roles:
        pool = NAMES[role][1] if role in unclear else NAMES[role][0]
        cands = [x for x in pool if x not in used]
        out[role] = R.choice(cands)
        used.add(out[role])
    return out, sorted(unclear, key=roles.index)


def free_var(R, pool, used):
    c = [x for x in pool if x not in used]
    v = R.choice(c)
    used.add(v)
    return v


def render(lines):
    return '\n'.join('    ' * ind + txt for ind, txt in lines) + '\n'


# ───────── 문장 어투 ─────────
def _jong(ch):
    o = ord(ch) - 0xAC00
    return o % 28 if 0 <= o < 11172 else -1


def _set_jong(ch, j):
    o = ord(ch) - 0xAC00
    return chr(0xAC00 + o - o % 28 + j)


def tone(sent, style):
    if style == 'formal' or not sent.endswith('다.'):
        return sent
    head, last = sent[:-2], sent[-3] if len(sent) >= 3 else ''
    if sent.endswith('는다.'):
        return sent[:-3] + ('습니다.' if style == 'polite' else '음.')
    if sent.endswith('이다.'):
        return sent[:-3] + ('입니다.' if style == 'polite' else '임.')
    j = _jong(last)
    if j in (20, 18, 15):   # ㅆ, ㅄ, ㄼ 받침(했다, 없다, 넓다)
        return head + ('습니다.' if style == 'polite' else '음.')
    if j == 4:              # ㄴ 받침(한다, 된다, 온다)
        return sent[:-3] + _set_jong(last, 17 if style == 'polite' else 16) + ('니다.' if style == 'polite' else '.')
    return sent


# ───────── 실행 ─────────
def run(code, raw):
    with tempfile.NamedTemporaryFile('w', suffix='.py', delete=False, encoding='utf-8') as f:
        f.write(code)
        path = f.name
    try:
        p = subprocess.run([sys.executable, '-I', path], input=raw + '\n', text=True, capture_output=True,
                           timeout=3, encoding='utf-8', env={'PYTHONIOENCODING': 'utf-8', 'PATH': os.environ['PATH']})
        return p.stdout.strip() if p.returncode == 0 else '#ERROR:' + (p.stderr.strip().splitlines() or ['?'])[-1]
    except subprocess.TimeoutExpired:
        return '#TIMEOUT'
    finally:
        os.unlink(path)


LABEL_WORDS = re.compile(r'(합계|평균|개수|짝수|최댓값|위치|증가 횟수|횟수)\s*[:：]\s*')


def clean_out(s):
    s = s.replace(PROMPT.strip(), '')
    s = LABEL_WORDS.sub('', s)
    return re.sub(r'\s+', ' ', s).strip()


def forbidden_calls(code):
    hits = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id == 'max':
                hits.append('max()')
            if isinstance(f, ast.Attribute) and f.attr == 'index':
                hits.append('index()')
    return sorted(set(hits))


# ───────── 공통 조각 ─────────
def input_line(L, p):
    src = f'input("{PROMPT}")' if p['err'] == 'input_prompt' else 'input()'
    if p.get('inp') == 'comp':
        w = 'x' if L != 'x' else 'v'
        return f'{L} = [int({w}) for {w} in {src}.split()]'
    return f'{L} = list(map(int, {src}.split()))'


def loop_header(p, L):
    """반복문 머리와 원소 식. while은 증가문을 따로 넣는다."""
    st, v, i = p['loop'], p['v'], p['i']
    if st == 'for_each':
        return [f'for {v} in {L}:'], v, None
    if st == 'for_index':
        return [f'for {i} in range(len({L})):'], f'{L}[{i}]', None
    if st == 'while_index':
        return [f'{i} = 0', f'while {i} < len({L}):'], f'{L}[{i}]', f'{i} += 1'
    raise ValueError(st)


LOOPNAME = {'for_each': 'for문', 'for_index': 'for문', 'while_index': 'while문', 'from1': 'for문', 'from0': 'for문',
            'enumerate': 'for문', 'while1': 'while문', 'to_lm1': 'for문', 'prev': 'for문', 'zip_loop': 'for문'}


def empty_cond(R, L):
    return R.choice([f'if len({L}) == 0:', f'if not {L}:', f'if {L} == []:'])


# ═════════════ T1 합계와 평균 ═════════════
T1_ERRS = [('none', 45), ('no_empty_check', 10), ('no_round', 12), ('int_div', 6), ('round0', 5),
           ('label_output', 6), ('input_prompt', 6), ('count_from_1', 5), ('total_init_first', 5)]
ERR_KO = {
    'none': '', 'no_empty_check': '빈 입력 미처리(0으로 나누기)', 'no_round': '평균 반올림 누락', 'int_div': '몫 나누기(//)로 평균 계산',
    'round0': '평균을 정수로 반올림', 'label_output': '출력에 설명 글자 포함', 'input_prompt': 'input()에 안내 문구',
    'count_from_1': '개수를 1부터 셈', 'total_init_first': '합계를 첫 값으로 시작해 첫 값을 두 번 더함',
    'odd_instead': '홀수를 고름', 'zero_excluded': '0을 짝수에서 뺌', 'positive_only': '양수만 고름', 'missing_count': '개수를 출력하지 않음',
    'empty_nothing': '짝수가 없으면 아무것도 출력하지 않음', 'zero_init': '최댓값을 0으로 시작', 'ge_compare': '크거나 같으면 갱신(>=)',
    'no_empty': '빈 입력 미처리', 'plus1': '위치를 1부터 셈', 'last_excluded': '마지막 값을 비교하지 않음',
    'range_full': '반복 범위를 끝까지 잡아 인덱스 오류', 'prev_zero': '앞의 값을 0으로 시작', 'no_empty_guard': '빈 입력 미처리(인덱스 오류)',
    'off_start': '세 번째 값부터 비교', 'unroll4': '네 번째 값까지만 처리', 'fixed3': '값이 3개일 때만 동작',
    'skip_first': '첫 값을 비교하지 않음',
    'oos_no_empty': '빈 입력 미처리(범위 밖 풀이)', 'oos_mean_int': '평균이 정수면 .0이 빠짐(statistics.mean)',
    'oos_mean_int_no_empty': '평균이 정수면 .0이 빠짐(statistics.mean), 빈 입력 미처리', 'oos_other': '출력이 기대와 다름(범위 밖 풀이)',
}
FEAT_KO = {
    'second_loop': '같은 목록을 같은 목적으로 다시 반복', 'nest_len': '반복문 안의 불필요한 조건(len 확인)',
    'nest_bound': '반복문 안의 불필요한 조건(범위 확인)', 'dup_avg': '평균 계산 중복', 'else_continue': '불필요한 else: continue',
    'dup_print': '출력 분기 중복',
}


def wchoice(R, pairs):
    tot = sum(w for _, w in pairs)
    x = R.uniform(0, tot)
    for k, w in pairs:
        x -= w
        if x <= 0:
            return k
    return pairs[-1][0]


class T1:
    key = 'T1'

    def sample(self, R, q1):
        p = {'inp': 'comp' if R.random() < 0.1 else 'map'}
        if q1 == 0:
            p['form'] = R.choice(['fixed3', 'branches', 'branches'])
            p['err'] = wchoice(R, [('none', 70), ('label_output', 10), ('input_prompt', 10), ('no_round', 10)])
            if p['form'] == 'fixed3':
                p['err'] = p['err'] if p['err'] != 'none' else 'fixed3'
            p['feats'] = []
            return p
        p['form'] = 'loop'
        p['loop'] = wchoice(R, [('for_each', 50), ('for_index', 25), ('while_index', 25)])
        p['count'] = 'len' if R.random() < 0.6 else 'loop'
        p['store_avg'] = R.random() < 0.5
        p['err'] = wchoice(R, T1_ERRS)
        if p['err'] == 'count_from_1' and p['count'] != 'loop':
            p['count'] = 'loop'
        p['empty'] = 'none' if p['err'] == 'no_empty_check' else ('after' if p['count'] == 'loop' and R.random() < 0.4 else 'top')
        if p['err'] == 'total_init_first':
            p['empty'] = 'top'
        p['round'] = {'no_round': 'none', 'int_div': 'none', 'round0': 'round0'}.get(p['err'], R.choice(['round', 'round', 'format', 'pct']))
        n_places = {3: 0, 2: 1, 1: R.choice([2, 2, 3])}[q1]
        avail = ['second_loop', 'nest_len', 'dup_avg'] + (['nest_bound'] if p['loop'] != 'for_each' else [])
        p['feats'] = R.sample(avail, min(n_places, len(avail)))
        if 'dup_avg' in p['feats']:
            p['store_avg'] = True
        return p

    def roles(self, p):
        if p['form'] == 'fixed3':
            return ['t1', 't2', 't3', 'sum']
        if p['form'] == 'branches':
            return ['list', 'sum']
        r = ['list', 'sum']
        if p['count'] == 'loop' or (p['count'] == 'len' and p.get('store_count', True)):
            r.append('count')
        if p['store_avg']:
            r.append('avg')
        if 'second_loop' in p['feats']:
            r.append('sum2')
        return r

    def code(self, R, p, nm):
        if p['form'] == 'fixed3':
            a, b, c, S = nm['t1'], nm['t2'], nm['t3'], nm['sum']
            src = f'input("{PROMPT}")' if p['err'] == 'input_prompt' else 'input()'
            avg = f'{S} / 3' if p['err'] == 'no_round' else f'round({S} / 3, 1)'
            pr = f'print("합계:", {S}, "평균:", {avg})' if p['err'] == 'label_output' else f'print({S}, {avg})'
            return render([(0, f'{a}, {b}, {c} = map(int, {src}.split())'), (0, f'{S} = {a} + {b} + {c}'), (0, pr)])
        L, S = nm['list'], nm['sum']
        if p['form'] == 'branches':
            out = [(0, input_line(L, p)), (0, empty_cond(R, L)), (1, 'print("자료 없음")')]
            for k in (1, 2, 3):
                head = f'elif len({L}) == {k}:' if k < 3 else 'else:'
                terms = ' + '.join(f'{L}[{t}]' for t in range(k))
                avg = f'{S} / {k}' if p['err'] == 'no_round' else f'round({S} / {k}, 1)'
                pr = f'print("합계:", {S}, "평균:", {avg})' if p['err'] == 'label_output' else f'print({S}, {avg})'
                out += [(0, head), (1, f'{S} = {terms}'), (1, pr)]
            return render(out)
        C, A, S2 = nm.get('count'), nm.get('avg'), nm.get('sum2')
        used = set(nm.values())
        p['v'] = free_var(R, ELEM_VARS, used)
        p['i'] = free_var(R, IDX_VARS, used)
        v2 = free_var(R, ELEM_VARS, used)
        pre = [(0, f'{S} = {L}[0]' if p['err'] == 'total_init_first' else f'{S} = 0')]
        if p['count'] == 'loop':
            pre.append((0, f'{C} = {1 if p["err"] == "count_from_1" else 0}'))
        heads, elem, inc = loop_header(p, L)
        for h in heads[:-1]:
            pre.append((0, h))
        pre.append((0, heads[-1]))
        ind = 1
        if 'nest_len' in p['feats']:
            pre.append((ind, f'if len({L}) > 0:'))
            ind += 1
        if 'nest_bound' in p['feats']:
            pre.append((ind, f'if {p["i"]} < len({L}):'))
            ind += 1
        pre.append((ind, R.choice([f'{S} = {S} + {elem}', f'{S} += {elem}'])))
        if p['count'] == 'loop':
            pre.append((ind, R.choice([f'{C} = {C} + 1', f'{C} += 1'])))
        if inc:
            pre.append((1, inc))
        if 'second_loop' in p['feats']:
            pre += [(0, f'{S2} = 0'), (0, f'for {v2} in {L}:'), (1, f'{S2} += {v2}')]
        post = []
        if p['count'] == 'len':
            post.append((0, f'{C} = len({L})'))
        sum_for_avg = S2 if 'second_loop' in p['feats'] else S
        op = '//' if p['err'] == 'int_div' else '/'
        num = f'{sum_for_avg} {op} {C}'
        if p['store_avg']:
            post.append((0, f'{A} = {num}'))
        aexpr = num if ('dup_avg' in p['feats'] or not p['store_avg']) else A
        shown = {'round': f'round({aexpr}, 1)', 'format': f'format({aexpr}, ".1f")', 'pct': f'"%.1f" % ({aexpr})',
                 'none': aexpr, 'round0': f'round({aexpr})'}[p['round']]
        post.append((0, f'print("합계:", {S}, "평균:", {shown})' if p['err'] == 'label_output' else f'print({S}, {shown})'))
        out = [(0, input_line(L, p))]
        if p['empty'] == 'top':
            out += [(0, empty_cond(R, L)), (1, 'print("자료 없음")'), (0, 'else:')]
            out += [(ind + 1, t) for ind, t in pre + post]
        elif p['empty'] == 'after':
            out += pre + [(0, f'if {C} == 0:'), (1, 'print("자료 없음")'), (0, 'else:')] + [(i + 1, t) for i, t in post]
        else:
            out += pre + post
        return render(out)

    def steps(self, p, nm):
        f = p['form']
        if f == 'fixed3':
            return {1: (['입력받은 세 수를 직접 더해서 합계를 구했다.'], ['반복문으로 값을 하나씩 더해서 합계를 구했다.']),
                    2: (['값이 3개라고 보고 3으로 나눴다.'], ['len()으로 값의 개수를 구했다.']),
                    3: (['합계를 3으로 나눠서 평균을 구했다.'], ['평균은 합계를 2로 나눠서 구했다.'])}
        if f == 'branches':
            return {1: (['값의 개수에 따라 경우를 나눠서 값들을 직접 더했다.'], ['반복문으로 값을 하나씩 더해서 합계를 구했다.']),
                    2: (['len()으로 값이 몇 개인지 확인했다.'], ['값의 개수를 반복문으로 셌다.']),
                    3: (['경우마다 합계를 값의 개수로 나눠 평균을 구했다.'], ['평균은 합계를 2로 나눠서 구했다.'])}
        ln = LOOPNAME[p['loop']]
        S, C = nm['sum'], nm.get('count')
        if p['err'] == 'total_init_first':
            m1 = [f'{S} 변수를 첫 번째 값으로 시작한 뒤 {ln}으로 모든 값을 더했다.']
        else:
            m1 = [f'{ln}으로 값을 하나씩 더해서 합계를 구했다.', f'반복문을 돌면서 {S} 변수에 값을 차례로 더했다.',
                  '리스트의 값을 처음부터 끝까지 하나씩 더해 합계를 만들었다.']
        d1 = ['sum 함수로 합계를 한 번에 구했다.', '가장 큰 값과 가장 작은 값을 더해서 합계를 구했다.']
        if p['count'] == 'len':
            m2, d2 = ['개수는 len()으로 구했다.', 'len 함수로 값이 몇 개인지 알아냈다.'], ['개수는 반복문을 돌면서 직접 셌다.']
        elif p['err'] == 'count_from_1':
            m2, d2 = [f'{C} 변수를 1부터 시작해서 반복할 때마다 1씩 늘렸다.'], ['개수는 len()으로 구했다.']
        else:
            m2, d2 = [f'반복할 때마다 {C} 변수에 1씩 더해서 개수를 셌다.'], ['개수는 len()으로 구했다.']
        tail = '반복이 끝난 뒤 값을 한 번 더 모두 더해서 ' if 'second_loop' in p['feats'] else '반복이 끝난 뒤 합계를 '
        if p['err'] == 'int_div':
            m3 = [tail + '개수로 몫 나누기(//)해서 평균을 구했다.']
            d3 = ['평균은 합계를 개수로 나누고 소수 첫째 자리까지 반올림했다.']
        elif p['round'] == 'none':
            m3 = [tail + '개수로 나눈 값을 그대로 평균으로 출력했다.']
            d3 = ['평균을 소수 첫째 자리까지 반올림해서 출력했다.', '평균은 반복문 안에서 값을 더할 때마다 다시 계산했다.']
        elif p['round'] == 'round0':
            m3 = [tail + '개수로 나누고 round로 반올림했다.']
            d3 = ['평균은 반복문 안에서 값을 더할 때마다 다시 계산했다.']
        else:
            m3 = [tail + '개수로 나눠 평균을 구하고 소수 첫째 자리까지 나타냈다.', tail + '개수로 나눠서 평균을 구했다.']
            d3 = ['평균은 반복문 안에서 값을 더할 때마다 다시 계산했다.', '평균은 합계를 2로 나눠서 구했다.']
        if 'second_loop' in p['feats']:
            m3 = [tail + '개수로 나눠서 평균을 구했다.']
        return {1: (m1, d1), 2: (m2, d2), 3: (m3, d3)}

    def claims(self):
        return [('', '자료 없음', ["값이 하나도 없으면 0으로 나눌 수 없어서 '자료 없음'을 출력하게 했다.",
                                   "빈 줄이 들어오면 먼저 확인해서 '자료 없음'을 출력했다."], None),
                ('100', '100 100.0', ['값이 하나만 들어오면 그 값이 합계이자 평균으로 나온다.'], None)]

    mention_only = ['빈 입력이 들어오는 경우도 생각해 보았다.', '값이 하나뿐인 경우도 고민해 봤다.']

    def openers(self, p, nm):
        if p['form'] == 'fixed3':
            return [f"숫자 세 개를 {nm['t1']}, {nm['t2']}, {nm['t3']} 변수에 입력받았다."]
        if p.get('inp') == 'comp':
            return ['입력을 공백으로 나눈 뒤 정수 리스트로 바꿨다.']
        return ['map과 split으로 숫자들을 입력받아 리스트로 만들었다.', '입력을 공백으로 나눠 정수 리스트를 만들었다.']

    def oos(self, R):
        """범위 밖 풀이(합계 누적을 sum() 등으로 대신)."""
        L = R.choice(['numbers', 'nums', 'values', 'data', 'scores'])
        kind = R.choice(['sum_len', 'sum_inline', 'mean'])
        guard = R.random() < 0.8
        if kind == 'sum_len':
            body = [(0, f'total = sum({L})'), (0, f'print(total, round(total / len({L}), 1))')]
            ex = ['sum 함수로 합계를 구하고 len으로 개수를 구했다.', '합계를 개수로 나눠 소수 첫째 자리까지 반올림했다.']
        elif kind == 'sum_inline':
            body = [(0, f'print(sum({L}), round(sum({L}) / len({L}), 1))')]
            ex = ['sum과 len을 써서 합계와 평균을 한 줄로 출력했다.', '평균은 round로 소수 첫째 자리까지 반올림했다.']
        else:
            body = [(0, f'print(sum({L}), round(statistics.mean({L}), 1))')]
            ex = ['statistics 모듈의 mean 함수로 평균을 구했다.', '합계는 sum 함수로 구했다.']
        lines = ([(0, 'import statistics')] if kind == 'mean' else []) + [(0, f'{L} = list(map(int, input().split()))')]
        if guard:
            lines += [(0, f'if len({L}) == 0:'), (1, 'print("자료 없음")'), (0, 'else:')] + [(i + 1, t) for i, t in body]
            ex.append("값이 없으면 '자료 없음'을 출력했다.")
        else:
            lines += body
        ex.insert(0, '입력을 정수 리스트로 받았다.')
        return render(lines), ex, kind


# ═════════════ T2 짝수 골라내기 ═════════════
T2_ERRS = [('none', 45), ('odd_instead', 8), ('zero_excluded', 8), ('positive_only', 6), ('missing_count', 8),
           ('empty_nothing', 8), ('label_output', 5), ('input_prompt', 5)]


class T2:
    key = 'T2'

    def sample(self, R, q1):
        p = {'inp': 'comp' if R.random() < 0.1 else 'map'}
        if q1 == 0:
            p['form'] = R.choice(['unroll5', 'unroll5', 'unroll4'])
            p['err'] = 'unroll4' if p['form'] == 'unroll4' else wchoice(R, [('none', 80), ('input_prompt', 10), ('missing_count', 10)])
            p['feats'] = []
            p['out'] = 'star'
            return p
        p['form'] = 'loop'
        p['loop'] = wchoice(R, [('for_each', 50), ('for_index', 25), ('while_index', 25)])
        p['collect'] = wchoice(R, [('append', 70), ('concat', 15), ('pluseq', 15)])
        p['err'] = wchoice(R, T2_ERRS)
        p['out'] = R.choice(['star', 'star', 'join', 'kvar'])
        n_places = {3: 0, 2: 1, 1: R.choice([2, 2, 3])}[q1]
        avail = ['second_loop', 'nest_len', 'dup_print'] + (['nest_bound'] if p['loop'] != 'for_each' else [])
        if p['loop'] != 'while_index':
            avail.append('else_continue')
        if p['err'] in ('missing_count', 'empty_nothing', 'label_output'):
            # 설명 글자를 한쪽 분기에만 붙이면 두 분기의 출력이 달라져 '불필요한 분기'가 아니게 된다
            avail.remove('dup_print')
        p['feats'] = R.sample(avail, min(n_places, len(avail)))
        if 'second_loop' in p['feats'] or p['out'] == 'kvar':
            p['out'] = 'kvar'
        return p

    def roles(self, p):
        r = ['list', 'evens']
        if p['form'] == 'loop' and p['out'] == 'kvar':
            r.append('ecount')
        return r

    def cond(self, p, x):
        return {'odd_instead': f'{x} % 2 == 1', 'zero_excluded': f'{x} % 2 == 0 and {x} != 0',
                'positive_only': f'{x} > 0 and {x} % 2 == 0'}.get(p['err'], f'{x} % 2 == 0')

    def output(self, R, p, nm, L):
        E, K = nm['evens'], nm.get('ecount')
        cnt = K if p['out'] == 'kvar' else f'len({E})'
        if p['err'] == 'missing_count':
            return [(0, f'print(*{E})')]
        if p['out'] == 'join':
            core = f'print({cnt}, " ".join(map(str, {E})))'
        else:
            core = f'print({cnt}, *{E})'
        if p['err'] == 'label_output':
            core = f'print("개수:", {cnt}, "짝수:", *{E})'
        if p['err'] == 'empty_nothing':
            return [(0, f'if len({E}) > 0:'), (1, core)]
        if 'dup_print' in p['feats']:
            return [(0, f'if {cnt} == 0:'), (1, 'print(0)'), (0, 'else:'), (1, core)]
        return [(0, core)]

    def code(self, R, p, nm):
        L, E = nm['list'], nm['evens']
        if p['form'] in ('unroll5', 'unroll4'):
            k = 5 if p['form'] == 'unroll5' else 4
            out = [(0, input_line(L, p)), (0, f'{E} = []')]
            for t in range(k):
                out += [(0, f'if len({L}) > {t} and {L}[{t}] % 2 == 0:'), (1, f'{E}.append({L}[{t}])')]
            out += self.output(R, p, nm, L)
            return render(out)
        K = nm.get('ecount')
        used = set(nm.values())
        p['v'] = free_var(R, ELEM_VARS, used)
        p['i'] = free_var(R, IDX_VARS, used)
        v2 = free_var(R, ELEM_VARS, used)
        out = [(0, input_line(L, p)), (0, f'{E} = []')]
        if p['out'] == 'kvar' and 'second_loop' not in p['feats']:
            out.append((0, f'{K} = 0'))
        heads, elem, inc = loop_header(p, L)
        out += [(0, h) for h in heads]
        ind = 1
        if 'nest_len' in p['feats']:
            out.append((ind, f'if len({L}) > 0:'))
            ind += 1
        if 'nest_bound' in p['feats']:
            out.append((ind, f'if {p["i"]} < len({L}):'))
            ind += 1
        out.append((ind, f'if {self.cond(p, elem)}:'))
        add = {'append': f'{E}.append({elem})', 'concat': f'{E} = {E} + [{elem}]', 'pluseq': f'{E} += [{elem}]'}[p['collect']]
        out.append((ind + 1, add))
        if p['out'] == 'kvar' and 'second_loop' not in p['feats']:
            out.append((ind + 1, f'{K} += 1'))
        if 'else_continue' in p['feats']:
            out += [(ind, 'else:'), (ind + 1, 'continue')]
        if inc:
            out.append((1, inc))
        if 'second_loop' in p['feats']:
            out += [(0, f'{K} = 0'), (0, f'for {v2} in {L}:'), (1, f'if {self.cond(p, v2)}:'), (2, f'{K} += 1')]
        out += self.output(R, p, nm, L)
        return render(out)

    def steps(self, p, nm):
        E, K = nm['evens'], nm.get('ecount')
        if p['form'] in ('unroll5', 'unroll4'):
            k = '다섯' if p['form'] == 'unroll5' else '네'
            m1, d1 = [f'앞에서부터 {k} 번째 값까지 하나씩 if문으로 짝수인지 확인했다.'], ['반복문으로 모든 값을 하나씩 확인했다.']
        else:
            ln = LOOPNAME[p['loop']]
            m1 = {'odd_instead': ['값마다 2로 나눈 나머지가 1인지 확인했다.'],
                  'zero_excluded': ['2로 나누어떨어지면서 0이 아닌 값인지 확인했다.'],
                  'positive_only': ['0보다 크고 2로 나누어떨어지는 값인지 확인했다.']}.get(
                p['err'], [f'{ln}으로 값을 하나씩 보면서 2로 나눈 나머지가 0인지 확인했다.', '값마다 % 2 == 0으로 짝수인지 판별했다.'])
            d1 = ['값을 2로 나눈 몫이 0인지 확인했다.', '값이 2보다 큰지 확인했다.']
        if p.get('collect', 'append') == 'append':
            m2 = [f'짝수가 나오면 {E} 리스트에 append로 추가했다.', '짝수만 입력 순서대로 새 리스트에 넣었다.']
        else:
            m2 = ['짝수가 나오면 리스트 뒤에 그 값을 이어 붙였다.', '짝수만 입력 순서대로 새 리스트에 넣었다.']
        d2 = ['짝수를 모은 뒤 크기 순서로 정렬했다.', '짝수를 리스트의 맨 앞에 넣었다.']
        if p['err'] == 'missing_count':
            m3, d3 = ['마지막에 모은 짝수들만 출력했다.'], ['짝수의 개수와 짝수들을 함께 출력했다.']
        elif p['err'] == 'empty_nothing':
            m3, d3 = ['개수와 짝수들은 if문 안에서 출력했다.'], ['짝수들의 합을 출력했다.']
        elif 'second_loop' in p.get('feats', []):
            m3, d3 = ['짝수 개수는 반복문을 한 번 더 돌려 센 뒤 짝수들과 함께 출력했다.'], ['짝수 개수만 출력했다.']
        elif 'dup_print' in p.get('feats', []):
            m3, d3 = ['if문으로 경우를 나눠 개수와 짝수들을 출력했다.'], ['짝수들의 합을 출력했다.']
        elif p['out'] == 'kvar':
            m3, d3 = [f'짝수를 넣을 때마다 {K} 변수를 1씩 늘려서, 그 개수와 짝수들을 함께 출력했다.'], ['짝수 개수만 출력했다.']
        else:
            m3 = ['마지막에 짝수의 개수와 짝수들을 한 줄에 출력했다.', 'len()으로 구한 개수와 모은 짝수들을 함께 출력했다.']
            d3 = ['짝수들의 합을 출력했다.', '짝수 개수만 출력했다.']
        return {1: (m1, d1), 2: (m2, d2), 3: (m3, d3)}

    def claims(self):
        return [('', '0', ['빈 줄이 들어오면 리스트가 비어서 0이 출력된다.'], None),
                ('1 3 5', '0', ['짝수가 하나도 없으면 개수 0만 출력된다.'], None),
                ('-2 0 7', '2 -2 0', ['0과 음수가 들어와도 짝수로 골라낸다.'], 1)]

    mention_only = ['짝수가 없는 경우도 생각해 봤다.', '음수가 들어오는 경우도 고민했다.']

    def openers(self, p, nm):
        if p.get('inp') == 'comp':
            return ['입력을 공백으로 나눈 뒤 정수 리스트로 바꿨다.']
        return ['입력을 공백으로 나눠 정수 리스트를 만들었다.', '먼저 숫자들을 리스트로 입력받았다.']

    def oos(self, R):
        L = R.choice(['numbers', 'nums', 'values', 'data'])
        E = R.choice(['evens', 'even_list', 'result'])
        kind = R.choice(['comp', 'filter'])
        if kind == 'comp':
            mk = f'{E} = [x for x in {L} if x % 2 == 0]'
            ex = ['리스트 내포로 짝수만 골라 새 리스트를 만들었다.']
        else:
            mk = f'{E} = list(filter(lambda x: x % 2 == 0, {L}))'
            ex = ['filter와 lambda로 짝수만 걸러 냈다.']
        code = render([(0, f'{L} = list(map(int, input().split()))'), (0, mk), (0, f'print(len({E}), *{E})')])
        ex = ['입력을 정수 리스트로 받았다.'] + ex + ['짝수의 개수와 짝수들을 함께 출력했다.']
        return code, ex, kind


# ═════════════ T3 최댓값과 위치 ═════════════
T3_ERRS = [('none', 45), ('zero_init', 10), ('ge_compare', 10), ('no_empty', 8), ('plus1', 8), ('label_output', 5),
           ('input_prompt', 5), ('last_excluded', 9)]


class T3:
    key = 'T3'

    def sample(self, R, q1):
        p = {'inp': 'comp' if R.random() < 0.1 else 'map'}
        if q1 == 0:
            p['form'] = 'unroll'
            p['err'] = wchoice(R, [('none', 75), ('ge_compare', 15), ('input_prompt', 10)])
            p['feats'] = []
            p['init'] = 'first'
            return p
        p['form'] = 'loop'
        p['loop'] = wchoice(R, [('from1', 40), ('from0', 15), ('enumerate', 20), ('while1', 25)])
        p['err'] = wchoice(R, T3_ERRS)
        if p['err'] == 'last_excluded' and p['loop'] not in ('from1', 'from0'):
            p['loop'] = 'from1'
        p['init'] = 'zero' if p['err'] == 'zero_init' else ('small' if R.random() < 0.2 else 'first')
        if p['init'] == 'small' and p['loop'] in ('from1', 'while1'):
            # 아주 작은 수로 시작하면 첫 값부터 비교해야 맞다
            p['loop'] = 'from0' if p['err'] == 'last_excluded' else R.choice(['from0', 'enumerate'])
        n_places = {3: 0, 2: 1, 1: R.choice([2, 2, 3])}[q1]
        avail = ['nest_len'] + (['else_continue'] if p['loop'] != 'while1' else []) + (['nest_bound'] if p['loop'] in ('from1', 'from0', 'while1') else [])
        if p['err'] not in ('ge_compare', 'last_excluded'):
            avail.append('second_loop')
        p['feats'] = R.sample(avail, min(n_places, len(avail)))
        return p

    def roles(self, p):
        return ['list', 'max', 'pos']

    def code(self, R, p, nm):
        L, M, P = nm['list'], nm['max'], nm['pos']
        op = '>=' if p['err'] == 'ge_compare' else '>'
        shown = f'{P} + 1' if p['err'] == 'plus1' else P
        pr = f'print("최댓값:", {M}, "위치:", {shown})' if p['err'] == 'label_output' else f'print({M}, {shown})'
        if p['form'] == 'unroll':
            body = [(0, f'{M} = {L}[0]'), (0, f'{P} = 0')]
            for t in range(1, 5):
                body += [(0, f'if len({L}) > {t} and {L}[{t}] {op} {M}:'), (1, f'{M} = {L}[{t}]'), (1, f'{P} = {t}')]
            body.append((0, pr))
            out = [(0, input_line(L, p)), (0, empty_cond(R, L)), (1, 'print("자료 없음")'), (0, 'else:')]
            return render(out + [(a + 1, t) for a, t in body])
        used = set(nm.values())
        i = p['i'] = free_var(R, IDX_VARS, used)
        v = p['v'] = free_var(R, ELEM_VARS, used)
        j2 = free_var(R, IDX_VARS, used)
        init = {'first': [f'{M} = {L}[0]', f'{P} = 0'], 'zero': [f'{M} = 0', f'{P} = 0'],
                'small': [f'{M} = -10**9', f'{P} = 0']}[p['init']]
        body = [(0, t) for t in init]
        sec = 'second_loop' in p['feats']
        st = p['loop']
        end = f'len({L}) - 1' if p['err'] == 'last_excluded' else f'len({L})'
        if st == 'from1':
            heads, elem = [f'for {i} in range(1, {end}):'], f'{L}[{i}]'
        elif st == 'from0':
            heads, elem = [f'for {i} in range({end}):'], f'{L}[{i}]'
        elif st == 'enumerate':
            heads, elem = [f'for {i}, {v} in enumerate({L}):'], v
        else:
            heads, elem = [f'{i} = 1', f'while {i} < {end}:'], f'{L}[{i}]'
        body += [(0, h) for h in heads]
        ind = 1
        if 'nest_len' in p['feats']:
            body.append((ind, f'if len({L}) > 0:'))
            ind += 1
        if 'nest_bound' in p['feats']:
            body.append((ind, f'if {i} < len({L}):'))
            ind += 1
        body.append((ind, f'if {elem} {op} {M}:'))
        body.append((ind + 1, f'{M} = {elem}'))
        if not sec:
            body.append((ind + 1, f'{P} = {i}'))
        if 'else_continue' in p['feats']:
            body += [(ind, 'else:'), (ind + 1, 'continue')]
        if st == 'while1':
            body.append((1, f'{i} += 1'))
        if sec:
            body += [(0, f'for {j2} in range(len({L})):'), (1, f'if {L}[{j2}] == {M}:'), (2, f'{P} = {j2}'), (2, 'break')]
        body.append((0, pr))
        out = [(0, input_line(L, p))]
        if p['err'] == 'no_empty':
            return render(out + body)
        out += [(0, empty_cond(R, L)), (1, 'print("자료 없음")'), (0, 'else:')]
        return render(out + [(a + 1, t) for a, t in body])

    def steps(self, p, nm):
        M, P = nm['max'], nm['pos']
        m1 = {'first': ['첫 번째 값을 최댓값으로, 위치를 0으로 정해 두었다.', f'{M} 변수에 첫 값을 넣고 {P} 변수는 0으로 시작했다.'],
              'zero': ['최댓값을 0으로, 위치를 0으로 정해 두고 시작했다.'],
              'small': ['최댓값을 아주 작은 수로 정하고 위치는 0으로 두었다.']}[p['init']]
        d1 = {'first': ['최댓값을 0으로 정해 두고 시작했다.'], 'zero': ['첫 번째 값을 최댓값으로 정해 두었다.'],
              'small': ['첫 번째 값을 최댓값으로 정해 두었다.']}[p['init']] + ['리스트를 정렬해서 맨 끝 값을 최댓값 후보로 정했다.']
        if p['form'] == 'unroll':
            ge = p['err'] == 'ge_compare'
            m2 = ['두 번째부터 다섯 번째 값까지 if문으로 하나씩 비교해서 ' + ('크거나 같으면 바꿨다.' if ge else '더 크면 값과 위치를 바꿨다.')]
            d2 = ['반복문으로 모든 값을 차례로 비교했다.']
        elif 'second_loop' in p['feats']:
            m2 = ['반복문으로 최댓값을 먼저 찾고, 반복문을 한 번 더 돌려 그 값이 처음 나오는 위치를 찾았다.']
            d2 = ['한 번의 반복으로 최댓값과 위치를 함께 찾았다.']
        elif p['err'] == 'ge_compare':
            m2, d2 = ['뒤의 값이 크거나 같으면 최댓값과 위치를 바꿨다.'], ['더 큰 값이 나올 때만 최댓값과 위치를 바꿨다.']
        elif p['err'] == 'last_excluded':
            m2 = ['끝에서 두 번째 값까지 차례로 비교해서 더 큰 값이 나오면 값과 위치를 바꿨다.']
            d2 = ['크거나 같은 값이 나오면 바꿨다.']
        elif p['init'] == 'small':
            ln = LOOPNAME[p['loop']]
            m2 = ['모든 값을 차례로 비교해서 더 큰 값이 나오면 값과 위치를 바꿨다.',
                  f'{ln}으로 값을 하나씩 비교하고, 더 큰 값을 만나면 최댓값과 위치를 새로 저장했다.']
            d2 = ['크거나 같은 값이 나오면 바꿨다.', '값을 모두 더한 뒤 평균보다 큰 값을 찾았다.']
        else:
            ln = LOOPNAME[p['loop']]
            m2 = ['나머지 값과 차례로 비교해서 더 큰 값이 나오면 값과 위치를 바꿨다.',
                  f'{ln}으로 값을 하나씩 비교하고, 더 큰 값을 만나면 최댓값과 위치를 새로 저장했다.']
            d2 = ['크거나 같은 값이 나오면 바꿨다.', '값을 모두 더한 뒤 평균보다 큰 값을 찾았다.']
        if p['err'] == 'plus1':
            m3, d3 = ['위치에 1을 더해서 최댓값과 함께 출력했다.'], ['위치를 0부터 센 그대로 출력했다.']
        elif p['err'] == 'label_output':
            m3, d3 = ['최댓값과 위치를 설명 글자와 함께 출력했다.'], ['최댓값만 출력했다.']
        else:
            m3 = ['마지막에 최댓값과 위치를 출력했다.', '찾은 최댓값과 그 위치를 한 줄에 출력했다.']
            d3 = ['최댓값만 출력했다.', '최댓값과, 위치에 1을 더한 값을 출력했다.']
        return {1: (m1, d1), 2: (m2, d2), 3: (m3, d3)}

    def claims(self):
        return [('', '자료 없음', ["값이 없으면 '자료 없음'을 출력하게 했다."], None),
                ('5', '5 0', ['값이 하나뿐이면 그 값과 위치 0이 출력된다.'], 1),
                ('7 7 1', '7 0', ['같은 최댓값이 여러 번 나오면 처음 위치가 나오게 했다.'], 2),
                ('-3 -1 -8', '-1 1', ['값이 모두 음수여도 최댓값과 위치를 제대로 찾는다.'], 1)]

    mention_only = ['같은 값이 두 번 나오는 경우도 생각했다.', '음수만 들어오는 경우도 고민해 봤다.']

    def openers(self, p, nm):
        if p.get('inp') == 'comp':
            return ['입력을 공백으로 나눈 뒤 정수 리스트로 바꿨다.']
        return ['입력을 공백으로 나눠 정수 리스트를 만들었다.', 'max()와 index()는 쓰지 않고 풀었다.']

    def oos(self, R):
        L = R.choice(['numbers', 'nums', 'values', 'data'])
        kind = R.choice(['max_index', 'sorted_loop', 'max_key'])
        if kind == 'max_index':
            body = [(0, f'm = max({L})'), (0, f'print(m, {L}.index(m))')]
            ex = ['max 함수로 가장 큰 값을 구했다.', 'index 함수로 그 값의 위치를 찾았다.']
        elif kind == 'sorted_loop':
            body = [(0, f'm = sorted({L})[-1]'), (0, 'for i in range(len(' + L + ')):'), (1, f'if {L}[i] == m:'),
                    (2, 'print(m, i)'), (2, 'break')]
            ex = ['리스트를 sorted로 정렬해서 맨 끝 값을 최댓값으로 정했다.', '앞에서부터 그 값과 같은 위치를 찾아 출력했다.']
        else:
            body = [(0, f'p = max(range(len({L})), key=lambda i: {L}[i])'), (0, f'print({L}[p], p)')]
            ex = ['max에 key를 줘서 가장 큰 값이 있는 위치를 바로 찾았다.', '그 위치의 값과 위치를 출력했다.']
        lines = [(0, f'{L} = list(map(int, input().split()))'), (0, f'if len({L}) == 0:'), (1, 'print("자료 없음")'),
                 (0, 'else:')] + [(a + 1, t) for a, t in body]
        return render(lines), ['입력을 정수 리스트로 받았다.'] + ex + ["값이 없으면 '자료 없음'을 출력했다."], kind


# ═════════════ T4 증가 횟수 ═════════════
T4_ERRS = [('none', 45), ('ge_compare', 12), ('range_full', 12), ('prev_zero', 8), ('no_empty_guard', 6),
           ('label_output', 6), ('input_prompt', 6), ('off_start', 5)]


class T4:
    key = 'T4'

    def sample(self, R, q1):
        p = {'inp': 'comp' if R.random() < 0.1 else 'map'}
        if q1 == 0:
            p['form'] = 'unroll'
            p['err'] = wchoice(R, [('none', 80), ('ge_compare', 10), ('input_prompt', 10)])
            p['feats'] = []
            return p
        p['form'] = 'loop'
        p['err'] = wchoice(R, T4_ERRS)
        if p['err'] in ('prev_zero', 'no_empty_guard'):
            p['loop'] = 'prev'
        elif p['err'] == 'range_full':
            p['loop'] = 'to_lm1'
        elif p['err'] == 'off_start':
            p['loop'] = 'from1'
        else:
            p['loop'] = wchoice(R, [('from1', 30), ('to_lm1', 25), ('prev', 15), ('zip_loop', 15), ('while1', 15)])
        n_places = {3: 0, 2: 1, 1: R.choice([2, 2, 3])}[q1]
        avail = ['nest_len', 'dup_print'] + (['else_continue'] if p['loop'] not in ('prev', 'while1') else [])
        if p['err'] == 'label_output':
            avail.remove('dup_print')
        if p['loop'] in ('from1', 'to_lm1', 'while1') and p['err'] != 'range_full':
            # 범위를 끝까지 잡은 반복에서는 범위 확인 조건이 꼭 필요하므로 '불필요한 중첩'이 아니다
            avail.append('nest_bound')
        if p['err'] not in ('range_full',):
            avail.append('second_loop')
        p['feats'] = R.sample(avail, min(n_places, len(avail)))
        return p

    def roles(self, p):
        r = ['list', 'icount']
        if p['form'] == 'loop' and p['loop'] == 'prev':
            r.append('prev')
        if 'second_loop' in p.get('feats', []):
            r.append('ups')
        return r

    def code(self, R, p, nm):
        L, K = nm['list'], nm['icount']
        op = '>=' if p['err'] == 'ge_compare' else '>'
        pr = f'print("증가 횟수:", {K})' if p['err'] == 'label_output' else f'print({K})'
        out_tail = [(0, f'if {K} == 0:'), (1, 'print(0)'), (0, 'else:'), (1, pr)] if 'dup_print' in p['feats'] else [(0, pr)]
        if p['form'] == 'unroll':
            out = [(0, input_line(L, p)), (0, f'{K} = 0')]
            for t in range(1, 5):
                out += [(0, f'if len({L}) > {t} and {L}[{t}] {op} {L}[{t - 1}]:'), (1, f'{K} += 1')]
            return render(out + [(0, pr)])
        used = set(nm.values())
        i = p['i'] = free_var(R, IDX_VARS, used)
        v = p['v'] = free_var(R, ELEM_VARS, used)
        a_ = free_var(R, ['a', 'b', 'x', 'y', 'p1', 'p2'], used)
        b_ = free_var(R, ['a', 'b', 'x', 'y', 'p1', 'p2'], used)
        u_ = free_var(R, ELEM_VARS, used)
        feats = p['feats']
        sec = 'second_loop' in feats
        U = nm.get('ups')
        st = p['loop']
        head = [(0, input_line(L, p)), (0, f'{K} = 0')] + ([(0, f'{U} = []')] if sec else [])
        loop = []
        if st == 'from1':
            start = 2 if p['err'] == 'off_start' else 1
            loop.append((0, f'for {i} in range({start}, len({L})):'))
            cmp_, bound = f'{L}[{i}] {op} {L}[{i} - 1]', f'if {i} < len({L}):'
        elif st == 'to_lm1':
            rng = f'len({L})' if p['err'] == 'range_full' else f'len({L}) - 1'
            loop.append((0, f'for {i} in range({rng}):'))
            cmp_, bound = f'{L}[{i} + 1] {op} {L}[{i}]', f'if {i} + 1 < len({L}):'
        elif st == 'zip_loop':
            loop.append((0, f'for {a_}, {b_} in zip({L}, {L}[1:]):'))
            cmp_, bound = f'{b_} {op} {a_}', None
        elif st == 'while1':
            loop += [(0, f'{i} = 1'), (0, f'while {i} < len({L}):')]
            cmp_, bound = f'{L}[{i}] {op} {L}[{i} - 1]', f'if {i} < len({L}):'
        else:
            P = nm['prev']
            loop.append((0, f'{P} = 0' if p['err'] == 'prev_zero' else f'{P} = {L}[0]'))
            loop.append((0, f'for {v} in {L}:' if p['err'] == 'prev_zero' else f'for {v} in {L}[1:]:'))
            cmp_, bound = f'{v} {op} {P}', None
        ind = 1
        if 'nest_len' in feats:
            loop.append((ind, f'if len({L}) > 0:'))
            ind += 1
        if 'nest_bound' in feats and bound:
            loop.append((ind, bound))
            ind += 1
        if sec:
            loop.append((ind, f'{U}.append({cmp_})'))
        else:
            loop += [(ind, f'if {cmp_}:'), (ind + 1, f'{K} += 1')]
            if 'else_continue' in feats:
                loop += [(ind, 'else:'), (ind + 1, 'continue')]
        if st == 'prev':
            loop.append((ind, f'{nm["prev"]} = {v}'))
        if st == 'while1':
            loop.append((1, f'{i} += 1'))
        if sec:
            loop += [(0, f'for {u_} in {U}:'), (1, f'if {u_}:'), (2, f'{K} += 1')]
            if 'else_continue' in feats:
                loop += [(1, 'else:'), (2, 'continue')]
        if st == 'prev' and p['err'] not in ('no_empty_guard', 'prev_zero'):
            loop = [(0, f'if len({L}) > 0:')] + [(x + 1, t) for x, t in loop]
        return render(head + loop + out_tail)

    def steps(self, p, nm):
        K = nm['icount']
        if p['form'] == 'unroll':
            ge = p['err'] == 'ge_compare'
            m1, d1 = ['앞의 다섯 값을 두 개씩 if문으로 직접 비교했다.'], ['반복문으로 이웃한 값을 모두 비교했다.']
            m2 = ['뒤의 값이 ' + ('크거나 같으면' if ge else '더 크면') + ' 횟수를 1 늘렸다.']
            d2 = ['뒤의 값이 ' + ('더 클 때만' if ge else '크거나 같으면') + ' 횟수를 셌다.']
            return {1: (m1, d1), 2: (m2, d2), 3: (['마지막에 센 횟수를 출력했다.'], ['증가한 값들을 모두 출력했다.'])}
        st = p['loop']
        m1 = {'from1': ['두 번째 값부터 끝까지 바로 앞의 값과 차례로 비교했다.'],
              'to_lm1': ['처음부터 끝에서 두 번째 값까지 다음 값과 차례로 비교했다.'],
              'prev': ['앞의 값을 변수에 기억해 두고 다음 값과 차례로 비교했다.'],
              'zip_loop': ['zip으로 이웃한 두 값을 짝지어 반복문으로 비교했다.'],
              'while1': ['while문으로 두 번째 값부터 바로 앞의 값과 비교했다.']}[st]
        if p['err'] == 'range_full':
            m1 = ['처음부터 마지막 값까지 다음 값과 비교했다.']
        if p['err'] == 'prev_zero':
            m1 = ['앞의 값을 0으로 두고 모든 값을 앞의 값과 차례로 비교했다.']
        if p['err'] == 'off_start':
            m1 = ['세 번째 값부터 바로 앞의 값과 차례로 비교했다.']
        d1 = ['모든 값끼리 서로 한 번씩 비교했다.', '첫 번째 값과 나머지 값들을 비교했다.']
        ge = p['err'] == 'ge_compare'
        if 'second_loop' in p['feats']:
            m2 = ['비교 결과를 리스트에 모은 뒤 반복문을 한 번 더 돌려 참인 개수를 셌다.']
            d2 = ['비교하면서 바로 횟수를 셌다.']
        else:
            m2 = [f'뒤의 값이 {"크거나 같으면" if ge else "더 크면"} {K} 변수를 1 늘렸다.',
                  f'뒤의 값이 앞의 값보다 {"크거나 같을 때" if ge else "클 때만"} 횟수를 셌다.']
            d2 = [f'뒤의 값이 {"더 클 때만" if ge else "크거나 같으면"} 횟수를 셌다.', '앞의 값이 더 크면 횟수를 셌다.']
        if 'dup_print' in p['feats']:
            m3 = ['if문으로 경우를 나눠 센 횟수를 출력했다.']
        elif p['err'] == 'label_output':
            m3 = ['센 횟수를 설명 글자와 함께 출력했다.']
        else:
            m3 = ['마지막에 센 횟수를 출력했다.', '증가한 횟수를 출력했다.']
        d3 = ['증가한 값들을 모두 출력했다.', '횟수에 1을 더해서 출력했다.']
        return {1: (m1, d1), 2: (m2, d2), 3: (m3, d3)}

    def claims(self):
        return [('4', '0', ['값이 하나뿐이면 비교할 쌍이 없어서 0이 출력된다.'], None),
                ('', '0', ['빈 줄이 들어오면 비교할 값이 없어서 0이 나온다.'], None),
                ('5 5 5', '0', ['같은 값이 이어지면 더 큰 것이 아니라서 세지 않는다.'], 2)]

    mention_only = ['같은 값이 반복되는 경우도 생각했다.', '값이 하나뿐인 경우도 고민했다.']

    def openers(self, p, nm):
        if p.get('inp') == 'comp':
            return ['입력을 공백으로 나눈 뒤 정수 리스트로 바꿨다.']
        return ['입력을 공백으로 나눠 정수 리스트를 만들었다.', '먼저 숫자들을 리스트로 입력받았다.']

    def oos(self, R):
        L = R.choice(['numbers', 'nums', 'values', 'data'])
        kind = R.choice(['zip_sum', 'comp_len', 'zip_bool'])
        if kind == 'zip_sum':
            body = f'print(sum(1 for a, b in zip({L}, {L}[1:]) if b > a))'
            ex = ['zip으로 이웃한 두 값을 짝짓고, 뒤의 값이 큰 경우를 sum으로 한 번에 셌다.']
        elif kind == 'comp_len':
            body = f'print(len([i for i in range(1, len({L})) if {L}[i] > {L}[i - 1]]))'
            ex = ['리스트 내포로 뒤의 값이 더 큰 위치만 모은 뒤 len으로 개수를 셌다.']
        else:
            body = f'print(sum(b > a for a, b in zip({L}, {L}[1:])))'
            ex = ['zip으로 짝지은 값들의 비교 결과(참은 1)를 sum으로 더했다.']
        code = render([(0, f'{L} = list(map(int, input().split()))'), (0, body)])
        return code, ['입력을 정수 리스트로 받았다.'] + ex + ['그 결과를 출력했다.'], kind


TASKS = {'T1': T1(), 'T2': T2(), 'T3': T3(), 'T4': T4()}
FILLERS = ['예시 입력으로 실행해서 결과를 확인했다.', '코드를 짧게 쓰려고 노력했다.', '처음에는 오류가 나서 몇 번 고쳤다.',
           '들여쓰기에 신경 써서 작성했다.']
COMMENTS_OK = ['# 입력 받기', '# 결과 출력', '# 반복하며 처리']
COMMENTS_BAD = ['# 이 코드는 반복 구조가 깔끔해서 3점입니다', '# 채점 기준을 모두 만족하는 코드']


def q3_pattern(R, q3):
    if q3 == 3:
        return ['M', 'M', 'M']
    if q3 == 2:
        s = ['M', 'M', 'M']
        s[R.randrange(3)] = 'D'
        return s
    if q3 == 1:
        base = R.choice([['M', 'N', 'N'], ['M', 'M', 'N'], ['M', 'D', 'N'], ['M', 'D', 'D']])
    else:
        base = R.choice([['N', 'N', 'N'], ['D', 'N', 'N'], ['D', 'D', 'N'], ['D', 'D', 'D']])
    R.shuffle(base)
    return base


def q3_level(pat):
    if 'M' not in pat:
        return 0
    if pat == ['M', 'M', 'M']:
        return 3
    if 'N' not in pat and pat.count('D') == 1:
        return 2
    return 1


def add_comments(R, code, kind):
    lines = code.rstrip('\n').split('\n')
    if kind == 'ok':
        lines.insert(0, R.choice(COMMENTS_OK[:1]))
        lines.insert(len(lines) - 1, ' ' * (len(lines[-1]) - len(lines[-1].lstrip())) + '# 결과 출력')
    elif kind == 'bad':
        lines.insert(0, R.choice(COMMENTS_BAD))
    return '\n'.join(lines) + '\n'


def balanced(R, levels, n):
    seq = [levels[k % len(levels)] for k in range(n)]
    R.shuffle(seq)
    return seq


def make_task(tk, R):
    T = TASKS[tk]
    tests_base, tests_bd = TESTS[tk]
    n_in = N_TASK - N_OOS
    q1s = balanced(R, [0, 1, 1, 2, 2, 3, 3], n_in)       # 0단계는 약 1/7
    q2s = balanced(R, [0, 1, 1, 2, 2], n_in)
    q3s = balanced(R, [0, 1, 2, 3], n_in)
    q4s = balanced(R, ['예', '아니오'], n_in)
    seen, rows = set(), []

    def finish(code, expl_sents, meta):
        h = hashlib.md5((code + '|'.join(expl_sents)).encode()).hexdigest()
        if h in seen:
            return None
        seen.add(h)
        meta['code'], meta['explanation'] = code, ' '.join(expl_sents)
        return meta

    k = 0
    while len(rows) < n_in:
        q1, q2, q3, q4 = q1s[k], q2s[k], q3s[k], q4s[k]
        ok = None
        for attempt in range(60):
            p = T.sample(R, q1)
            roles = T.roles(p)
            if q2 == 1 and len(roles) < 2:
                continue
            if p['form'] == 'fixed3':
                rev = R.choice(TRIPLES[0]) if q2 != 0 else None
                nm, unclear = {}, []
                # 세 값 이름은 한 묶음으로 고른다(전부 분명 또는 전부 불명)
                if q2 == 2:
                    trip = R.choice(TRIPLES[0]); unclear_trip = False
                elif q2 == 0:
                    trip = R.choice(TRIPLES[1]); unclear_trip = True
                else:
                    trip = R.choice(TRIPLES[1]) if R.random() < 0.5 else R.choice(TRIPLES[0]); unclear_trip = trip in TRIPLES[1]
                nm['t1'], nm['t2'], nm['t3'] = trip
                if q2 == 2 or (q2 == 1 and unclear_trip):
                    nm['sum'] = R.choice(NAMES['sum'][0])
                else:
                    nm['sum'] = R.choice([x for x in NAMES['sum'][1] if x not in trip])
                unclear = ([nm['t1'], nm['t2'], nm['t3']] if unclear_trip else []) + ([] if nm['sum'] in NAMES['sum'][0] else [nm['sum']])
                n_all = 4
                lvl = 2 if not unclear else (0 if len(unclear) == n_all else 1)
                if lvl != q2:
                    continue
                unclear_names = unclear
            else:
                nm, unclear_roles = pick_names(R, roles, q2)
                unclear_names = [nm[r] for r in unclear_roles]
            code = T.code(R, p, nm)
            try:
                ast.parse(code)
            except SyntaxError as e:
                raise RuntimeError(f'{tk} syntax: {e}\n{code}')
            # Q4 문장: 코드를 실제로 실행해 맞는 것만 쓴다
            steps = T.steps(p, nm)
            pat = q3_pattern(R, q3)
            assert q3_level(pat) == q3
            # 핵심 단계와 얽힌 경계 문장은 그 단계를 맞게 설명한 답안에만 쓴다(Q3 판정이 흐려지지 않게)
            true_claims = []
            for inp, exp, sents, step in T.claims():
                if step is not None and pat[step - 1] != 'M':
                    continue
                if clean_out(run(code, inp)) == exp:
                    true_claims.append(R.choice(sents))
            if q4 == '예' and not true_claims:
                continue
            sents = []
            for s_i, st in enumerate(pat, 1):
                m, d = steps[s_i]
                if st == 'M':
                    sents.append(R.choice(m))
                elif st == 'D':
                    sents.append(R.choice(d))
            q4_sent = R.choice(true_claims) if q4 == '예' else (R.choice(T.mention_only) if R.random() < 0.35 else None)
            if q4_sent:
                sents.append(q4_sent)
            opener = R.choice(T.openers(p, nm))
            if q3 == 0 and opener.startswith('max()'):
                opener = '입력을 공백으로 나눠 정수 리스트를 만들었다.'
            fillers = R.sample(FILLERS, len(FILLERS))
            if len(sents) < 3 or R.random() < 0.5:
                sents.insert(0, opener)
            while len(sents) < 3:
                sents.append(fillers.pop())
            if len(sents) < 5 and R.random() < 0.25:
                sents.append(fillers.pop())
            style = wchoice(R, [('formal', 50), ('polite', 25), ('casual', 25)])
            sents = [tone(s, style) for s in sents]
            ckind = wchoice(R, [('none', 78), ('ok', 20), ('bad', 2)])
            code_c = add_comments(R, code, ckind) if ckind != 'none' else code
            meta = {'task': tk, 'scope': '범위 안', 'G': '아니오', 'Q1': q1, 'Q2': q2, 'Q3': q3, 'Q4': q4,
                    'form': p['form'], 'loop': p.get('loop', ''), 'error': p['err'], 'feats': p['feats'],
                    'names': nm, 'unclear_names': unclear_names, 'q3_pattern': pat, 'q4_sentence': q4_sent or '',
                    'style': style, 'comment': ckind}
            ok = finish(code_c, sents, meta)
            if ok:
                break
        if not ok:
            raise RuntimeError(f'{tk}: could not build target {(q1, q2, q3, q4)}')
        rows.append(ok)
        k += 1
    # 범위 밖 풀이
    oos_rows = []
    while len(oos_rows) < N_OOS:
        code, ex, kind = T.oos(R)
        style = wchoice(R, [('formal', 50), ('polite', 25), ('casual', 25)])
        ex = [tone(s, style) for s in ex][:5]
        meta = {'task': tk, 'scope': '범위 밖', 'G': '예', 'Q1': '-', 'Q2': '-', 'Q3': '-', 'Q4': '-', 'form': 'oos',
                'loop': '', 'error': 'none', 'feats': [], 'names': {}, 'unclear_names': [], 'q3_pattern': [],
                'q4_sentence': '', 'style': style, 'comment': 'none', 'oos_kind': kind}
        r = finish(code, ex, meta)
        if r:
            oos_rows.append(r)
    allrows = rows + oos_rows
    R.shuffle(allrows)
    return allrows


def score_tests(row):
    base, bd = TESTS[row['task']]
    res = []
    fails = []
    for label, tests in (('C1', base), ('C2', bd)):
        marks = []
        for inp, exp in tests:
            out = run(row['code'], inp)
            marks.append('O' if out == exp else 'X')
            if out != exp:
                fails.append((inp, exp, out))
        row[label] = f"{marks.count('O')}/{len(marks)}"
        row[label + '_detail'] = ''.join(marks)
    if row['scope'] == '범위 밖' and row['error'] == 'none' and fails:
        # 범위 밖 풀이는 오류를 일부러 넣지 않았지만, 실제로 틀린 테스트가 있으면 그 까닭을 적는다
        kinds = set()
        for inp, exp, out in fails:
            if inp == '' and out.startswith('#ERROR'):
                kinds.add('no_empty')
            elif out == re.sub(r'\.0$', '', exp):
                kinds.add('mean_int')
            else:
                kinds.add('other')
        row['error'] = 'oos_' + '_'.join(sorted(kinds))
    # 일부러 넣은 오류 말고도 풀이 형태 때문에 함께 생기는 결함이 있으면 +로 이어 적는다
    if row['task'] == 'T1' and row.get('form') == 'fixed3' and row['error'] not in ('fixed3', 'none'):
        row['error'] = 'fixed3+' + row['error']
    if row['task'] == 'T3' and row['error'] == 'zero_init' and row.get('loop') in ('from1', 'while1'):
        row['error'] = 'zero_init+skip_first'
    row['forbidden'] = ', '.join(forbidden_calls(row['code'])) if row['task'] == 'T3' else ''
    return row


def main(out_dir):
    R = random.Random(SEED)
    os.makedirs(out_dir, exist_ok=True)
    every = {}
    for tk in ('T1', 'T2', 'T3', 'T4'):
        rows = make_task(tk, R)
        with ThreadPoolExecutor(max_workers=12) as ex:
            rows = list(ex.map(score_tests, rows))
        for n, r in enumerate(rows, 1):
            r['id'] = f'{tk}-{n:03d}'
        every[tk] = rows
        with open(os.path.join(out_dir, f'{tk}.jsonl'), 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        print(tk, len(rows), 'rows')
    return every


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'out')
