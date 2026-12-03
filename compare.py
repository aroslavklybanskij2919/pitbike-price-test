# -*- coding: utf-8 -*-
"""Сравнение текущего каталога PitBikeMarket с новым прайсом поставщика.

Запуск:  python compare.py [каталог.csv] [прайс.csv] [папка_результата]
По умолчанию: catalog.csv, price.csv, папка output/.

Каталог: артикул;цена за штуку;остаток в штуках
Прайс:   артикул;название;цена упаковки;штук в упаковке;остаток упаковок
Исходные файлы не изменяются. Результат: output/result.csv и output/problems.csv.
"""
import csv
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal('0.01')
# Кириллические буквы, похожие на латинские (частая ошибка в артикулах)
LOOKALIKES = str.maketrans('АВЕКМНОРСТХ', 'ABEKMHOPCTX')
DASHES = str.maketrans({'–': '-', '—': '-', '‐': '-', '‑': '-', '−': '-'})
HEADER_WORDS = ('артикул', 'article', 'sku')
RESULT_COLUMNS = ['артикул', 'название', 'статус', 'цена_было', 'цена_стало',
                  'остаток_было', 'остаток_стало', 'публикация',
                  'строки_прайса', 'строки_каталога', 'комментарий']
PROBLEM_COLUMNS = ['файл', 'строка', 'артикул', 'значение', 'причина']


def norm_article(raw):
    """' pbm–101 ' -> 'PBM-101': без пробелов, верхний регистр, латиница, обычный дефис."""
    s = raw.replace('\xa0', '').replace(' ', '').strip().upper()
    return s.translate(LOOKALIKES).translate(DASHES)


def parse_num(raw, what, integer=False):
    """'1 050,50 руб.' -> Decimal('1050.50'). При ошибке ValueError с понятной причиной."""
    s = raw.strip().lower()
    for junk in ('руб.', 'руб', 'р.', '₽', '\xa0', ' ', ' '):
        s = s.replace(junk, '')
    s = s.replace(',', '.')
    if s == '':
        raise ValueError(f'пустое значение: {what}')
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(f'не число: {what}') from None
    if not value.is_finite():
        raise ValueError(f'не число: {what}')
    if value < 0:
        raise ValueError(f'отрицательное значение: {what}')
    if integer and value != value.to_integral_value():
        raise ValueError(f'дробное количество: {what}')
    return value


def problem(file, line, article, value, reason):
    return {'файл': file, 'строка': line, 'артикул': article, 'значение': value, 'причина': reason}


def read_rows(path, ncols, file_label, problems, stats):
    """Читает CSV с ';'. Пропускает пустые строки и заголовок, строки с неверным числом столбцов -> problems."""
    data = Path(path).read_bytes()
    try:
        text = data.decode('utf-8-sig')  # utf-8-sig убирает BOM от Excel
    except UnicodeDecodeError:
        text = data.decode('cp1251')     # старые выгрузки из Excel под Windows
    rows = []
    for line_no, cells in enumerate(csv.reader(text.splitlines(), delimiter=';'), start=1):
        if not any(c.strip() for c in cells):
            continue  # пустая строка — данных нет
        if line_no == 1 and cells[0].strip().lower() in HEADER_WORDS:
            continue  # строка заголовка
        stats[file_label] += 1
        if len(cells) != ncols:
            problems.append(problem(file_label, line_no, '', ';'.join(cells),
                                    f'ожидалось столбцов: {ncols}, найдено: {len(cells)}'))
            continue
        rows.append((line_no, cells))
    return rows


def load_catalog(path, problems, stats):
    """артикул -> {lines, price, stock, conflict}"""
    items = {}
    for line, cells in read_rows(path, 3, 'каталог', problems, stats):
        raw = ';'.join(cells)
        art = norm_article(cells[0])
        if not art:
            problems.append(problem('каталог', line, '', raw, 'пустой артикул'))
            continue
        try:
            price = parse_num(cells[1], 'цена').quantize(CENT)
            stock = parse_num(cells[2], 'остаток', integer=True)
        except ValueError as e:
            problems.append(problem('каталог', line, art, raw, str(e)))
            continue
        if art in items:
            prev = items[art]
            prev['lines'].append(line)
            if (prev['price'], prev['stock']) != (price, stock):
                prev['conflict'] = True
                problems.append(problem('каталог', line, art, raw,
                                        f'конфликтующий дубль артикула в каталоге (строки {join(prev["lines"])})'))
            continue  # одинаковый дубль учитываем один раз
        items[art] = {'lines': [line], 'price': price, 'stock': stock, 'conflict': False}
    return items


def load_price(path, problems, stats):
    """артикул -> список строк прайса, цена и остаток уже пересчитаны в штуки."""
    groups = {}
    for line, cells in read_rows(path, 5, 'прайс', problems, stats):
        raw = ';'.join(cells)
        art = norm_article(cells[0])
        rec = {'line': line, 'raw': raw, 'name': cells[1].strip(), 'ok': False, 'stock_hint': None}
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
        if per_pack == 0:
            errors.append('нулевая упаковка: штук в упаковке = 0')
        if per_pack and packs is not None:
            rec['stock_hint'] = packs * per_pack  # остаток в штуках, даже если цена битая
        if errors:
            problems.append(problem('прайс', line, art, raw, '; '.join(errors)))
        else:
            rec.update(ok=True,
                       price=(pack_price / per_pack).quantize(CENT, ROUND_HALF_UP),
                       stock=packs * per_pack)
        groups.setdefault(art, []).append(rec)
    return groups


def join(nums):
    return ', '.join(str(n) for n in nums)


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
    stats = {'каталог': 0, 'прайс': 0}
    catalog = load_catalog(catalog_path, problems, stats)
    groups = load_price(price_path, problems, stats)
    results = {}
    for art in sorted(set(catalog) | set(groups)):
        cat = catalog.get(art)
        recs = groups.get(art, [])
        row = {'артикул': art, 'название': recs[0]['name'] if recs else '',
               'статус': [], 'комментарий': [],
               'цена_было': cat['price'] if cat else None, 'цена_стало': None,
               'остаток_было': cat['stock'] if cat else None, 'остаток_стало': None,
               'строки_прайса': join(r['line'] for r in recs),
               'строки_каталога': join(cat['lines']) if cat else '', 'публикация': ''}
        results[art] = row
        if not recs:
            row['статус'].append('нет в прайсе')
            row['публикация'] = 'проверить: нет у поставщика'
            continue
        rec, why = resolve(art, recs, problems)
        if cat and cat['conflict']:
            rec, why = None, 'конфликтующие дубли в каталоге'
        if rec is None:
            row['статус'].append('на проверке')
            row['комментарий'].append(why)
            row['публикация'] = 'нет: до проверки'
            hints = {r['stock_hint'] for r in recs if r['stock_hint'] is not None}
            if len(hints) == 1:
                row['комментарий'].append(f'остаток в прайсе: {fmt(hints.pop())} шт')
            if not cat:
                row['комментарий'].append('артикула нет в каталоге')
            continue
        if len(recs) > 1:
            row['комментарий'].append(f'одинаковые дубли (строки {row["строки_прайса"]}) учтены один раз')
        row['цена_стало'], row['остаток_стало'] = rec['price'], rec['stock']
        if not cat:
            row['статус'].append('новая позиция')
        else:
            if rec['price'] != cat['price']:
                row['статус'].append('изменение цены')
            if rec['stock'] != cat['stock']:
                row['статус'].append('изменение наличия')
            if not row['статус']:
                row['статус'].append('без изменений')
        row['публикация'] = 'нет: остаток 0' if rec['stock'] == 0 else 'да'
    return results, problems, stats


def fmt(v):
    """Decimal -> '240' или '333,33' (запятая — для русского Excel)."""
    if v is None:
        return ''
    if isinstance(v, Decimal):
        if v == v.to_integral_value():
            return str(int(v))
        return f'{v:.2f}'.replace('.', ',')
    if isinstance(v, list):
        return '; '.join(v)
    return str(v)


def write_csv(path, columns, rows):
    # utf-8-sig и ';' — чтобы Excel под Windows открыл кириллицу без проблем
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(columns)
        for r in rows:
            w.writerow([fmt(r[c]) for c in columns])


def main(argv):
    catalog_path = argv[1] if len(argv) > 1 else 'catalog.csv'
    price_path = argv[2] if len(argv) > 2 else 'price.csv'
    out_dir = Path(argv[3] if len(argv) > 3 else 'output')
    for p in (catalog_path, price_path):
        if not Path(p).is_file():
            print(f'Файл не найден: {p}')
            return 1
    results, problems, stats = compare(catalog_path, price_path)
    problems.sort(key=lambda p: (p['файл'] != 'каталог', p['строка']))
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / 'result.csv', RESULT_COLUMNS, results.values())
    write_csv(out_dir / 'problems.csv', PROBLEM_COLUMNS, problems)

    counts = {}
    for row in results.values():
        for s in row['статус']:
            counts[s] = counts.get(s, 0) + 1
    bad = {f: len({p['строка'] for p in problems if p['файл'] == f}) for f in stats}
    print(f'Прочитано строк:   каталог {stats["каталог"]}, прайс {stats["прайс"]}')
    print(f'Обработано строк:  каталог {stats["каталог"] - bad["каталог"]}, прайс {stats["прайс"] - bad["прайс"]}')
    print(f'Проблемных строк:  каталог {bad["каталог"]}, прайс {bad["прайс"]} (подробно в problems.csv)')
    print(f'Артикулов в результате: {len(results)}')
    for s, n in sorted(counts.items()):
        print(f'  {s}: {n}')
    print(f'  не публиковать (остаток 0): {sum(r["публикация"] == "нет: остаток 0" for r in results.values())}')
    print()
    for r in results.values():
        parts = [f'{r["артикул"]} {r["название"]}: {fmt(r["статус"])}']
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
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main(sys.argv))
