"""AGENTS is a bounded view. Full memory cards must remain queryable."""
from copy import deepcopy
import sqlite3

from brief_scope import Focus,current,project


def card(i,text):
    return dict(id=i,text=text,day='今日',explicit=False)


def test_cap_rank_and_no_unrelated_padding():
    rows=[card(i,f'电机温度数据校准 {i}') for i in range(1,85)]
    rows.append(card(200,'音箱连接'))
    data=dict(today=rows,next=[card(201,'音箱校准')],activity=[card(20,'电机温度数据校准 20')])
    before=deepcopy(data)
    view=project(data,Focus(999,'电机温度数据校准'))
    assert [x['id'] for x in view['today']]==list(range(84,64,-1))
    assert not view['next']
    assert data==before
    empty=project(data,Focus(998,'日历导出'))
    assert not empty['today'] and not empty['next'] and not empty['activity']


def test_nested_budget_and_cross_section_deduplication():
    reminders=[dict(source=i,text=f'#{i} 备注{i} 订单结算校验') for i in range(100,60,-1)]
    goals=[dict(card(i,f'订单结算校验 {i}'),hints=dict(items=reminders),steps=['订单结算校验明细']) for i in (1,2)]
    data=dict(next=goals,context='#100 备注100 订单结算校验',rule_refs=['#100 备注100 订单结算校验'])
    view=project(data,Focus(1,'订单结算校验'))
    assert sum(1+len(g['steps'])+len(g['references'])+len(g['hints']['items']) for g in view['next'])==20
    assert len({h['source'] for g in view['next'] for h in g['hints']['items']})==18
    assert not view['rule_refs'] and '备注100' not in view['context']
    assert len(goals[0]['hints']['items'])==40


def test_short_reply_inherits_same_session_only():
    c=sqlite3.connect(':memory:')
    c.executescript("""create table sessions(id,project,local);
        create table readable_messages(id,session,stamp,role,body);
        insert into sessions values('aaa','p',1),('bbb','p',1),('ccc','q',1);
        insert into readable_messages values(1,'aaa','01','user','检查仓库库存统计'),
        (2,'bbb','02','user','检查日历日期格式'),(3,'aaa','03','user','继续'),
        (4,'ccc','04','user','检查蓝牙连接');""")
    focus=current(c,str,'p')
    assert focus.source==3 and focus.query=='检查仓库库存统计'
    assert focus.score('仓库库存统计') and not focus.score('日历日期格式')
    c.close()
