# -*- coding: utf-8 -*-
"""Gemini 連携。個人を特定できる情報（氏名・学籍番号）は送らない。"""
import os
import re
import threading

_client = None
_mode = None   # 'genai'（新SDK） / 'legacy'（google-generativeai） / None
MODEL = os.environ.get('GEMINI_MODEL', 'gemini-2.5-flash')


def _init():
    global _client, _mode
    if _mode is not None:
        return
    key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
    if not key:
        _mode = ''
        print('【Gemini】APIキー未設定のため、定型コメントを使用します')
        return
    try:
        from google import genai  # 新SDK: pip install google-genai
        _client = genai.Client(api_key=key)
        _mode = 'genai'
    except ImportError:
        try:
            import google.generativeai as legacy
            legacy.configure(api_key=key)
            _client = legacy.GenerativeModel(f'models/{MODEL}')
            _mode = 'legacy'
        except ImportError:
            _mode = ''
    print(f'【Gemini】mode={_mode or "無効"} model={MODEL}')


def available():
    _init()
    return bool(_mode)


def generate(prompt, timeout=60):
    """テキストを返す。失敗・タイムアウト時は None。"""
    if not available():
        return None
    box = {}

    def run():
        try:
            if _mode == 'genai':
                cfg = None
                try:  # 思考モードを切ると出力トークン（=費用）が大きく減る
                    from google.genai import types
                    cfg = types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_budget=0))
                except Exception:  # noqa: BLE001
                    cfg = None
                resp = _client.models.generate_content(model=MODEL, contents=prompt, config=cfg)
            else:
                resp = _client.generate_content(prompt)
            box['text'] = (resp.text or '').strip()
        except Exception as e:  # noqa: BLE001
            box['error'] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        print('【Gemini】タイムアウト')
        return None
    if 'error' in box:
        print(f'【Gemini】エラー: {box["error"]}')
        return None
    return box.get('text') or None


# ---------------------------------------------------------------------
# 結果コメント
# ---------------------------------------------------------------------
def fallback_comment(score, details):
    labels = details.get('labels', [])
    scores = details.get('scores', [])
    if score >= 90:
        level, msg = '優秀', '非常に高いレベルです。素晴らしい結果です！'
    elif score >= 75:
        level, msg = '良好', '安定した実力があります。'
    elif score >= 52:
        level, msg = '合格', '合格ラインです。さらなる向上を目指しましょう。'
    elif score >= 40:
        level, msg = '要改善', '基礎的な部分の復習が必要です。'
    else:
        level, msg = '要注意', '学習方法の見直しが必要です。'
    strengths = [l for l, s in zip(labels, scores) if s >= 70]
    weaknesses = [l for l, s in zip(labels, scores) if s <= 40]
    out = f'【総合評価: {level}】\n{msg}\n\n'
    if strengths:
        out += f'【強み】\n{"、".join(strengths)} の分野が得意です。\n\n'
    if weaknesses:
        out += f'【改善ポイント】\n{"、".join(weaknesses)} の分野を復習しましょう。\n\n'
    if score >= 75:
        out += '【アドバイス】\nこの調子で学習を続けてください。'
    elif score >= 60:
        out += '【アドバイス】\n弱点分野を集中的に学習しましょう。'
    else:
        out += '【アドバイス】\n基礎問題を繰り返し解くことから始めましょう。'
    return out


def result_comment(score, details, test_name, use_ai=True):
    labels = details.get('labels', [])
    scores = details.get('scores', [])
    if not use_ai or not labels or not available():
        return fallback_comment(score, details)
    avg = sum(scores) / len(scores) if scores else 0
    strong = [l for l, s in zip(labels, scores) if s >= 70]
    weak = [l for l, s in zip(labels, scores) if s <= 50]
    lines = '\n'.join(f'- {l}: {s}%' for l, s in zip(labels, scores))
    prompt = f"""あなたは学生を励ます経験豊かな教師です。以下の試験結果を分析し、学生本人に向けた励ましと具体的な学習アドバイスを日本語で作成してください。
学生の名前は書かず「あなた」と呼びかけてください。科目や分野名から内容を推測し、その分野に合ったアドバイスにしてください。

試験名: {test_name}
総合得点: {score}点 / 100点
平均正解率: {avg:.1f}%

【分野別の正解率】
{lines}

【特徴】
得意な分野: {'、'.join(strong) if strong else '特になし'}
苦手な分野: {'、'.join(weak) if weak else '特になし'}

【出力形式】
以下の4つのセクションに分けて、全体で300〜400字程度で回答してください：

💡 **総合評価**
⭐ **あなたの強み**
📚 **伸ばしたい力**
🎯 **次のステップ（具体的な行動）**

学生のやる気が高まるよう、温かく前向きな表現を心がけてください。"""
    return generate(prompt, timeout=60) or fallback_comment(score, details)


# ---------------------------------------------------------------------
# 志望動機・自己PR
# ---------------------------------------------------------------------
SAMPLE_MOTIVATION = {
    'motivation': '私が御社を志望する理由は、○○という事業に魅力を感じたからです。\n私は△△で培った経験を活かし、御社の△△として貢献したいと考えています。\nアルバイトでは、チームの一員として目標達成に貢献しました。\nこの経験から、協力することの大切さを学びました。\n貴社で働くことで、さらに成長し、社会に貢献できる人材になりたいです。',
    'hobby': '私の趣味は○○です。\nこの趣味を通じて、継続する力や新しいことに挑戦する勇気を学びました。\nこれらの経験は、仕事でも必ず活きると考えています。',
    'self_pr': '私の強みは○○です。\n例えば、アルバイトでは△△という成果を上げました。\nまた、課題があった場合は、積極的に改善案を提案するよう心がけています。\nこれからも向上心を持って、仕事に取り組みたいと思います。',
}


def _motivation_prompt(d):
    uni = {'none': '行っていない', 'dropout': '中退した', 'graduate': '卒業した'}.get(d.get('university_status', 'none'), '行っていない')
    leader = 'あり' if d.get('has_leader_exp') == 'yes' else 'なし'
    other = f"あり（会社名: {d.get('other_job_company', '')}）" if d.get('other_job_exists') == 'yes' else 'なし'
    g = lambda k: str(d.get(k, ''))[:500]  # noqa: E731
    return f"""
あなたは学生が就職活動で使う「志望動機」「趣味・特技」「自己PR」を書くプロのライターです。
以下の学生の情報をもとに、**品格があり、説得力のある文章**を書いてください。

【学生の情報】
■ 基本情報
- 志望する会社: {g('company_name')}
- 志望する仕事: {g('desired_position')}

■ 学校生活
- 高校でがんばったこと: {g('high_school_efforts')}
- 大学の状況: {uni}
- 大学の専攻: {g('major')}
- 大学でがんばったこと: {g('university_efforts')}

■ アルバイト・仕事
- 今のアルバイト: {g('current_part_time')}
- アルバイトの内容: {g('part_time_description')}
- アルバイト以外の仕事: {other}
- リーダー経験: {leader}
- アルバイトでの成果: {g('part_time_achievement')}

■ スキル
- 話せる言語: {g('languages')}
- 資格: {g('certifications')}

■ 自分のこと
- 自分の強み: {g('strengths')}
- 自分の弱み: {g('weaknesses')}
- 弱みの克服方法: {g('how_overcome')}

■ 趣味・特技
- 趣味: {g('hobbies')}
- 趣味から学んだこと: {g('learned_from_hobby')}

■ 志望理由・将来
- 会社を選んだ理由: {g('motivation_reason')}
- 将来の夢: {g('career_plan')}
- アピールしたいこと: {g('appeal_points')}

【出力形式】
【志望動機】（本文）
【趣味・特技】（本文）
【自己PR】（本文）
"""


def _extract(text, name):
    for pat in (rf'【{name}】\s*(.+?)(?=【|$)', rf'{name}\s*[:：]\s*(.+?)(?=\n\n|\n【|$)', rf'■{name}\s*(.+?)(?=■|$)'):
        m = re.search(pat, text, re.DOTALL)
        if m:
            return m.group(1).strip()
    return ''


def motivation(data, use_ai=True):
    text = generate(_motivation_prompt(data), timeout=60) if use_ai else None
    if not text:
        return dict(SAMPLE_MOTIVATION)
    return {
        'motivation': _extract(text, '志望動機') or text[:500],
        'hobby': _extract(text, '趣味・特技') or SAMPLE_MOTIVATION['hobby'],
        'self_pr': _extract(text, '自己PR') or SAMPLE_MOTIVATION['self_pr'],
    }
