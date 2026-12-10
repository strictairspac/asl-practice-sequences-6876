PROFILE = {
 'title':'掌序教室·手语手形连贯练习',
 'direction':'个性化手形衔接顺序、侧别适配与证据回流',
 'summary':'社区手语课堂的助教为学员安排连续手形练习。系统按已通过手形、惯用手、课时预算和前置动作生成下一练习序列，助教提交明确考核分数后在线更新学习进度。',
 'object':'手语学员已掌握手形、动作前置关系与双侧演示练习评定凭证',
 'outcome':'课程时长以内覆盖目标手形且可按前置动作连续练习的个性化序列',
 'workflow':['加载学员已通过的手形和侧别。','筛出当前可用侧别的动作演示。','按手形依赖逐步推导连续练习计划。','助教登记实际练习和考核成绩。','重新生成基于当前掌握状态的下一课。'],
}
RECORDS = [
 {'id':'ASL-01','kind':'exercise','title':'平掌定位','skill':'flat','needs':['open'],'sides':['left','right'],'minutes':4,'version':1,'active':True},
 {'id':'ASL-02','kind':'exercise','title':'弯指衔接','skill':'hook','needs':['flat'],'sides':['left','right'],'minutes':6,'version':1,'active':True},
 {'id':'ASL-03','kind':'exercise','title':'拇指位置组合','skill':'thumb','needs':['open'],'sides':['right'],'minutes':5,'version':1,'active':True},
 {'id':'ASL-04','kind':'exercise','title':'双形过渡','skill':'switch','needs':['flat','hook'],'sides':['left','right'],'minutes':7,'version':1,'active':True},
 {'id':'learner-7','kind':'learner','side':'left','mastered':['open'],'version':1,'attempts':[]},
]
POLICY={'edition':1,'threshold':80,'max_steps':3,'default_goals':['flat','hook','switch']}
OTHER_POLICY={**POLICY,'max_steps':2}
DEMOS=[({'learner':'learner-7','minutes':17},'ASL-01'),({'learner':'learner-7','minutes':4,'goals':['flat']},'ASL-01'),({'learner':'learner-7','minutes':10,'goals':['thumb']},None)]
COMMANDS={'record_assessment':'登记助教审核分数和当前练习版次。','change_preference':'登记学员自主要求的演示侧别。'}


WALKTHROUGH = {'dirty_status': 400, 'dirty_items': 0, 'expected_top': 'ASL-02'}
