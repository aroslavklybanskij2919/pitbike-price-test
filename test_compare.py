# -*- coding: utf-8 -*-
"""Проверки сложных случаев и «ломающих» входных данных. Запуск: python test_compare.py"""
import os
import random
import shutil
import sys
import tempfile
import traceback
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from compare import compare, main, norm_article, parse_num  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix='pbm_test_'))
TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


def files(catalog, price, enc='utf-8'):
    """Записывает временные входные файлы (байты или текст в нужной кодировке)."""
    d = Path(tempfile.mkdtemp(dir=TMP))
    c, p = d / 'c.csv', d / 'p.csv'
    for path, data in ((c, catalog), (p, price)):
        path.write_bytes(data if isinstance(data, bytes) else data.encode(enc))
    return c, p


def run(catalog, price, enc='utf-8'):
    r, problems, stats = compare(*files(catalog, price, enc))
    return r, problems, stats


def reasons(problems, file='прайс'):
    return {p['строка']: p['причина'] for p in problems if p['файл'] == file}


def run_main(*args):
    out = StringIO()
    with redirect_stdout(out):
        code = main(['compare.py', *map(str, args)])
    return code, out.getvalue()


# ---------- Данные из формы ----------

@test
def form_data():
    r, problems, stats = compare(HERE / 'catalog.csv', HERE / 'price.csv')
    why = reasons(problems)
    # PBM-205: 2400 за упаковку из 10 -> 240 ₽/шт (было 220); 2 уп. -> 20 шт (было 2)
    assert r['PBM-205']['цена_стало'] == Decimal('240') and r['PBM-205']['остаток_стало'] == 20
    assert r['PBM-205']['статус'] == ['изменение цены', 'изменение наличия']
    # PBM-101: 'pbm-101 ' (стр. 1) и 'PBM-101' (стр. 10) — одинаковый дубль, учтён один раз
    assert r['PBM-101']['строки_прайса'] == '1, 10' and 1 not in why and 10 not in why
    assert r['PBM-101']['статус'] == ['изменение цены', 'изменение наличия']
    # PBM-310: 1100 / 1180 — конфликт, обе строки на проверку
    assert r['PBM-310']['статус'] == ['на проверке'] and r['PBM-310']['цена_стало'] is None
    assert 'конфликтующий дубль' in why[3] and 'конфликтующий дубль' in why[4]
    # PBM-410: остаток 0 — не публиковать
    assert r['PBM-410']['статус'] == ['изменение наличия'] and r['PBM-410']['публикация'] == 'нет: остаток 0'
    assert 'пустое значение' in why[6] and r['PBM-520']['статус'] == ['на проверке']
    assert 'нулевая упаковка' in why[9] and r['PBM-820']['статус'] == ['на проверке']
    assert r['PBM-700']['статус'] == ['без изменений']
    assert r['PBM-810']['статус'] == ['новая позиция'] and r['PBM-810']['цена_стало'] == 1790
    assert stats['каталог'] == 6 and stats['прайс'] == 10 and len(problems) == 4
    assert len(r) == 8 and not stats['заголовки']


@test
def form_data_main_and_output():
    out = TMP / 'out_form'
    code, text = run_main(HERE / 'catalog.csv', HERE / 'price.csv', out)
    assert code == 0, text
    assert 'Проблемных строк:  каталог 0, прайс 4' in text
    data = (out / 'result.csv').read_bytes()
    assert data.startswith(b'\xef\xbb\xbf')  # BOM для Excel
    assert 'PBM-205;Трос;изменение цены; изменение наличия' not in data.decode('utf-8-sig')  # статус в кавычках
    assert '"изменение цены; изменение наличия";220;240;2;20' in data.decode('utf-8-sig')


# ---------- Числа ----------

@test
def number_formats():
    assert parse_num('1 050,50 руб.', 'x') == Decimal('1050.50')
    assert parse_num('1\xa0050,5', 'x') == Decimal('1050.5')
    assert parse_num('260р', 'x') == 260 and parse_num('260 ₽', 'x') == 260
    assert parse_num('9 шт', 'x', integer=True) == 9 and parse_num('2 уп.', 'x', integer=True) == 2
    assert parse_num('1.0', 'x', integer=True) == 1


@test
def bad_numbers_rejected():
    for bad in ('', '  ', 'abc', '-5', 'NaN', 'inf', '1e999999999', '1,050', '1.050', '12.5.1', '1 050,50,1'):
        try:
            parse_num(bad, 'x')
        except ValueError:
            continue
        raise AssertionError(f'должно быть ошибкой: {bad!r}')
    try:
        parse_num('2.5', 'x', integer=True)
        raise AssertionError('дробное количество пропущено')
    except ValueError:
        pass


@test
def huge_number_does_not_crash():
    r, problems, _ = run('PBM-1;100;1\n', 'PBM-1;А;1e999999999;1;1\nPBM-2;Б;100;1e999999999;1\n')
    why = reasons(problems)
    assert 'большое' in why[1] and 'большое' in why[2]
    assert r['PBM-1']['статус'] == ['на проверке']


@test
def zero_and_tiny_prices():
    r, problems, _ = run('PBM-1;0;1\nPBM-2;100;1\n', 'PBM-1;А;100;1;1\nPBM-2;Б;0;1;1\nPBM-3;В;0,01;10;1\n')
    assert 'нулевая цена' in reasons(problems, 'каталог')[1]
    why = reasons(problems)
    assert 'нулевая цена' in why[2] and '1 копейки' in why[3]
    assert all(r[a]['статус'] == ['на проверке'] for a in ('PBM-1', 'PBM-2', 'PBM-3'))
    assert r['PBM-1']['цена_было'] is None  # битая строка каталога не выдаётся за «было»


@test
def rounding_half_up_and_no_false_change():
    r, _, _ = run('PBM-1;333,33;3\nPBM-2;0,01;1\n', 'PBM-1;А;1000;3;1\nPBM-2;Б;0,05;10;1\n')
    assert r['PBM-1']['цена_стало'] == Decimal('333.33') and r['PBM-1']['статус'] == ['без изменений']
    assert r['PBM-2']['цена_стало'] == Decimal('0.01')  # 0,005 -> 0,01 (округление вверх, не к чётному)


# ---------- Артикулы ----------

@test
def article_normalization():
    assert norm_article(' рвм–101 ') == 'PBM-101'  # кириллица + длинное тире
    assert norm_article('PBM\xa0-​101') == 'PBM-101'
    r, problems, _ = run('PBM-101;240;6\n', 'РВМ‑101;Свеча;240;1;6\n')  # кириллица + неразрывный дефис
    assert r['PBM-101']['статус'] == ['без изменений'] and not problems


@test
def empty_article():
    r, problems, _ = run('PBM-1;100;1\n;100;1\n', ' ;Свеча;100;1;1\nPBM-1;А;100;1;1\n')
    assert reasons(problems, 'каталог')[2] == 'пустой артикул' and reasons(problems)[1] == 'пустой артикул'
    assert list(r) == ['PBM-1']


# ---------- Структура файла ----------

@test
def headers_detected_any_wording():
    r, problems, stats = run('Код;Цена, руб;Остаток, шт\nPBM-1;100;1\n',
                             'Артикул;Наименование;Цена уп.;Шт в уп.;Остаток уп.\nPBM-1;А;100;1;1\n')
    assert not problems and len(stats['заголовки']) == 2 and stats['каталог'] == 1
    assert r['PBM-1']['статус'] == ['без изменений']


@test
def data_row_not_mistaken_for_header():
    # первая строка — данные с пустым артикулом: это ошибка, а не заголовок
    _, problems, stats = run('PBM-1;100;1\n', ';Свеча;260;1;9\nPBM-1;А;100;1;1\n')
    assert not stats['заголовки'] and reasons(problems)[1] == 'пустой артикул'


@test
def trailing_semicolons_and_empty_rows():
    r, problems, stats = run('PBM-1;100;1;;\n;;\n\n', 'PBM-1;А;100;1;1;\n;;;;\n   \nPBM-2;Б;5;1;1\n')
    assert not problems and stats['каталог'] == 1 and stats['прайс'] == 2
    assert r['PBM-2']['статус'] == ['новая позиция']


@test
def wrong_column_count():
    _, problems, _ = run('PBM-1;100\n', 'PBM-1;А;100;1\nPBM-2;Б;100;1;1;лишнее\n')
    assert 'найдено: 2' in reasons(problems, 'каталог')[1]
    why = reasons(problems)
    assert 'найдено: 4' in why[1] and 'найдено: 6' in why[2]


@test
def quotes_in_csv():
    # ';' внутри кавычек — часть названия; незакрытая кавычка ломает только свою строку
    r, problems, _ = run('PBM-1;100;1\nPBM-2;100;1\n',
                         'PBM-1;"Свеча; NGK";100;1;1\n"PBM-2;Б;100;1;1\nPBM-3;В;100;1;1\n')
    assert r['PBM-1']['название'] == 'Свеча; NGK'
    assert 'найдено: 1' in reasons(problems)[2]
    assert r['PBM-3']['статус'] == ['новая позиция']  # следующая строка не «съедена»


@test
def line_endings():
    for nl in ('\r\n', '\r', '\n'):
        r, problems, _ = run(f'PBM-1;100;1{nl}PBM-2;100;1{nl}', f'PBM-1;А;100;1;1{nl}PBM-2;Б;;1;1{nl}')
        assert reasons(problems) == {2: 'пустое значение: цена упаковки'}, nl


@test
def encodings():
    cat, price = 'PBM-1;100;1\n', 'PBM-1;Свеча;100;1;1\n'
    for enc in ('utf-8', 'utf-8-sig', 'cp1251', 'utf-16'):
        r, problems, _ = run(cat, price, enc)
        assert r['PBM-1']['название'] == 'Свеча' and not problems, enc


@test
def nul_byte_and_empty_files():
    r, problems, stats = run(b'', b'')
    assert r == {} and problems == [] and stats['прайс'] == 0
    r, problems, _ = run('PBM-1;100;1\n', 'PBM-1;А\x00;100;1;1\n')
    assert 'PBM-1' in r


# ---------- Дубли ----------

@test
def duplicates_in_price():
    r, problems, _ = run('PBM-1;240;20\n',
                         'PBM-1;Трос;2400;10;2\npbm-1;трос ;240;1;20\n'   # одинаковы в пересчёте на штуки
                         'PBM-2;А;100;1;1\nPBM-2;А;100;1;1\nPBM-2;А;101;1;1\n'  # 2 одинаковых + 1 другой
                         'PBM-3;Б;100;1;1\nPBM-3;В;100;1;1\n'              # различаются только названием
                         'PBM-4;Г;100;1;1\nPBM-4;Г;;1;1\n')               # одна копия битая
    assert r['PBM-1']['статус'] == ['без изменений']
    why = reasons(problems)
    assert all('конфликтующий' in why[n] for n in (3, 4, 5, 6, 7))
    assert r['PBM-4']['статус'] == ['на проверке'] and 8 not in why and 'пустое' in why[9]


@test
def duplicates_and_errors_in_catalog():
    r, problems, _ = run('PBM-1;100;1\nPBM-1;100;1\nPBM-2;100;1\nPBM-2;200;1\nPBM-3;;1\nPBM-4;abc;1\n',
                         'PBM-1;А;100;1;1\nPBM-2;Б;100;1;1\nPBM-3;В;100;1;1\n')
    cat = reasons(problems, 'каталог')
    assert 1 not in cat and 2 not in cat and 'одинаковые дубли в каталоге' in r['PBM-1']['комментарий'][0]
    assert 'конфликтующий' in cat[3] and 'конфликтующий' in cat[4]
    assert r['PBM-2']['статус'] == ['на проверке']
    # ошибка в каталоге не превращает товар в «новую позицию»
    assert r['PBM-3']['статус'] == ['на проверке'] and r['PBM-3']['строки_каталога'] == '5'
    # артикул с ошибкой только в каталоге тоже виден в результате
    assert r['PBM-4']['статус'] == ['на проверке']


# ---------- Бизнес-правила ----------

@test
def statuses_and_publication():
    r, _, _ = run('PBM-1;100;5\nPBM-2;100;0\nPBM-9;100;1\n',
                  'PBM-1;А;100;1;0\nPBM-2;Б;100;1;0\nPBM-3;В;100;1;0\n')
    assert r['PBM-1']['статус'] == ['изменение наличия'] and r['PBM-1']['публикация'] == 'нет: остаток 0'
    assert r['PBM-2']['статус'] == ['без изменений'] and r['PBM-2']['публикация'] == 'нет: остаток 0'
    assert r['PBM-3']['статус'] == ['новая позиция'] and r['PBM-3']['публикация'] == 'нет: остаток 0'
    assert r['PBM-9']['статус'] == ['нет в прайсе']


@test
def big_price_change_flagged():
    r, _, _ = run('PBM-1;220;2\nPBM-2;100;1\n', 'PBM-1;Трос;2400;1;2\nPBM-2;Б;120;1;1\n')
    assert 'резкое изменение цены: +991%' in r['PBM-1']['комментарий'][0]
    assert r['PBM-2']['комментарий'] == []


@test
def new_item_without_name():
    r, problems, _ = run('PBM-1;100;1\n', 'PBM-1;;100;1;1\nPBM-2; ;100;1;1\n')
    assert r['PBM-1']['статус'] == ['без изменений']  # для существующего товара название не обязательно
    assert r['PBM-2']['статус'] == ['на проверке'] and 'пустое название' in reasons(problems)[2]


# ---------- Запуск и вывод ----------

@test
def cli_errors_do_not_crash():
    c, p = files('PBM-1;100;1\n', 'PBM-1;А;100;1;1\n')
    assert run_main(TMP / 'nope.csv', p)[0] == 1
    assert run_main(c, p, c.parent / 'x', 'лишний')[0] == 1
    assert run_main('--help')[0] == 0
    # результат не должен затирать входной файл
    c2 = c.parent / 'result.csv'
    c2.write_bytes(c.read_bytes())
    assert run_main(c2, p, c.parent)[0] == 1 and c2.read_bytes() == c.read_bytes()
    # result.csv занят (на месте файла — папка): понятная ошибка вместо падения
    locked = TMP / 'locked'
    (locked / 'result.csv').mkdir(parents=True)
    code, text = run_main(c, p, locked)
    assert code == 1 and 'Не удалось записать' in text


@test
def excel_formula_injection_escaped():
    c, p = files('PBM-1;100;1\n', 'PBM-1;=HYPERLINK("http://x");100;1;1\n')
    out = TMP / 'out_inj'
    assert run_main(c, p, out)[0] == 0
    text = (out / 'result.csv').read_text(encoding='utf-8-sig')
    assert ';"\'=HYPERLINK(""http://x"")";' in text  # апостроф отключает формулу, кавычки — по стандарту CSV


@test
def inputs_not_modified():
    before = [(HERE / f).read_bytes() for f in ('catalog.csv', 'price.csv')]
    run_main(HERE / 'catalog.csv', HERE / 'price.csv', TMP / 'out_ro')
    assert before == [(HERE / f).read_bytes() for f in ('catalog.csv', 'price.csv')]


# ---------- Фазз: случайный мусор ----------

@test
def fuzz_never_crashes_and_never_loses_rows():
    rnd = random.Random(42)
    arts = ['PBM-1', 'pbm-1 ', 'РВМ-1', 'PBM-2', '', ' ', 'PBM–3', '"PBM-4', 'X']
    nums = ['0', '1', '10', '100', '', ' ', '-1', '1,5', '1.050', '1e9999', 'abc', '2 шт',
            '1 000 руб.', '0,001', 'nan', '3', '"5"', '=1+1']
    names = ['Свеча', '', '"Цепь; X"', '=cmd', 'Трос']
    for _ in range(300):
        cat_lines, price_lines = [], []
        for _ in range(rnd.randint(0, 8)):
            cells = [rnd.choice(arts)] + [rnd.choice(nums) for _ in range(rnd.choice((1, 2, 2, 2, 3)))]
            cat_lines.append(';'.join(cells))
        for _ in range(rnd.randint(0, 10)):
            cells = [rnd.choice(arts), rnd.choice(names)] + [rnd.choice(nums) for _ in range(rnd.choice((2, 3, 3, 3, 4)))]
            price_lines.append(';'.join(cells))
        r, problems, stats = run('\n'.join(cat_lines), '\n'.join(price_lines))
        # Инвариант: каждая непустая строка прайса либо в result (строки_прайса), либо в problems
        used = {int(n) for row in r.values() for n in row['строки_прайса'].split(', ') if n}
        flagged = {p['строка'] for p in problems if p['файл'] == 'прайс'}
        headers = {int(h.split('строка ')[1].split(':')[0]) for h in stats['заголовки'] if h.startswith('прайс')}
        for n, line in enumerate(price_lines, start=1):
            if line.replace(';', '').strip() and n not in headers:
                assert n in used or n in flagged, (n, line, price_lines)
        for row in r.values():
            assert row['статус'], row
            if row['цена_стало'] is not None:
                assert row['цена_стало'] > 0 and row['остаток_стало'] >= 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    os.chdir(TMP)  # тесты не зависят от текущей папки
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f'OK    {t.__name__}')
        except Exception:
            failed += 1
            print(f'FAIL  {t.__name__}')
            traceback.print_exc()
    os.chdir(HERE)
    shutil.rmtree(TMP, ignore_errors=True)  # убираем временные файлы тестов
    print(f'\nПройдено {len(TESTS) - failed} из {len(TESTS)}')
    sys.exit(1 if failed else 0)
