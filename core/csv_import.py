# -*- coding: utf-8 -*-
"""CSV読み込み（テスト問題・学生名簿）。DBに依存しない純粋な関数だけを置く。"""
import csv
import io
import re

MAX_CHOICES = 10


def decode_csv_bytes(data):
    """UTF-8(BOM有無) / Shift_JIS(cp932) を自動判別して文字列に。"""
    for enc in ('utf-8-sig', 'cp932'):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError('CSVの文字コードを判別できません。UTF-8 または Shift_JIS で保存してください。')


def _find_column(fieldnames, patterns):
    """完全一致 → 部分一致 の順で列名を探す（大文字小文字・前後空白は無視）。"""
    if not fieldnames:
        return None
    cols = [(c, c.strip().lower()) for c in fieldnames if c]
    for p in patterns:
        for orig, low in cols:
            if low == p.lower():
                return orig
    for p in patterns:
        for orig, low in cols:
            if p.lower() in low:
                return orig
    return None


def _cell(row, col):
    if not col:
        return ''
    v = row.get(col)
    return (v or '').strip()


# ---------------------------------------------------------------------
# テスト問題CSV
#   列: test_number, test genre, test questions, target, Answer,
#       Answer_1 〜 Answer_10, Test explanation
#   （旧システムと同じ形式。日本語の列名でも可）
# ---------------------------------------------------------------------
def normalize_answer(answer_raw, choices):
    """正答欄（番号 or 選択肢の文字）を選択肢番号(1始まり)に正規化。不正なら None。"""
    a = (answer_raw or '').strip()
    if not a:
        return None
    # 全角数字も許可
    a_num = a.translate(str.maketrans('０１２３４５６７８９', '0123456789'))
    if a_num.isdigit():
        n = int(a_num)
        if 1 <= n <= len(choices) and choices[n - 1]:
            return n
        return None
    for i, c in enumerate(choices, start=1):
        if c and c == a:
            return i
    return None


def parse_test_csv(text):
    """(questions, errors, warnings) を返す。errors が空なら登録してよい。"""
    reader = csv.DictReader(io.StringIO(text))
    fns = reader.fieldnames or []
    q_no_col = _find_column(fns, ['test_number', '問題番号', 'No'])
    category_col = _find_column(fns, ['test genre', 'ジャンル', 'カテゴリ', '分野'])
    question_col = _find_column(fns, ['test questions', '問題文'])
    target_col = _find_column(fns, ['target', '対象語'])
    explanation_col = _find_column(fns, ['Test explanation', '解説'])
    choice_cols = []
    for i in range(1, MAX_CHOICES + 1):
        choice_cols.append(_find_column(fns, [f'Answer_{i}', f'選択肢{i}']))
    # 'Answer' は Answer_1 等にも部分一致してしまうので完全一致のみで探す
    answer_col = next((c for c in fns if c and c.strip().lower() in ('answer', '正解', '正答')), None)

    errors, warnings, questions = [], [], []
    if not q_no_col:
        errors.append('「test_number」列が見つかりません。サンプルCSVの見出し行を使ってください。')
    if not answer_col:
        errors.append('「Answer」列（正解）が見つかりません。')
    if errors:
        return [], errors, warnings

    seen = set()
    for line_no, row in enumerate(reader, start=2):  # 1行目は見出し
        q_raw = _cell(row, q_no_col)
        if not q_raw or q_raw.lower() == 'end':
            continue
        try:
            q_no = int(float(q_raw))
        except ValueError:
            errors.append(f'{line_no}行目: 問題番号「{q_raw}」が数値ではありません')
            continue
        if q_no in seen:
            errors.append(f'{line_no}行目: 問題番号 {q_no} が重複しています')
            continue
        seen.add(q_no)

        choices = [_cell(row, c) for c in choice_cols]
        while choices and not choices[-1]:
            choices.pop()
        filled = [c for c in choices if c]
        if len(filled) < 2:
            errors.append(f'問題{q_no}: 選択肢が2つ以上必要です')
            continue
        if len(set(filled)) != len(filled):
            warnings.append(f'問題{q_no}: 同じ内容の選択肢があります')

        ans_raw = _cell(row, answer_col)
        ans = normalize_answer(ans_raw, choices)
        if ans is None:
            if not ans_raw:
                errors.append(f'問題{q_no}: 正解（Answer）が空欄です')
            else:
                errors.append(f'問題{q_no}: 正解「{ans_raw}」が選択肢の番号・内容と一致しません')
            continue
        if ans_raw in choices and choices.index(ans_raw) + 1 != ans:
            warnings.append(f'問題{q_no}: 正解「{ans_raw}」を「{ans}番目の選択肢（{choices[ans - 1]}）」として登録しました。'
                            f'選択肢の「{ans_raw}」が正解なら、正解欄を {choices.index(ans_raw) + 1} に直してください')

        questions.append({
            'q_no': q_no,
            'category': _cell(row, category_col)[:100],
            'question': _cell(row, question_col),
            'target': _cell(row, target_col),
            'choices': choices,
            'answer': ans,
            'explanation': _cell(row, explanation_col),
        })

    if not questions and not errors:
        errors.append('問題が1問も見つかりませんでした。')
    questions.sort(key=lambda q: q['q_no'])
    return questions, errors, warnings


# ---------------------------------------------------------------------
# 学生名簿CSV
#   列: 学籍番号, 氏名, クラス, 初期パスワード（任意）
# ---------------------------------------------------------------------
LOGIN_ID_RE = re.compile(r'^[A-Za-z0-9_.@-]{1,50}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def parse_students_csv(text):
    """(students, errors) を返す。"""
    reader = csv.DictReader(io.StringIO(text))
    fns = reader.fieldnames or []
    id_col = _find_column(fns, ['学籍番号', 'ログインID', 'login_id', 'student_id', 'id'])
    name_col = _find_column(fns, ['氏名', '名前', 'name'])
    class_col = _find_column(fns, ['クラス', 'class_id', 'class'])
    pw_col = _find_column(fns, ['初期パスワード', 'パスワード', 'password'])

    errors = []
    if not id_col:
        errors.append('「学籍番号」列が見つかりません。')
    if not name_col:
        errors.append('「氏名」列が見つかりません。')
    if not class_col:
        errors.append('「クラス」列が見つかりません。')
    if errors:
        return [], errors

    students, seen = [], set()
    for line_no, row in enumerate(reader, start=2):
        login_id = _cell(row, id_col)
        name = _cell(row, name_col)
        class_id = _cell(row, class_col)
        password = _cell(row, pw_col)
        if not login_id and not name:
            continue
        if not LOGIN_ID_RE.match(login_id):
            errors.append(f'{line_no}行目: 学籍番号「{login_id}」は半角英数字（50文字以内）で入力してください')
            continue
        if login_id in seen:
            errors.append(f'{line_no}行目: 学籍番号「{login_id}」が重複しています')
            continue
        seen.add(login_id)
        if not name:
            errors.append(f'{line_no}行目: 氏名が空欄です')
            continue
        if not class_id:
            errors.append(f'{line_no}行目: クラスが空欄です')
            continue
        if password and len(password) < 6:
            errors.append(f'{line_no}行目: 初期パスワードは6文字以上にしてください（空欄なら自動発行）')
            continue
        students.append({'login_id': login_id, 'name': name[:100], 'class_id': class_id[:50],
                         'password': password})
    if not students and not errors:
        errors.append('学生データが1件も見つかりませんでした。')
    return students, errors


# ---------------------------------------------------------------------
# 採点
# ---------------------------------------------------------------------
def grade(questions, answers):
    """questions: [{'id','category','answer'}], answers: {"<qid>": "<番号>"}"""
    total = len(questions)
    correct = 0
    stats = {}
    for q in questions:
        cat = q['category'] or '未分類'
        st = stats.setdefault(cat, [0, 0])
        st[1] += 1
        if q['answer'] is not None and answers.get(str(q['id'])) == str(q['answer']):
            correct += 1
            st[0] += 1
    labels = list(stats.keys())
    scores = [int(stats[c][0] / stats[c][1] * 100) for c in labels]
    score = int(correct / total * 100) if total else 0
    return {'score': score, 'correct': correct, 'total': total,
            'details': {'labels': labels, 'scores': scores}}
