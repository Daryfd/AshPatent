from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


def export(s):
    wb = Workbook()
    wb.remove(wb.active)
    labels = dict(
        zip(
            s["fields"],
            [
                "Номер публикации",
                "Юрисдикция",
                "Название",
                "Дата публикации",
                "Дата подачи",
                "Приоритет",
                "Номер заявки",
                "Первоначальный правообладатель",
                "Авторы",
                "Тематика",
                "Проверка сырья",
                "Источник",
            ],
        )
    )
    labels.update(
        title_ru="Перевод",
        kind="Вид публикации",
        relevance="Предварительная релевантность",
        favorite="Избранное",
    )
    for name in ["Патентная библиотека", "Избранное"]:
        ws = wb.create_sheet(name)
        ws.append(list(labels.values()))
        for r in s["rows"]:
            if name == "Избранное" and not r["favorite"]:
                continue
            ws.append([r[k] for k in labels])
            if r.get("url"):
                ws.cell(ws.max_row, 12).hyperlink = r["url"]
    ws = wb.create_sheet("Изменения")
    ws.append(["Дата UTC", "Номер", "Событие", "Поле", "Было", "Стало"])
    for h in s["history"]:
        for k, pair in h["diff"].items():
            ws.append([h["at"], h["id"], h["kind"], labels.get(k, k), *pair])
    ws = wb.create_sheet("Статистика")
    ws.append(["Локальная библиотека", "Группа", "Публикации"])
    for k, label in zip(
        ("total", "review", "favorites", "years", "topics", "regions", "owners"),
        (
            "Всего",
            "Ручная проверка",
            "Избранное",
            "Год",
            "Тема",
            "Юрисдикция",
            "Топ-10 правообладателей",
        ),
    ):
        v = s["stats"][k]
        for group, count in (v if isinstance(v, dict) else {"Все": v}).items():
            ws.append([label, group, count])
    for ws in wb:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, col in enumerate(ws.columns, 1):
            ws.column_dimensions[get_column_letter(i)].width = min(
                65, max(len(str(c.value)) for c in col) + 6
            )
            for c in col:
                if isinstance(c.value, str):
                    c.data_type = "s"
                c.alignment = Alignment(wrap_text=True, vertical="center")
                if c.row == 1:
                    c.font = Font(color="FFFFFF", bold=True)
                    c.fill = PatternFill("solid", fgColor="105448")
                elif c.hyperlink:
                    c.style = "Hyperlink"
                elif c.row % 2 == 0:
                    c.fill = PatternFill("solid", fgColor="EDF7F4")
    out = BytesIO()
    wb.save(out)
    return out.getvalue()
