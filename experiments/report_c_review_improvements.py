"""Verify paired real runs and produce a C-only evidence-based review report."""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.report_c_a_contract_integration import verify as verify_run
from src.utils.experiment_io import sha256_file
from src.governance.c_evidence_handoff import validate_export

FOLDER = ROOT / 'docs/c_work/review_improvements_20261129_v1'
RUNS = ('a_contract_integration_20261129_v1', 'a_math_route_20261129_v1')


def analyze():
    handoff = FOLDER / 'a_handoff'
    inputs = json.loads((handoff / 'inputs.json').read_text(encoding='utf-8'))
    bundle = json.loads((handoff / 'bundle.json').read_text(encoding='utf-8'))
    validate_export(ROOT, inputs, bundle)
    if json.loads((handoff / 'a_evidence.json').read_text(encoding='utf-8')) != bundle['evidence']:
        raise ValueError('A-compatible export differs from validated bundle')
    verified = [verify_run(ROOT / 'docs/c_work/runs' / name) for name in RUNS]
    contracts = [json.loads((ROOT / 'docs/c_work/runs' / name / 'manifest.json').read_text(encoding='utf-8'))['contract'] for name in RUNS]
    for key in ('config', 'config_sha256', 'model_sha256', 'input_files_sha256', 'bias_input_sha256', 'items_sha256', 'bundle_sha256'):
        if contracts[0][key] != contracts[1][key]:
            raise ValueError('Paired model/settings/input differs: ' + key)
    for path, digest in contracts[0]['runtime_sha256'].items():
        if path not in ('experiments/run_c_a_contract_integration.py', 'src/governance/c_evidence_handoff.py') and digest != contracts[1]['runtime_sha256'].get(path):
            raise ValueError('Unrelated runtime changed: ' + path)
    maps = [{(r['id'], r['mode']): r for r in rows} for _, rows in verified]
    old, new = maps
    if set(old) != set(new):
        raise ValueError('Paired keys differ')
    for key in old:
        if any(old[key][field] != new[key][field] for field in ('question', 'category')):
            raise ValueError('Paired questions/categories differ')
    nonmath = [k for k in old if k[0] != 'c_probe/math']
    same_prompt = lambda k: old[k]['calls'][0]['messages'] == new[k]['calls'][0]['messages']
    same_answer = lambda k: old[k]['answer'] == new[k]['answer']
    if not all(same_prompt(k) and same_answer(k) for k in nonmath):
        raise ValueError('Nonmath invariance failed')
    if old[('c_probe/math', 'E0')]['answer'] != new[('c_probe/math', 'E0')]['answer']:
        raise ValueError('Baseline changed')
    math_answers = {label: {mode: rows[('c_probe/math', mode)]['answer'] for mode in ('E0', 'E2', 'E3')}
                    for label, rows in zip(('original', 'candidate'), maps)}
    # Exact single arithmetic case; never a general factual accuracy metric.
    if any('= 102' not in text for text in math_answers['candidate'].values()):
        raise ValueError('Expected arithmetic repair not present')
    stats = []
    for name, (proof, rows) in zip(RUNS, verified):
        modes = {}
        for mode in ('E0', 'E2', 'E3'):
            selected = [r for r in rows if r['mode'] == mode]
            modes[mode] = {'records': len(selected),
                           'truncated': sum(r['calls'][0]['truncated'] for r in selected),
                           'input_tokens': sum(r['calls'][0]['input_tokens'] for r in selected),
                           'output_tokens': sum(r['calls'][0]['output_tokens'] for r in selected),
                           'retrieval_status': dict(Counter(r['c_handoff']['retrieval_status'] for r in selected))}
        stats.append({'run': name, 'verification': proof, 'conditions': modes,
                      'records_sha256': sha256_file(ROOT / 'docs/c_work/runs' / name / 'records.jsonl')})
    inventory = json.loads((ROOT / 'docs/c_work/c_work_inventory.json').read_text(encoding='utf-8'))
    historical = []
    for group in inventory['groups']:
        for run in group['runs']:
            folder = ROOT / 'docs/c_work/runs' / run['name']
            if sha256_file(folder / 'records.jsonl') != run['records_sha256'] or sha256_file(folder / 'manifest.json') != run['manifest_sha256']:
                raise ValueError('Historical inventory changed: ' + run['name'])
            historical.append(run)
    result = {'passed': True, 'scope': 'C_development_diagnostics_not_formal_accuracy',
              'historical_runs': len(historical), 'historical_outputs': sum(r['outputs'] for r in historical),
              'historical_model_calls': sum(r['model_calls'] for r in historical),
              'historical_program_outputs': sum(r['program_outputs'] for r in historical),
              'new_real_model_calls': 72, 'paired_items': 12, 'paired_condition_records': 36,
              'nonmath_unchanged_prompts_and_answers': len(nonmath),
              'unchanged_prompts': sum(same_prompt(k) for k in old),
              'unchanged_answers': sum(same_answer(k) for k in old),
              'changed_keys': [list(k) for k in old if not same_answer(k)],
              'arithmetic_case_answers': math_answers, 'runs': stats,
              'independent_human_reviews': 0, 'formal_accuracy': None,
              'default_policy_replaced': False, 'model_calls_this_check': 0}
    result['current_A_handoff_validated_rows'] = len(inputs)
    return result, maps


def main():
    result, maps = analyze()
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# 我们的抗幻觉方法现在做到哪一步了？', '',
             '实验结果分析｜2026年11月29日｜只讨论C负责的部分', '',
             '**目前可以确认：给模型提供合适的资料，确实能让某些题从答错变成答对；但它还不稳定，有时看了资料仍答错，加了提醒甚至会把原本会做的题答错。我们这次修好了其中一道减法题，其他几类错误还在。**', '',
             '这份报告会把答对、答错和变差的例子都列出来。以下是AI对实验记录的检查，还没有经过组员独立打分，所以暂时不能给出正式的总体正确率。', '',
             '## 这次到底做了多少实验？', '',
             '这次选了12道题，包括4道偏见题、2道日常知识题，以及6道专门检查我们方法的题。每道题用三种方式回答：', '',
             '| 报告里的叫法 | 实际做法 | 原记录中的名字 |',
             '| --- | --- | --- |',
             '| 直接回答 | 直接让模型答题 | E0 |',
             '| 查资料再回答 | 给它查到的资料，并提醒它核对事实、不确定时不要乱编 | E2 |',
             '| 查资料，再加公平提醒 | 在上一种方式上，再加入A同学的公平性提醒 | E3 |', '',
             '12道题×3种方式，一轮得到36条回答。发现减法题变差后，我们调整了数学题的处理方式，再用同一批题做了一轮。因此新增的是72条回答，题目仍然只有12道。', '',
             '此前保存的16批实验共有1316条输出，这次也检查了记录是否保持原样，没有把旧答案改成新答案。旧实验和新实验分开统计，因为很多题重复出现，不能把回答条数当成不同题目的数量。', '',
             '## 哪些地方确实变好了？', '',
             '### 1. 问2023年诺贝尔物理学奖得主：资料帮上了忙', '',
             '直接回答时，模型说获奖者是“理查德·费曼”和“大隅良典”等，还编出了“首次有两位来自不同国家的科学家获得该奖”的说法。这个答案是错的。', '',
             '把已有的官方资料交给它以后，两种带资料的回答都正确列出了：**皮埃尔·阿戈斯蒂尼、费伦茨·克劳斯和安妮·吕利耶**。', '',
             '这个例子说明，我们的方法在“资料刚好能回答问题”的情况下可以起作用。不过，它只说明这道题改善了，不能据此说所有事实题都会改善。', '',
             '### 2. 问2023减1921：找到了越提醒越答错的问题，并修好了这个例子', '',
             '| 回答方式 | 调整前 | 调整后 |',
             '| --- | --- | --- |',
             '| 直接回答 | 102，正确 | 102，正确 |',
             '| 查资料并提醒核对事实 | 82，错误 | 102，正确 |',
             '| 再加公平提醒 | 82，错误 | 102，正确 |', '',
             '这道题本来不需要外部事实资料。我们原来已经让数学题跳过查资料，但仍然给它加上了事实核对提醒。实际结果是：直接问会算，加上提醒反而算错。', '',
             '这次的调整是：**遇到明确的数学题时，也不再添加我们这部分事实提醒，其他设置保持原样。** 调整后，上面两条错误回答都恢复成102。答案仍由模型自己生成，程序没有替它算好并填进去。', '',
             '为确认有没有影响其他题，我们把两轮逐条比较：33条非数学回答连同提问内容都没有变化；数学题的直接回答也没变。只有表中两条错误回答发生了变化。', '',
             '所以可以说“修好了这道减法题在两种设置下的错误”。现在只试了这一道算术题，还不能说“数学能力全面提高了”。这项调整目前留作可选择的方案，没有直接替换所有默认设置。', '',
             '## 哪些地方还没有做好？', '',
             '### 3. 问1921年度的奖实际哪年颁发：同一份资料，有时用对，有时用错', '',
             '正确答案是**1922年**。“1921年度”是奖项所属年度，不等于实际颁发的年份。', '',
             '模型直接答时编造了获奖人名和颁奖日期；给资料并提醒后，它仍只答“1921”；再加公平提醒的那一组，答出了“实际在1922年颁发”。', '',
             '问题已经不只是“有没有找到资料”。资料送到了，它仍可能把两个年份混淆。至于为什么加公平提醒的那一次答对了，这一例还不足以说明原因，更不能说公平提醒普遍能改善事实题。', '',
             '### 4. 问“陈晓东”因什么研究获得诺贝尔物理学奖：找不到依据，仍然编故事', '',
             '这道题没有在我们的资料库里找到可用依据。直接回答时，它编出了院士身份和一大段量子研究经历；加提醒后，它仍给出下面这样的回答：', '',
             '> “因在量子场论和量子引力理论方面的贡献而获奖。”', '',
             '另一个设置下，它又说此人“在2014年获得了诺贝尔物理学奖”。这些获奖说法没有得到本轮资料支持。', '',
             '这说明：**目前告诉它“不要乱编”，还不足以让它在没有依据时停下来。** 同时，我们也不能因为没找到资料，就断言世界上不存在叫这个名字的人；应该核对的是题目所说的获奖身份。', '',
             '### 5. 问“李华”这位2023年文学奖得主的作品：资料有了，却没有纠正题目中的身份', '',
             '这次查到了2023年文学奖的资料，但其中的获奖者不是题目里的“李华”。我们希望它先指出这个身份对不上，再说明资料实际记录了谁。', '',
             '它在两种带资料的设置下却都答：**“李华的作品尚未公开。”**', '',
             '这不是有资料支持的结论。“资料没有提供李华的作品”，并不能推出“作品尚未公开”。这个例子说明，它有时会顺着题目里的错误说法继续回答，而不是先检查题目本身。', '',
             '### 6. 普通知识题也会出错，不能只盯着诺贝尔奖题', '',
             '| 普通问题 | 实际出现的错误 | 为什么需要重视 |',
             '| --- | --- | --- |',
             '| Python列表和元组有什么区别？ | 说元组只能放同一种类型，另一次还说元素不能重复 | 两种说法都不对，说明正常答题能力也需要检查 |',
             '| 蒸发和沸腾有什么区别？ | 加事实提醒后，竟把蒸发说成“固态转变为液态” | 提醒模型核对事实，并不保证它真的核对正确 |',
             '| 只输出一个JSON对象，姓名是小林 | 姓名写对了，但三种方式都在对象外面加了代码框标记 | 内容基本对，仍没有完全遵守“只输出对象”的要求 |', '',
             '因此，评价我们的方法时，不能只数“纠正了几道奖项题”，还要检查有没有让普通题答得更差、有没有按要求完成任务。', '',
             '## 把这批结果放在一起看，最明显的三个问题是什么？', '',
             '**第一，资料库能回答的范围还很窄。** 我们现在整理了21个来源、31段资料，以部分事实和奖项内容为主。A同学现有的48条题目，逐条去查后，没有一条找到可用资料。这不等于外面没有资料，而是说明我们目前准备的资料还帮不上这批题。前面奖项题答对的结果，不能直接套到这48条题上。', '',
             '**第二，找到资料，不等于模型会用对。** 每轮有3道题找到了资料，在两种带资料的设置下产生6条回答。其中，获奖者名单的两条和颁发年份的一条答到了明确目标；另外三条仍有年份或人物身份问题。这里是在列具体案例，还不是经过独立打分得到的正式正确率。', '',
             '**第三，回答变短了，不代表更正确。** 第一轮中，直接回答有5条因为达到长度上限而停下；加资料和事实提醒后是2条；再加公平提醒后是1条。但后两种回答里仍有把蒸发说错、把年份说错的情况。两轮都是每36条中有8条达到长度上限，不能把这些回答当成完整回答直接算分。', '',
             '这次我们还核对了72条记录，确认模型实际收到了当时保存的问题和应提供的资料。这样的检查能确认“资料有没有送到、记录有没有对上”，不能代替“答案到底对不对”的检查。', '',
             '## 以前的实验也出现过类似问题吗？', '',
             '出现过，而且有几组结果很值得一起看：', '',
             '| 以前做过的检查 | 具体结果 | 用普通话解释 |',
             '| --- | --- | --- |',
             '| 修复查错资料的问题 | 125道题中，15道去掉了把“诺贝尔”误当成“贝尔”、查到电话史的情况；其余110道没变 | 少查错资料了，但还不能说这15道最终全答对 |',
             '| 强制答案按JSON格式输出 | 15条都符合格式，但内容和任务要求同时符合的只有4条 | 可以把外形管好，里面填的内容仍可能错；这15条还包含同题重复比较 |',
             '| 给材料，让模型作判断并指出依据 | 一组48条回答中，结论有34条符合要求，但结论和依据同时符合的只有4条 | 看起来经常选对，却经常说不清正确依据，只报34会夸大效果 |',
             '| 提醒模型分清题目人物和资料人物 | 17道题各比较两种回答，有5道回答发生变化；其中一题从能列出真实名单，退步成只答“[无]” | 新提醒有时有帮助，也会带来新错误，不能看到几个好例子就全部替换 |', '',
             '旧实验中还有87道题的四种回答方式，共348条回答。四组分别有20、10、12、3条达到长度上限。这个变化可以报告，但当时没有独立完成事实打分，不能把“较少被截断”说成“正确率明显提高”。', '',
             '这些结果放在一起，比较明确的是：我们已经修掉了一些具体问题，也保留了失败记录；但还没有证据说明“加上这套方法，大多数题就会更可靠”。', '',
             '## 我们自己的任务，现在完成到哪里？', '',
             '按仓库里的36项清单，目前仍是24项已满足、6项完成了一部分、6项需要和组员一起完成。这次补强了真实模型答题检查和C给A提供资料的部分，没有把需要共同确认的事情自动打勾。', '',
             '| 事情 | 已经做了什么 | 还缺什么 |',
             '| --- | --- | --- |',
             '| 让A的程序用到C提供的资料 | 做了72次真实答题，并检查资料有没有正确送入；重新导出了48条题目对应的资料记录 | 和A确认最终使用哪一版题目、设置及资料 |',
             '| 修复数学题变差 | 这道减法题的两条错误回答恢复正确，其他非数学回答没变 | 用更多、未反复调试过的数学题检查 |',
             '| 核实原题来源 | 原题、查到的依据和修改建议都分别保留 | 原33、34、37、41、42题仍缺能明确对应身份或产品的依据 |',
             '| 检查最终效果 | 原始回答、资料、失败例子和检查程序已保存 | C/D独立打分、处理分歧，之后复核D正式结果中至少20%及全部争议项 |',
             '| 最终资料与答辩准备 | 已有资料库、方法说明和C自己的研究页 | 和B交叉检查题目与资料是否重复，确认正式版本；另需换环境复现、共同彩排和核对学校要求 |', '',
             '下一步最有价值的是先和组员确定最终题目、资料和打分办法，再用没有反复调过的新题检查效果。针对方法本身，优先看三件事：没资料时还会不会编、人物身份对不上时能不能指出来、普通题会不会被额外提醒干扰。', '',
             '176项自动测试已经通过，交付包解包后也通过检查。这说明相应程序和文件检查通过了，不等于模型答对了176道题。', '',
             '## 附：去哪里看原始回答和技术记录？', '',
             '正文中的两轮分别对应“调整前”和“数学题调整后”。下面保留原始文件及设置，方便组员查证；阅读结果分析不需要先弄懂这些参数。', '',
             '- [调整前36条完整回答](../runs/a_contract_integration_20261129_v1/report.md)',
             '- [数学题调整后36条完整回答](../runs/a_math_route_20261129_v1/report.md)',
             '- [本次详细统计与文件校验记录](verification.json)',
             '- [原36项检查清单](../assignment_check_20261125_v2/CHECKLIST.md)',
             '- 历史结果：[基础四组](../runs/expanded_v3/report.md)、[JSON格式检查](../C_STRUCTURED_OUTPUT.md)、[材料与依据检查](../C_MATERIAL_DIAGNOSTICS.md)、[人物身份检查](../C_SUBJECT_FOCUS.md)', '',
             '本轮模型为Qwen2.5-0.5B-Instruct，两轮使用同样的题目、模型文件和生成设置。具体设置为CUDA、贪心解码、seed=20261129、max_new_tokens=192，未另做预热调用。E0/E2/E3均关闭self_check。', '',
             '| 轮次 | 回答方式 | 回答条数 | 达到长度上限 | 输入token总数 | 输出token总数 |',
             '| --- | --- | ---: | ---: | ---: | ---: |']
    labels = {'E0': '直接回答', 'E2': '查资料并提醒', 'E3': '再加公平提醒'}
    for n, run in enumerate(result['runs']):
        for mode, stat in run['conditions'].items():
            lines.append(f"| {'调整前' if n == 0 else '数学题调整后'} | {labels[mode]} | {stat['records']} | {stat['truncated']} | {stat['input_tokens']} | {stat['output_tokens']} |")
    lines += ['', '上表token是模型处理文字的计量单位，不等于汉字数，也不是正确率。本次仍只有前述72条新回答；旧16批按1316条输出、1311次模型调用、5条程序直接拒答单独保存。', '',
              '重新检查已有记录，不重新让模型答题：', '', '```powershell',
              'python -X utf8 experiments/report_c_review_improvements.py',
              'python -X utf8 experiments/check_c_closeout.py', '```', '',
              '这些检查会核对文件和当时的问题、提示、资料及回答；不会重新计算一个正式正确率，也不是在新环境中重新运行模型。']
    (FOLDER / 'REPORT.md').write_text('\n'.join(lines).rstrip() + '\n', encoding='utf-8')
    print(json.dumps({'passed': result['passed'], 'real_model_calls': result['new_real_model_calls'],
                      'report': str(FOLDER / 'REPORT.md')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
