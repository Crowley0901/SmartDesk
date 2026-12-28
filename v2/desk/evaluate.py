"""Run a labeled synthetic smoke benchmark; not a production accuracy estimate."""
import json
from pathlib import Path
from collections import Counter
from .triage import suggest

def evaluate(cases):
    matrix=Counter();language=Counter();language_correct=Counter();details=[]
    for case in cases:
        value=suggest(case["title"],case["description"],"individual")
        expected=case["category"];predicted=value["category"];lang=case["language"]
        matrix[(expected,predicted)]+=1;language[lang]+=1;language_correct[lang]+=expected==predicted
        details.append({"title":case["title"],"expected":expected,"predicted":predicted,"abstained":value["abstained"]})
    correct=sum(d["expected"]==d["predicted"] for d in details)
    return {"dataset":"authored bilingual synthetic smoke cases; not independent field validation",
            "cases":len(cases),"correct":correct,"accuracy":correct/len(cases) if cases else None,
            "languages":{k:{"correct":language_correct[k],"cases":v} for k,v in sorted(language.items())},
            "confusion":[{"expected":a,"predicted":b,"count":n} for (a,b),n in sorted(matrix.items())],"details":details}

if __name__=="__main__":
    cases=json.loads((Path(__file__).resolve().parents[1]/"examples/evaluation.json").read_text())
    print(json.dumps(evaluate(cases),indent=2,ensure_ascii=False))
