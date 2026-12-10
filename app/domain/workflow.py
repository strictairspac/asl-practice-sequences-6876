from .sequences import Exercise,integer,label,learner_state


def apply(command,payload,records,policy,context):
    learner=label(payload.get('learner'),'学员')
    profile=next((row for row in records if row.get('id')==learner and row.get('kind')=='learner'),None)
    if profile is None:
        raise ValueError('学员不存在')
    side,mastered,version=learner_state(profile)
    if integer(payload.get('version'),'进度版次',1)!=version:
        raise ValueError('进度版本已变化')
    if command=='record_assessment':
        key=label(payload.get('exercise'),'练习')
        source=next((row for row in records if row.get('id')==key and row.get('kind')=='exercise'),None)
        if source is None or source.get('active') is not True:
            raise ValueError('练习已撤回')
        exercise=Exercise.parse(source)
        if integer(payload.get('exercise_version'),'练习版次',1)!=exercise.version:
            raise ValueError('练习已换版')
        if side not in exercise.sides or not exercise.needs<=mastered:
            raise ValueError('侧别和前置动作尚不满足')
        docket=label(payload.get('assessment'),'考核凭证')
        attempts=profile.get('attempts',[])
        if not isinstance(attempts,list) or any(row.get('assessment')==docket for row in attempts):
            raise ValueError('考核凭证已登记')
        score=integer(payload.get('score'),'考核得分',0,100)
        threshold=integer(policy['threshold'],'合格阈值',1,100)
        passed=score>=threshold
        if passed:
            mastered.add(exercise.skill)
        attempt={'assessment':docket,'exercise':key,'exercise_version':exercise.version,'score':score,'passed':passed,'side':side}
        updated={**profile,'mastered':sorted(mastered),'attempts':[*attempts,attempt],'version':version+1}
        return {'changes':[updated],'response':{'passed':passed,'mastered':updated['mastered'],'version':version+1}}
    if command=='change_preference':
        new_side=payload.get('side')
        if new_side not in ('left','right') or new_side==side:
            raise ValueError('演示侧别未变化或无效')
        ticket=label(payload.get('request'),'自主选择记录')
        updated={**profile,'side':new_side,'version':version+1,'preference_request':ticket}
        return {'changes':[updated],'response':{'side':new_side,'version':version+1}}
    raise ValueError('未知学习操作')
