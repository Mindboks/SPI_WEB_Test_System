# -*- coding: utf-8 -*-
from core.csv_import import grade, normalize_answer, parse_students_csv, parse_test_csv

HEADER = 'test_number,test genre,test questions,target,Answer,Answer_1,Answer_2,Answer_3,Answer_4,Test explanation\n'


def test_answer_by_number_and_text_are_normalized():
    csv_text = HEADER + '1,計算,1+1は？,,2,1,2,3,4,\n2,計算,2+2は？,,4,3,5,4,6,\n'
    qs, errors, warnings = parse_test_csv(csv_text)
    assert errors == []
    # 数字は「番号」として解釈（旧仕様と同じ）。選択肢の文字と紛らわしい場合は警告を出す
    assert [q['answer'] for q in qs] == [2, 4]
    assert len(warnings) == 1 and '問題2' in warnings[0]


def test_text_answer_matches_choice_position():
    csv_text = HEADER + '1,語句,意味は？,,きちんと,ざっくり,きちんと,短気,,\n'
    qs, errors, _ = parse_test_csv(csv_text)
    assert errors == [] and qs[0]['answer'] == 2


def test_invalid_answer_and_duplicate_number_are_errors():
    csv_text = HEADER + '1,a,q,,9,x,y,,,\n1,a,q,,1,x,y,,,\n2,a,q,,ないもの,x,y,,,\n'
    _, errors, _ = parse_test_csv(csv_text)
    assert len(errors) == 3


def test_end_row_and_blank_rows_ignored():
    csv_text = HEADER + '1,a,q,,1,x,y,,,\n,,,,,,,,,\nend,,,,,,,,,\n'
    qs, errors, _ = parse_test_csv(csv_text)
    assert errors == [] and len(qs) == 1


def test_fullwidth_number_answer():
    assert normalize_answer('２', ['a', 'b']) == 2


def test_students_csv():
    text = '学籍番号,氏名,クラス,初期パスワード\n26401,山田,1A,\n26402,佐藤,1B,abcdefg\n26401,重複,1A,\n'
    students, errors = parse_students_csv(text)
    assert len(students) == 2 and len(errors) == 1


def test_grade():
    qs = [{'id': 1, 'category': 'A', 'answer': 2}, {'id': 2, 'category': 'A', 'answer': 1},
          {'id': 3, 'category': 'B', 'answer': 3}]
    r = grade(qs, {'1': '2', '2': '3', '3': '3'})
    assert r['score'] == 66 and r['correct'] == 2
    assert r['details'] == {'labels': ['A', 'B'], 'scores': [50, 100]}
