from .sequences import Exercise,best_plan,integer,label,labels,learner_state


def evaluate(query,records,policy,context):
    learner=label(query.get('learner'),'学员')
    budget=integer(query.get('minutes'),'课时预算',1,90)
    goals=labels(query.get('goals',policy['default_goals']),'目标手形')
    max_steps=integer(policy['max_steps'],'连续练习上限',1,4)
    profile=next((row for row in records if row.get('id')==learner and row.get('kind')=='learner'),None)
    if profile is None:
        return {'items':[],'status':'learner-unavailable'}
    try:
        side,mastered,version=learner_state(profile)
    except ValueError:
        return {'items':[],'status':'learner-needs-review'}
    exercises=[]
    ignored=0
    for row in records:
        if row.get('kind')!='exercise' or row.get('active') is not True:
            continue
        try:
            exercise=Exercise.parse(row)
            if side in exercise.sides:
                exercises.append(exercise)
        except (KeyError,ValueError,TypeError):
            ignored+=1
    plan=best_plan(exercises,mastered,goals,budget,max_steps)
    coverage=sorted(goals & (set(mastered)|{item.skill for item in plan}))
    return {'items':[item.item() for item in plan],'status':'practice' if plan else 'no-next-step',
            'side':side,'minutes_used':sum(item.minutes for item in plan),'covered_goals':coverage,
            'uncovered_goals':sorted(goals-set(coverage)), 'learner_version':version,'edition':policy['edition'],
            'ignored_exercises':ignored}
