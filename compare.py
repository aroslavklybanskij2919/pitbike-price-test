# -*- coding: utf-8 -*-
"""Сравнение текущего каталога PitBikeMarket с новым прайсом поставщика.

Запуск:  python compare.py [каталог.csv] [прайс.csv] [папка_результата]
По умолчанию: catalog.csv, price.csv, папка output/.

Каталог: артикул;цена за штуку;остаток в штуках
Прайс:   артикул;название;цена упаковки;штук в упаковке;остаток упаковок
Исходные файлы не изменяются. Результат: result.csv и problems.csv в папке результата.
"""
import csv
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal('0.01')
MAX_VALUE = Decimal('1e9')     # всё больше — явный мусор (и защита Decimal от переполнения)
BIG_CHANGE = Decimal('0.5')    # изменение цены больше чем на 50% — подсветить в комментарии
# Кириллические буквы, похожие на латинские (частая ошибка в артикулах)
LOOKALIKES = str.maketrans('АВЕКМНОРСТХ', 'ABEKMHOPCTX')
DASHES = str.maketrans({'–': '-', '—': '-', '‐': '-', '‑': '-', '−': '-'})
INVISIBLE = '​‌‍⁠﻿'  # символы нулевой ширины и BOM внутри строки
# Хвосты, которые встречаются в числах: «260 руб.», «9 шт», «2 уп.» (длинные — раньше коротких)
UNIT_JUNK = ('руб.', 'руб', 'rub', 'р.', 'р', '₽', 'шт.', 'шт', 'уп.', 'уп')
# «1,050» или «1.050»: то ли 1050 с разделителем тысяч, то ли 1,05 — не угадываем
AMBIGUOUS = re.compile(r'^[1-9]\d{0,2}[.,]\d{3}$')
RESULT_COLUMNS = ['артикул', 'название', 'статус', 'цена_было', 'цена_стало',
                  'остаток_было', 'остаток_стало', 'публикация',
                  'строки_прайса', 'строки_каталога', 'комментарий']
PROBLEM_COLUMNS = ['файл', 'строка', 'артикул', 'значение', 'причина']
ON_REVIEW = 'нет: до проверки'
ZERO_STOCK = 'нет: остаток 0'


def clean(raw):
    """Убирает все пробельные (в т.ч. неразрывные) и невидимые символы."""
    return ''.join(ch for ch in raw if not ch.isspace() and ch not in INVISIBLE)


def norm_article(raw):
    """' pbm–101 ' -> 'PBM-101': без пробелов, верхний регистр, латиница, обычный дефис."""
    return clean(raw).upper().translate(LOOKALIKES).translate(DASHES)


def parse_num(raw, what, integer=False):
    """'1 050,50 руб.' -> Decimal('1050.50'). При ошибке ValueError с понятной причиной."""
    s = clean(raw).lower()
    for junk in UNIT_JUNK:
        s = s.replace(junk, '')
    if s == '':
        raise ValueError(f'пустое значение: {what}')
    if AMBIGUOUS.match(s):
        raise ValueError(f'неоднозначное число «{raw.strip()}» (тысячи или дробная часть?): {what}')
    try:
        value = Decimal(s.replace(',', '.'))
    except InvalidOperation:
        raise ValueError(f'не число «{raw.strip()}»: {what}') from None
    if not value.is_finite():
        raise ValueError(f'не число «{raw.strip()}»: {what}')
    if value < 0:
        raise ValueError(f'отрицательное значение: {what}')
    if value > MAX_VALUE:
        raise ValueError(f'неправдоподобно большое значение: {what}')
    if integer and value != value.to_integral_value():
        raise ValueError(f'дробное количество: {what}')
    return value


def problem(file, line, article, value, reason):
    return {'файл': file, 'строка': line, 'артикул': article, 'значение': value, 'причина': reason}


def join(nums):
    return ', '.join(str(n) for n in nums)


def decode(data):
    """UTF-8 (с BOM или без), UTF-16 с BOM (Excel «Юникод-текст»), иначе cp1251."""
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('cp1251', errors='replace')


def looks_like_header(cells, numeric_cols):
    """Заголовок: в артикуле нет цифр, а в числовых столбцах — текст, а не числа."""
    if not clean(cells[0]) or any(ch.isdigit() for ch in cells[0]):
        return False
    for i in numeric_cols:
        if i < len(cells):
            try:
                parse_num(cells[i], '')
                return False
            except ValueError:
                pass
    return True


def read_rows(path, ncols, numeric_cols, label, problems, stats):
    """Читает CSV с ';' построчно. Строки с неверным числом столбцов -> problems."""
    text = decode(Path(path).read_bytes())
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    rows = []
    first = True
    for line_no, line in enumerate(lines, start=1):
        # Каждую строку разбираем отдельно: незакрытая кавычка не «съест» следующие строки
        cells = next(csv.reader([line], delimiter=';'), [])
        if not any(clean(c) for c in cells):
            continue  # пустая строка или ';;;' — данных нет
        if first:
            first = False
            if looks_like_header(cells, numeric_cols):
                stats['заголовки'].append(f'{label}, строка {line_no}: {line.strip()}')
                continue
        stats[label] += 1
        while len(cells) > ncols and not clean(cells[-1]):
            cells.pop()  # лишние ';' в конце строки (так часто сохраняет Excel)
        if len(cells) != ncols:
            problems.append(problem(label, line_no, norm_article(cells[0]), line.strip(),
                                    f'ожидалось столбцов: {ncols}, найдено: {len(cells)}'))
            continue
        rows.append((line_no, cells))
    return rows


def load_catalog(path, problems, stats):
    """Возвращает (артикул -> запись, артикул -> номера строк с ошибками)."""
    items, bad = {}, {}
    for line, cells in read_rows(path, 3, (1, 2), 'каталог', problems, stats):
        raw = ';'.join(cells)
        art = norm_article(cells[0])
        if not art:
            problems.append(problem('каталог', line, '', raw, 'пустой артикул'))
            continue
        try:
            price = parse_num(cells[1], 'цена').quantize(CENT, ROUND_HALF_UP)
            stock = parse_num(cells[2], 'остаток', integer=True)
            if price == 0:
                raise ValueError('нулевая цена')
        except ValueError as e:
            problems.append(problem('каталог', line, art, raw, str(e)))
            bad.setdefault(art, []).append(line)
            continue
        if art not in items:
            items[art] = {'lines': [], 'raws': [], 'price': price, 'stock': stock, 'conflict': False}
        item = items[art]
        item['lines'].append(line)
        item['raws'].append(raw)
        if (item['price'], item['stock']) != (price, stock):
            item['conflict'] = True  # одинаковый дубль учитываем один раз, разный — на проверку
    for art, item in items.items():
        if item['conflict']:
            for line, raw in zip(item['lines'], item['raws']):
                problems.append(problem('каталог', line, art, raw,
                                        f'конфликтующий дубль в каталоге (строки {join(item["lines"])})'))
    return items, bad


def load_price(path, problems, stats):
    """артикул -> список строк прайса; цена и остаток пересчитаны в штуки."""
    groups = {}
    for line, cells in read_rows(path, 5, (2, 3, 4), 'прайс', problems, stats):
        raw = ';'.join(cells)
        art = norm_article(cells[0])
        rec = {'line': line, 'raw': raw, 'name': ' '.join(cells[1].split()), 'ok': False,
               'stock_hint': None}
        if not art:
            problems.append(problem('прайс', line, '', raw, 'пустой артикул'))
            continue
        errors = []

        def get(i, what, integer=False):
            try:
                return parse_num(cells[i], what, integer)
            except ValueError as e:
                errors.append(str(e))
                return None

        pack_price = get(2, 'цена упаковки')
        per_pack = get(3, 'штук в упаковке', integer=True)
        packs = get(4, 'остаток упаковок', integer=True)
        if pack_price == 0:
            errors.append('нулевая цена')
        if per_pack == 0:
            errors.append('нулевая упаковка: штук в упаковке = 0')
        if per_pack and packs is not None:
            rec['stock_hint'] = packs * per_pack  # остаток в штуках — для справки, даже если цена битая
        if not errors:
            price = (pack_price / per_pack).quantize(CENT, ROUND_HALF_UP)
            if price == 0:
                errors.append('цена за штуку меньше 1 копейки')
            rec.update(price=price, stock=packs * per_pack)
        if errors:
            problems.append(problem('прайс', line, art, raw, '; '.join(errors)))
        else:
            rec['ok'] = True
        groups.setdefault(art, []).append(rec)
    return groups


def resolve(art, recs, problems):
    """Сводит дубли артикула в одну запись. Возвращает (запись, '') или (None, причина проверки)."""
    if any(not r['ok'] for r in recs):
        return None, 'ошибка в строке прайса, см. problems.csv'
    variants = {(r['name'].lower(), r['price'], r['stock']) for r in recs}
    if len(variants) > 1:
        lines = join(r['line'] for r in recs)
        prices = ' / '.join(fmt(r['price']) for r in recs)
        for r in recs:
            problems.append(problem('прайс', r['line'], art, r['raw'],
                                    f'конфликтующий дубль (строки {lines}; цены за шт: {prices})'))
        return None, f'конфликтующие дубли в прайсе (строки {lines})'
    return recs[0], ''


def compare(catalog_path, price_path):
    problems = []
    stats = {'каталог': 0, 'прайс': 0, 'заголовки': []}
    catalog, catalog_bad = load_catalog(catalog_path, problems, stats)
    groups = load_price(price_path, problems, stats)
    results = {}
    for art in sorted(set(catalog) | set(catalog_bad) | set(groups)):
        cat = catalog.get(art)
        recs = groups.get(art, [])
        cat_lines = sorted((cat['lines'] if cat else []) + catalog_bad.get(art, []))
        cat_ok = cat is not None and not cat['conflict'] and art not in catalog_bad
        row = {'артикул': art, 'название': recs[0]['name'] if recs else '',
               'статус': [], 'комментарий': [],
               'цена_было': cat['price'] if cat_ok else None, 'цена_стало': None,
               'остаток_было': cat['stock'] if cat_ok else None, 'остаток_стало': None,
               'строки_прайса': join(r['line'] for r in recs),
               'строки_каталога': join(cat_lines), 'публикация': ''}
        results[art] = row

        reasons = []
        if art in catalog_bad:
            reasons.append('ошибка в строке каталога, см. problems.csv')
        if cat and cat['conflict']:
            reasons.append('конфликтующие дубли в каталоге')
        rec = None
        if recs:
            rec, why = resolve(art, recs, problems)
            if why:
                reasons.append(why)
        elif not reasons:
            row['статус'].append('нет в прайсе')
            row['публикация'] = 'проверить: нет у поставщика'
            continue
        if rec and not reasons and cat is None and not rec['name']:
            reasons.append('новая позиция без названия')
            for r in recs:
                problems.append(problem('прайс', r['line'], art, r['raw'], 'пустое название у новой позиции'))
        if reasons:
            row['статус'].append('на проверке')
            row['комментарий'].extend(reasons)
            row['публикация'] = ON_REVIEW
            hints = {r['stock_hint'] for r in recs if r['stock_hint'] is not None}
            if len(hints) == 1:
                row['комментарий'].append(f'остаток в прайсе: {fmt(hints.pop())} шт')
            if not recs:
                row['комментарий'].append('нет в прайсе')
            elif cat is None and art not in catalog_bad:
                row['комментарий'].append('артикула нет в каталоге')
            continue

        if len(recs) > 1:
            row['комментарий'].append(f'одинаковые дубли (строки {row["строки_прайса"]}) учтены один раз')
        if cat and len(cat['lines']) > 1:
            row['комментарий'].append(f'одинаковые дубли в каталоге (строки {join(cat["lines"])})')
        row['цена_стало'], row['остаток_стало'] = rec['price'], rec['stock']
        if cat is None:
            row['статус'].append('новая позиция')
        else:
            if rec['price'] != cat['price']:
                row['статус'].append('изменение цены')
                change = (rec['price'] - cat['price']) / cat['price']
                if abs(change) > BIG_CHANGE:
                    pct = (change * 100).quantize(Decimal('1'), ROUND_HALF_UP)
                    row['комментарий'].append(f'резкое изменение цены: {pct:+}%, проверьте упаковку/единицы')
            if rec['stock'] != cat['stock']:
                row['статус'].append('изменение наличия')
            if not row['статус']:
                row['статус'].append('без изменений')
        row['публикация'] = ZERO_STOCK if rec['stock'] == 0 else 'да'
    problems.sort(key=lambda p: (p['файл'] != 'каталог', p['строка']))
    return results, problems, stats


def fmt(v):
    """Decimal -> '240' или '333,33' (запятая — для русского Excel); список -> 'a; b'."""
    if v is None:
        return ''
    if isinstance(v, Decimal):
        if v == v.to_integral_value():
            return str(int(v))
        return f'{v:.2f}'.replace('.', ',')
    if isinstance(v, list):
        return '; '.join(v)
    return str(v)


def cell(v):
    """Значение для CSV. Текст, начинающийся с = + - @, Excel принял бы за формулу — экранируем."""
    s = fmt(v)
    return "'" + s if s[:1] in ('=', '+', '-', '@') else s


def write_csv(path, columns, rows):
    # utf-8-sig и ';' — чтобы Excel под Windows открыл кириллицу без проблем
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(columns)
        for r in rows:
            w.writerow([cell(r[c]) for c in columns])


def print_summary(results, problems, stats, out_dir):
    bad = {f: len({p['строка'] for p in problems if p['файл'] == f}) for f in ('каталог', 'прайс')}
    counts = {}
    for row in results.values():
        for s in row['статус']:
            counts[s] = counts.get(s, 0) + 1
    print(f'Прочитано строк:   каталог {stats["каталог"]}, прайс {stats["прайс"]}')
    print(f'Обработано строк:  каталог {stats["каталог"] - bad["каталог"]}, прайс {stats["прайс"] - bad["прайс"]}')
    print(f'Проблемных строк:  каталог {bad["каталог"]}, прайс {bad["прайс"]} (подробно в problems.csv)')
    for h in stats['заголовки']:
        print(f'Пропущен заголовок: {h}')
    print(f'Артикулов в результате: {len(results)}')
    for s, n in sorted(counts.items()):
        print(f'  {s}: {n}')
    print(f'  не публиковать (остаток 0): {sum(r["публикация"] == ZERO_STOCK for r in results.values())}')
    print()
    for r in results.values():
        parts = [f'{r["артикул"]} {r["название"]}'.strip() + f': {fmt(r["статус"])}']
        if r['цена_было'] is not None or r['цена_стало'] is not None:
            parts.append(f'цена {fmt(r["цена_было"]) or "—"} → {fmt(r["цена_стало"]) or "?"}')
        if r['остаток_было'] is not None or r['остаток_стало'] is not None:
            parts.append(f'остаток {fmt(r["остаток_было"]) or "—"} → {fmt(r["остаток_стало"]) or "?"}')
        parts.append(f'публикация: {r["публикация"]}')
        parts.append(f'строки прайса: {r["строки_прайса"] or "—"}, каталога: {r["строки_каталога"] or "—"}')
        if r['комментарий']:
            parts.append(fmt(r['комментарий']))
        print(' | '.join(parts))
    print(f'\nФайлы: {out_dir / "result.csv"}, {out_dir / "problems.csv"}')


def main(argv):
    if len(argv) > 1 and argv[1] in ('-h', '--help', '/?'):
        print(__doc__)
        return 0
    if len(argv) > 4:
        print('Слишком много аргументов. Справка: python compare.py --help')
        return 1
    catalog_path = Path(argv[1] if len(argv) > 1 else 'catalog.csv')
    price_path = Path(argv[2] if len(argv) > 2 else 'price.csv')
    out_dir = Path(argv[3] if len(argv) > 3 else 'output')
    for p in (catalog_path, price_path):
        if not p.is_file():
            print(f'Файл не найден: {p}')
            return 1
    out_files = (out_dir / 'result.csv', out_dir / 'problems.csv')
    inputs = {catalog_path.resolve(), price_path.resolve()}
    if any(f.resolve() in inputs for f in out_files):
        print('Результат перезаписал бы входной файл. Укажите другую папку результата.')
        return 1
    try:
        results, problems, stats = compare(catalog_path, price_path)
    except OSError as e:
        print(f'Не удалось прочитать входной файл: {e}')
        return 1
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        write_csv(out_files[0], RESULT_COLUMNS, results.values())
        write_csv(out_files[1], PROBLEM_COLUMNS, problems)
    except OSError as e:
        print(f'Не удалось записать результат ({e}). Если файл открыт в Excel — закройте его.')
        return 1
    print_summary(results, problems, stats, out_dir)
    return 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main(sys.argv))
