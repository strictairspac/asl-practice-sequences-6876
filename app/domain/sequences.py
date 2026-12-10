from dataclasses import dataclass


def label(value,field):
    if not isinstance(value,str) or not 1<=len(value)<=80 or not all(char.isalnum() or char in '-_' for char in value):
        raise ValueError(f'{field}标识无效')
    return value


def integer(value,field,low=0,high=100000):
    if type(value) is not int or not low<=value<=high:
        raise ValueError(f'{field}数值超出范围')
    return value


def labels(raw,field):
    if not isinstance(raw,list) or len(raw)>30:
        raise ValueError(f'{field}清单无效')
    parsed=[label(item,field) for item in raw]
    if len(set(parsed))!=len(parsed):
        raise ValueError(f'{field}不允许重复')
    return set(parsed)


@dataclass(frozen=True)
class Exercise:
    key: str
    title: str
    skill: str
    needs: frozenset
    sides: frozenset
    minutes: int
    version: int

    @classmethod
    def parse(cls,row):
        title=row.get('title')
        if not isinstance(title,str) or not title.strip() or len(title)>200:
            raise ValueError('练习名称无效')
        return cls(label(row.get('id'),'练习'),title,label(row.get('skill'),'手形'),
                   frozenset(labels(row.get('needs'),'前置动作')),frozenset(labels(row.get('sides'),'侧别')),
                   integer(row.get('minutes'),'所需分钟',1,60),integer(row.get('version'),'练习版次',1))

    def item(self):
        return {'id':self.key,'title':self.title,'skill':self.skill,'needs':sorted(self.needs),
                'minutes':self.minutes,'version':self.version}


def learner_state(row):
    side=row.get('side')
    if side not in ('left','right'):
        raise ValueError('学员演示侧别无效')
    return side,labels(row.get('mastered'),'已掌握动作'),integer(row.get('version'),'记录版次',1)


def best_plan(exercises,mastered,goals,budget,max_steps):
    best=(0,0,0,())
    plan=[]
    explored=0
    def visit(skills,remaining,path):
        nonlocal best,plan,explored
        explored+=1
        if explored>30000:
            raise ValueError('可用动作组合过多，请缩小课节范围')
        gains=len((skills-mastered)&goals)
        # Prefer more target skills, then less time, then fewer non-target actions.
        score=(-gains,budget-remaining,len(path),tuple(item.key for item in path))
        if score<best:
            best,plan=score,list(path)
        if len(path)>=max_steps:
            return
        for exercise in exercises:
            if exercise.skill in skills or not exercise.needs<=skills or exercise.minutes>remaining:
                continue
            visit(skills|{exercise.skill},remaining-exercise.minutes,[*path,exercise])
    visit(set(mastered),budget,[])
    return plan
