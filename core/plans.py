# -*- coding: utf-8 -*-
"""料金プランと利用上限。金額・上限を変えるときはこのファイルだけ直せばよい。

原価の目安（2026年12月時点の想定。為替 1ドル=150円）:
  ・Gemini 2.5 Flash: 入力 $0.30 / 出力 $2.50（100万トークンあたり）
    結果コメント1件 ≒ 入力900 + 出力700トークン ≒ $0.002 ≒ 0.3円（思考モードOFF時）
  ・VPS 4GB: 月2,000〜3,000円（20〜30校を1台で収容できる想定）
  ・請求書発行サービス: 月10通まで無料（例: Misoca 無料プラン）。超えたら年8,800円〜（月あたり約730円）
  ・振込手数料: 学校側の負担（利用規約 第4条）
"""
import datetime

TAX_NOTE = '税込'

# 有料プラン（期間で割引。12ヶ月は「2ヶ月分無料」）
PLANS = [
    {'key': '1m',  'months': 1,  'price': 9_800,  'label': '1ヶ月プラン',  'badge': ''},
    {'key': '3m',  'months': 3,  'price': 27_900, 'label': '3ヶ月プラン',  'badge': ''},
    {'key': '6m',  'months': 6,  'price': 52_800, 'label': '6ヶ月プラン',  'badge': '人気'},
    {'key': '12m', 'months': 12, 'price': 98_000, 'label': '12ヶ月プラン', 'badge': '2ヶ月分おトク'},
]
PLAN_BY_KEY = {p['key']: p for p in PLANS}
BASE_MONTHLY = PLANS[0]['price']
for _p in PLANS:
    _p['per_month'] = _p['price'] // _p['months']
    _p['saving'] = BASE_MONTHLY * _p['months'] - _p['price']

# 無料体験
TRIAL_DAYS = 30
TRIAL_MAX_STUDENTS = 30
TRIAL_AI_LIMIT = 100          # 月あたりのAI生成回数

# 有料プランの上限（1校あたり）
PAID_MAX_STUDENTS = 300
PAID_AI_LIMIT = 3_000         # 月あたり。超えた分は定型コメントに切り替わる（費用の上限を守る）

PLAN_NAMES = {'trial': '無料体験', 'paid': '有料プラン', 'unlimited': '無期限（運営者設定）'}


def status(school, now=None):
    """学校の契約状態を返す。school には plan, expires_at が必要。"""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    plan = school.get('plan') or 'trial'
    exp = school.get('expires_at')
    if plan == 'unlimited' or exp is None and plan != 'trial':
        return {'plan': plan, 'name': PLAN_NAMES.get(plan, plan), 'active': True, 'days_left': None}
    active = bool(exp and exp > now)
    days_left = max(0, (exp - now).days + (1 if (exp - now).seconds else 0)) if exp else 0
    return {'plan': plan, 'name': PLAN_NAMES.get(plan, plan), 'active': active, 'days_left': days_left,
            'expires_at': exp}
