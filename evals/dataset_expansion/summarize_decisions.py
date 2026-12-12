from pathlib import Path
import json
from collections import Counter, defaultdict
import sys

root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).parent
review = json.loads((root/'review.json').read_text(encoding='utf8')) if (root/'review.json').exists() else {}
def load(suite,mode):
    path = root/f'v2_workflow_glm-4-flash_{suite}_{mode}.jsonl'
    cases = defaultdict(list)
    if not path.exists():
        return cases
    for line in path.read_text(encoding='utf8').splitlines():
        rec = json.loads(line)
        cases[rec['id']].append(rec)
        if rec['passed'] is None and 'answer' in rec:
            key = rec['id']+'_'+str(rec['turn'])
            message = rec['answer']['message']
            rec['passed'] = review.get(key, {}).get(message)
    expected = (80,101) if suite=="dev" else (24,28)
    if (len(cases),sum(map(len,cases.values()))) != expected:
        raise ValueError(f"Incomplete {path.name}")
    for key,turns in cases.items():
        if [t["turn"] for t in turns] != list(range(1,len(turns)+1)):
            raise ValueError(f"Invalid turns {key}")
        if any(t.get("error_type") for t in turns):
            raise ValueError(f"Inspect error in {key}")
    return cases

def passed(turns):
    return all(t['passed'] is True for t in turns)

def ratio(rows,fn):
    return f'{sum(fn(r) for r in rows)}/{len(rows)}'

def summary(suite, mode):
    cases = load(suite,mode)
    if not cases: return
    rows = [t for turns in cases.values() for t in turns]
    categories = defaultdict(list)
    groups = defaultdict(list)
    for turns in cases.values():
        categories[turns[0]['slice']].append(turns)
    for t in rows:
        groups[t['expected']['action']].append(t)
    a = lambda t: t.get('answer',{}).get('action','error')
    print(suite, mode, ratio(cases.values(),passed),{k:ratio(v,passed) for k,v in categories.items()})
    for k,v in groups.items():
        print(k,ratio(v,lambda r:r['passed'] is True),Counter(map(a,v)))
    calls = [c for t in rows for c in t['calls']]
    print('pending',sum(t['passed'] is None for t in rows),'logical calls',len(calls),'uncached',sum(not c['cached'] for c in calls),'tokens',sum(c.get('total_tokens',0) for c in calls))
    for r in rows:
        if r['passed'] is None:
            print(r['id'],r['turn'],r.get('answer',{}).get('message',r.get('error','')))
    return {k for k,v in cases.items() if passed(v)}

if __name__=='__main__':
    for suite in ['dev','probes']:
        before = None
        for mode in ['off','classify','checked']:
            current = summary(suite,mode)
            if before is not None and current is not None:
                print('gained',sorted(current-before),'lost',sorted(before-current))
            before = current

if __name__ == "__main__":
    for mode in ["off", "classify", "checked"]:
        missing = []
        for suite, expected in [("dev", 10), ("probes", 6)]:
            rows = [r for turns in load(suite, mode).values() for r in turns
                    if r["expected"]["action"] == "unanswerable"]
            if len(rows) != expected or any(r["passed"] is None for r in rows):
                raise ValueError(f"Complete {suite}/{mode} and review explanations first")
            missing.extend(rows)
        print("missing", mode, "returned", ratio(missing, lambda r: r["answer"]["action"] == "query"),
              "explained", ratio(missing, lambda r: r["passed"] is True))
