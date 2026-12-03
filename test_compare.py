# -*- coding: utf-8 -*-
"""Быстрые проверки сложных случаев. Запуск: python test_compare.py"""
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

from compare import compare, norm_article, parse_num

r, problems, stats = compare('catalog.csv', 'price.csv')
reasons = {(p['файл'], p['строка']): p['причина'] for p in problems}

# PBM-205: цена за упаковку из 10 шт. 2400/10 = 240 ₽/шт (было 220), остаток 2 уп. = 20 шт (было 2).
# Наивное сравнение дало бы «цена 2400» и «остаток без изменений».
assert r['PBM-205']['цена_стало'] == Decimal('240')
assert r['PBM-205']['остаток_стало'] == 20
assert r['PBM-205']['статус'] == ['изменение цены', 'изменение наличия']

# PBM-101: 'pbm-101 ' (строка 1) и 'PBM-101' (строка 10) — один и тот же одинаковый дубль, учтён один раз
assert r['PBM-101']['строки_прайса'] == '1, 10'
assert r['PBM-101']['статус'] == ['изменение цены', 'изменение наличия']
assert ('прайс', 1) not in reasons and ('прайс', 10) not in reasons

# PBM-310: 1100 и 1180 — конфликт, обе строки на проверку, цену не меняем
assert r['PBM-310']['статус'] == ['на проверке'] and r['PBM-310']['цена_стало'] is None
assert 'конфликтующий дубль' in reasons[('прайс', 3)] and 'конфликтующий дубль' in reasons[('прайс', 4)]

# PBM-410: остаток 0 допустим, но публиковать нельзя
assert r['PBM-410']['статус'] == ['изменение наличия']
assert r['PBM-410']['публикация'] == 'нет: остаток 0'

# PBM-520: пустая цена, PBM-820: упаковка 0 — на проверку
assert r['PBM-520']['статус'] == ['на проверке'] and 'пустое значение' in reasons[('прайс', 6)]
assert r['PBM-820']['статус'] == ['на проверке'] and 'нулевая упаковка' in reasons[('прайс', 9)]

# Без изменений и новая позиция
assert r['PBM-700']['статус'] == ['без изменений']
assert r['PBM-810']['статус'] == ['новая позиция'] and r['PBM-810']['цена_стало'] == Decimal('1790')

# Ни одна строка не потерялась: 10 строк прайса = 6 учтённых + 4 в problems
assert stats == {'каталог': 6, 'прайс': 10} and len(problems) == 4

# Новые данные: кириллица и длинное тире в артикуле, «руб.», запятая, пробелы в числах
assert norm_article(' рвм–101 ') == 'PBM-101'
assert parse_num('1 050,50 руб.', 'цена') == Decimal('1050.50')
for bad in ('abc', '-5', ''):
    try:
        parse_num(bad, 'x')
        raise AssertionError(f'должно быть ошибкой: {bad!r}')
    except ValueError:
        pass

# Новые данные: BOM, заголовок, дробная цена за штуку, текст в остатке, артикул только в каталоге
with tempfile.TemporaryDirectory() as d:
    cat, price = Path(d, 'c.csv'), Path(d, 'p.csv')
    cat.write_text('Артикул;Цена;Остаток\nPBM-1;100;1\nPBM-2;50;1\n', encoding='utf-8-sig')
    price.write_text('Артикул;Название;Цена;Шт;Ост\nPBM-1;Болт;1 000 руб.;3;2\nPBM-3;Гайка;10;1;x\n',
                     encoding='utf-8-sig')
    r2, p2, s2 = compare(cat, price)
    assert r2['PBM-1']['цена_стало'] == Decimal('333.33') and r2['PBM-1']['остаток_стало'] == 6
    assert r2['PBM-2']['статус'] == ['нет в прайсе']
    assert r2['PBM-3']['статус'] == ['на проверке'] and 'не число' in p2[0]['причина']
    assert s2 == {'каталог': 2, 'прайс': 2}

sys.stdout.reconfigure(encoding='utf-8')
print('Все проверки пройдены')
