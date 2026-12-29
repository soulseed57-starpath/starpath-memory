"""Local, explainable query coverage. No model or network needed."""
import logging
import re
import unicodedata
from functools import lru_cache

import jieba

jieba.setLogLevel(logging.WARNING)
STOP = set("的 了 啊 呢 吧 嗯 那个 这个 这 那 我 你 他 它 我们 你们 咱们 之前 以前 刚才 关于 有关 是否 能 能不能 想得到 想起 记得 说 说过 帮 帮我 查 找 查一下 找一下 请 一下 是 在 和 与 或 有 什么 时候 具体 就是 就 还 吗 哪个 讨论 过 看到 看 看看".split())


def normalize(s):
    return unicodedata.normalize("NFKC",s).casefold()


@lru_cache(maxsize=128)
def tokens(query):
    words = [w for w in jieba.lcut(normalize(query)) if re.search(r"\w",w)]
    if "只" in query:
        from jieba import posseg
        tagged=[w for w in posseg.cut(normalize(query)) if re.search(r"\w",w.word)]
        words=[w.word for i,w in enumerate(tagged) if not (
            w.word=="只" and i+1<len(tagged) and tagged[i+1].flag.startswith("n")
            and (w.flag=="m" or (i and tagged[i-1].word in {"是","不是","有","像","那","这","哪"})))]
    valid=[w for w in words if w not in STOP]
    if "记忆" in valid and len(valid)>1 and re.search("那个记忆|那段记忆|这段记忆",query):
        valid.remove("记忆")
    return tuple(dict.fromkeys(valid or words))


def coverage(words,text):
    body = normalize(text)
    hit, miss = [], []
    for w in words:
        found = (re.search(r"(?<![a-z0-9_])"+re.escape(w)+r"(?![a-z0-9_])",body)
                 if w.isascii() else w in body)
        (hit if found else miss).append(w)
    return dict(matched=hit,missing=miss,percent=round(100*len(hit)/len(words),2) if words else None)


def fragments(query):
    """Inverted-index probes. Punctuation never creates an artificial neighbor."""
    runs=tuple(dict.fromkeys(re.findall(r"[\u3400-\u9fff]+|[a-z0-9_]+",normalize(query[:256]))))
    words=[]
    for s in runs:
        if s.isascii() or len(s)==1:
            words.append(s)
        else:
            words.extend(s[i:i+2] for i in range(len(s)-1))
    return runs,tuple(dict.fromkeys(words))


def continuous(runs,fields):
    """Longest common substring per query run. No gaps, reversals or field joins."""
    texts=[normalize(v) for v in fields]
    spans=[]
    for s in runs:
        if s.isascii():
            best=s if any(coverage([s],t)["matched"] for t in texts) else ""
        else:
            lo,hi=1 if len(s)==1 else 2,len(s)
            best=""
            while lo<=hi:
                n=(lo+hi)//2
                found=next((s[j:j+n] for j in range(len(s)-n+1)
                            if any(s[j:j+n] in t for t in texts)),None)
                if found:
                    best=found
                    lo=n+1
                else:
                    hi=n-1
        if best:spans.append(best)
    return round(100*sum(map(len,spans))/sum(map(len,runs)),2),spans
