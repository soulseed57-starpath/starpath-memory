"""Reconstruct turns from the archived mobile chat theme, without inferring missing text."""
import re


def parse(text, positions):
    lines=text.splitlines()
    if not lines or len(lines)!=len(positions):
        raise ValueError("图片文字与行坐标数量不一致")
    rows=sorted(zip(positions,lines),key=lambda r:r[0]["y"])
    ordered=[]
    for box,line in rows:
        if not ordered or box["y"]-ordered[-1][0][0]["y"]>20:
            ordered.append([])
        ordered[-1].append((box,line))
    rows=[item for row in ordered for item in sorted(row,key=lambda r:r[0]["x"])]
    web=any("www.dou" in s.lower() and box["y"]<260 for box,s in rows)
    header=next((box["y"]+20 for box,s in rows if box["y"]<270 and "内容由" in s),0)
    if not header and not any(b["blue"]>=3 and b["y"]<260 for b,_ in rows):
        header=270
    footer=min((box["y"]-30 for box,s in rows
                if box["y"]>rows[-1][0]["y"]-520 and
                re.search(r"帮我写作|Seedance|豆包继续聊|^快速$|^豆包$|^发消息或按住|^内容由",s,re.I)),default=float("inf"))
    # A screen edge may show the input field even when quick actions weren't recognized.
    groups=[]
    for box,line in rows:
        x,y=box["x"],box["y"]
        if y<header or y>=footer or (y>rows[-1][0]["y"]-50 and line.strip() in ("囗","O","口","○")):
            continue
        if not re.search(r"[a-zA-Z0-9\u3400-\u9fff]",line) or (not groups and line.strip()=="0"):
            continue
        if line.strip()=="0" and (box["blue"] or y>footer-240):
            continue
        if box["blue"]==3 and y>footer-240 and len(line.strip())==1:
            continue
        blue=box["blue"]>=5 and (x>=115 or web)
        if web and not groups and not blue:
            continue
        line=re.sub(r"(?<=[\u3400-\u9fff，。？！、：]) +(?=[\u3400-\u9fff，。？！、：])","",line.strip())
        speaker="用户" if blue else "助手"
        if not groups or groups[-1]["speaker"]!=speaker:
            groups.append(dict(speaker=speaker,top=y,bottom=y,text=line))
        else:
            prev=groups[-1]
            new_paragraph=y-prev["bottom"]>95 or prev["text"].endswith(("。","！","？","：","；"))
            prev["text"]+=("\n" if new_paragraph else "")+line
            prev["bottom"]=y
    if not groups:
        raise ValueError("未定位对话，请核查原图")
    return groups


def formatted(groups):
    return "\n\n".join("【"+g["speaker"]+"】\n"+g["text"] for g in groups)


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS screenshot_text(
        parent INTEGER PRIMARY KEY REFERENCES messages(id), raw BLOB NOT NULL, layout BLOB NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS dialogue_messages(
        parent INTEGER REFERENCES screenshot_text(parent),sequence INTEGER,turn INTEGER,
        speaker TEXT NOT NULL,top INTEGER,bottom INTEGER,body BLOB NOT NULL,
        PRIMARY KEY(parent,sequence))""")


def save(c,parent,source,protect,reveal):
    raw,layout,groups=source
    old=c.execute("SELECT raw,layout FROM screenshot_text WHERE parent=?",(parent,)).fetchone()
    if old and reveal(old[0])==raw and reveal(old[1])==layout and get(c,parent,reveal)==groups:
        return
    c.execute("""INSERT INTO screenshot_text VALUES(?,?,?)
                 ON CONFLICT(parent) DO UPDATE SET raw=excluded.raw,layout=excluded.layout""",
              (parent,protect(raw),protect(layout)))
    c.execute("DELETE FROM dialogue_messages WHERE parent=?",(parent,))
    turn=0
    for seq,g in enumerate(groups):
        turn+=int(g["speaker"]=="用户")
        c.execute("INSERT INTO dialogue_messages VALUES(?,?,?,?,?,?,?)",
                  (parent,seq,turn,g["speaker"],g["top"],g["bottom"],protect(g["text"])))


def get(c,parent,reveal):
    return [dict(speaker=s,top=y,bottom=end,text=reveal(b)) for s,y,end,b in
            c.execute("SELECT speaker,top,bottom,body FROM dialogue_messages WHERE parent=? ORDER BY sequence",(parent,))]
